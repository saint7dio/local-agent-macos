import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
import coordination
import desktop_events
import desktop_control
import job
import run_tests


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for folder in ['logs', 'state', 'demo', 'evidence']:
            (self.root / folder).mkdir()
        for module in [coordination, desktop_events, desktop_control, job]:
            p = patch.object(module, 'ROOT', self.root)
            p.start()
            self.addCleanup(p.stop)

    def test_whole_ui_turn_excludes_native_operation(self):
        with coordination.ui_turn():
            with self.assertRaises(coordination.BusyError):
                with coordination.operation():
                    self.fail('Must not enter')
        with coordination.operation():
            with self.assertRaises(coordination.BusyError):
                with coordination.ui_turn():
                    self.fail('Must not enter')

    def test_parallel_operations_and_exception_release(self):
        with self.assertRaises(ValueError):
            with coordination.operation():
                with self.assertRaises(coordination.BusyError):
                    with coordination.operation():
                        self.fail('Must not enter')
                raise ValueError('failure')
        with coordination.operation():
            pass

    @patch('desktop_control.stack.records', return_value={})
    @patch('desktop_control.stack.start')
    def test_start_never_restarts_stack_during_job_pause(self, start, records):
        with coordination.operation():
            state = desktop_control.dispatch(['start'])
        self.assertEqual(state['state'], 'busy')
        start.assert_not_called()

    def test_atomic_events_only_contain_small_result_metadata(self):
        event = desktop_events.emit('job_finished', 'timeout', trusted=True)
        path = self.root / 'state/desktop-events' / (event['id'] + '.json')
        self.assertEqual(json.loads(path.read_text()), event)
        self.assertLess(path.stat().st_size, 4096)
        self.assertEqual(list(path.parent.glob('*.tmp')), [])
        self.assertEqual(set(event), {'version','id','kind','result','run_id','parent_job_id','finished_at'})
        with self.assertRaises(ValueError):
            desktop_events.emit('shell', 'passed')

    def test_test_events_preserve_parent_job_and_use_allowed_logs(self):
        parent = desktop_events.identifier()
        event = desktop_events.emit('tests_finished', 'failed', parent_job_id=parent)
        self.assertEqual(event['parent_job_id'], parent)
        self.assertTrue((self.root / 'logs/test-events' / (event['id'] + '.json')).exists())

    @patch('run_tests.emit')
    @patch('run_tests.subprocess.call', return_value=1)
    def test_failing_suite_keeps_real_failure_status(self, call, emit):
        self.assertEqual(run_tests.main(), 1)
        self.assertEqual(emit.call_args.args[:2], ('tests_finished', 'failed'))
        self.assertIn('unittest', call.call_args.args[0])

    @patch('run_tests.emit', side_effect=OSError('read-only'))
    @patch('run_tests.subprocess.call', return_value=0)
    def test_notification_failure_does_not_break_passing_tests(self, call, emit):
        self.assertEqual(run_tests.main(), 0)

    @patch('job.os.killpg')
    @patch('job.subprocess.Popen')
    def test_timeout_terminates_only_owned_child_group(self, popen, killpg):
        proc = popen.return_value
        proc.pid = 1234
        proc.wait.side_effect = [subprocess.TimeoutExpired('demo', 1), 0]
        with (self.root / 'logs/test.log').open('w') as log:
            self.assertEqual(job.bounded(['fixed-command'], log, 1, {}), 124)
        killpg.assert_called_once_with(1234, job.signal.SIGTERM)
        self.assertTrue(popen.call_args.kwargs['start_new_session'])

    @patch('job.emit')
    @patch('job.stack.start', side_effect=RuntimeError('port conflict'))
    def test_start_error_emits_job_failure(self, start, emit):
        self.assertEqual(job.run_locked('task'), 1)
        self.assertEqual(emit.call_args.args[:2], ('job_finished', 'error'))
        self.assertEqual(len(list((self.root / 'evidence/jobs').glob('*.log'))), 1)

    @patch('desktop_control.subprocess.Popen')
    def test_arbitrary_actions_and_oversized_tasks_rejected(self, popen):
        for args in [['shell', 'id'], ['run-job', 'a' * 16385], ['run-job', '']]:
            with self.assertRaises(ValueError):
                desktop_control.dispatch(args)
        popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
