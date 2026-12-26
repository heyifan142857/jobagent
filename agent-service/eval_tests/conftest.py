import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def pg_eval_schema_setup():
    from app.db_migrate import ensure_pg_ready

    admin_url = os.environ.get(
        "JOBAGENT_EVAL_DATABASE_ADMIN_URL",
        "postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent_eval",
    )
    from sqlalchemy.engine import make_url

    if make_url(admin_url).database != "jobagent_eval":
        raise RuntimeError("Evaluation tests require jobagent_eval")
    app_password = "jobagent_app_pw"
    ensure_pg_ready(admin_url, app_password)
    yield
