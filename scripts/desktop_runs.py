"""Trusted, bounded review records. Agent output is display data, never commands."""
import difflib
import json
import os
from pathlib import Path
import stat
from datetime import datetime, timezone
from desktop_events import identifier

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 262144


def read_text(path, offset=0, limit=LIMIT):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return ''
            source.seek(offset)
            return source.read(limit).decode('utf-8', errors='replace')
    except OSError:
        return ''


def responses(text):
    """Only current request's response blocks, excluding repeated prompt history."""
    blocks, current = [], None
    for line in text.splitlines():
        if line.startswith('LLM RESPONSE '):
            if current:
                blocks.append('\n'.join(current))
            current = []
        elif line.startswith('TO LLM '):
            if current:
                blocks.append('\n'.join(current))
            current = None
        elif current is not None and line.startswith('ASSISTANT '):
            current.append(line[len('ASSISTANT '):])
    if current:
        blocks.append('\n'.join(current))
    return '\n\n'.join(blocks)[:65536]


class RunRecord:
    def __init__(self, root, run_id, task):
        self.root = root
        self.folder = root / 'state/desktop-runs'
        self.folder.mkdir(parents=True, exist_ok=True)
        self.data = dict(version=1, id=identifier(run_id), task=task or 'Tests ausführen',
                         kind='job' if task is not None else 'tests',
                         started_at=datetime.now(timezone.utc).isoformat(),
                         stage='preparing', result=None, response='', diff='',
                         test_result=None, agent_finished=False, exit_code=None, finished_at=None)
        self.before = read_text(root / 'demo/names.py')
        history = root / 'logs/llm-history.jsonl'
        self.offset = history.stat().st_size if history.is_file() else 0
        self.save()

    def save(self, **changes):
        self.data.update(changes)
        path = self.folder / (self.data['id'] + '.json')
        temporary = self.folder / ('.' + identifier() + '.tmp')
        try:
            with temporary.open('x') as output:
                json.dump(self.data, output, ensure_ascii=False)
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def finish(self, result, code):
        after = read_text(self.root / 'demo/names.py')
        diff = ''.join(difflib.unified_diff(self.before.splitlines(True), after.splitlines(True),
                       fromfile='names.py (vorher)', tofile='names.py (nachher)'))[:65536]
        response = responses(read_text(self.root / 'logs/llm-history.jsonl', self.offset)) if self.data['kind'] == 'job' else ''
        self.save(stage='finished', result=result, exit_code=code, diff=diff,
                  response=response, finished_at=datetime.now(timezone.utc).isoformat())
