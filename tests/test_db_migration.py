"""Pruebas de las migraciones idempotentes de data/db.py:

1. reminders.last_triggered_at (V3.1 -> V3.2): agregar una columna.
2. exercise_goals.target_weight_kg NOT NULL -> nullable (V4.1 -> V4.2):
   aflojar un constraint existente.
3. exercise_sets.set_number (soporte de dropsets): agregar una columna.

Todas usan un archivo SQLite temporal propio -- nunca tocan
data/gym_agent.db.
"""
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

# Schema literal de V3.1: reminders tal como la creaba data/db.py antes
# de agregar last_triggered_at. No se reutiliza el _SCHEMA actual a
# propósito, para simular fielmente una DB vieja real, no la de hoy.
_V3_1_SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message TEXT NOT NULL,
    category TEXT,
    time TEXT NOT NULL,
    recurrence_type TEXT NOT NULL,
    weekdays TEXT,
    timezone TEXT NOT NULL DEFAULT 'America/Argentina/Buenos_Aires',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
"""

# Schema literal de V4.1: exercise_goals tal como la creaba data/db.py
# antes de permitir target_weight_kg nulo (objetivos de peso corporal).
_V4_1_SCHEMA = """
CREATE TABLE IF NOT EXISTS exercise_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise TEXT NOT NULL,
    target_weight_kg REAL NOT NULL,
    target_reps INTEGER NOT NULL,
    target_date TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_goal_per_exercise
