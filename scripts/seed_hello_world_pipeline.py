#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from ai_pipeline_db import connect, create_run, dumps


def get_id(conn: sqlite3.Connection, query: str, params: tuple = ()) -> int:
    row = conn.execute(query, params).fetchone()
    if row is None:
        raise RuntimeError(f"Expected row not found for query: {query}")
    return int(row[0])


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed POC 0.1 hello-world translation pipeline and create one run.")
    parser.add_argument("--db", default="ai_pipeline.db")
    parser.add_argument("--model", default="gemma3:27b")
    parser.add_argument("--text", default="Hello world.")
    args = parser.parse_args()

    if not Path(args.db).exists():
        raise SystemExit(f"Database does not exist: {args.db}. Create it with schema_v2.sql first.")

    conn = connect(args.db)
    try:
        conn.execute("BEGIN")

        conn.execute(
            """
            INSERT OR IGNORE INTO model_configs(
                model_key, version, provider, model_name, options_json, description, created_by
            ) VALUES (?, 1, 'ollama', ?, ?, ?, 'seed_hello_world_pipeline')
            """,
            (
                "ollama_translate_poc",
                args.model,
                json.dumps({"temperature": 0.0, "num_ctx": 4096}, ensure_ascii=False),
                "POC 0.1 local Ollama model for hello-world translation",
            ),
        )
        model_config_id = get_id(
            conn,
            "SELECT id FROM model_configs WHERE model_key = ? AND version = 1",
            ("ollama_translate_poc",),
        )

        prompt_text = """Translate the following text into Finnish.\nReturn only the translated text, with no explanation.\n\nTEXT:\n{{source_text}}"""
        conn.execute(
            """
            INSERT OR IGNORE INTO prompt_versions(
                prompt_key, version, prompt_text, expects_json, output_schema_json, description, created_by
            ) VALUES (?, 1, ?, 0, '{}', ?, 'seed_hello_world_pipeline')
            """,
            (
                "translate_to_finnish_poc",
                prompt_text,
                "POC 0.1 prompt: translate source_text to Finnish",
            ),
        )
        prompt_version_id = get_id(
            conn,
            "SELECT id FROM prompt_versions WHERE prompt_key = ? AND version = 1",
            ("translate_to_finnish_poc",),
        )

        conn.execute(
            """
            INSERT OR IGNORE INTO pipelines(pipeline_key, display_name, description, created_by)
            VALUES (?, ?, ?, 'seed_hello_world_pipeline')
            """,
            (
                "hello_world_translate",
                "Hello World Translate POC",
                "Minimal POC pipeline: one input artifact, one LLM step, one output artifact.",
            ),
        )
        pipeline_id = get_id(conn, "SELECT id FROM pipelines WHERE pipeline_key = ?", ("hello_world_translate",))

        conn.execute(
            """
            INSERT OR IGNORE INTO pipeline_revisions(
                pipeline_id, revision, input_schema_json, output_contract_json, description, created_by
            ) VALUES (?, 1, ?, ?, ?, 'seed_hello_world_pipeline')
            """,
            (
                pipeline_id,
                dumps({"type": "object", "required": ["text"], "properties": {"text": {"type": "string"}}}),
                dumps({"final_artifact_key": "translated_text", "format": "text"}),
                "POC 0.1 immutable revision",
            ),
        )
        pipeline_revision_id = get_id(
            conn,
            "SELECT id FROM pipeline_revisions WHERE pipeline_id = ? AND revision = 1",
            (pipeline_id,),
        )

        input_mapping = {
            "template_vars": {
                "source_text": {"source": "run_input", "path": "$.text"}
            }
        }
        output_mapping = {
            "artifact_key": "translated_text",
            "artifact_type": "text",
            "mime_type": "text/plain",
            "final": True,
        }
        conn.execute(
            """
            INSERT OR IGNORE INTO pipeline_steps(
                pipeline_revision_id, step_key, step_order, step_type, execution_mode,
                prompt_version_id, model_config_id, input_mapping_json, options_json,
                output_format, output_schema_json, output_mapping_json, description, created_by
            ) VALUES (?, ?, 1, 'llm', 'once', ?, ?, ?, '{}', 'text', '{}', ?, ?, 'seed_hello_world_pipeline')
            """,
            (
                pipeline_revision_id,
                "translate_to_finnish",
                prompt_version_id,
                model_config_id,
                dumps(input_mapping),
                dumps(output_mapping),
                "Single generic LLM step. No domain-specific Python logic.",
            ),
        )

        # Pointer/control table: intentionally mutable. For seed use, upsert is acceptable.
        existing_pointer = conn.execute(
            "SELECT pipeline_revision_id FROM pipeline_current_revisions WHERE pipeline_id = ?",
            (pipeline_id,),
        ).fetchone()
        if existing_pointer is None:
            conn.execute(
                """
                INSERT INTO pipeline_current_revisions(pipeline_id, pipeline_revision_id, reason)
                VALUES (?, ?, ?)
                """,
                (pipeline_id, pipeline_revision_id, "Initial POC 0.1 active revision"),
            )
        elif int(existing_pointer[0]) != pipeline_revision_id:
            conn.execute(
                """
                UPDATE pipeline_current_revisions
                SET pipeline_revision_id = ?, reason = ?, row_updated_at = datetime('now')
                WHERE pipeline_id = ?
                """,
                (pipeline_revision_id, "Seed switched active revision to POC 0.1", pipeline_id),
            )
            conn.execute(
                """
                INSERT INTO control_pointer_events(pointer_table, pointer_key, old_target_id, new_target_id, reason, created_by)
                VALUES ('pipeline_current_revisions', ?, ?, ?, ?, 'seed_hello_world_pipeline')
                """,
                ("hello_world_translate", int(existing_pointer[0]), pipeline_revision_id, "Seed switched active revision to POC 0.1"),
            )

        run_id = create_run(
            conn,
            pipeline_revision_id=pipeline_revision_id,
            input_data={"text": args.text},
            metadata={"poc": "0.1", "pipeline_key": "hello_world_translate"},
            created_by="seed_hello_world_pipeline",
        )

        conn.commit()
        print(json.dumps({"ok": True, "run_id": run_id, "pipeline_revision_id": pipeline_revision_id}, ensure_ascii=False, indent=2))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
