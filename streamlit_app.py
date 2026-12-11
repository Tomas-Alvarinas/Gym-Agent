"""Interfaz web (Streamlit) para Gym Agent: chat + vistas de datos.

No modifica agent/graph.py, tools/*, prompts/system_prompt.py ni cli.py:
el tab de chat reutiliza build_graph() y extract_text() (definida en
cli.py) tal cual. Los tabs de datos leen directo de la capa de datos
(data/exercise_logs.py, data/exercise_goals.py, data/reminders.py), no
de las tools -- las tools devuelven texto formateado para charla, no
filas listas para una tabla.

Correr con: streamlit run streamlit_app.py
"""
import streamlit as st
from langchain_core.messages import AIMessage, HumanMessage

from agent.graph import build_graph
from cli import extract_text
from data.exercise_goals import fetch_exercise_goals
from data.exercise_logs import fetch_exercise_history
from data.reminders import fetch_reminders

st.set_page_config(page_title="Gym Agent", page_icon="🏋️")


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


def render_history_tab():
    exercise = st.text_input("Ejercicio", placeholder="ej. Press banca")
    if not exercise:
        st.caption("Escribí el nombre de un ejercicio para ver su historial.")
        return

    sessions = fetch_exercise_history(exercise)
    if not sessions:
        st.info(f"No hay registros de '{exercise}'.")
        return

    rows = []
    for session in sessions:
        for i, s in enumerate(session["sets"], start=1):
            rows.append(
                {
                    "Fecha": session["date"],
                    "Serie": i,
                    "Peso (kg)": s["weight_kg"],
                    "Peso estimado": s["weight_is_estimated"],
                    "Reps": s["reps"],
                    "Reps estimadas": s["reps_is_estimated"],
                }
            )
    st.dataframe(rows, use_container_width=True, hide_index=True)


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

tab_chat, tab_history, tab_goals, tab_reminders = st.tabs(
    ["💬 Chat", "📊 Historial", "🎯 Objetivos", "⏰ Recordatorios"]
)

with tab_chat:
    render_chat()

with tab_history:
    render_history_tab()

with tab_goals:
    render_goals_tab()

with tab_reminders:
    render_reminders_tab()
