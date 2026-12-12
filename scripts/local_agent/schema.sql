-- SQLite schema version 3. Existing databases are backed up and migrated by store.py.
CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    data TEXT NOT NULL CHECK (json_valid(data)),
    is_archived BOOLEAN NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    archived_at TEXT NULL,
    state TEXT NULL,
    conversation_id TEXT NULL
);
CREATE INDEX IF NOT EXISTS entities_kind ON entities(kind);
CREATE INDEX IF NOT EXISTS entities_archive ON entities(kind, is_archived, id);
CREATE INDEX IF NOT EXISTS artifacts_run
    ON entities(json_extract(data, '$.run_id')) WHERE kind = 'artifact';
CREATE INDEX IF NOT EXISTS documents_library
    ON entities(is_archived) WHERE kind='attachment' AND json_extract(data,'$.scope')='document';
CREATE INDEX IF NOT EXISTS document_results
    ON entities(json_extract(data,'$.kind')) WHERE kind='artifact';
CREATE INDEX IF NOT EXISTS runs_conversation_state
    ON entities(conversation_id, state) WHERE kind = 'run';
CREATE INDEX IF NOT EXISTS runs_active_queue
    ON entities(state, id)
    WHERE kind = 'run' AND is_archived = 0
      AND state IN ('queued', 'running', 'awaiting_approval', 'paused', 'pausing', 'cancelling');
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    kind TEXT NOT NULL,
    data TEXT NOT NULL CHECK (json_valid(data)),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