ON exercise_goals(exercise COLLATE NOCASE)
WHERE is_active = 1;
"""

# Schema literal de antes de soportar dropsets: exercise_sessions /
# exercise_sets sin set_number.
_PRE_DROPSET_SCHEMA = """
CREATE TABLE IF NOT EXISTS exercise_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise TEXT NOT NULL,
    date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exercise_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES exercise_sessions(id) ON DELETE CASCADE,
    set_order INTEGER NOT NULL,
    reps INTEGER,
    reps_is_estimated INTEGER NOT NULL DEFAULT 0,
    weight_kg REAL,
    weight_is_estimated INTEGER NOT NULL DEFAULT 0
);
"""


def _make_v3_1_db_with_existing_reminder(db_path: Path) -> int:
    """Crea un archivo SQLite con el schema viejo (sin last_triggered_at)
    y un reminder insertado directamente, simulando datos reales
    preexistentes de un usuario. Devuelve el id del reminder insertado.
    """
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_V3_1_SCHEMA)
        cursor = conn.execute(
            "INSERT INTO reminders "
            "(message, category, time, recurrence_type, weekdays, timezone, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "probar la alarma de Telegram",
                None,
                "19:24",
                "daily",
                None,
                "America/Argentina/Buenos_Aires",
                1,
                "2026-09-20T10:00:00-03:00",
            ),
        )
        conn.commit()
        reminder_id = cursor.lastrowid
    finally:
        conn.close()
    return reminder_id


def test_migration_adds_column_preserves_data_and_is_idempotent():
    from data.db import get_connection

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "v3_1_legacy.db"
        reminder_id = _make_v3_1_db_with_existing_reminder(db_path)

        # Confirmamos el punto de partida: la DB "vieja" todavia no
        # tiene la columna, tal como la tendria un usuario real de V3.1.
        raw_conn = sqlite3.connect(db_path)
        columns_before = {row[1] for row in raw_conn.execute("PRAGMA table_info(reminders)")}
        raw_conn.close()
        assert "last_triggered_at" not in columns_before

        # Mecanismo normal de inicializacion/migracion: el mismo que usa
        # toda la app en cada conexion.
        conn = get_connection(db_path)
        try:
            columns_after = {row["name"] for row in conn.execute("PRAGMA table_info(reminders)")}
            assert "last_triggered_at" in columns_after

            row = conn.execute(
                "SELECT * FROM reminders WHERE id = ?", (reminder_id,)
            ).fetchone()
            assert row is not None
            assert row["message"] == "probar la alarma de Telegram"
            assert row["time"] == "19:24"
            assert row["recurrence_type"] == "daily"
            assert row["weekdays"] is None
            assert row["timezone"] == "America/Argentina/Buenos_Aires"
            assert bool(row["is_active"]) is True
            assert row["created_at"] == "2026-09-20T10:00:00-03:00"
            assert row["last_triggered_at"] is None
        finally:
            conn.close()

        # Idempotencia: reabrir la conexion (misma DB, ya migrada) no
        # debe fallar ni duplicar/alterar nada.
        conn2 = get_connection(db_path)
        try:
            columns_again = {row["name"] for row in conn2.execute("PRAGMA table_info(reminders)")}
            assert "last_triggered_at" in columns_again

            rows = conn2.execute("SELECT * FROM reminders").fetchall()
            assert len(rows) == 1
            assert rows[0]["id"] == reminder_id
            assert rows[0]["last_triggered_at"] is None
        finally:
            conn2.close()


def test_migration_is_noop_on_a_fresh_v3_2_database():
    from data.db import get_connection

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "fresh.db"

        # Una DB nueva ya se crea con la columna incluida en _SCHEMA;
        # el paso de migracion no debe hacer nada ni fallar.
        conn = get_connection(db_path)
        try:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(reminders)")}
            assert "last_triggered_at" in columns
        finally:
            conn.close()


def _make_v4_1_db_with_existing_goal(db_path: Path) -> int:
    """Crea un archivo SQLite con el schema viejo de exercise_goals
    (target_weight_kg NOT NULL) y un objetivo insertado directamente,
    simulando datos reales preexistentes de un usuario (incluido el
    caso real que motivo este cambio: un valor de peso "inventado"
    como placeholder para un ejercicio de peso corporal). Devuelve el
    id del objetivo insertado.
    """
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_V4_1_SCHEMA)
        cursor = conn.execute(
            "INSERT INTO exercise_goals "
            "(exercise, target_weight_kg, target_reps, target_date, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("Dominadas", 1, 8, None, 1, "2026-09-20T10:00:00-03:00"),
        )
        conn.commit()
        goal_id = cursor.lastrowid
    finally:
        conn.close()
    return goal_id


def test_exercise_goals_weight_migration_relaxes_constraint_preserves_data_and_is_idempotent():
    from data.db import get_connection

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "v4_1_legacy.db"
        goal_id = _make_v4_1_db_with_existing_goal(db_path)

        # Confirmamos el punto de partida: la DB "vieja" todavia tiene
        # target_weight_kg NOT NULL, tal como la tendria un usuario
        # real de V4.1.
        raw_conn = sqlite3.connect(db_path)
        notnull_before = {
            row[1]: row[3] for row in raw_conn.execute("PRAGMA table_info(exercise_goals)")
        }
        raw_conn.close()
        assert notnull_before["target_weight_kg"] == 1

        # Mecanismo normal de inicializacion/migracion: el mismo que usa
        # toda la app en cada conexion.
        conn = get_connection(db_path)
        try:
            notnull_after = {
                row["name"]: row["notnull"]
                for row in conn.execute("PRAGMA table_info(exercise_goals)")
            }
            assert notnull_after["target_weight_kg"] == 0

            row = conn.execute(
                "SELECT * FROM exercise_goals WHERE id = ?", (goal_id,)
            ).fetchone()
            assert row is not None
            assert row["exercise"] == "Dominadas"
            assert row["target_weight_kg"] == 1  # dato viejo preservado tal cual
            assert row["target_reps"] == 8
            assert row["target_date"] is None
            assert bool(row["is_active"]) is True
            assert row["created_at"] == "2026-09-20T10:00:00-03:00"

            # La migracion debe permitir ahora insertar un objetivo con
            # peso NULO (lo que motivo el cambio).
            conn.execute(
                "INSERT INTO exercise_goals "
                "(exercise, target_weight_kg, target_reps, target_date, is_active, created_at) "
                "VALUES (?, NULL, ?, ?, 1, ?)",
                ("Flexiones", 30, None, "2026-09-20T10:00:00-03:00"),
            )
            conn.commit()
        finally:
            conn.close()

        # El indice unico parcial debe seguir vigente tras la migracion:
        # un segundo objetivo activo para "Dominadas" debe rechazarse.
        conn_check = get_connection(db_path)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                conn_check.execute(
                    "INSERT INTO exercise_goals "
                    "(exercise, target_weight_kg, target_reps, target_date, is_active, created_at) "
                    "VALUES (?, ?, ?, ?, 1, ?)",
                    ("dominadas", 5, 10, None, "2026-09-21T10:00:00-03:00"),
                )
        finally:
            conn_check.close()

        # Idempotencia: reabrir la conexion (misma DB, ya migrada) no
        # debe fallar ni duplicar/alterar nada.
        conn2 = get_connection(db_path)
        try:
            notnull_again = {
                row["name"]: row["notnull"]
                for row in conn2.execute("PRAGMA table_info(exercise_goals)")
            }
            assert notnull_again["target_weight_kg"] == 0

            rows = conn2.execute("SELECT * FROM exercise_goals ORDER BY id").fetchall()
            assert len(rows) == 2
            assert rows[0]["exercise"] == "Dominadas"
            assert rows[0]["target_weight_kg"] == 1
            assert rows[1]["exercise"] == "Flexiones"
            assert rows[1]["target_weight_kg"] is None
        finally:
            conn2.close()


def test_exercise_goals_weight_migration_is_noop_on_a_fresh_database():
    from data.db import get_connection

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "fresh_goals.db"

        conn = get_connection(db_path)
        try:
            notnull = {
                row["name"]: row["notnull"]
                for row in conn.execute("PRAGMA table_info(exercise_goals)")
            }
            assert notnull["target_weight_kg"] == 0
        finally:
            conn.close()


def _make_pre_dropset_db_with_existing_sets(db_path: Path) -> int:
    """Crea un archivo SQLite con el schema viejo de exercise_sets (sin
    set_number) y una sesion con 2 series insertadas directamente,
    simulando datos reales preexistentes. Devuelve el session_id.
    """
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(_PRE_DROPSET_SCHEMA)
        cursor = conn.execute(
            "INSERT INTO exercise_sessions (exercise, date) VALUES (?, ?)",
            ("Press en máquina", "2026-12-10"),
        )
        session_id = cursor.lastrowid
        conn.executemany(
            "INSERT INTO exercise_sets "
            "(session_id, set_order, reps, reps_is_estimated, weight_kg, weight_is_estimated) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (session_id, 1, 8, 0, 70, 0),
                (session_id, 2, 8, 0, 70, 0),
            ],
        )
        conn.commit()
    finally:
        conn.close()
    return session_id


def test_exercise_sets_set_number_migration_preserves_data_and_is_idempotent():
    from data.db import get_connection

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "pre_dropset_legacy.db"
        session_id = _make_pre_dropset_db_with_existing_sets(db_path)

        raw_conn = sqlite3.connect(db_path)
        columns_before = {row[1] for row in raw_conn.execute("PRAGMA table_info(exercise_sets)")}
        raw_conn.close()
        assert "set_number" not in columns_before

        conn = get_connection(db_path)
        try:
            columns_after = {
                row["name"] for row in conn.execute("PRAGMA table_info(exercise_sets)")
            }
            assert "set_number" in columns_after

            rows = conn.execute(
                "SELECT * FROM exercise_sets WHERE session_id = ? ORDER BY set_order",
                (session_id,),
            ).fetchall()
            assert len(rows) == 2
            assert rows[0]["reps"] == 8 and rows[0]["weight_kg"] == 70
            assert rows[0]["set_number"] is None  # dato viejo, sin tocar
            assert rows[1]["set_number"] is None
        finally:
            conn.close()

        # Idempotencia.
        conn2 = get_connection(db_path)
        try:
            columns_again = {
                row["name"] for row in conn2.execute("PRAGMA table_info(exercise_sets)")
            }
            assert "set_number" in columns_again
            rows_again = conn2.execute(
                "SELECT COUNT(*) AS n FROM exercise_sets WHERE session_id = ?", (session_id,)
            ).fetchone()
            assert rows_again["n"] == 2
        finally:
            conn2.close()


def test_exercise_sets_set_number_migration_is_noop_on_a_fresh_database():
    from data.db import get_connection

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "fresh_sets.db"

        conn = get_connection(db_path)
        try:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(exercise_sets)")}
            assert "set_number" in columns
        finally:
            conn.close()


def test_legacy_sets_without_set_number_display_correctly_via_tools():
    """Las filas viejas (set_number=None) deben seguir mostrandose como
    series independientes, no agruparse entre si por error.
    """
    from unittest.mock import patch as _patch

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "pre_dropset_legacy_tools.db"
        _make_pre_dropset_db_with_existing_sets(db_path)

        with _patch("data.db.DB_PATH", db_path):
            from tools.exercise_tools import get_exercise_history

            result = get_exercise_history.invoke({"exercise": "Press en máquina"})
            assert "70.0 kg, 8 reps; 70.0 kg, 8 reps" in result
            assert "→" not in result


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
