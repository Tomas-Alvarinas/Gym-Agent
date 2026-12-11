"""Interfaz web (Streamlit) para Gym Agent: chat + vistas de datos +
carga rápida de entrenamiento por dropdown.

No modifica agent/graph.py, prompts/system_prompt.py ni cli.py: el tab
de chat reutiliza build_graph() y extract_text() (definida en cli.py)
tal cual. Los tabs de datos leen directo de la capa de datos
(data/exercise_logs.py, data/exercise_goals.py, data/reminders.py), no
de las tools -- las tools devuelven texto formateado para charla, no
filas listas para una tabla. El tab de carga rápida sí llama a la tool
log_exercise directamente (misma validación que usa el chat), pero sin
pasar por el LLM/grafo -- no hace falta interpretar lenguaje natural
cuando los datos ya vienen estructurados de un formulario.

Correr con: streamlit run streamlit_app.py
"""
from datetime import date, timedelta

import pandas as pd
import streamlit as st
from langchain_core.messages import AIMessage, HumanMessage

from agent.graph import build_graph
from cli import extract_text
from data.exercise_goals import fetch_exercise_goals
from data.exercise_logs import fetch_exercise_history, fetch_sessions
from data.reminders import fetch_reminders
from date_utils import today_in_argentina
from tools.exercise_tools import delete_exercise_session, log_exercise, update_exercise_session

st.set_page_config(page_title="Gym Agent", page_icon="🏋️")

# Organiza el dropdown de carga rápida. No restringe nada: por chat
# seguís pudiendo registrar cualquier ejercicio en texto libre, y
# "Otro ejercicio..." cubre lo que no esté en esta lista. Editable acá
# mismo, sin tocar ningún otro archivo ni la base de datos.
EXERCISE_CATALOG = {
    "Pecho": [
        "Press banca",
        "Press inclinado",
        "Aperturas en máquina",
        "Aperturas en polea",
        "Press en máquina",
    ],
    "Espalda": [
        "Dominadas",
        "Remo con polea",
        "Remo unilateral",
        "Jalón al pecho",
        "Facepull",
        "Tracciones",
        "Aperturas inversas en máquina",
    ],
    "Hombro": ["Press militar", "Elevaciones laterales", "Trapecios"],
    "Bíceps": ["Curl con barra", "Banco inclinado", "Martillo"],
    "Tríceps": [
        "Extensión en polea",
        "Rompecráneos",
        "Fondos",
        "Trasnuca en polea",
        "Unilateral en polea",
    ],
    "Pierna": [
        "Sentadilla",
        "Prensa",
        "Extensión de cuádriceps",
        "Aductores",
        "Gemelos",
        "Peso muerto",
        "Aperturas",
    ],
    "Abdominales": ["Crunch", "Elevación de piernas", "Plancha", "Crunch en polea", "Rueda abdominal"],
}
_OTRO_EJERCICIO = "Otro ejercicio..."


@st.cache_resource
def get_graph():
    return build_graph()


def render_chat():
    st.session_state.setdefault("messages", [])

    for message in st.session_state["messages"]:
        if isinstance(message, HumanMessage):
            st.chat_message("user").write(extract_text(message))
        elif isinstance(message, AIMessage):
            text = extract_text(message)
            if text:
                st.chat_message("assistant").write(text)
        # ToolMessage y otros: no se muestran, igual que cli.py (que
        # solo imprime la respuesta final de cada turno).

    user_input = st.chat_input("Escribile algo a Gym Agent...")
    if not user_input:
        return

    try:
        graph = get_graph()
    except Exception as exc:
        st.error(
            "No se pudo inicializar el agente. Revisá que GOOGLE_API_KEY "
            f"esté configurada en tu .env.\n\nDetalle: {exc}"
        )
        return

    st.session_state["messages"].append(("user", user_input))
    result = graph.invoke({"messages": st.session_state["messages"]})
    st.session_state["messages"] = result["messages"]
    st.rerun()


def _empty_sets_editor_df() -> pd.DataFrame:
    return pd.DataFrame([{"Peso (kg)": None, "Reps": None} for _ in range(3)])


