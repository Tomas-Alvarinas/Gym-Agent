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
import os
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

st.set_page_config(page_title="Gym Agent", page_icon="🏋️", layout="wide")


def _get_secret(key: str) -> str | None:
    """Lee 'key' de st.secrets (configurado en Streamlit Community
    Cloud) o, si no hay secrets.toml, de una variable de entorno (caso
    de desarrollo local). st.secrets lanza una excepción -- no
    devuelve None -- cuando no hay ningún secrets.toml, por eso el
    try/except.
    """
    try:
        if key in st.secrets:
            return st.secrets[key]
    except Exception:
        pass
    return os.environ.get(key)


# data/db.py lee las credenciales de Turso directo de las variables de
# entorno (para no depender de streamlit); si están en st.secrets (uso
# en la nube) las copiamos ahí antes de que algo llame a get_connection().
for _turso_key in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"):
    _turso_value = _get_secret(_turso_key)
    if _turso_value:
        os.environ[_turso_key] = _turso_value


def _check_password() -> bool:
    """Gate simple por contraseña única: alcanza para que la app no
    quede abierta a cualquiera en una URL pública (expone datos
    personales y puede gastar la cuota de la API de Gemini), sin
    construir un sistema de usuarios -- sigue siendo una app de una
    sola persona. Si no hay contraseña configurada (desarrollo local)
    no pide nada.
    """
    expected = _get_secret("APP_PASSWORD")
    if not expected:
        return True
    if st.session_state.get("authenticated"):
        return True

    st.markdown(
        f"""
        <div class="gym-agent-header">
            {_brand_logo_html(large=True)}
            <h1>Gym Agent</h1>
        </div>
        """,
        unsafe_allow_html=True,
    )
    password = st.text_input("Contraseña", type="password")
    if st.button("Entrar", icon=":material/login:", type="primary", use_container_width=True):
        if password == expected:
            st.session_state["authenticated"] = True
            st.rerun()
        else:
            st.error("Contraseña incorrecta.")
    return False


