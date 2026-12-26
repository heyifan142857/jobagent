import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .schema import ROOT


def trial(c, mode="offline", stream=False, timeout=90, **limits):
    env = {
        k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR") if k in os.environ
    }
    env["DATABASE_URL"] = os.environ.get(
        "JOBAGENT_EVAL_DATABASE_URL",
        "postgresql+psycopg://jobagent_app:jobagent_app_pw@127.0.0.1:15432/jobagent_eval",
    )
    env["DATABASE_ADMIN_URL"] = os.environ.get(
        "JOBAGENT_EVAL_DATABASE_ADMIN_URL",
        "postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent_eval",
    )
    if mode == "offline":
        env["LLM_API_KEY"] = ""
    if mode != "offline":
        for k in ["BASE_URL", "API_KEY", "MODEL"]:
            env["LLM_" + k] = os.environ["EVAL_AGENT_" + k]
    if mode == "online":
        env.update(
            EXTERNAL_JOBS_HTTP_ENABLED="true",
            EXTERNAL_JOBS_SEARCH_URL=os.environ["EVAL_JOBS_URL"],
        )
    req = dict(
        mode=mode,
        stream=stream,
        case=c.model_dump(exclude={"expect", "rubric"}),
        **limits,
    )
    with tempfile.TemporaryDirectory() as tmp:
        env.update(
            HOME=tmp,
            USERPROFILE=tmp,
            PYTHONPATH=str(ROOT / "agent-service"),
            PYTHONUTF8="1",
            PYTHONNOUSERSITE="1",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
        )
        try:
            p = subprocess.run(
                [sys.executable, "-m", "jobagent_eval.worker"],
                cwd=tmp,
                env=env,
                input=json.dumps(req),
                text=True,
                encoding="utf8",
                capture_output=True,
                check=False,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {"error": "timeout"}
        if p.returncode:
            return {
                "error": p.stderr.strip().splitlines()[-1].split(":")[0][:60]
                if p.stderr
                else "worker"
            }
        return json.loads((Path(tmp) / "result.json").read_text())