def _parse_stage_rows(stage_df: pd.DataFrame) -> list[dict]:
    """Convierte las filas de un data_editor de Peso/Reps en una lista de
    escalones (dicts con 'reps'/'weight_kg'), ignorando filas vacías.
    Se usa tanto para la tabla de series base como para los escalones
    extra de un dropset: misma forma de datos en los dos casos.
    """
    stages = []
    for _, row in stage_df.iterrows():
        weight = row.get("Peso (kg)")
        reps = row.get("Reps")
        weight_empty = weight is None or pd.isna(weight)
        reps_empty = reps is None or pd.isna(reps)
        if weight_empty and reps_empty:
            continue  # fila vacía, se ignora

        stage_entry = {}
        if not reps_empty:
            stage_entry["reps"] = int(reps)
        if not weight_empty:
            stage_entry["weight_kg"] = float(weight)
        stages.append(stage_entry)
    return stages


def render_log_workout_tab():
    if "log_success_message" in st.session_state:
        st.success(st.session_state.pop("log_success_message"))

    st.session_state.setdefault("log_dropset_blocks", [])

    muscle_group = st.selectbox(
        "Grupo muscular", list(EXERCISE_CATALOG.keys()), key="log_muscle_group"
    )
    exercise_choice = st.selectbox(
        "Ejercicio", EXERCISE_CATALOG[muscle_group] + [_OTRO_EJERCICIO], key="log_exercise_choice"
    )

    if exercise_choice == _OTRO_EJERCICIO:
        exercise_name = st.text_input("Nombre del ejercicio", key="log_exercise_custom")
    else:
        exercise_name = exercise_choice

    log_date = st.date_input("Fecha", value=today_in_argentina(), key="log_date")

    st.caption(
        "Series: una fila por serie. Agregá o sacá filas con los botones de la "
        "tabla. Dejá 'Peso (kg)' vacío si es un ejercicio sin peso agregado."
    )
    sets_df = st.data_editor(
        _empty_sets_editor_df(),
        num_rows="dynamic",
        use_container_width=True,
        key="log_sets_editor",
        column_config={
            "Peso (kg)": st.column_config.NumberColumn("Peso (kg)", min_value=0.0, step=0.5),
            "Reps": st.column_config.NumberColumn("Reps", min_value=1, step=1),
        },
    )
    sets = _parse_stage_rows(sets_df)

    st.markdown("---")
    st.caption(
        "¿Alguna serie fue un dropset (bajaste de peso sin descansar, todo dentro "
        "de la misma serie)? Agregá un bloque por cada serie así, con los "
        "escalones siguientes (no repitas ahí el peso que ya pusiste arriba)."
    )

    dropset_entries = []
    for block_id in list(st.session_state["log_dropset_blocks"]):
        with st.container(border=True):
            serie_options = list(range(1, max(len(sets), 1) + 1))
            col_select, col_remove = st.columns([3, 1])
            with col_select:
                serie_num = st.selectbox(
                    "¿A qué serie le agregamos escalones extra?",
                    serie_options,
                    key=f"dropset_serie_{block_id}",
                )
            with col_remove:
                if st.button("Quitar", key=f"dropset_remove_{block_id}"):
                    st.session_state["log_dropset_blocks"].remove(block_id)
                    st.session_state.pop(f"dropset_serie_{block_id}", None)
                    st.session_state.pop(f"dropset_stages_{block_id}", None)
                    st.rerun()
            stage_df = st.data_editor(
                pd.DataFrame([{"Peso (kg)": None, "Reps": None}]),
                num_rows="dynamic",
                use_container_width=True,
                key=f"dropset_stages_{block_id}",
                column_config={
                    "Peso (kg)": st.column_config.NumberColumn("Peso (kg)", min_value=0.0, step=0.5),
                    "Reps": st.column_config.NumberColumn("Reps", min_value=1, step=1),
                },
            )
            dropset_entries.append((serie_num, stage_df))

    if st.button("+ Agregar dropset"):
        st.session_state.setdefault("log_dropset_block_next_id", 0)
        new_id = st.session_state["log_dropset_block_next_id"]
        st.session_state["log_dropset_block_next_id"] += 1
        st.session_state["log_dropset_blocks"].append(new_id)
        st.rerun()

    if not st.button("Guardar entrenamiento", type="primary"):
        return

    if not exercise_name or not exercise_name.strip():
        st.error("Elegí o escribí un ejercicio antes de guardar.")
        return

    if not sets:
        st.error("Agregá al menos una serie con reps y/o peso antes de guardar.")
        return

    for serie_num, stage_df in dropset_entries:
        extra_stages = _parse_stage_rows(stage_df)
        if not extra_stages:
            continue
        sets[serie_num - 1].setdefault("extra_stages", [])
        sets[serie_num - 1]["extra_stages"].extend(extra_stages)

    result = log_exercise.invoke(
        {"exercise": exercise_name.strip(), "sets": sets, "date": log_date.isoformat()}
    )

    if result.startswith("No se pudo"):
        st.error(result)
        return

    st.session_state["log_success_message"] = result
    del st.session_state["log_sets_editor"]
    for block_id in st.session_state["log_dropset_blocks"]:
        st.session_state.pop(f"dropset_serie_{block_id}", None)
        st.session_state.pop(f"dropset_stages_{block_id}", None)
    st.session_state["log_dropset_blocks"] = []
    st.rerun()


