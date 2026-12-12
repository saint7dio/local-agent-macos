"""Fixed native-app commands. JSON on stdout, no HTTP or shell execution."""
import contextlib
import io
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import traceback
import stack
from coordination import operation, is_locked, BusyError, ROOT
from desktop_events import identifier


def status():
    busy = is_locked(ROOT / "state/job.lock")
    coding = is_locked(ROOT / "logs/ui-turn.lock")
    data = stack.records()
    services = {name: bool(data.get(name) and stack.owned(name, data[name]) and stack.occupied(port))
                for name, port, _, _ in stack.SPECS}
    state = "busy" if busy or coding else "ready" if all(services.values()) else "stopped"
    return {"ok": True, "state": state, "operation_busy": busy,
            "coding_busy": coding and not busy, "services": services}


def worker(kind, run_id, task=None):
    from job import run_locked
    try:
        with operation():
            # Acceptance is acknowledged only after both locks are acquired.
            print(json.dumps({"ok": True, "state": "busy", "run_id": identifier(run_id)}), flush=True)
            with (ROOT / "logs/desktop-worker.log").open("a") as log:
                os.dup2(log.fileno(), 1)
                os.dup2(log.fileno(), 2)
                return run_locked(task if kind == "_job" else None, run_id)
    except BusyError:
        print(json.dumps({"ok": False, "state": "busy", "message": "Coding oder ein Auftrag läuft bereits."}), flush=True)
        return 2


def dispatch(args):
    for path in [ROOT / "state/desktop-events", ROOT / "logs/test-events"]:
        path.mkdir(parents=True, exist_ok=True)
    if args == ["status"]:
        return status()
    if args == ["start"]:
        try:
            with operation(), contextlib.redirect_stdout(io.StringIO()) as output:
                stack.start()
            with (ROOT / "logs/desktop-start.log").open("a") as log:
                log.write(output.getvalue())
            return status()
        except BusyError:
            return status()  # A deliberately paused UI must never restart a busy stack.
    if args == ["run-tests"] or (len(args) == 2 and args[0] == "run-job" and args[1].strip()):
        if len(args) == 2 and len(args[1].encode()) > 16384:
            raise ValueError("Auftrag ist zu lang.")
        run_id = identifier()
        command = ["/usr/bin/python3", str(Path(__file__).resolve()),
                   "_job" if args[0] == "run-job" else "_tests", run_id]
        if args[0] == "run-job":
            command.append(args[1])
        env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"}
        with (ROOT / "logs/desktop-worker.log").open("a") as log:
            proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                    stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            if not select.select([proc.stdout], [], [], 10)[0]:
                proc.terminate()  # It has not acknowledged acceptance.
                raise RuntimeError("Auftrag konnte nicht reserviert werden.")
            line = proc.stdout.readline(4096)
            return json.loads(line)
        finally:
            proc.stdout.close()
    raise ValueError("Erlaubt: start, status, run-job <Aufgabe>, run-tests")


if __name__ == "__main__":
    args = sys.argv[1:]
    if len(args) in (2, 3) and args[0] in {"_job", "_tests"}:
        raise SystemExit(worker(*args))
    try:
        print(json.dumps(dispatch(args)))
    except Exception as exc:
        with (ROOT / "logs/desktop-errors.log").open("a") as log:
            traceback.print_exc(file=log)
        print(json.dumps({"ok": False, "state": "error", "message": str(exc)}))
        raise SystemExit(1)
