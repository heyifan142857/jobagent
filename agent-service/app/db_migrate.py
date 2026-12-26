from __future__ import annotations

import os
from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from alembic import command

_AGENT_DIR = Path(__file__).resolve().parent.parent
_ALEMBIC_INI = _AGENT_DIR / "alembic.ini"


def _sql_literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def run_migrations(admin_database_url: str) -> None:
    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("script_location", str(_AGENT_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", admin_database_url)
    command.upgrade(cfg, "head")


def ensure_pg_ready(admin_database_url: str, app_password: str) -> None:
    """Create target DB, runtime role, extensions, DML grants and run Alembic migrations.

    Safe to call repeatedly on a shared Docker PostgreSQL instance (local dev or CI).
    """
    url = make_url(admin_database_url)
    database_name = url.database or "jobagent"
    owner_user = url.username or "jobagent_owner"
    maintenance_db = "postgres" if database_name != "postgres" else "template1"
    maintenance_url = url.set(database=database_name if database_name == "postgres" else maintenance_db)
    admin_password = os.environ.get("POSTGRES_OWNER_PASSWORD") or url.password
    maintenance_url = maintenance_url.set(password=admin_password) if admin_password else maintenance_url

    engine = create_engine(maintenance_url.render_as_string(hide_password=False), isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as conn:
            exists = conn.execute(text("select 1 from pg_database where datname = :db"), {"db": database_name}).first()
            if not exists:
                quoted_db = '"' + database_name.replace('"', '""') + '"'
                conn.exec_driver_sql(f"CREATE DATABASE {quoted_db}")
            escaped_pw = _sql_literal(app_password)
            conn.exec_driver_sql(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'jobagent_app') THEN "
                f"CREATE ROLE jobagent_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {escaped_pw}; "
                f"ELSE ALTER ROLE jobagent_app LOGIN PASSWORD {escaped_pw}; END IF; END $$;"
            )
    finally:
        engine.dispose()

    target_engine = create_engine(admin_database_url, isolation_level="AUTOCOMMIT")
    try:
        with target_engine.connect() as conn:
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
            conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS citext")
            conn.exec_driver_sql("GRANT USAGE ON SCHEMA public TO jobagent_app")
            conn.exec_driver_sql(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{owner_user}" IN SCHEMA public '
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO jobagent_app"
            )
            conn.exec_driver_sql(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{owner_user}" IN SCHEMA public '
                "GRANT USAGE, SELECT ON SEQUENCES TO jobagent_app"
            )
            conn.exec_driver_sql(f'GRANT ALL PRIVILEGES ON SCHEMA public TO "{owner_user}"')
    finally:
        target_engine.dispose()

    run_migrations(admin_database_url)

    post_engine = create_engine(admin_database_url, isolation_level="AUTOCOMMIT")
    try:
        with post_engine.connect() as conn:
            conn.exec_driver_sql(
                f'ALTER DEFAULT PRIVILEGES FOR ROLE "{owner_user}" IN SCHEMA public '
                "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO jobagent_app"
            )
            conn.exec_driver_sql(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO jobagent_app"
            )
            conn.exec_driver_sql("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO jobagent_app")
    finally:
        post_engine.dispose()
