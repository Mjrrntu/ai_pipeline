#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
from typing import Any

import requests

import ai_pipeline_db as db


def json_path_get(data: Any, path: str) -> Any:
    """Very small JSON path resolver for POC 0.1: supports '$' and '$.a.b'."""
    if path in ("", "$", None):
        return data
    if not path.startswith("$."):
        raise ValueError(f"Unsupported JSON path in POC 0.1: {path}")
    current = data
    for part in path[2:].split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            raise KeyError(f"Path not found: {path}")
    return current


def render_template(template: str, variables: dict[str, Any]) -> str:
    rendered = template
    for key, value in variables.items():
        if isinstance(value, (dict, list)):
            replacement = json.dumps(value, ensure_ascii=False, indent=2)
        else:
            replacement = str(value)
        rendered = rendered.replace("{{" + key + "}}", replacement)
    missing = sorted(set(re.findall(r"{{\s*([a-zA-Z0-9_]+)\s*}}", rendered)))
    if missing:
        raise ValueError(f"Unresolved template variables: {missing}")
    return rendered


def resolve_template_vars(conn, run, step) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    mapping = db.loads(step["input_mapping_json"], {})
    template_vars_spec = mapping.get("template_vars", {})
    run_input = db.loads(run["input_json"], {})

    values: dict[str, Any] = {}
    bindings: list[dict[str, Any]] = []

    for var_name, spec in template_vars_spec.items():
        source = spec.get("source")
        path = spec.get("path", "$")

        if source == "run_input":
            values[var_name] = json_path_get(run_input, path)
            artifact = db.latest_artifact_by_key(conn, run_id=run["id"], artifact_key="run_input")
            if artifact is not None:
                bindings.append({"artifact_id": artifact["id"], "binding_key": var_name})
        elif source == "artifact":
            artifact_key = spec["artifact_key"]
            artifact = db.latest_artifact_by_key(conn, run_id=run["id"], artifact_key=artifact_key)
            if artifact is None:
                raise KeyError(f"Input artifact not found: {artifact_key}")
            artifact_data = db.loads(artifact["content_json"], None)
            if artifact_data in ({}, None) and artifact["content"]:
                artifact_data = artifact["content"]
            values[var_name] = json_path_get(artifact_data, path)
            bindings.append({"artifact_id": artifact["id"], "binding_key": var_name})
        else:
            raise ValueError(f"Unsupported input source in POC 0.1: {source}")

    return values, bindings


def call_ollama(*, model_name: str, prompt: str, options: dict[str, Any], output_format: str, timeout: int, dry_run: bool) -> str:
    if dry_run:
        return "Hei maailma."

    payload: dict[str, Any] = {
        "model": model_name,
        "prompt": prompt,
        "stream": False,
        "options": options,
    }
    if output_format == "json":
        payload["format"] = "json"

    response = requests.post("http://127.0.0.1:11434/api/generate", json=payload, timeout=timeout)
    response.raise_for_status()
    return response.json()["response"].strip()


