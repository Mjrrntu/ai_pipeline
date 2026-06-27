#!/usr/bin/env python3
from __future__ import annotations

import html
import json
import pathlib
import sqlite3
import subprocess
import sys
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

# Intended location in the new repo: api/server.py
# Project layout assumption:
#   ai_pipeline/
#     ai_pipeline.db
#     api/server.py
#     src/ai_pipeline_db.py
#     src/run_pipeline_0_1.py   # later: src/engine.py
PROJECT_DIR = pathlib.Path(__file__).resolve().parents[1]
SRC_DIR = PROJECT_DIR / "src"
DB_PATH = PROJECT_DIR / "ai_pipeline.db"
PYTHON = PROJECT_DIR / ".venv" / "bin" / "python"
ENGINE = SRC_DIR / "engine.py"
POC_ENGINE = SRC_DIR / "run_pipeline_0_1.py"

if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import ai_pipeline_db as db  # noqa: E402


app = FastAPI(title="AI Pipeline", version="0.1")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class RunRequest(BaseModel):
    pipeline_key: str = "hello_world_translate"
    input: dict[str, Any] = Field(default_factory=dict)
    text: Optional[str] = None
    dry_run: bool = False


class RunResponse(BaseModel):
    ok: bool
    run_id: Optional[int] = None
    final_artifact_id: Optional[int] = None
    mime_type: str = ""
    content: str = ""
    stdout: str = ""
    stderr: str = ""
    error: str = ""


def connect() -> sqlite3.Connection:
    return db.connect(str(DB_PATH))


def python_executable() -> str:
    return str(PYTHON) if PYTHON.exists() else sys.executable


def engine_script() -> pathlib.Path:
    # POC compatibility: use engine.py once run_pipeline_0_1.py is renamed.
    return ENGINE if ENGINE.exists() else POC_ENGINE


def run_command(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        timeout=7200,
    )


def active_pipeline_revision_id(conn: sqlite3.Connection, pipeline_key: str) -> int:
    row = conn.execute(
        """
        SELECT pcr.pipeline_revision_id
        FROM pipelines p
        JOIN pipeline_current_revisions pcr ON pcr.pipeline_id = p.id
        WHERE p.pipeline_key = ?
        """,
        (pipeline_key,),
    ).fetchone()
    if row is None:
        raise KeyError(f"No active pipeline revision found for pipeline_key={pipeline_key!r}")
    return int(row["pipeline_revision_id"])


def latest_run_event(conn: sqlite3.Connection, run_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        """
        SELECT *
        FROM run_events
        WHERE run_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (run_id,),
    ).fetchone()


def artifact_to_content(artifact: sqlite3.Row) -> str:
    mime_type = artifact["mime_type"] or "text/plain"
    if artifact["content"]:
        if mime_type == "text/html":
            return artifact["content"]
        return f"<pre>{html.escape(artifact['content'])}</pre>"

    data = db.loads(artifact["content_json"], {})
    pretty = json.dumps(data, ensure_ascii=False, indent=2)
    return f"<pre>{html.escape(pretty)}</pre>"


def create_pipeline_run(*, pipeline_key: str, input_data: dict[str, Any]) -> int:
    conn = connect()
    try:
        conn.execute("BEGIN")
        revision_id = active_pipeline_revision_id(conn, pipeline_key)
        run_id = db.create_run(
            conn,
            pipeline_revision_id=revision_id,
            input_data=input_data,
            metadata={"source": "api", "pipeline_key": pipeline_key},
            created_by="api_server",
        )
        conn.commit()
        return run_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "db_exists": DB_PATH.exists(),
        "engine_exists": engine_script().exists(),
    }


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    # Keep frontend intentionally tiny for POC 0.1.
    return """
<!doctype html>
<html lang="fi">
<head>
  <meta charset="utf-8" />
  <title>AI Pipeline</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 900px; margin: 2rem auto; padding: 0 1rem; }
    input, textarea, button { font: inherit; }
    textarea { width: 100%; min-height: 6rem; }
    button { padding: .5rem .8rem; cursor: pointer; }
    #result { margin-top: 1.5rem; border: 1px solid #ddd; padding: 1rem; border-radius: .5rem; }
    pre { white-space: pre-wrap; }
  </style>
