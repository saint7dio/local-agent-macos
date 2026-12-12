"""Bounded detached operations. UI turns and jobs share cooperative locks."""
import hashlib
import os
import signal
import subprocess
import sys
import shutil
import traceback
from datetime import datetime, timezone
import stack
from coordination import operation, BusyError
from desktop_events import emit, identifier
from desktop_runs import RunRecord

ROOT = stack.ROOT


def bounded(command, log, timeout, env):
    proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            start_new_session=True)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        log.write("\nTIME LIMIT: operation stopped. Review partial changes.\n")
        log.flush()
        return 124


def run_locked(task=None, run_id=None):
    """Caller holds operation(). A None task runs only the fixed test suite."""
    run_id = identifier(run_id)
    kind = "job_finished" if task is not None else "tests_finished"
    record = RunRecord(ROOT, run_id, task)
    code, result = 1, "error"
    awake = None
    paused = False
    log_path = ROOT / "logs/demo-agent-task.log"
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8",
           "LOCAL_AGENT_JOB_ID": run_id}
    with log_path.open("w") as log:
        try:
            stack.start()
            stack.stop_browser()
            paused = True
            awake = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            tests = ROOT / "demo/test_names.py"
            digest = hashlib.sha256(tests.read_bytes()).hexdigest()
            command = ["/usr/bin/python3", str(ROOT / "scripts/agent.py")]
            if task is None:
                record.save(stage="testing")
                code = bounded(command + ["--test"], log, 30, env)
                record.save(test_result="passed" if code == 0 else "failed")
            else:
                record.save(stage="coding")
                code = bounded(command + ["--task", "7b", task], log, 600, env)
                record.save(agent_finished=True)
                unchanged = tests.exists() and hashlib.sha256(tests.read_bytes()).hexdigest() == digest
                log.write(f"\nIndependent check: pre-existing tests unchanged = {unchanged}\n")
                log.flush()
                record.save(stage="testing")
                verify = bounded(command + ["--test"], log, 30, env)
                record.save(test_result="passed" if unchanged and verify == 0 else "failed")
                if code != 124 and (not unchanged or verify != 0):
                    code = verify if verify else 1
            result = "passed" if code == 0 else "timeout" if code == 124 else "failed"
        except Exception:
            traceback.print_exc(file=log)
            code, result = 1, "error"
        finally:
            record.save(stage="restoring")
            if awake:
                awake.terminate()
                awake.wait()
            if paused:
                try:
                    stack.start()
                except Exception:
                    traceback.print_exc(file=log)
                    code, result = 1, "error"
            log.flush()
            try:
                archive = ROOT / "evidence/jobs"
                archive.mkdir(exist_ok=True)
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                shutil.copy2(log_path, archive / f"job-{stamp}-{run_id}.log")
            except OSError:
                traceback.print_exc(file=log)
                code, result = 1, "error"
    record.finish(result, code)
    emit(kind, result, run_id=run_id, trusted=True)
    return code


def main():
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        raise SystemExit('Usage: python3 scripts/job.py "Concrete task for demo/"')
    try:
        with operation():
            code = run_locked(sys.argv[1])
    except BusyError as exc:
        raise SystemExit(str(exc))
    print(f"Task exit status: {code}. Review: http://127.0.0.1:11436/review")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
