import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import desktop_runs
import job


class RunRecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ['logs', 'state', 'demo', 'evidence']:
            (self.root / name).mkdir()
        (self.root / 'demo/names.py').write_text('original\n')

    def test_actual_response_excludes_prompt_examples_and_old_runs(self):
        log = self.root / 'logs/llm-history.jsonl'
        log.write_text('LLM RESPONSE earlier\nASSISTANT Old answer\n')
        record = desktop_runs.RunRecord(self.root, None, 'My task')
        with log.open('a') as output:
            output.write('TO LLM now\nASSISTANT Fake example\nLLM RESPONSE now\nASSISTANT Real answer\nASSISTANT ```python\nASSISTANT print(1)\nASSISTANT ```\nTO LLM next\nASSISTANT repeated answer\nLLM RESPONSE next\nASSISTANT Correction\n')
        (self.root / 'demo/names.py').write_text('updated\n')
        record.save(stage='testing', test_result='passed')
        record.finish('passed', 0)
        data = json.loads((self.root / 'state/desktop-runs' / (record.data['id'] + '.json')).read_text())
        self.assertEqual(data['response'], 'Real answer\n```python\nprint(1)\n```\n\nCorrection')
        self.assertIn('-original', data['diff'])
        self.assertIn('+updated', data['diff'])
        self.assertEqual(data['task'], 'My task')
        self.assertEqual(data['test_result'], 'passed')
        self.assertEqual(data['exit_code'], 0)
        self.assertTrue(data['finished_at'])
        self.assertEqual(list((self.root / 'state/desktop-runs').glob('*.tmp')), [])

    def test_test_only_record_never_replays_model_answer(self):
        record = desktop_runs.RunRecord(self.root, None, None)
        (self.root / 'logs/llm-history.jsonl').write_text('LLM RESPONSE now\nASSISTANT irrelevant\n')
        record.finish('failed', 1)
        self.assertEqual(record.data['kind'], 'tests')
        self.assertEqual(record.data['response'], '')
        self.assertEqual(record.data['diff'], '')
        self.assertEqual(record.data['result'], 'failed')

    def test_bounded_reads_and_no_symlink_following(self):
        target = self.root / 'large.txt'
        target.write_bytes(b'a' * (desktop_runs.LIMIT + 100))
        link = self.root / 'link'
        link.symlink_to(target)
        self.assertEqual(desktop_runs.read_text(link), '')
        self.assertEqual(len(desktop_runs.read_text(target)), desktop_runs.LIMIT)
        self.assertEqual(desktop_runs.read_text(self.root), '')

    @patch('job.subprocess.Popen')
    @patch('job.stack.stop_browser')
    @patch('job.stack.start')
    @patch('job.emit')
    def test_independent_failure_is_recorded_even_if_agent_succeeds(self, emit, start, stop, popen):
        (self.root / 'demo/test_names.py').write_text('immutable tests')
        with patch.object(job, 'ROOT', self.root), patch('job.bounded', side_effect=[0, 1]):
            self.assertEqual(job.run_locked('Do a small change'), 1)
        record = json.loads(next((self.root / 'state/desktop-runs').glob('*.json')).read_text())
        self.assertEqual(record['result'], 'failed')
        self.assertEqual(record['test_result'], 'failed')
        self.assertEqual(record['stage'], 'finished')
        self.assertEqual(start.call_count, 2)


if __name__ == '__main__':
    unittest.main()
