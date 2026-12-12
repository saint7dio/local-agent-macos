"""Small atomic result events. Payloads never carry tasks, code or commands."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import uuid

ROOT = Path(__file__).resolve().parents[1]
RESULTS = {"passed", "failed", "timeout", "error"}


def identifier(value=None):
    return str(uuid.UUID(value)) if value else str(uuid.uuid4())


def emit(kind, result, run_id=None, parent_job_id=None, trusted=False):
    if kind not in {"job_finished", "tests_finished"} or result not in RESULTS:
        raise ValueError("Unsupported event")
    event = {"version": 1, "id": identifier(), "kind": kind, "result": result,
             "run_id": identifier(run_id),
             "parent_job_id": identifier(parent_job_id) if parent_job_id else None,
             "finished_at": datetime.now(timezone.utc).isoformat()}
    folder = ROOT / ("state/desktop-events" if trusted else "logs/test-events")
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / ("." + event["id"] + ".tmp")
    try:
        with temporary.open("x") as output:
            json.dump(event, output)
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(folder / (event["id"] + ".json"))
    finally:
        temporary.unlink(missing_ok=True)
    return event
