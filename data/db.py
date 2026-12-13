"""Conexión y schema de la base de datos.

Único archivo que sabe dónde vive la base de datos y qué tablas existen.
No contiene lógica de negocio ni queries de dominio: eso vive en los
módulos de acceso a datos específicos (ej. data/exercise_logs.py).

Usa libsql en vez de sqlite3 para poder, opcionalmente, sincronizar con
una base remota en Turso (variables de entorno TURSO_DATABASE_URL y
TURSO_AUTH_TOKEN) además de funcionar como archivo local puro cuando esas
variables no están seteadas -- mismo código para desarrollo/tests y para
producción. Como libsql no tiene row_factory y devuelve tuplas planas, se
envuelve conexión y cursores para que el resto del código pueda seguir
usando conn.execute(...), .fetchall()/.fetchone() y el acceso a filas por
nombre de columna (row["col"]) exactamente como con sqlite3.Row.
"""
import os
import sqlite3
from pathlib import Path

import libsql

_CONSTRAINT_ERROR_MARKERS = (
    "UNIQUE constraint failed",
    "NOT NULL constraint failed",
    "FOREIGN KEY constraint failed",
    "CHECK constraint failed",
)


def _reraise_as_sqlite3_error(exc: Exception):
    """libsql no distingue tipos de error de integridad de SQL (todo
    llega como ValueError/libsql.Error), así que lo traducimos a
    sqlite3.IntegrityError cuando el mensaje es uno de constraint, para
    que el resto del código -- y los tests -- puedan seguir esperando
    las mismas excepciones que con sqlite3.
    """
    message = str(exc)
    if any(marker in message for marker in _CONSTRAINT_ERROR_MARKERS):
        raise sqlite3.IntegrityError(message) from exc
    raise exc

DB_PATH = Path(__file__).parent / "gym_agent.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS exercise_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise TEXT NOT NULL,
    date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exercise_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES exercise_sessions(id) ON DELETE CASCADE,
    set_order INTEGER NOT NULL,
    set_number INTEGER,
    reps INTEGER,
    reps_is_estimated INTEGER NOT NULL DEFAULT 0,
    weight_kg REAL,
    weight_is_estimated INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message TEXT NOT NULL,
    category TEXT,
    time TEXT NOT NULL,
    recurrence_type TEXT NOT NULL,
    weekdays TEXT,
    timezone TEXT NOT NULL DEFAULT 'America/Argentina/Buenos_Aires',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_triggered_at TEXT
);

CREATE TABLE IF NOT EXISTS exercise_goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exercise TEXT NOT NULL,
    target_weight_kg REAL,
    target_reps INTEGER NOT NULL,
    target_date TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_goal_per_exercise