def _rows_with_serie_labels(sets: list[dict]) -> list[dict]:
    """Numera cada fila con su serie y, si es parte de un dropset, su
    escalón dentro de esa serie. Filas consecutivas con el mismo
    set_number (no None) son el mismo dropset; set_number None siempre
    arranca una serie nueva (dato viejo, sin agrupar).
    """
    rows = []
    serie_idx = 0
    stage_idx = 0
    last_set_number = object()  # sentinel: nunca es igual a un set_number real
    for s in sets:
        set_number = s["set_number"]
        if set_number is not None and set_number == last_set_number:
            stage_idx += 1
        else:
            serie_idx += 1
            stage_idx = 1
            last_set_number = set_number
        rows.append(
            {
                "Serie": serie_idx,
                "Escalón": stage_idx,
                "Peso (kg)": s["weight_kg"],
                "Reps": s["reps"],
            }
        )
    return rows


def render_history_tab():
    filter_mode = st.radio(
        "Ver",
        ["Últimos días", "Por fecha", "Por ejercicio"],
        horizontal=True,
        key="history_filter_mode",
    )

    show_exercise_column = True
    if filter_mode == "Por fecha":
        picked_date = st.date_input(
            "Fecha", value=today_in_argentina(), key="history_date_filter"
        )
        sessions = fetch_sessions(
            date_from=picked_date.isoformat(), date_to=picked_date.isoformat()
        )
    elif filter_mode == "Por ejercicio":
        col1, col2 = st.columns(2)
        with col1:
            muscle_group = st.selectbox(
                "Grupo muscular", list(EXERCISE_CATALOG.keys()), key="history_muscle_group"
            )
        with col2:
            exercise_choice = st.selectbox(
                "Ejercicio",
                EXERCISE_CATALOG[muscle_group] + [_OTRO_EJERCICIO],
                key="history_exercise_choice",
            )
        if exercise_choice == _OTRO_EJERCICIO:
            exercise = st.text_input("Nombre del ejercicio", key="history_exercise_custom")
        else:
            exercise = exercise_choice

        if not exercise or not exercise.strip():
            st.caption("Elegí o escribí un ejercicio para ver su historial.")
            return

        sessions = fetch_exercise_history(exercise.strip())
        for session in sessions:
            session["exercise"] = exercise.strip()
        show_exercise_column = False
    else:  # "Últimos días" (default: no hay que buscar nada)
        days = st.slider(
            "Mostrar los últimos... días", min_value=7, max_value=60, value=14,
            step=7, key="history_recent_days",
        )
        since = (today_in_argentina() - timedelta(days=days)).isoformat()
        sessions = fetch_sessions(date_from=since)

    if not sessions:
        st.info("No hay registros en ese rango.")
        return

    if filter_mode == "Últimos días":
        _render_sessions_grouped_by_day(sessions)
    else:
        for session in sessions:
            _render_session_card(session, show_exercise_column)


def _render_sessions_grouped_by_day(sessions: list[dict]):
    sessions_by_date: dict[str, list[dict]] = {}
    for session in sessions:
        sessions_by_date.setdefault(session["date"], []).append(session)

    for day in dict.fromkeys(s["date"] for s in sessions):
        day_sessions = sessions_by_date[day]
        exercise_names = list(dict.fromkeys(s["exercise"] for s in day_sessions))
        is_active = any(
            st.session_state.get(f"history_editing_{s['session_id']}")
            or st.session_state.get(f"history_confirm_delete_{s['session_id']}")
            for s in day_sessions
        )
        with st.expander(f"{day} — {', '.join(exercise_names)}", expanded=is_active):
            for session in day_sessions:
                _render_session_card(session, show_exercise=True)


def _session_has_dropset(labeled_rows: list[dict]) -> bool:
    return any(r["Escalón"] > 1 for r in labeled_rows)


