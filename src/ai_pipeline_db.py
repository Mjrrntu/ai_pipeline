from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, UTC
from pathlib import Path
from typing import Any, Optional

DEFAULT_DB = "ai_pipeline.db"


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def loads(text: Optional[str], default: Any = None) -> Any:
    if text is None or text == "":
        return default
    return json.loads(text)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def connect(db_path: str = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(db_path)
    if path.parent != Path("."):
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def insert_run_event(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    event_type: str,
    event_text: str = "",
    metadata: Optional[dict[str, Any]] = None,
    created_by: str = "runner",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO run_events(run_id, event_type, event_text, metadata_json, created_by)
        VALUES (?, ?, ?, ?, ?)
        """,
        (run_id, event_type, event_text, dumps(metadata or {}), created_by),
    )
    return int(cur.lastrowid)


def insert_artifact(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    artifact_key: str,
    artifact_type: str,
    mime_type: str,
    content: str = "",
    content_json: Optional[Any] = None,
    metadata: Optional[dict[str, Any]] = None,
    step_run_id: Optional[int] = None,
    step_run_item_id: Optional[int] = None,
    created_by: str = "runner",
) -> int:
    content_json_text = dumps(content_json if content_json is not None else {})
    hash_source = content if content else content_json_text
    cur = conn.execute(
        """
        INSERT INTO artifacts(
            run_id, step_run_id, step_run_item_id, artifact_key, artifact_type,
            mime_type, content, content_json, content_sha256, metadata_json, created_by
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            step_run_id,
            step_run_item_id,
            artifact_key,
            artifact_type,
            mime_type,
            content,
            content_json_text,
            sha256_text(hash_source),
            dumps(metadata or {}),
            created_by,
        ),
    )
    return int(cur.lastrowid)


def link_artifact(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    artifact_id: int,
    artifact_role: str,
    binding_key: str = "",
    step_run_id: Optional[int] = None,
    step_run_item_id: Optional[int] = None,
    metadata: Optional[dict[str, Any]] = None,
    created_by: str = "runner",
) -> int:
    cur = conn.execute(
        """
        INSERT INTO step_run_artifacts(
            run_id, step_run_id, step_run_item_id, artifact_id,
            artifact_role, binding_key, metadata_json, created_by
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            step_run_id,
            step_run_item_id,
            artifact_id,
            artifact_role,
            binding_key,
            dumps(metadata or {}),
            created_by,
        ),
    )
    return int(cur.lastrowid)


def create_run(
    conn: sqlite3.Connection,
    *,
    pipeline_revision_id: int,
    input_data: dict[str, Any],
    endpoint_id: Optional[int] = None,
    metadata: Optional[dict[str, Any]] = None,
    created_by: str = "runner",
) -> int:
    input_json = dumps(input_data)
    cur = conn.execute(
        """
        INSERT INTO runs(pipeline_revision_id, endpoint_id, input_json, input_sha256, metadata_json, created_by)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (pipeline_revision_id, endpoint_id, input_json, sha256_text(input_json), dumps(metadata or {}), created_by),
    )
    run_id = int(cur.lastrowid)
    insert_run_event(conn, run_id=run_id, event_type="created", metadata={"pipeline_revision_id": pipeline_revision_id}, created_by=created_by)
    artifact_id = insert_artifact(
        conn,
        run_id=run_id,
        artifact_key="run_input",
        artifact_type="request",
        mime_type="application/json",
        content_json=input_data,
        metadata={"source": "runs.input_json"},
        created_by=created_by,
    )
    link_artifact(conn, run_id=run_id, artifact_id=artifact_id, artifact_role="run_input", binding_key="run_input", created_by=created_by)
    return run_id


def get_run(conn: sqlite3.Connection, run_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise KeyError(f"Run not found: {run_id}")
    return row


def load_steps_for_run(conn: sqlite3.Connection, run_id: int) -> list[sqlite3.Row]:
    run = get_run(conn, run_id)
    rows = conn.execute(
        """
        SELECT
            ps.*,
            pv.prompt_text,
            pv.expects_json,
            pv.prompt_key,
            pv.version AS prompt_version,
            mc.provider,
            mc.model_name,
            mc.options_json AS model_options_json,
            mc.model_key,
            mc.version AS model_version
        FROM pipeline_steps ps
        LEFT JOIN prompt_versions pv ON pv.id = ps.prompt_version_id
        LEFT JOIN model_configs mc ON mc.id = ps.model_config_id
        WHERE ps.pipeline_revision_id = ?
        ORDER BY ps.step_order
        """,
        (run["pipeline_revision_id"],),
    ).fetchall()
    return list(rows)


def insert_step_run(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    step: sqlite3.Row,
    status: str,
    input_data: dict[str, Any],
    input_text: str,
    raw_output_text: str,
    parsed_output: Optional[Any],
    output_text: str,
    output_format: str,
    metadata: Optional[dict[str, Any]] = None,
    error_text: str = "",
    started_at: Optional[str] = None,
) -> int:
    input_json = dumps(input_data)
    parsed_json = dumps(parsed_output if parsed_output is not None else {})
    cur = conn.execute(
        """
        INSERT INTO step_runs(
            run_id, pipeline_step_id, step_key, step_order, step_type, execution_mode,
            status, input_json, input_text, input_sha256, raw_output_text,
            parsed_output_json, output_text, output_format, output_sha256,
            metadata_json, error_text, row_started_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            step["id"],
            step["step_key"],
            step["step_order"],
            step["step_type"],
            step["execution_mode"],
            status,
            input_json,
            input_text,
            sha256_text(input_text or input_json),
            raw_output_text,
            parsed_json,
            output_text,
            output_format,
            sha256_text(output_text or parsed_json),
            dumps(metadata or {}),
            error_text,
            started_at,
        ),
    )
    return int(cur.lastrowid)


def insert_model_call(
    conn: sqlite3.Connection,
    *,
    run_id: int,
    step_run_id: int,
    step: sqlite3.Row,
    rendered_prompt_text: str,
    request_options: dict[str, Any],
    raw_response_text: str,
    parsed_response: Optional[Any],
    response_format: str,
    usage: Optional[dict[str, Any]] = None,
    metadata: Optional[dict[str, Any]] = None,
    error_text: str = "",
    started_at: Optional[str] = None,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO model_calls(
            run_id, step_run_id, pipeline_step_id, prompt_version_id, model_config_id,
            provider, model_name, rendered_prompt_text, rendered_prompt_sha256,
            request_options_json, raw_response_text, parsed_response_json,
            response_format, usage_json, metadata_json, error_text, row_started_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            step_run_id,
            step["id"],
            step["prompt_version_id"],
            step["model_config_id"],
            step["provider"] or "",
            step["model_name"] or "",
            rendered_prompt_text,
            sha256_text(rendered_prompt_text),
            dumps(request_options),
            raw_response_text,
            dumps(parsed_response if parsed_response is not None else {}),
            response_format,
            dumps(usage or {}),
            dumps(metadata or {}),
            error_text,
            started_at,
        ),
    )
    return int(cur.lastrowid)


def latest_artifact_by_key(conn: sqlite3.Connection, *, run_id: int, artifact_key: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        """
        SELECT * FROM artifacts
        WHERE run_id = ? AND artifact_key = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (run_id, artifact_key),
    ).fetchone()


def latest_final_artifact(conn: sqlite3.Connection, *, run_id: int) -> Optional[sqlite3.Row]:
    return conn.execute(
        """
        SELECT a.*
        FROM artifacts a
        JOIN step_run_artifacts sra ON sra.artifact_id = a.id
        WHERE a.run_id = ? AND sra.artifact_role = 'final'
        ORDER BY sra.id DESC
        LIMIT 1
        """,
        (run_id,),
    ).fetchone()
