"""
Main-DB connection pool.

The existing `database` module (get_postgres_connection / postgres_pool) points
at the COMMS db, where ai_langsmith_traces lives. Evaluator feedback must be
written to the MAIN db instead, so this module provides a *separate* pool that
mirrors the same pattern but reads its own env vars.

Tech team note:
  If you already have a main-db pool somewhere in `database.py`, you can delete
  this file and re-export that pool as `get_main_postgres_connection` /
  `main_postgres_pool`. The rest of the code only depends on those two names.

Env vars (see .env.example):
  Either a single DSN...
      MAIN_DATABASE_URL=postgresql://user:pass@host:5432/main_db
  ...or discrete parts:
      MAIN_DB_HOST, MAIN_DB_PORT, MAIN_DB_NAME, MAIN_DB_USER, MAIN_DB_PASSWORD
  Optional pool sizing:
      MAIN_DB_POOL_MIN (default 1), MAIN_DB_POOL_MAX (default 10)
"""
import logging
import os
from contextlib import contextmanager

from psycopg2 import pool as pg_pool

logger = logging.getLogger(__name__)

main_postgres_pool = None


def _build_pool():
    """Create the ThreadedConnectionPool for the main db, or return None."""
    minconn = int(os.getenv("MAIN_DB_POOL_MIN", "1"))
    maxconn = int(os.getenv("MAIN_DB_POOL_MAX", "10"))

    dsn = os.getenv("MAIN_DATABASE_URL")
    try:
        if dsn:
            return pg_pool.ThreadedConnectionPool(minconn, maxconn, dsn=dsn)

        host = os.getenv("MAIN_DB_HOST")
        name = os.getenv("MAIN_DB_NAME")
        user = os.getenv("MAIN_DB_USER")
        password = os.getenv("MAIN_DB_PASSWORD")
        port = os.getenv("MAIN_DB_PORT", "5432")

        if not all([host, name, user, password]):
            logger.warning(
                "[MAIN_DB] Not configured — set MAIN_DATABASE_URL or "
                "MAIN_DB_HOST/NAME/USER/PASSWORD. Eval feedback will NOT be saved."
            )
            return None

        return pg_pool.ThreadedConnectionPool(
            minconn,
            maxconn,
            host=host,
            port=port,
            dbname=name,
            user=user,
            password=password,
        )
    except Exception as e:
        logger.error(f"[MAIN_DB] Failed to initialise connection pool: {e}")
        return None


def init_main_pool():
    """Initialise the module-level pool once. Safe to call multiple times."""
    global main_postgres_pool
    if main_postgres_pool is None:
        main_postgres_pool = _build_pool()
    return main_postgres_pool


@contextmanager
def get_main_postgres_connection():
    """
    Borrow a connection from the main-db pool and return it when done.

    Usage:
        with get_main_postgres_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(...)
            conn.commit()
    """
    if main_postgres_pool is None:
        init_main_pool()
    if main_postgres_pool is None:
        raise RuntimeError("Main DB pool is not configured (see MAIN_DB_* env vars).")

    conn = main_postgres_pool.getconn()
    try:
        yield conn
    finally:
        main_postgres_pool.putconn(conn)


# Initialise on import so the pool is ready for daemon-thread writes,
# matching how the comms `database` module behaves.
init_main_pool()
