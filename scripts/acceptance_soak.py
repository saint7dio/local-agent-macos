"""Opt-in real local-service exercise; no model mocks, installs or user projects.

Run explicitly with --confirm-own-practice and --seconds 7200. A 120-second
smoke mode checks the runner, not the two-hour acceptance. Results include idle
time; repeated small exercises do not prove arbitrary autonomous development.
After each finished round its own exercise folder is removed while it still holds
exactly the prepared bytes; --keep-practice keeps every folder. Project copies
inside the app data stay, because the archived runs and reviews refer to them.
"""
import argparse
import collections
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import stat
import subprocess
import threading
import time
import uuid

from local_agent.practice import HASHES, remove_unchanged_exercise

TERMINAL = {'completed', 'failed', 'cancelled', 'budget_exceeded', 'interrupted'}
BUSY = {'running', 'queued', 'pausing', 'cancelling'}
MAX_LINE = 2 * 1024 * 1024


def atomic_json(path, value):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
    os.replace(temporary, path)


class Lines:
    """Bounded framing handles UTF-8 split anywhere, including within a codepoint."""
    def __init__(self):
        self.buffer = bytearray()

    def feed(self, fragment):
        self.buffer.extend(fragment)
        values = []
        while b'\n' in self.buffer:
            end = self.buffer.index(b'\n')
            if end > MAX_LINE:
                raise ValueError('Protocol line too large')
            raw = bytes(self.buffer[:end]); del self.buffer[:end + 1]
            value = json.loads(raw.decode('utf-8'))
            if not isinstance(value, dict):
                raise ValueError('Protocol object required')
            values.append(value)
        if len(self.buffer) > MAX_LINE:
            raise ValueError('Protocol buffer too large')
        return values


class RPC:
    def __init__(self, data):
        self.data = data; self.latencies = []

    def call(self, method, **params):
        started = time.monotonic(); key = str(uuid.uuid4()); framing = Lines()
        with socket.socket(socket.AF_UNIX) as stream:
            stream.settimeout(40); stream.connect(str(self.data / 'agent.sock'))
            stream.sendall((json.dumps(dict(version=1, type='request', id=key,
                                           method=method, params=params)) + '\n').encode())
            while True:
                block = stream.recv(16384)
                if not block:
                    raise RuntimeError('RPC ended before response')
                for value in framing.feed(block):
                    if value.get('id') != key or value.get('type') != 'response':
                        raise RuntimeError('Unexpected RPC response')
                    self.latencies.append(time.monotonic() - started)
                    if not value.get('ok'):
                        raise RuntimeError(value.get('error', 'RPC failed'))
                    return value['result']


def database(data):
    return sqlite3.connect('file:' + str(data / 'agent.sqlite3') + '?mode=ro', uri=True, timeout=5)


def foreign_busy(data, owned):
    with database(data) as db:
        return {row[0] for row in db.execute("SELECT id FROM entities WHERE kind='run' AND state IN ('running','queued','pausing','cancelling')")} - owned


def process_sample(root, data):
    """Process-tree RSS samples, not physical/peak memory or total machine load."""
    lines = subprocess.check_output(['/bin/ps', '-axo', 'pid=,ppid=,rss=,pcpu=,command='], text=True).splitlines()
    rows = {}
    for line in lines:
        parts = line.strip().split(None, 4)
        if len(parts) == 5:
            try: rows[int(parts[0])] = (int(parts[1]), int(parts[2]), float(parts[3]), parts[4])
            except ValueError: pass
    app = str(Path.home() / 'Applications/Local Agent.app/Contents/MacOS/LocalAgent')
    selected = set()
    for pid, (_, _, _, command) in rows.items():
        executable = command.split(' ', 1)[0]
        if command == app or (str(root / 'scripts/archive_service.py') in command and str(data) in command) or Path(executable).name == 'ollama':
            selected.add(pid)
    while True:
        descendants = {pid for pid, row in rows.items() if row[0] in selected}
        if descendants <= selected: break
        selected |= descendants
    processes = []
    for pid in sorted(selected):
        parent, rss, cpu, command = rows[pid]
        role = 'app' if command == app else 'service' if 'archive_service.py' in command else 'model' if 'ollama' in command else 'child'
        processes.append(dict(pid=pid, parent=parent, role=role, rss_kib=rss, cpu_percent=cpu))
    swap = subprocess.check_output(['/usr/sbin/sysctl', '-n', 'vm.swapusage'], text=True).strip()
    return dict(timestamp=time.time(), processes=processes, sum_rss_kib=sum(p['rss_kib'] for p in processes),
                sum_cpu_percent=sum(p['cpu_percent'] for p in processes), system_swap=swap)


