"""Acceso a datos de exercise_sessions/exercise_sets. Único módulo con SQL directo.

Las tools no arman queries ni conocen el modelo relacional: llaman a estas
funciones con tipos simples de Python (str/list[dict]) y reciben tipos
simples de vuelta.
"""
from pathlib import Path

from data.db import get_connection


def insert_exercise_log(
    exercise: str,
    sets: list[dict],
    date: str,
    db_path: Path | None = None,
) -> int:
    """sets: lista de
    {"reps": int | None, "reps_is_estimated": bool,
     "weight_kg": float | None, "weight_is_estimated": bool,
     "set_number": int},
    en orden. set_number agrupa escalones de un mismo dropset -- varias
    filas con el mismo set_number son una sola serie con varios pesos.
    """
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            "INSERT INTO exercise_sessions (exercise, date) VALUES (?, ?)",
            (exercise, date),
        )
        session_id = cursor.lastrowid

        conn.executemany(
            "INSERT INTO exercise_sets "
            "(session_id, set_order, set_number, reps, reps_is_estimated, weight_kg, weight_is_estimated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    session_id,
                    order,
                    s["set_number"],
                    s["reps"],
                    int(s["reps_is_estimated"]),
                    s["weight_kg"],
                    int(s["weight_is_estimated"]),
                )
                for order, s in enumerate(sets, start=1)
            ],
        )
        conn.commit()
        return session_id
    finally:
        conn.close()


def _fetch_sets_for_session(conn, session_id: int) -> list[dict]:
    set_rows = conn.execute(
        "SELECT reps, reps_is_estimated, weight_kg, weight_is_estimated, set_number "
        "FROM exercise_sets WHERE session_id = ? ORDER BY set_order ASC",
        (session_id,),
    ).fetchall()
    return [
        {
            "reps": row["reps"],
            "reps_is_estimated": bool(row["reps_is_estimated"]),
            "weight_kg": row["weight_kg"],
            "weight_is_estimated": bool(row["weight_is_estimated"]),
            "set_number": row["set_number"],
        }
        for row in set_rows
    ]


def fetch_exercise_history(
    exercise: str,
    limit: int | None = None,
    db_path: Path | None = None,
) -> list[dict]:
    """Devuelve una lista de sesiones (mas reciente primero), cada una como
    {"session_id": int, "date": str, "sets": [
        {"reps": int | None, "reps_is_estimated": bool,
         "weight_kg": float | None, "weight_is_estimated": bool,
         "set_number": int | None},
        ...
    ]}. set_number es None para filas de antes de soportar dropsets
    (cada una es su propia serie de un solo escalon).
    """
    conn = get_connection(db_path)
    try:
        session_query = (
            "SELECT id, date FROM exercise_sessions "
            "WHERE exercise = ? COLLATE NOCASE "
            "ORDER BY date DESC, id DESC"
        )
        params: list = [exercise]
        if limit is not None:
            session_query += " LIMIT ?"
            params.append(limit)

        sessions = conn.execute(session_query, params).fetchall()

        return [
            {
                "session_id": session["id"],
                "date": session["date"],
                "sets": _fetch_sets_for_session(conn, session["id"]),
            }
            for session in sessions
        ]
    finally:
        conn.close()


def fetch_sessions(
    date_from: str | None = None,
    date_to: str | None = None,
    db_path: Path | None = None,
) -> list[dict]:
    """Devuelve sesiones de TODOS los ejercicios dentro del rango de fechas
    dado (ambos extremos inclusive; None no acota ese extremo), mas
    reciente primero. Cada sesion es como fetch_exercise_history pero
    incluye tambien 'exercise'.
    """
    conn = get_connection(db_path)
    try:
        conditions = []
        params: list = []
        if date_from is not None:
            conditions.append("date >= ?")
            params.append(date_from)
        if date_to is not None:
            conditions.append("date <= ?")
            params.append(date_to)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

        sessions = conn.execute(
            f"SELECT id, exercise, date FROM exercise_sessions {where} "
            "ORDER BY date DESC, id DESC",
            params,
        ).fetchall()

        return [
            {
                "session_id": session["id"],
                "exercise": session["exercise"],
                "date": session["date"],
                "sets": _fetch_sets_for_session(conn, session["id"]),
            }
            for session in sessions
        ]
    finally:
        conn.close()


def fetch_session_by_id(session_id: int, db_path: Path | None = None) -> dict | None:
    """Devuelve {"id": int, "exercise": str, "date": str} o None si no existe."""
    conn = get_connection(db_path)
    try:
        row = conn.execute(
            "SELECT id, exercise, date FROM exercise_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def update_session_record(
    session_id: int,
    exercise: str,
    date: str,
    sets: list[dict] | None = None,
    db_path: Path | None = None,
) -> None:
    """Actualiza exercise/date de la sesion y, si sets no es None, reemplaza
    por completo sus series (mismo formato que insert_exercise_log). Todo
    ocurre en una sola transaccion: si algo falla, no queda nada aplicado.
    """
    conn = get_connection(db_path)
    try:
        conn.execute(
            "UPDATE exercise_sessions SET exercise = ?, date = ? WHERE id = ?",
            (exercise, date, session_id),
        )
        if sets is not None:
            conn.execute(
                "DELETE FROM exercise_sets WHERE session_id = ?", (session_id,)
            )
            conn.executemany(
                "INSERT INTO exercise_sets "
                "(session_id, set_order, set_number, reps, reps_is_estimated, weight_kg, weight_is_estimated) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        session_id,
                        order,
                        s["set_number"],
                        s["reps"],
                        int(s["reps_is_estimated"]),
                        s["weight_kg"],
                        int(s["weight_is_estimated"]),
                    )
                    for order, s in enumerate(sets, start=1)
                ],
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_session_record(session_id: int, db_path: Path | None = None) -> bool:
    """Elimina la sesion (y en cascada sus series, via ON DELETE CASCADE +
    PRAGMA foreign_keys). Devuelve True si existia y se elimino, False si
    el session_id no correspondia a ninguna sesion.
    """
    conn = get_connection(db_path)
    try:
        cursor = conn.execute(
            "DELETE FROM exercise_sessions WHERE id = ?", (session_id,)
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()
