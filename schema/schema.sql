PRAGMA foreign_keys=OFF;
BEGIN TRANSACTION;
CREATE TABLE ai_models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_key TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL DEFAULT 'ollama',
    model_name TEXT NOT NULL,
    default_options_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
INSERT INTO ai_models VALUES(1,'ollama_gemma3_27b','ollama','gemma3:27b','{"temperature":0.2,"num_ctx":32768}',1,'Default local Ollama model','2026-06-27 13:16:56','2026-06-27 13:16:56');
CREATE TABLE prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_key TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    prompt_text TEXT NOT NULL,
    expects_json INTEGER NOT NULL DEFAULT 1,
    output_schema_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(prompt_key, version)
);
CREATE TABLE pipelines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_key TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    input_schema_json TEXT NOT NULL DEFAULT '{}',
    output_contract_json TEXT NOT NULL DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1,
    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
INSERT INTO pipelines VALUES(1,'source_summary_verification','Source Summary Verification','Generic pipeline that summarizes source text, extracts checkable statements, verifies each statement against source text, annotates results, and renders HTML.','{"type":"object","properties":{"source_text":{"type":"string"},"source_url":{"type":"string"},"source_metadata":{"type":"object"}},"required":[]}','{"final_artifact_type":"html"}',1,'2026-06-27 13:16:56','2026-06-27 13:16:56');
CREATE TABLE pipeline_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id) ON DELETE CASCADE,
    step_key TEXT NOT NULL,
    step_order INTEGER NOT NULL,

    -- Generic executor type. Examples: llm, function, renderer, passthrough.
    -- Python implements only generic step types, not domain-specific steps.
    step_type TEXT NOT NULL DEFAULT 'llm',

    -- Generic execution mode. Examples: once, per_item.
    -- per_item means: resolve input_list_path, run the same step once per item.
    execution_mode TEXT NOT NULL DEFAULT 'once',

    prompt_id INTEGER REFERENCES prompts(id),
    model_id INTEGER REFERENCES ai_models(id),

    -- Name/key of a registered generic function, only used when step_type='function' or 'renderer'.
    function_key TEXT NOT NULL DEFAULT '',

    -- All input control lives here.
    -- Example:
    -- {
    --   "template_vars": {
    --     "transcript": {"source": "run_input", "path": "$.transcript"},
    --     "summary_json": {"source": "step_output", "step_key": "summarize", "path": "$"}
    --   },
    --   "input_list": {"source": "step_output", "step_key": "collect_claims", "path": "$.claims"},
    --   "item_var": "claim_json"
    -- }
    input_mapping_json TEXT NOT NULL DEFAULT '{}',

    -- Step-specific options. Examples: temperature, num_ctx, timeout, retry count.
    options_json TEXT NOT NULL DEFAULT '{}',

    -- Declares expected output and parsing behavior.
    -- Examples: json, text, markdown, html.
    output_format TEXT NOT NULL DEFAULT 'json',
    output_schema_json TEXT NOT NULL DEFAULT '{}',

    -- Optional storage hint for final artifacts or named outputs.
    output_mapping_json TEXT NOT NULL DEFAULT '{}',

    is_enabled INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now')),

    UNIQUE(pipeline_id, step_key),
    UNIQUE(pipeline_id, step_order)
);
CREATE TABLE api_endpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint_key TEXT NOT NULL UNIQUE,
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id) ON DELETE CASCADE,
    request_schema_json TEXT NOT NULL DEFAULT '{}',
    response_format TEXT NOT NULL DEFAULT 'html',
    is_active INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_id INTEGER NOT NULL REFERENCES pipelines(id),
    endpoint_id INTEGER REFERENCES api_endpoints(id),
    status TEXT NOT NULL DEFAULT 'pending',

    -- Original request/input lives in the database.
    input_json TEXT NOT NULL DEFAULT '{}',

    -- Run-level metadata produced by API, runner, environment, etc.
    metadata_json TEXT NOT NULL DEFAULT '{}',

    error_text TEXT NOT NULL DEFAULT '',
    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_started_at TEXT,
    row_finished_at TEXT,
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE step_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    pipeline_step_id INTEGER NOT NULL REFERENCES pipeline_steps(id),
    step_key TEXT NOT NULL,
    step_order INTEGER NOT NULL,
    step_type TEXT NOT NULL,
    execution_mode TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'pending',

    -- Fully resolved input for this step/item.
    input_json TEXT NOT NULL DEFAULT '{}',
    input_text TEXT NOT NULL DEFAULT '',
    input_sha256 TEXT NOT NULL DEFAULT '',

    -- Output exactly as produced and parsed.
    raw_output_text TEXT NOT NULL DEFAULT '',
    parsed_output_json TEXT NOT NULL DEFAULT '{}',
    output_text TEXT NOT NULL DEFAULT '',
    output_format TEXT NOT NULL DEFAULT 'json',
    output_sha256 TEXT NOT NULL DEFAULT '',

    -- Step metadata belongs here, not in Python-only logs.
    metadata_json TEXT NOT NULL DEFAULT '{}',
    error_text TEXT NOT NULL DEFAULT '',

    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_started_at TEXT,
    row_finished_at TEXT,
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now')),

    UNIQUE(run_id, step_order)
);
CREATE TABLE step_run_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    step_run_id INTEGER NOT NULL REFERENCES step_runs(id) ON DELETE CASCADE,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    item_index INTEGER NOT NULL,
    item_key TEXT NOT NULL DEFAULT '',

    status TEXT NOT NULL DEFAULT 'pending',

    input_json TEXT NOT NULL DEFAULT '{}',
    input_text TEXT NOT NULL DEFAULT '',
    input_sha256 TEXT NOT NULL DEFAULT '',

    raw_output_text TEXT NOT NULL DEFAULT '',
    parsed_output_json TEXT NOT NULL DEFAULT '{}',
    output_text TEXT NOT NULL DEFAULT '',
    output_format TEXT NOT NULL DEFAULT 'json',
    output_sha256 TEXT NOT NULL DEFAULT '',

    metadata_json TEXT NOT NULL DEFAULT '{}',
    error_text TEXT NOT NULL DEFAULT '',

    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_started_at TEXT,
    row_finished_at TEXT,
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now')),

    UNIQUE(step_run_id, item_index)
);
CREATE TABLE model_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    step_run_id INTEGER NOT NULL REFERENCES step_runs(id) ON DELETE CASCADE,
    step_run_item_id INTEGER REFERENCES step_run_items(id) ON DELETE CASCADE,

    pipeline_step_id INTEGER NOT NULL REFERENCES pipeline_steps(id),
    prompt_id INTEGER REFERENCES prompts(id),
    model_id INTEGER REFERENCES ai_models(id),

    provider TEXT NOT NULL DEFAULT '',
    model_name TEXT NOT NULL DEFAULT '',

    rendered_prompt_text TEXT NOT NULL DEFAULT '',
    rendered_prompt_sha256 TEXT NOT NULL DEFAULT '',
    request_options_json TEXT NOT NULL DEFAULT '{}',

    raw_response_text TEXT NOT NULL DEFAULT '',
    parsed_response_json TEXT NOT NULL DEFAULT '{}',
    response_format TEXT NOT NULL DEFAULT 'json',

    usage_json TEXT NOT NULL DEFAULT '{}',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    error_text TEXT NOT NULL DEFAULT '',

    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_started_at TEXT,
    row_finished_at TEXT,
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    step_run_id INTEGER REFERENCES step_runs(id) ON DELETE SET NULL,
    artifact_key TEXT NOT NULL,
    artifact_type TEXT NOT NULL DEFAULT 'html',
    content TEXT NOT NULL DEFAULT '',
    content_json TEXT NOT NULL DEFAULT '{}',
    content_sha256 TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    is_final INTEGER NOT NULL DEFAULT 0,
    row_created_at TEXT NOT NULL DEFAULT (datetime('now')),
    row_updated_at TEXT NOT NULL DEFAULT (datetime('now')),

    UNIQUE(run_id, artifact_key)
);
DELETE FROM sqlite_sequence;
INSERT INTO sqlite_sequence VALUES('ai_models',1);
INSERT INTO sqlite_sequence VALUES('pipelines',1);
CREATE INDEX idx_pipeline_steps_pipeline_order
    ON pipeline_steps(pipeline_id, step_order);
CREATE INDEX idx_runs_pipeline_status
    ON runs(pipeline_id, status);
CREATE INDEX idx_step_runs_run_order
    ON step_runs(run_id, step_order);
CREATE INDEX idx_step_run_items_step_index
    ON step_run_items(step_run_id, item_index);
CREATE INDEX idx_model_calls_run
    ON model_calls(run_id);
CREATE INDEX idx_model_calls_step_run
    ON model_calls(step_run_id);
CREATE INDEX idx_artifacts_run_final
    ON artifacts(run_id, is_final);
COMMIT;
