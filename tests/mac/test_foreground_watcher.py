import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('watcher', Path(__file__).with_name('watch_foreground_comparison.py'))
watcher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watcher)


@pytest.mark.parametrize('ready,start', [('12','13'), ('0','0'), ('-1','-1'), ('12; echo x','12; echo x'), ('','')])
def test_wrong_or_malformed_pid_is_rejected_before_recording(tmp_path, ready, start):
    a, b = tmp_path/'ready', tmp_path/'start'
    a.write_text(ready); b.write_text(start)
    with pytest.raises(ValueError):
        watcher.requested_pid(a, b)


def test_same_positive_pid_is_accepted(tmp_path):
    a, b = tmp_path/'ready', tmp_path/'start'
    a.write_text('123\n'); b.write_text('123')
    assert watcher.requested_pid(a, b) == 123


def test_stop_signal_does_not_follow_existing_symlink(tmp_path):
    target = tmp_path/'not-created'
    alias = tmp_path/'stop'
    alias.symlink_to(target)
    watcher.signal_stop(alias)
    assert alias.is_symlink()
    assert not target.exists()


def test_stop_signal_preserves_existing_file(tmp_path):
    path = tmp_path/'stop'
    path.write_text('preserve')
    watcher.signal_stop(path)
    assert path.read_text() == 'preserve'