def _inject_custom_css():
    st.markdown(
        """
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

        :root {
            --gym-bg: #0B0E14;
            --gym-surface: #12161F;
            --gym-border: rgba(255, 255, 255, 0.08);
            --gym-border-strong: rgba(255, 255, 255, 0.18);
            --gym-text-muted: #9BA3AF;
            --gym-accent: #FF5A36;
            --gym-blue: #4C9CFF;
            --gym-green: #4CC97A;
            --gym-purple: #B37FEB;
            --gym-pink: #FF6FB5;
            --gym-shadow: 0 1px 2px rgba(0, 0, 0, 0.4), 0 20px 36px -22px rgba(0, 0, 0, 0.7);
            --gym-radius: 16px;
        }

        html, body, [class*="css"] {
            font-family: 'Inter', sans-serif;
        }
        h1, h2, h3, h4, .gym-agent-page-header h2, .gym-agent-header h1 {
            letter-spacing: -0.02em;
        }
        [data-testid="stAppViewContainer"] {
            background:
                radial-gradient(1100px 480px at 15% -12%, rgba(255, 90, 54, 0.09), transparent 60%),
                var(--gym-bg);
        }

        /* Fuente de íconos de Material Symbols, ya cargada por Streamlit;
           la reutilizamos en nuestro propio HTML (insignias, logo, etc.) */
        .gym-agent-icon {
            font-family: 'Material Symbols Rounded';
            font-weight: 400;
            font-style: normal;
            line-height: 1;
            display: inline-block;
            vertical-align: middle;
            white-space: nowrap;
        }

        /* Oculta el watermark de Streamlit para que se sienta como app propia */
        footer { visibility: hidden; }
        [data-testid="stDecoration"] { display: none; }

        /* Botones: más altos, táctiles, con feedback al pasar el mouse */
        .stButton > button {
            border-radius: 10px;
            min-height: 2.75rem;
            font-weight: 600;
            border: 1px solid var(--gym-border);
            transition: transform 0.12s ease, box-shadow 0.12s ease, border-color 0.12s ease;
        }
        .stButton > button:hover {
            transform: translateY(-1px);
            border-color: var(--gym-border-strong);
        }
        .stButton > button[kind="primary"] {
            border: none;
            box-shadow: 0 10px 24px -10px rgba(255, 90, 54, 0.65);
        }
        .stButton > button[kind="primary"]:hover {
            box-shadow: 0 14px 28px -10px rgba(255, 90, 54, 0.8);
        }

        /* Radio en modo "segmented control" (filtro del Historial) */
        [data-testid="stRadioGroup"] {
            gap: 0.4rem;
        }
        [data-testid="stRadioOption"] {
            border-radius: 999px;
            padding: 0.3rem 0.85rem;
            border: 1px solid var(--gym-border);
            transition: background 0.12s ease, border-color 0.12s ease;
        }
        [data-testid="stRadioOption"][data-selected="true"] {
            background: rgba(255, 90, 54, 0.16);
            border-color: var(--gym-accent);
        }

        /* Tarjetas (st.container(border=True)): elevadas, con sombra y borde sutil */
        [data-testid="stVerticalBlockBorderWrapper"] > div > [data-testid="stVerticalBlock"] {
            gap: 0.5rem;
        }
        div[data-testid="stContainer"] {
            border-radius: var(--gym-radius);
            border: 1px solid var(--gym-border) !important;
            background: linear-gradient(165deg, rgba(255, 255, 255, 0.035), rgba(255, 255, 255, 0.012));
            box-shadow: var(--gym-shadow);
        }

        /* Dropdowns de Historial/Inicio, con el mismo lenguaje visual que las tarjetas */
        [data-testid="stExpander"] {
            border: 1px solid var(--gym-border) !important;
            border-radius: var(--gym-radius) !important;
            overflow: hidden;
            box-shadow: var(--gym-shadow);
        }

        /* Tablas de series: bordes redondeados en vez del cuadrado por defecto */
        [data-testid="stDataFrame"], [data-testid="stDataFrameResizable"] {
            border-radius: 12px;
            overflow: hidden;
            border: 1px solid var(--gym-border);
        }

        /* Limita el ancho de línea del contenido en pantallas muy anchas,
           pero deja mucho más aire que el layout "centered" anterior */
        [data-testid="stMainBlockContainer"] {
            max-width: 1320px;
            padding-top: 5.5rem;
        }

        /* Header superior: ahora hace de "headliner" (logo + nombre + nav) */
        header[data-testid="stHeader"] {
            background: var(--gym-surface);
            border-bottom: 1px solid var(--gym-border);
            height: auto;
        }
        header[data-testid="stHeader"] [data-testid="stToolbar"] {
            padding: 0.65rem 1.5rem;
        }

        /* Logo del header: insignia con degradé + nombre de la app al lado */
        div[data-testid="stHeaderLogoContainer"] {
            display: flex;
            align-items: center;
            gap: 0.7rem;
            margin-right: 1.2rem;
        }
        div[data-testid="stHeaderLogoContainer"]::after {
            content: "Gym Agent";
            font-family: 'Inter', sans-serif;
            font-weight: 800;
            font-size: 1.2rem;
            letter-spacing: -0.01em;
            color: #F5F5F5;
            white-space: nowrap;
        }
        div[data-testid="stHeaderLogo"] {
            width: 2.5rem;
            height: 2.5rem;
            border-radius: 12px;
            background: linear-gradient(135deg, var(--gym-accent), #FF8A5C);
            display: flex;
            align-items: center;
            justify-content: center;
        }
        div[data-testid="stHeaderLogo"] span[data-testid="stIconMaterial"] {
            color: #1A0F0A !important;
            font-size: 1.5rem !important;
        }

        /* En pantallas angostas, Streamlit repliega la navegación superior
           a un drawer lateral (mismo testid que un sidebar normal) */
        section[data-testid="stSidebar"] {
            background: var(--gym-surface);
        }
        [data-testid="stSidebarNavLink"][aria-current="page"] {
            background: rgba(255, 90, 54, 0.16) !important;
        }
        [data-testid="stSidebarNavLink"][aria-current="page"] p {
            color: var(--gym-accent) !important;
            font-weight: 700 !important;
        }

        /* Navegación superior: links más grandes y con estado activo marcado */
        nav[data-testid="stTopNav"] {
            gap: 0.3rem;
        }
        a[data-testid="stTopNavLink"] {
            border-radius: 10px;
            padding: 0.55rem 1rem !important;
            transition: background 0.12s ease;
        }
        a[data-testid="stTopNavLink"] [data-testid="stMarkdownContainer"] p {
            font-size: 0.98rem;
            font-weight: 600;
        }
        a[data-testid="stTopNavLink"]:hover {
            background: rgba(255, 255, 255, 0.06);
        }
        a[data-testid="stTopNavLink"][aria-current="page"] {
            background: rgba(255, 90, 54, 0.16) !important;
        }
        a[data-testid="stTopNavLink"][aria-current="page"] [data-testid="stMarkdownContainer"] p {
            color: var(--gym-accent) !important;
            font-weight: 700 !important;
        }
        a[data-testid="stTopNavLink"][aria-current="page"] span[data-testid="stIconMaterial"] {
            color: var(--gym-accent) !important;
        }

        /* Logo: insignia con degradé, reutilizada en el login, el sidebar y el Inicio */
        .gym-agent-logo {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            flex-shrink: 0;
            background: linear-gradient(135deg, var(--gym-accent), #FF8A5C);
            color: #1A0F0A;
        }
        .gym-agent-logo-lg {
            width: 3.4rem;
            height: 3.4rem;
            font-size: 1.8rem;
            border-radius: 18px;
        }
        .gym-agent-logo-sm {
            width: 2.1rem;
            height: 2.1rem;
            font-size: 1.15rem;
            border-radius: 10px;
        }

        .gym-agent-header {
            display: flex;
            align-items: center;
            gap: 1rem;
            margin-bottom: 0.3rem;
        }
        .gym-agent-header h1 {
            margin: 0;
            padding: 0;
            font-size: 2rem;
            font-weight: 800;
        }
        .gym-agent-tagline {
            color: var(--gym-text-muted);
            margin: 0 0 1.3rem 0;
            font-size: 0.95rem;
        }

        /* Encabezado de cada página del sidebar (ícono + título) */
        .gym-agent-page-header {
            display: flex;
            align-items: center;
            gap: 0.75rem;
            margin-bottom: 1.2rem;
        }
        .gym-agent-page-header h2 {
            margin: 0;
            font-size: 1.5rem;
            font-weight: 800;
        }

        .gym-agent-chip {
            display: inline-block;
            padding: 0.15rem 0.6rem;
            border-radius: 999px;
            font-size: 0.78rem;
            font-weight: 700;
        }
        .gym-agent-chip.active {
            background: rgba(76, 201, 122, 0.18);
            color: #4CC97A;
        }
        .gym-agent-chip.inactive {
            background: rgba(155, 163, 175, 0.18);
            color: #9BA3AF;
        }

        /* Insignia circular con ícono, reutilizada en tarjetas de
           métricas y en los encabezados de Objetivos/Recordatorios */
        .gym-agent-icon-badge {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 2.2rem;
            height: 2.2rem;
            border-radius: 50%;
            font-size: 1.15rem;
            flex-shrink: 0;
        }
        .gym-agent-item-header {
            display: flex;
            align-items: center;
            gap: 0.65rem;
            margin-bottom: 0.3rem;
        }

        /* Tarjetas de métricas del dashboard */
        .gym-agent-stat-card {
            background: linear-gradient(165deg, rgba(255, 255, 255, 0.05), rgba(255, 255, 255, 0.015));
            border: 1px solid var(--gym-border);
            border-radius: var(--gym-radius);
            padding: 1.15rem 1.25rem;
            box-shadow: var(--gym-shadow);
            transition: transform 0.15s ease, border-color 0.15s ease;
        }
        .gym-agent-stat-card:hover {
            transform: translateY(-2px);
            border-color: var(--gym-border-strong);
        }
        .gym-agent-stat-icon-badge {
            width: 2.4rem;
            height: 2.4rem;
            font-size: 1.3rem;
            margin-bottom: 0.6rem;
        }
        .gym-agent-stat-value {
            font-size: 2rem;
            font-weight: 800;
            line-height: 1.1;
            font-variant-numeric: tabular-nums;
        }
        .gym-agent-stat-label {
            font-size: 0.8rem;
            color: var(--gym-text-muted);
            margin-top: 0.25rem;
        }
        .gym-agent-stat-sparkline {
            margin-top: 0.6rem;
            opacity: 0.9;
        }
        .gym-agent-stat-sparkline svg {
            display: block;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _material_icon_span(icon_name: str) -> str:
    return f'<span class="gym-agent-icon">{icon_name}</span>'


def _brand_logo_html(large: bool = False) -> str:
    size_class = "gym-agent-logo-lg" if large else "gym-agent-logo-sm"
    return f'<span class="gym-agent-logo {size_class}">{_material_icon_span("fitness_center")}</span>'


def _icon_badge_html(icon_name: str, color: str, extra_class: str = "") -> str:
    classes = f"gym-agent-icon-badge {extra_class}".strip()
    return (
        f'<span class="{classes}" style="background:{color}26;color:{color};">'
        f"{_material_icon_span(icon_name)}</span>"
    )


def _page_header(icon_name: str, color: str, title: str):
    st.markdown(
        f'<div class="gym-agent-page-header">'
        f'{_icon_badge_html(icon_name, color, "gym-agent-page-header-badge")}'
        f"<h2>{title}</h2>"
        f"</div>",
        unsafe_allow_html=True,
    )


_inject_custom_css()

if not _check_password():
    st.stop()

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
    _page_header("forum", "#FF6FB5", "Chat")
    st.session_state.setdefault("messages", [])

    if not st.session_state["messages"]:
        st.info(
            ":material/waving_hand: Contame qué hiciste en el gimnasio, pedime recomendaciones o fijate "
            "tu progreso. Por ejemplo:\n\n"
            "- *\"Hoy hice press banca: 3 series de 10 con 80 kilos.\"*\n"
            "- *\"¿Cómo vengo con las dominadas este mes?\"*\n"
            "- *\"Recordame entrenar lunes, miércoles y viernes a las 19:00.\"*"
        )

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


def _sets_editor_df(rows: list[dict]) -> pd.DataFrame:
    """DataFrame para un data_editor de Peso/Reps. Usa los dtypes 'nullable'
    de pandas (Float64/Int64) en vez de float/object comunes: así una
    celda sin valor queda en blanco en vez de mostrar el texto 'None'.
    """
    return pd.DataFrame(
        {
            "Peso (kg)": pd.array([r.get("Peso (kg)") for r in rows], dtype="Float64"),
            "Reps": pd.array([r.get("Reps") for r in rows], dtype="Int64"),
        }
    )


def _empty_sets_editor_df() -> pd.DataFrame:
    return _sets_editor_df([{"Peso (kg)": None, "Reps": None} for _ in range(3)])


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
    _page_header("fitness_center", "#FF5A36", "Cargar rutina")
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
        "tabla. Si es un ejercicio sin peso agregado, dejá 'Peso (kg)' vacío "
        "(va a decir 'None': significa sin valor, está bien así)."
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
                if st.button(
                    "Quitar",
                    key=f"dropset_remove_{block_id}",
                    icon=":material/close:",
                    use_container_width=True,
                ):
                    st.session_state["log_dropset_blocks"].remove(block_id)
                    st.session_state.pop(f"dropset_serie_{block_id}", None)
                    st.session_state.pop(f"dropset_stages_{block_id}", None)
                    st.rerun()
            stage_df = st.data_editor(
                _sets_editor_df([{"Peso (kg)": None, "Reps": None}]),
                num_rows="dynamic",
                use_container_width=True,
                key=f"dropset_stages_{block_id}",
                column_config={
                    "Peso (kg)": st.column_config.NumberColumn("Peso (kg)", min_value=0.0, step=0.5),
                    "Reps": st.column_config.NumberColumn("Reps", min_value=1, step=1),
                },
            )
            dropset_entries.append((serie_num, stage_df))

    if st.button("Agregar dropset", icon=":material/add:", use_container_width=True):
        st.session_state.setdefault("log_dropset_block_next_id", 0)
        new_id = st.session_state["log_dropset_block_next_id"]
        st.session_state["log_dropset_block_next_id"] += 1
        st.session_state["log_dropset_blocks"].append(new_id)
        st.rerun()

    if not st.button(
        "Guardar entrenamiento", icon=":material/save:", type="primary", use_container_width=True
    ):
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


def _labeled_rows_df(labeled_rows: list[dict]) -> pd.DataFrame:
    """Tabla de solo lectura del Historial. Arma Peso/Reps como texto propio
    (en vez de delegar en NumberColumn) porque esta versión de Streamlit
    muestra el texto "None" para celdas numéricas vacías; acá controlamos
    nosotros el placeholder ("—") para que se vea prolijo.
    """
    return pd.DataFrame(
        {
            "Serie": [r["Serie"] for r in labeled_rows],
            "Escalón": [r["Escalón"] for r in labeled_rows],
            "Peso (kg)": [
                "—" if r["Peso (kg)"] is None else f"{r['Peso (kg)']:g}" for r in labeled_rows
            ],
            "Reps": ["—" if r["Reps"] is None else str(r["Reps"]) for r in labeled_rows],
        }
    )


def render_history_tab():
    _page_header("bar_chart", "#4C9CFF", "Historial")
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
        st.dataframe(_labeled_rows_df(labeled_rows), use_container_width=True, hide_index=True)

        if st.session_state.get(confirm_key):
            st.warning("¿Seguro que querés borrar este registro? No se puede deshacer.")
            col_yes, col_no = st.columns(2)
            with col_yes:
                if st.button(
                    "Sí, borrar",
                    key=f"history_confirm_yes_{session_id}",
                    icon=":material/delete:",
                    type="primary",
                    use_container_width=True,
                ):
                    delete_exercise_session.invoke({"session_id": session_id})
                    st.session_state.pop(confirm_key, None)
                    st.rerun()
            with col_no:
                if st.button(
                    "Cancelar",
                    key=f"history_confirm_no_{session_id}",
                    icon=":material/close:",
                    use_container_width=True,
                ):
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
            elif st.button(
                "Editar", key=f"history_edit_{session_id}", icon=":material/edit:", use_container_width=True
            ):
                st.session_state[editing_key] = True
                st.rerun()
        with col_delete:
            if st.button(
                "Borrar", key=f"history_delete_{session_id}", icon=":material/delete:", use_container_width=True
            ):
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
        _sets_editor_df(labeled_rows),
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
        if st.button(
            "Guardar cambios",
            key=f"history_save_{session_id}",
            icon=":material/save:",
            type="primary",
            use_container_width=True,
        ):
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
        if st.button(
            "Cancelar", key=f"history_cancel_{session_id}", icon=":material/close:", use_container_width=True
        ):
            st.session_state.pop(editing_key, None)
            st.rerun()


def _status_chip(is_active: bool) -> str:
    cls = "active" if is_active else "inactive"
    label = "Activo" if is_active else "Inactivo"
    return f"<span class='gym-agent-chip {cls}'>{label}</span>"


def render_goals_tab():
    _page_header("flag", "#4CC97A", "Objetivos")
    goals = fetch_exercise_goals(active_only=False)
    if not goals:
        st.info(
            ":material/flag: Todavía no tenés objetivos cargados. Pedíselo al chat, por ejemplo: "
            "*\"Quiero hacer 10 dominadas para marzo.\"*"
        )
        return

    for goal in goals:
        with st.container(border=True):
            st.markdown(
                f'<div class="gym-agent-item-header">'
                f'{_icon_badge_html("flag", "#4CC97A")}'
                f"<span><strong>{goal['exercise']}</strong> {_status_chip(goal['is_active'])}</span>"
                f"</div>",
                unsafe_allow_html=True,
            )
            detail = f"{goal['target_reps']} reps"
            if goal["target_weight_kg"] is not None:
                detail += f" con {goal['target_weight_kg']} kg"
            else:
                detail += " con tu propio peso corporal"
            if goal["target_date"]:
                detail += f" · objetivo para el {goal['target_date']}"
            st.caption(detail)


_WEEKDAY_ABBR = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def _format_schedule(reminder: dict) -> str:
    if reminder["recurrence_type"] == "daily":
        return f"Todos los días a las {reminder['time']}"
    days = ", ".join(_WEEKDAY_ABBR[d] for d in reminder["weekdays"])
    return f"{days} a las {reminder['time']}"


def render_reminders_tab():
    _page_header("notifications", "#B37FEB", "Recordatorios")
    reminders = fetch_reminders(active_only=False)
    if not reminders:
        st.info(
            ":material/notifications: Todavía no tenés recordatorios. Pedíselo al chat, por ejemplo: "
            "*\"Recordame entrenar lunes, miércoles y viernes a las 19:00.\"*"
        )
        return

    for reminder in reminders:
        with st.container(border=True):
            st.markdown(
                f'<div class="gym-agent-item-header">'
                f'{_icon_badge_html("notifications", "#B37FEB")}'
                f"<span><strong>{reminder['message']}</strong> {_status_chip(reminder['is_active'])}</span>"
                f"</div>",
                unsafe_allow_html=True,
            )
            schedule_line = _format_schedule(reminder)
            if reminder["category"]:
                schedule_line += f" · {reminder['category']}"
            st.caption(schedule_line)


def _sparkline_svg(values: list[int], color: str) -> str:
    """Mini gráfico de línea para una tarjeta de métrica. Si no hay
    actividad en todo el rango, dibuja una línea plana en vez de
    dividir por cero.
    """
    if len(values) < 2:
        return ""
    max_value = max(values) or 1
    step = 100 / (len(values) - 1)
    points = " ".join(
        f"{i * step:.1f},{18 - (v / max_value) * 16:.1f}" for i, v in enumerate(values)
    )
    return (
        f'<svg viewBox="0 0 100 20" width="100%" height="24" preserveAspectRatio="none">'
        f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )


def _stat_card(col, icon: str, value: str, label: str, color: str, sparkline: list[int] | None = None):
    sparkline_html = ""
    if sparkline is not None:
        sparkline_html = f'<div class="gym-agent-stat-sparkline">{_sparkline_svg(sparkline, color)}</div>'
    with col:
        st.markdown(
            f"""
            <div class="gym-agent-stat-card">
                {_icon_badge_html(icon, color, "gym-agent-stat-icon-badge")}
                <div class="gym-agent-stat-value">{value}</div>
                <div class="gym-agent-stat-label">{label}</div>
                {sparkline_html}
            </div>
            """,
            unsafe_allow_html=True,
        )


def _sessions_per_day_df(sessions: list[dict], since: date, until: date) -> pd.DataFrame:
    counts: dict[str, int] = {}
    for session in sessions:
        counts[session["date"]] = counts.get(session["date"], 0) + 1

    all_days = [(since + timedelta(days=i)).isoformat() for i in range((until - since).days + 1)]
    return pd.DataFrame(
        {"Entrenamientos": [counts.get(day, 0) for day in all_days]}, index=all_days
    )


def render_dashboard_tab():
    _page_header("home", "#FF5A36", "Inicio")
    st.markdown(
        """
        <p class="gym-agent-tagline" style="margin-top: -0.8rem;">Tu entrenador personal con memoria:
        cargá tus entrenamientos, seguí tu progreso y no te pierdas ni una serie.</p>
        """,
        unsafe_allow_html=True,
    )

    today = today_in_argentina()
    since_30d_date = today - timedelta(days=29)

    sessions_30d = fetch_sessions(date_from=since_30d_date.isoformat())
    chart_df_30 = _sessions_per_day_df(sessions_30d, since_30d_date, today)
    sparkline_30 = chart_df_30["Entrenamientos"].tolist()
    sparkline_7 = sparkline_30[-7:]

    since_7d = (today - timedelta(days=6)).isoformat()
    days_7d = len({s["date"] for s in sessions_30d if s["date"] >= since_7d})
    days_30d = len({s["date"] for s in sessions_30d})

    active_goals = fetch_exercise_goals(active_only=True)
    active_reminders = fetch_reminders(active_only=True)

    col1, col2, col3, col4 = st.columns(4)
    _stat_card(col1, "local_fire_department", str(days_7d), "Días entrenados (7 días)", "#FF5A36", sparkline_7)
    _stat_card(col2, "calendar_month", str(days_30d), "Días entrenados (30 días)", "#4C9CFF", sparkline_30)
    _stat_card(col3, "flag", str(len(active_goals)), "Objetivos activos", "#4CC97A")
    _stat_card(col4, "notifications", str(len(active_reminders)), "Recordatorios activos", "#B37FEB")

    st.write("")
    st.markdown("#### Actividad de los últimos 14 días")
    st.bar_chart(chart_df_30.tail(14), height=220)

    st.markdown("#### Último entrenamiento")
    if not sessions_30d:
        st.info(
            ":material/info: Todavía no registraste entrenamientos en los últimos 30 días. Contale "
            "al chat qué hiciste hoy para arrancar, por ejemplo: "
            "*\"Hoy hice press banca: 3 series de 10 con 80 kilos.\"*"
        )
    else:
        last_date = max(s["date"] for s in sessions_30d)
        last_day_sessions = [s for s in sessions_30d if s["date"] == last_date]
        _render_sessions_grouped_by_day(last_day_sessions)


_PAGES = [
    st.Page(render_dashboard_tab, title="Inicio", icon=":material/home:", default=True),
    st.Page(render_chat, title="Chat", icon=":material/forum:"),
    st.Page(render_log_workout_tab, title="Cargar rutina", icon=":material/fitness_center:"),
    st.Page(render_history_tab, title="Historial", icon=":material/bar_chart:"),
    st.Page(render_goals_tab, title="Objetivos", icon=":material/flag:"),
    st.Page(render_reminders_tab, title="Recordatorios", icon=":material/notifications:"),
]

# El nombre "Gym Agent" se agrega al lado del logo vía CSS (::after en
# stHeaderLogoContainer, en _inject_custom_css) porque st.logo no admite
# texto junto al ícono.
st.logo(image=":material/fitness_center:", size="large")

_current_page = st.navigation(_PAGES, position="top")
_current_page.run()