def finish_exercise(source, initial, keep):
    """Remove this round's own untouched exercise folder; report what happened."""
    if keep: return 'kept_on_request'
    return 'removed' if remove_unchanged_exercise(source, initial) else 'kept_changed_or_unsafe'


class Watcher:
    def __init__(self, data, root, output):
        self.data = data; self.root = root; self.output = output; self.stop = threading.Event()
        with database(data) as db: self.cursor = db.execute('SELECT COALESCE(MAX(seq),0) FROM events').fetchone()[0]
        self.initial_cursor = self.cursor; self.events = {}; self.errors = []; self.samples = 0
        self.connections = 0; self.sampled_rss_max_kib = 0; self.sampled_cpu_max_percent = 0
        self.owned = set(); self.lock = threading.Lock()

    def own(self, key):
        with self.lock: self.owned.add(key)

    def stream(self):
        while not self.stop.is_set():
            try:
                with socket.socket(socket.AF_UNIX) as connection:
                    connection.settimeout(.5); connection.connect(str(self.data / 'agent.sock'))
                    connection.sendall((json.dumps(dict(version=1, type='request', id='acceptance-events', method='subscribe', params={'after': self.cursor})) + '\n').encode())
                    self.connections += 1; connected = time.monotonic(); framing = Lines()
                    while not self.stop.is_set() and time.monotonic() - connected < 30:
                        try: block = connection.recv(4096)
                        except socket.timeout: continue
                        if not block: break
                        for event in framing.feed(block):
                            if event.get('type') != 'event': continue
                            seq = event['seq']
                            if type(seq) is not int or seq <= self.cursor: raise RuntimeError('Non-increasing event sequence')
                            self.cursor = seq
                            with self.lock:
                                # Store only IDs/kinds, never event content. The
                                # filter at reconciliation includes creation
                                # events delivered before create RPC returns.
                                self.events[seq] = (event['kind'], event.get('run_id'))
            except Exception as error:
                self.errors.append(type(error).__name__)
                self.stop.wait(1)

    def sample(self):
        with (self.output / 'samples.ndjson').open('w') as log:
            while not self.stop.is_set():
                try:
                    sample = process_sample(self.root, self.data)
                    self.sampled_rss_max_kib = max(self.sampled_rss_max_kib, sample['sum_rss_kib'])
                    self.sampled_cpu_max_percent = max(self.sampled_cpu_max_percent, sample['sum_cpu_percent'])
                    self.samples += 1; log.write(json.dumps(sample) + '\n'); log.flush()
                except Exception as error: self.errors.append('sample:' + type(error).__name__)
                self.stop.wait(5)

    def reconcile(self):
        with self.lock:
            owned = set(self.owned)
            observed = {seq: kind for seq, (kind, run_id) in self.events.items() if run_id in owned}
        with database(self.data) as db:
            expected = {seq: kind for seq, kind, run_id in db.execute('SELECT seq,kind,run_id FROM events WHERE seq>?', (self.initial_cursor,)) if run_id in owned}
        missing = set(expected) - set(observed)
        return dict(database_events=len(expected), observed_events=len(observed), missing_events=len(missing),
                    missing_kinds=dict(collections.Counter(expected[key] for key in missing)),
                    connections=self.connections, errors=self.errors[:20])


