"""Opt-in installed-app check. Never part of the normal backend test run."""
import os
from pathlib import Path
import re
import subprocess
import time
import pytest

pytestmark = pytest.mark.skipif(os.environ.get('LOCAL_AGENT_MAC_UI') != '1', reason='Explicit LOCAL_AGENT_MAC_UI=1 and existing macOS grants required')
ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / 'state/ui-probe'
APP = Path.home() / 'Applications/Local Agent.app'


def windows():
    text = subprocess.check_output([str(HELPER), 'windows'], text=True)
    return re.findall(r'^id=(\d+) layer=0', text, re.M)


def app_pid():
    target = str(APP / 'Contents/MacOS/LocalAgent')
    rows = subprocess.check_output(['/bin/ps', '-axo', 'pid=,command='], text=True).splitlines()
    values = [int(row.split(None, 1)[0]) for row in rows if row.strip().endswith(target)]
    assert len(values) == 1, 'Exactly one Local Agent process required'
    return values[0]


def test_close_hides_and_reopen_reuses_same_window():
    assert HELPER.is_file(), 'Compile tests/mac/AcceptanceUI.swift first'
    original = windows()
    assert len(original) == 1, 'Start with one visible Local Agent main window'
    pid = app_pid()
    try:
        subprocess.run([str(HELPER), 'close-window'], check=True)
        time.sleep(1)
        assert app_pid() == pid, 'Closing the window terminated the app'
        assert windows() == [], 'Main window did not hide'
        for _ in range(2):
            subprocess.run(['/usr/bin/open', str(APP)], check=True)
            time.sleep(1)
            assert app_pid() == pid
            assert windows() == original, 'Reopen did not reuse exactly the same retained window'
    finally:
        subprocess.run(['/usr/bin/open', str(APP)], check=False)