</head>
<body>
  <h1>AI Pipeline</h1>
  <p>POC 0.1: aja <code>hello_world_translate</code>-pipeline.</p>

  <label>Input text</label>
  <textarea id="text">Hello world.</textarea>
  <p>
    <label><input type="checkbox" id="dryRun"> dry-run</label>
  </p>
  <button id="run">Execute</button>

  <div id="result"></div>

  <script>
    const result = document.getElementById('result');
    document.getElementById('run').onclick = async () => {
      result.textContent = 'Running...';
      const res = await fetch('/api/runs', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          pipeline_key: 'hello_world_translate',
          text: document.getElementById('text').value,
          dry_run: document.getElementById('dryRun').checked
        })
      });
      const data = await res.json();
      if (!data.ok) {
        result.innerHTML = '<h2>Error</h2><pre>' + JSON.stringify(data, null, 2) + '</pre>';
        return;
      }
      result.innerHTML = '<h2>Run #' + data.run_id + '</h2>' + data.content;
    };
  </script>
</body>
</html>
"""


@app.post("/api/runs", response_model=RunResponse)
def create_and_execute_run(req: RunRequest) -> RunResponse:
    input_data = dict(req.input or {})
    if req.text is not None:
        input_data["text"] = req.text
    if not input_data:
        raise HTTPException(status_code=400, detail="Request must contain either input or text")

    try:
        run_id = create_pipeline_run(pipeline_key=req.pipeline_key, input_data=input_data)
    except Exception as exc:
        return RunResponse(ok=False, error=str(exc))

    cmd = [
        python_executable(),
        str(engine_script()),
        "--db",
        str(DB_PATH),
        "--run-id",
        str(run_id),
    ]
    if req.dry_run:
        cmd.append("--dry-run")

    result = run_command(cmd)
    if result.returncode != 0:
        return RunResponse(
            ok=False,
            run_id=run_id,
            stdout=result.stdout,
            stderr=result.stderr,
            error="engine execution failed",
        )

    conn = connect()
    try:
        final_artifact = db.latest_final_artifact(conn, run_id=run_id)
        if final_artifact is None:
            return RunResponse(
                ok=False,
                run_id=run_id,
                stdout=result.stdout,
                stderr=result.stderr,
                error="No final artifact found",
            )

        return RunResponse(
            ok=True,
            run_id=run_id,
            final_artifact_id=int(final_artifact["id"]),
            mime_type=final_artifact["mime_type"] or "",
            content=artifact_to_content(final_artifact),
            stdout=result.stdout,
            stderr=result.stderr,
        )
    finally:
        conn.close()


@app.get("/api/runs/{run_id}")
def get_run(run_id: int) -> dict[str, Any]:
    conn = connect()
    try:
        run = db.get_run(conn, run_id)
        event = latest_run_event(conn, run_id)
        final_artifact = db.latest_final_artifact(conn, run_id)
        return {
            "ok": True,
            "run": dict(run),
            "latest_event": dict(event) if event else None,
            "final_artifact_id": int(final_artifact["id"]) if final_artifact else None,
        }
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    finally:
        conn.close()


@app.get("/api/artifacts/{artifact_id}")
def get_artifact(artifact_id: int) -> Response:
    conn = connect()
    try:
        artifact = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
        if artifact is None:
            raise HTTPException(status_code=404, detail="Artifact not found")

        mime_type = artifact["mime_type"] or "text/plain"
        if artifact["content"]:
            return Response(content=artifact["content"], media_type=mime_type)

        content_json = artifact["content_json"] or "{}"
        return Response(content=content_json, media_type="application/json")
    finally:
        conn.close()