class Exercise:
    def __init__(self, root, data, output, seconds, keep_practice=False):
        self.root = root; self.data = data; self.output = output; self.seconds = seconds
        self.keep_practice = keep_practice
        self.rpc = RPC(data); self.watch = Watcher(data, root, output)
        self.runs = {}; self.started = time.monotonic(); self.deadline = self.started + seconds
        self.stop = threading.Event(); self.rounds = []; self.busy_seconds = 0

    def wait_run(self, key, wanted=TERMINAL):
        while True:
            value = self.rpc.call('task_get', run_id=key)
            if value['run']['state'] in wanted: return value
            if self.stop.is_set(): raise InterruptedError('Acceptance stopped')
            if time.monotonic() >= self.deadline: raise TimeoutError('Acceptance time reached')
            if self.stop.wait(.5): raise InterruptedError('Acceptance stopped')

    def round(self, ordinal):
        if foreign_busy(self.data, set(self.runs)): raise InterruptedError('Other user work detected; no further exercise started')
        started = time.monotonic(); preview = self.rpc.call('practice_preview')
        prepared = self.rpc.call('practice_prepare', ticket=preview['ticket'], confirmed=True)
        if prepared['execution_started'] or prepared['approval_created']: raise RuntimeError('Preparation started execution')
        workspace = prepared['workspace']; source = Path(workspace['source'])
        parent = Path.home() / 'Local Agent Examples/Guided'
        if source.parent != parent or not source.name.startswith('Uebung-') or source.is_symlink():
            raise RuntimeError('Exercise source outside fixed parent')
        initial = {path.name: path.read_bytes() for path in source.iterdir()}
        if set(initial) != set(HASHES) | {'README.txt'}: raise RuntimeError('Unexpected exercise sources')
        if any(hashlib.sha256(initial[name]).hexdigest() != digest for name, digest in HASHES.items()): raise RuntimeError('Exercise source mismatch')
        value = self.rpc.call('task_create', workspace_id=workspace['id'], **prepared['draft'])
        key = value['run']['id']; self.runs[key] = value['run']['conversation_id']; self.watch.own(key)
        expected_hash = value['run']['plan_hash']
        approval = self.rpc.call('task_approval_preview', run_id=key)
        if approval['plan_hash'] != expected_hash: raise RuntimeError('Approval mismatch')
        self.rpc.call('task_approve', run_id=key, expected_plan_hash=expected_hash)
        case = 'cancel' if ordinal % 10 == 3 else 'pause_resume' if ordinal % 10 == 2 else 'complete'
        if case == 'cancel':
            self.wait_run(key, {'running'} | TERMINAL)
            self.rpc.call('task_cancel', run_id=key)
        elif case == 'pause_resume':
            self.wait_run(key, {'running'} | TERMINAL)
            self.rpc.call('task_pause', run_id=key)
            paused = self.wait_run(key, {'paused'} | TERMINAL)
            if paused['run']['state'] != 'paused': raise RuntimeError('Pause not reached')
            self.rpc.call('task_resume', run_id=key)
            next_value = self.rpc.call('task_get', run_id=key)
            self.rpc.call('task_approve', run_id=key, expected_plan_hash=next_value['run']['plan_hash'])
        value = self.wait_run(key); run = value['run']
        expected_state = 'cancelled' if case == 'cancel' else 'completed'
        if run['state'] != expected_state: raise RuntimeError('Exercise ended in ' + run['state'])
        if initial != {path.name: path.read_bytes() for path in source.iterdir()}: raise RuntimeError('Original modified before review')
        reports = []
        if case != 'cancel':
            reports = [step['test_reports'][-1] for step in run['steps']]
            if any(any(report.get(field) != 'passed' for field in ('status', 'type_check', 'build_status', 'runtime_tests')) for report in reports):
                raise RuntimeError('Separate checks did not pass')
            if [report['tests_run'] for report in reports] != [1, 2]: raise RuntimeError('Cumulative tests mismatch')
            for report in reports:
                self.rpc.call('task_build_artifact', run_id=key, artifact_id=report['build_artifact_id'])
            review = self.rpc.call('task_review', run_id=key)
            if {item['path'] for item in review['items']} != {'scale.mts', 'score.mts'}: raise RuntimeError('Review path mismatch')
        self.rpc.call('archive_run', run_id=key)
        self.rpc.call('archive_conversation', conversation_id=run['conversation_id'])
        self.rpc.call('restore_conversation', conversation_id=run['conversation_id'])
        self.rpc.call('restore_run', run_id=key)
        if self.rpc.call('task_get', run_id=key)['run']['state'] != expected_state: raise RuntimeError('Archive changed state')
        self.rpc.call('archive_run', run_id=key)
        self.rpc.call('archive_conversation', conversation_id=run['conversation_id'])
        # A failed round raises before this point and keeps its folder for inspection.
        exercise_folder = finish_exercise(source, initial, self.keep_practice)
        elapsed = time.monotonic() - started; self.busy_seconds += elapsed
        result = dict(ordinal=ordinal, case=case, state=run['state'], elapsed_seconds=elapsed,
                      completed_steps=sum(step['state'] == 'completed' for step in run['steps']),
                      tool_count=run['tool_count'], tests=[report['tests_run'] for report in reports], originals_unchanged=True,
                      workspace_id=workspace['id'], exercise_folder=exercise_folder)
        self.rounds.append(result); atomic_json(self.output / 'rounds.json', self.rounds)
        print(json.dumps(result), flush=True)

    def execute(self):
        threads = [threading.Thread(target=self.watch.stream, daemon=True), threading.Thread(target=self.watch.sample, daemon=True)]
        for thread in threads: thread.start()
        self.status('running')
        failure = None
        try:
            ordinal = 1
            while time.monotonic() < self.deadline and not self.stop.is_set():
                if self.deadline - time.monotonic() < 90:
                    self.stop.wait(max(0, self.deadline - time.monotonic())); break
                self.round(ordinal); ordinal += 1
                self.status('running')
                self.stop.wait(min(30, max(0, self.deadline - time.monotonic())))
        except TimeoutError:
            pass  # Explicit test window ended; cancel only own remaining work.
        except Exception as error:
            failure = str(error); print(type(error).__name__ + ': ' + failure, flush=True)
        finally:
            # Cancel only runs whose IDs this process obtained from its own create.
            for key in self.runs:
                try:
                    value = self.rpc.call('task_get', run_id=key)
                    if value['run']['state'] not in TERMINAL:
                        self.rpc.call('task_cancel', run_id=key)
                        until = time.monotonic() + 15
                        while time.monotonic() < until:
                            if self.rpc.call('task_get', run_id=key)['run']['state'] in TERMINAL: break
                            time.sleep(.25)
                        else: raise RuntimeError('Own cancellation unconfirmed')
                except Exception as error:
                    failure = failure or ('Cleanup: ' + type(error).__name__)
            until = time.monotonic() + 3
            while self.watch.reconcile()['missing_events'] and time.monotonic() < until:
                time.sleep(.05)
            self.watch.stop.set()
            for thread in threads: thread.join(3)
            stream_result = self.watch.reconcile()
            if stream_result['missing_events'] or stream_result['errors']:
                failure = failure or 'Event delivery or sampling check failed; inspect report'
            state = 'failed' if failure else 'stopped' if self.stop.is_set() else 'completed'
            self.status(state, failure)
        return 0 if failure is None and not self.stop.is_set() else 1

    def status(self, state, failure=None):
        elapsed = time.monotonic() - self.started; latencies = sorted(self.rpc.latencies)
        atomic_json(self.output / 'report.json', dict(state=state, failure=failure, requested_seconds=self.seconds,
            elapsed_seconds=elapsed, exercise_seconds=self.busy_seconds, between_round_seconds=max(0, elapsed - self.busy_seconds),
            completed_rounds=len(self.rounds), cases=dict(collections.Counter(row['case'] for row in self.rounds)),
            rpc_count=len(latencies), sampled_rpc_p95_seconds=latencies[min(len(latencies)-1, int(len(latencies)*.95))] if latencies else None,
            sample_count=self.watch.samples, sampled_sum_rss_max_kib=self.watch.sampled_rss_max_kib,
            sampled_sum_cpu_max_percent=self.watch.sampled_cpu_max_percent, event_stream=self.watch.reconcile(),
            gui_test=False, frame_measurement=False, arbitrary_long_project_proven=False,
            limits=['Repeated fixed small TypeScript exercises; no large-project completion proof.',
                    'RSS sums can double-count shared pages; five-second sampled maximum is not physical/true peak memory.',
                    'Process tree may omit reparented or shared WebKit processes; system swap includes other apps.',
                    'No desktop interaction, cloud, installs, original adoption or existing-user-run changes.']))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--seconds', type=int, choices=[120, 7200], required=True)
    parser.add_argument('--confirm-own-practice', action='store_true')
    parser.add_argument('--keep-practice', action='store_true',
                        help='Keep every generated exercise folder instead of removing untouched ones')
    args = parser.parse_args()
    if not args.confirm_own_practice: parser.error('Explicit --confirm-own-practice required')
    data = args.data.absolute(); root = Path(__file__).resolve().parents[1]
    for path, kind in ((data, 'directory'), (data / 'agent.sock', 'socket')):
        info = path.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o077 or (not stat.S_ISDIR(info.st_mode) if kind == 'directory' else not stat.S_ISSOCK(info.st_mode)):
            parser.error('Private user-owned existing data directory and socket required')
    output = root / 'state' / ('acceptance-soak-' + str(uuid.uuid4()))
    output.mkdir(mode=0o700)
    with (root / 'state/acceptance-soak.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if foreign_busy(data, set()): parser.error('Other active work present; left unchanged')
        exercise = Exercise(root, data, output, args.seconds, keep_practice=args.keep_practice)
        for signum in (signal.SIGINT, signal.SIGTERM): signal.signal(signum, lambda *_: exercise.stop.set())
        print('Results: ' + str(output), flush=True)
        return exercise.execute()


if __name__ == '__main__':
    raise SystemExit(main())
