"""Bounded local watcher for the synthetic Start button; no product service.

Run after launching StreamingFixture with the matching state/<prefix> files.
Only that fixture PID may be recorded. No shell commands are assembled.
"""
import argparse
import json
import os
import re
import subprocess
import time
from pathlib import Path


def requested_pid(ready, start):
    a, b = ready.read_text().strip(), start.read_text().strip()
    if not re.fullmatch(r'[1-9][0-9]{0,9}', a) or a != b:
        raise ValueError('Start and ready must name the same positive PID')
    return int(a)


def signal_stop(path):
    try:
        with path.open('x'):
            pass
    except FileExistsError:
        pass


def run(root, prefix):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,60}', prefix):
        raise ValueError('Invalid test prefix')
    state = root / 'state'
    if state.is_symlink():
        raise ValueError('Test state directory must not be a symlink')
    ready = state / f'{prefix}.ready'
    start = state / f'{prefix}.start'
    go = state / f'{prefix}.go'
    stop = state / f'{prefix}.stop'
    result = state / f'{prefix}-result.json'
    done = state / f'{prefix}-watcher.json'
    trace = state / f'{prefix}.trace'
    log = state / f'{prefix}-record.log'
    if any(p.exists() or p.is_symlink() for p in (go, stop, result, done, trace, log)):
        raise ValueError('Use a new prefix; existing test output is preserved')
    deadline = time.monotonic() + 1200
    process = None
    outcome = {'complete': False, 'prefix': prefix, 'whole_frame_acceptance': False}
    try:
        print('Waiting for the native comparison Start button', flush=True)
        while not (ready.exists() and start.exists()):
            if time.monotonic() >= deadline:
                raise TimeoutError('No manual start within 20 minutes')
            time.sleep(.2)
        pid = requested_pid(ready, start)
        expected = (root / 'desktop/build/StreamingFixture.app/Contents/MacOS/StreamingFixture').resolve()
        actual = subprocess.check_output(['/bin/ps', '-p', str(pid), '-o', 'comm='], text=True).strip()
        if Path(actual).resolve() != expected:
            raise ValueError('PID does not belong to the expected synthetic fixture')
        outcome['pid'] = pid
        command = ['/usr/bin/xcrun', 'xctrace', 'record', '--template', 'SwiftUI',
                   '--output', str(trace), '--attach', str(pid), '--time-limit', '180s']
        with log.open('x') as output:
            process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT)
            attach_deadline = time.monotonic() + 40
            while 'Starting recording' not in log.read_text():
                if process.poll() is not None:
                    raise RuntimeError('Recorder exited before attachment')
                if time.monotonic() >= attach_deadline:
                    raise TimeoutError('Recorder attachment timed out')
                time.sleep(.1)
            go.touch(exist_ok=False)
            print(f'Recording the confirmed fixture PID {pid}', flush=True)
            try:
                outcome['recorder_exit_code'] = process.wait(timeout=240)
            except subprocess.TimeoutExpired:
                process.send_signal(2)
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.terminate()
                raise TimeoutError('Recorder did not finish')
        if not result.exists():
            signal_stop(stop)
            for _ in range(50):
                if result.exists():
                    break
                time.sleep(.1)
        if not result.exists():
            raise RuntimeError('Fixture did not produce a result')
        data = json.loads(result.read_text())
        phases = [p for p in data.get('phases', []) if p.get('accepted')]
        expected_names = {'SwiftUI reference', 'Native single', 'Native bounded'}
        valid = (data.get('accepted') is True and data.get('pid') == pid
                 and len(phases) == 3 and {p.get('renderer') for p in phases} == expected_names
                 and all(p.get('foreground_samples') == p.get('visible_samples') ==
                         p.get('fragments') == 600 and p.get('scroll_requests') == 30
                         and p.get('ordered_text_verified') is True for p in phases))
        outcome['complete'] = valid
        outcome['accepted_phases'] = len(phases)
        if not valid:
            outcome['error'] = 'Comparison interrupted or controls not satisfied; not a performance pass'
    except Exception as error:
        outcome['error'] = str(error)
        signal_stop(stop)
    finally:
        with done.open('x') as destination:
            destination.write(json.dumps(outcome, indent=2) + '\n')
        print(json.dumps(outcome), flush=True)
    return 0 if outcome['complete'] else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', required=True)
    args = parser.parse_args()
    raise SystemExit(run(Path(__file__).resolve().parents[2], args.prefix))