ON exercise_goals(exercise COLLATE NOCASE)
WHERE is_active = 1;
"""


class _Row:
    """Imita sqlite3.Row: acceso por nombre de columna o índice, y
    soporta dict(row). Hace falta porque libsql no tiene row_factory y
    sus cursores devuelven tuplas planas en vez de filas con nombre.
    """

    __slots__ = ("_columns", "_values")

    def __init__(self, columns: list[str], values: tuple):
        self._columns = columns
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._values[self._columns.index(key)]
        return self._values[key]

    def keys(self) -> list[str]:
        return list(self._columns)

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return repr(dict(zip(self._columns, self._values)))


class _CursorWrapper:
    """Envuelve un cursor de libsql para que .fetchone()/.fetchall()
    devuelvan _Row (en vez de tuplas planas) y para poder iterar el
    cursor directamente, igual que con sqlite3. Trae todas las filas
    de una porque libsql no soporta fetch perezoso entre llamadas;
    para los volúmenes de esta app no es un problema.
    """

    def __init__(self, raw_cursor):
        self.lastrowid = raw_cursor.lastrowid
        self.rowcount = raw_cursor.rowcount
        if raw_cursor.description:
            columns = [col[0] for col in raw_cursor.description]
            self._rows = [_Row(columns, tuple(row)) for row in raw_cursor.fetchall()]
        else:
            self._rows = []
        self._pos = 0

    def fetchall(self) -> list[_Row]:
        rows = self._rows[self._pos :]
        self._pos = len(self._rows)
        return rows

    def fetchone(self) -> _Row | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def __iter__(self):
        return iter(self.fetchall())


class _ConnectionWrapper:
    """Envuelve libsql.Connection para que se comporte como
    sqlite3.Connection en todo lo que usa el resto del código:
    execute()/executemany() devuelven un cursor cuyas filas se acceden
    por nombre de columna, y commit() sincroniza con Turso cuando la
    conexión está en modo remoto (embedded replica).
    """

    def __init__(self, raw_conn, is_remote: bool):
        self._conn = raw_conn
        self._is_remote = is_remote

    def execute(self, sql: str, params=()) -> _CursorWrapper:
        try:
            return _CursorWrapper(self._conn.execute(sql, params))
        except Exception as exc:
            _reraise_as_sqlite3_error(exc)

    def executemany(self, sql: str, seq_of_params) -> _CursorWrapper:
        try:
            return _CursorWrapper(self._conn.executemany(sql, seq_of_params))
        except Exception as exc:
            _reraise_as_sqlite3_error(exc)

    def executescript(self, script: str) -> None:
        self._conn.executescript(script)

    def commit(self) -> None:
        self._conn.commit()
        if self._is_remote:
            self._conn.sync()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


def _ensure_column(conn: _ConnectionWrapper, table: str, column: str, column_def: str) -> None:
    """Migración idempotente: agrega 'column' a 'table' si todavía no
    existe (ej. una DB creada por una versión anterior de la app, donde
    CREATE TABLE IF NOT EXISTS no toca la tabla ya existente). No hace
    nada si la columna ya está -- seguro de llamar en cada conexión.
    """
    existing_columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in existing_columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_def}")
        conn.commit()


def _relax_exercise_goals_weight_constraint(conn: _ConnectionWrapper) -> None:
    """Migración idempotente: afloja exercise_goals.target_weight_kg de
    NOT NULL a nullable (la tabla se creó así en V4.1, antes de soportar
    objetivos de ejercicios con peso corporal). SQLite no tiene
    ALTER COLUMN: hay que recrear la tabla con el constraint nuevo,
    copiar los datos existentes tal cual (sin tocar ningún valor) y
    reemplazar la vieja. No hay FKs hacia ni desde exercise_goals, así
    que no hace falta tocar PRAGMA foreign_keys para esto.
    """
    columns = {
        row["name"]: row["notnull"] for row in conn.execute("PRAGMA table_info(exercise_goals)")
    }
    if columns.get("target_weight_kg", 0) == 0:
        return  # ya nullable: DB nueva, o ya migrada

    conn.executescript(
        """
        BEGIN TRANSACTION;

        CREATE TABLE exercise_goals_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            exercise TEXT NOT NULL,
            target_weight_kg REAL,
            target_reps INTEGER NOT NULL,
            target_date TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        );

        INSERT INTO exercise_goals_new
            (id, exercise, target_weight_kg, target_reps, target_date, is_active, created_at)
        SELECT id, exercise, target_weight_kg, target_reps, target_date, is_active, created_at
        FROM exercise_goals;

        DROP TABLE exercise_goals;

        ALTER TABLE exercise_goals_new RENAME TO exercise_goals;

        CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_goal_per_exercise
        ON exercise_goals(exercise COLLATE NOCASE)
        WHERE is_active = 1;

        COMMIT;
        """
    )


def get_connection(db_path: Path | None = None) -> _ConnectionWrapper:
    if db_path is None:
        db_path = DB_PATH

    sync_url = os.environ.get("TURSO_DATABASE_URL")
    auth_token = os.environ.get("TURSO_AUTH_TOKEN")
    is_remote = bool(sync_url)

    if is_remote:
        raw_conn = libsql.connect(str(db_path), sync_url=sync_url, auth_token=auth_token)
        raw_conn.sync()
    else:
        raw_conn = libsql.connect(str(db_path))

    conn = _ConnectionWrapper(raw_conn, is_remote=is_remote)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA)
    _ensure_column(conn, "reminders", "last_triggered_at", "TEXT")
    _ensure_column(conn, "exercise_sets", "set_number", "INTEGER")
    _relax_exercise_goals_weight_constraint(conn)
    if is_remote:
        conn.commit()
    return conn
