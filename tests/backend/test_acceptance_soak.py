import json
import sqlite3
import pytest
from acceptance_soak import Lines, MAX_LINE, atomic_json, foreign_busy, finish_exercise, Watcher


def exercise_folder(root, name='Uebung-1'):
    folder = root.resolve() / name; folder.mkdir()
    initial = {'scale.mts': b'scale\n', 'README.txt': b'readme\n'}
    for file, raw in initial.items(): (folder / file).write_bytes(raw)
    return folder, initial


def test_finished_round_removes_only_its_untouched_folder(tmp_path):
    folder, initial = exercise_folder(tmp_path)
    neighbour, _ = exercise_folder(tmp_path, 'Uebung-2')
    assert finish_exercise(folder, initial, keep=False) == 'removed'
    assert not folder.exists() and neighbour.exists()


@pytest.mark.parametrize('change', ['edited', 'extra_file'])
def test_changed_round_folder_is_kept(tmp_path, change):
    folder, initial = exercise_folder(tmp_path)
    if change == 'edited': (folder / 'scale.mts').write_bytes(b'mine\n')
    if change == 'extra_file': (folder / 'notes.txt').write_text('mine\n')
    assert finish_exercise(folder, initial, keep=False) == 'kept_changed_or_unsafe'
    assert folder.exists() and len(list(folder.iterdir())) == len(initial) + (change == 'extra_file')


def test_keep_practice_leaves_untouched_folder(tmp_path):
    folder, initial = exercise_folder(tmp_path)
    assert finish_exercise(folder, initial, keep=True) == 'kept_on_request'
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == initial


def test_framing_split_unicode_and_multiple_messages():
    reader = Lines()
    raw = ('{"text":"Übung 🟣"}\n{"done":true}\n').encode()
    result = []
    for value in raw: result += reader.feed(bytes([value]))
    assert result == [{'text': 'Übung 🟣'}, {'done': True}]
    assert reader.buffer == b''


@pytest.mark.parametrize('raw', [b'[]\n', b'{bad}\n', b'{"x":"\xff"}\n', b'a' * (MAX_LINE + 1), b'a' * (MAX_LINE + 1) + b'\n'])
def test_invalid_or_oversized_stream_rejected(raw):
    with pytest.raises((ValueError, UnicodeError)):
        Lines().feed(raw)


def test_atomic_report_is_complete_and_replaced(tmp_path):
    path = tmp_path / 'report.json'
    atomic_json(path, {'state': 'running'})
    atomic_json(path, {'state': 'completed', 'exercise_seconds': 3})
    assert json.loads(path.read_text()) == {'state': 'completed', 'exercise_seconds': 3}
    assert not path.with_suffix('.tmp').exists()


def test_foreign_work_is_not_treated_as_owned(tmp_path):
    with sqlite3.connect(tmp_path / 'agent.sqlite3') as db:
        db.execute('CREATE TABLE entities(id TEXT,kind TEXT,state TEXT)')
        db.executemany('INSERT INTO entities VALUES(?,?,?)', [('own', 'run', 'running'), ('foreign', 'run', 'queued'), ('old', 'run', 'completed')])
    assert foreign_busy(tmp_path, {'own'}) == {'foreign'}
    assert foreign_busy(tmp_path, set()) == {'own', 'foreign'}


def test_events_before_create_response_are_counted_without_payload(tmp_path):
    with sqlite3.connect(tmp_path / 'agent.sqlite3') as db:
        db.execute('CREATE TABLE events(seq INTEGER,kind TEXT,run_id TEXT)')
    watcher = Watcher(tmp_path, tmp_path, tmp_path)
    watcher.events[1] = ('task.created', 'own')
    watcher.events[2] = ('chat.delta', 'foreign')
    watcher.own('own')
    with sqlite3.connect(tmp_path / 'agent.sqlite3') as db:
        db.executemany('INSERT INTO events VALUES(?,?,?)', [(1, 'task.created', 'own'), (2, 'chat.delta', 'foreign'), (3, 'task.completed', 'own')])
    result = watcher.reconcile()
    assert result['database_events'] == 2 and result['observed_events'] == 1
    assert result['missing_events'] == 1 and result['missing_kinds'] == {'task.completed': 1}
    assert 'foreign' not in json.dumps(result)