def _render_session_card(session: dict, show_exercise: bool):
    session_id = session["session_id"]
    labeled_rows = _rows_with_serie_labels(session["sets"])
    has_dropset = _session_has_dropset(labeled_rows)

    header = session["date"]
    if show_exercise:
        header += f" — {session['exercise']}"

    editing_key = f"history_editing_{session_id}"
    confirm_key = f"history_confirm_delete_{session_id}"

    with st.container(border=True):
        st.markdown(f"**{header}**")
        st.dataframe(labeled_rows, use_container_width=True, hide_index=True)

        if st.session_state.get(confirm_key):
            st.warning("¿Seguro que querés borrar este registro? No se puede deshacer.")
            col_yes, col_no = st.columns(2)
            with col_yes:
                if st.button("Sí, borrar", key=f"history_confirm_yes_{session_id}", type="primary"):
                    delete_exercise_session.invoke({"session_id": session_id})
                    st.session_state.pop(confirm_key, None)
                    st.rerun()
            with col_no:
                if st.button("Cancelar", key=f"history_confirm_no_{session_id}"):
                    st.session_state.pop(confirm_key, None)
                    st.rerun()
            return

        if st.session_state.get(editing_key):
            _render_session_edit_form(session, labeled_rows, editing_key)
            return

        col_edit, col_delete = st.columns(2)
        with col_edit:
            if has_dropset:
                st.caption(
                    "Esta serie es un dropset: para editarla, borrala y "
                    "volvé a cargarla desde 'Cargar rutina'."
                )
            elif st.button("✏️ Editar", key=f"history_edit_{session_id}"):
                st.session_state[editing_key] = True
                st.rerun()
        with col_delete:
            if st.button("🗑️ Borrar", key=f"history_delete_{session_id}"):
                st.session_state[confirm_key] = True
                st.rerun()


def _render_session_edit_form(session: dict, labeled_rows: list[dict], editing_key: str):
    session_id = session["session_id"]

    exercise_name = st.text_input(
        "Ejercicio", value=session["exercise"], key=f"history_edit_exercise_{session_id}"
    )
    edit_date = st.date_input(
        "Fecha",
        value=date.fromisoformat(session["date"]),
        key=f"history_edit_date_{session_id}",
    )
    edited_df = st.data_editor(
        pd.DataFrame([{"Peso (kg)": r["Peso (kg)"], "Reps": r["Reps"]} for r in labeled_rows]),
        num_rows="dynamic",
        use_container_width=True,
        key=f"history_edit_sets_{session_id}",
        column_config={
            "Peso (kg)": st.column_config.NumberColumn("Peso (kg)", min_value=0.0, step=0.5),
            "Reps": st.column_config.NumberColumn("Reps", min_value=1, step=1),
        },
    )

    col_save, col_cancel = st.columns(2)
    with col_save:
        if st.button("Guardar cambios", key=f"history_save_{session_id}", type="primary"):
            if not exercise_name or not exercise_name.strip():
                st.error("El ejercicio no puede quedar vacío.")
                return
            new_sets = _parse_stage_rows(edited_df)
            if not new_sets:
                st.error("Agregá al menos una serie con reps y/o peso.")
                return
            result = update_exercise_session.invoke(
                {
                    "session_id": session_id,
                    "exercise": exercise_name.strip(),
                    "date": edit_date.isoformat(),
                    "sets": new_sets,
                }
            )
            if result.startswith("No se pudo"):
                st.error(result)
                return
            st.session_state.pop(editing_key, None)
            st.rerun()
    with col_cancel:
        if st.button("Cancelar", key=f"history_cancel_{session_id}"):
            st.session_state.pop(editing_key, None)
            st.rerun()


def render_goals_tab():
    goals = fetch_exercise_goals(active_only=False)
    if not goals:
        st.info("No hay objetivos.")
        return
    st.dataframe(goals, use_container_width=True, hide_index=True)


def render_reminders_tab():
    reminders = fetch_reminders(active_only=False)
    if not reminders:
        st.info("No hay recordatorios.")
        return

    rows = [
        {**r, "weekdays": ",".join(map(str, r["weekdays"])) if r["weekdays"] else None}
        for r in reminders
    ]
    st.dataframe(rows, use_container_width=True, hide_index=True)


st.title("🏋️ Gym Agent")

tab_chat, tab_log, tab_history, tab_goals, tab_reminders = st.tabs(
    ["💬 Chat", "🏋️ Cargar rutina", "📊 Historial", "🎯 Objetivos", "⏰ Recordatorios"]
)

with tab_chat:
    render_chat()

with tab_log:
    render_log_workout_tab()

with tab_history:
    render_history_tab()

with tab_goals:
    render_goals_tab()

with tab_reminders:
    render_reminders_tab()
