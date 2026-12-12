"""Run the fixed demo suite and preserve its actual exit status."""
import os
import subprocess
import sys
from desktop_events import ROOT, emit


def main():
    result = "error"
    code = 1
    try:
        code = subprocess.call([sys.executable, "-m", "unittest", "discover", "-s", ".",
                                "-p", "test_*.py", "-v"], cwd=ROOT / "demo")
        result = "passed" if code == 0 else "failed"
    finally:
        try:
            emit("tests_finished", result, parent_job_id=os.environ.get("LOCAL_AGENT_JOB_ID"))
        except (OSError, ValueError):
            print("Hinweis: Testereignis konnte nicht gespeichert werden.", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