def execute_llm_step(conn, run, step, *, dry_run: bool) -> int:
    started_at = db.utc_now()
    variables, input_bindings = resolve_template_vars(conn, run, step)
    rendered_prompt = render_template(step["prompt_text"] or "", variables)

    model_options = db.loads(step["model_options_json"], {})
    step_options = db.loads(step["options_json"], {})
    timeout = int(step_options.get("timeout", 1800))
    output_format = step["output_format"] or "text"

    raw_output = call_ollama(
        model_name=step["model_name"],
        prompt=rendered_prompt,
        options=model_options,
        output_format=output_format,
        timeout=timeout,
        dry_run=dry_run,
    )

    parsed_output = None
    output_text = raw_output
    if output_format == "json":
        parsed_output = json.loads(raw_output)
        output_text = json.dumps(parsed_output, ensure_ascii=False, indent=2)

    step_run_id = db.insert_step_run(
        conn,
        run_id=run["id"],
        step=step,
        status="completed",
        input_data={"template_vars": variables},
        input_text=rendered_prompt,
        raw_output_text=raw_output,
        parsed_output=parsed_output,
        output_text=output_text,
        output_format=output_format,
        metadata={"dry_run": dry_run},
        started_at=started_at,
    )

    for binding in input_bindings:
        db.link_artifact(
            conn,
            run_id=run["id"],
            step_run_id=step_run_id,
            artifact_id=binding["artifact_id"],
            artifact_role="input",
            binding_key=binding["binding_key"],
        )

    db.insert_model_call(
        conn,
        run_id=run["id"],
        step_run_id=step_run_id,
        step=step,
        rendered_prompt_text=rendered_prompt,
        request_options=model_options,
        raw_response_text=raw_output,
        parsed_response=parsed_output,
        response_format=output_format,
        metadata={"dry_run": dry_run},
        started_at=started_at,
    )

    output_mapping = db.loads(step["output_mapping_json"], {})
    artifact_key = output_mapping.get("artifact_key", step["step_key"])
    artifact_type = output_mapping.get("artifact_type", output_format)
    mime_type = output_mapping.get("mime_type", "application/json" if output_format == "json" else "text/plain")
    is_final = bool(output_mapping.get("final", False))

    artifact_id = db.insert_artifact(
        conn,
        run_id=run["id"],
        step_run_id=step_run_id,
        artifact_key=artifact_key,
        artifact_type=artifact_type,
        mime_type=mime_type,
        content=output_text if output_format != "json" else "",
        content_json=parsed_output if output_format == "json" else None,
        metadata={"producer_step_key": step["step_key"]},
    )
    db.link_artifact(
        conn,
        run_id=run["id"],
        step_run_id=step_run_id,
        artifact_id=artifact_id,
        artifact_role="output",
        binding_key=artifact_key,
    )
    if is_final:
        db.link_artifact(
            conn,
            run_id=run["id"],
            step_run_id=step_run_id,
            artifact_id=artifact_id,
            artifact_role="final",
            binding_key=artifact_key,
        )

    return step_run_id


def main() -> None:
    parser = argparse.ArgumentParser(description="Run generic pipeline POC 0.1.")
    parser.add_argument("--db", default="ai_pipeline.db")
    parser.add_argument("--run-id", required=True, type=int)
    parser.add_argument("--dry-run", action="store_true", help="Do not call Ollama; return deterministic fake translation.")
    args = parser.parse_args()

    conn = db.connect(args.db)
    try:
        conn.execute("BEGIN")
        run = db.get_run(conn, args.run_id)
        db.insert_run_event(conn, run_id=args.run_id, event_type="started", metadata={"runner": "run_pipeline_0_1"})

        executed = []
        for step in db.load_steps_for_run(conn, args.run_id):
            db.insert_run_event(conn, run_id=args.run_id, event_type="step_started", event_text=step["step_key"], metadata={"step_order": step["step_order"]})
            if step["step_type"] != "llm" or step["execution_mode"] != "once":
                raise ValueError(f"POC 0.1 supports only step_type='llm' and execution_mode='once'. Got {step['step_type']} / {step['execution_mode']}")
            step_run_id = execute_llm_step(conn, run, step, dry_run=args.dry_run)
            db.insert_run_event(conn, run_id=args.run_id, event_type="step_completed", event_text=step["step_key"], metadata={"step_run_id": step_run_id})
            executed.append({"step_key": step["step_key"], "step_run_id": step_run_id})

        final_artifact = db.latest_final_artifact(conn, run_id=args.run_id)
        db.insert_run_event(conn, run_id=args.run_id, event_type="completed", metadata={"steps": executed, "final_artifact_id": final_artifact["id"] if final_artifact else None})
        conn.commit()

        print(json.dumps({
            "ok": True,
            "run_id": args.run_id,
            "steps": executed,
            "final_artifact": dict(final_artifact) if final_artifact else None,
        }, ensure_ascii=False, indent=2))
    except Exception as exc:
        conn.rollback()
        try:
            conn.execute("BEGIN")
            db.insert_run_event(conn, run_id=args.run_id, event_type="failed", event_text=str(exc), metadata={"runner": "run_pipeline_0_1"})
            conn.commit()
        except Exception:
            conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
