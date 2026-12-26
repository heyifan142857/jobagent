"""Run offline demo scenarios in a freshly created disposable PostgreSQL database."""
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import psycopg
from psycopg import sql


def main() -> int:
    service = Path(__file__).resolve().parents[1] / "agent-service"
    name = "jobagent_demo_" + uuid4().hex
    host = "127.0.0.1:15432"
    owner = f"jobagent_owner:jobagent_owner_pw@{host}"
    env = dict(
        os.environ,
        DATABASE_URL=f"postgresql+psycopg://jobagent_app:jobagent_app_pw@{host}/{name}",
        DATABASE_ADMIN_URL=f"postgresql+psycopg://{owner}/{name}",
        LLM_API_KEY="",
        SILICONFLOW_API_KEY="",
    )
    with psycopg.connect(f"postgresql://{owner}/postgres", autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            return subprocess.run([
                sys.executable, "-m", "pytest", "-v", "--tb=short",
                "tests/test_auth_and_isolation.py", "tests/test_isolation_acceptance.py",
                "--junitxml=logs/isolation-demo.xml",
            ], cwd=service, env=env).returncode
        finally:
            conn.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


if __name__ == "__main__":
    sys.exit(main())
