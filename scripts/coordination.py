"""Cooperative execution locks, not a security boundary for untrusted code."""
from contextlib import contextmanager, ExitStack
import fcntl
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BusyError(RuntimeError):
    pass


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BusyError("Coding oder ein anderer Auftrag ist noch beschäftigt.")
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def ui_turn():
    return locked(ROOT / "logs/ui-turn.lock")


@contextmanager
def operation():
    # Always this order. UI turns acquire only ui-turn.lock.
    with ExitStack() as locks:
        locks.enter_context(locked(ROOT / "state/job.lock"))
        locks.enter_context(ui_turn())
        yield


def is_locked(path):
    try:
        with locked(path):
            return False
    except BusyError:
        return True
