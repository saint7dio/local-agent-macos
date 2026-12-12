"""Killable offline web text extraction using the existing Python runtime."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
from .code_tests import process, PYTHON
from .protocol import reject_constant
from .store import StoreError
from .web_text import MAX_TEXT

ROOT = Path(__file__).resolve().parents[2]


async def parse_body(body, content_type):
    if sys.platform != 'darwin' or not PYTHON.is_file(): raise StoreError('Das geprüfte macOS-Webtextprofil ist nicht verfügbar. Kein ungeschützter Ersatzweg.')
    worker = ROOT/'scripts/web_text_worker.py'; profile = ROOT/'config/web-parser.sb'
    if not worker.is_file() or worker.is_symlink() or not profile.is_file() or profile.is_symlink():
        raise StoreError('Quellen für die geschützte Webtextextraktion fehlen.')
    if not isinstance(body, bytes) or len(body) > 512*1024 or not isinstance(content_type, str) or len(content_type.encode()) > 512:
        raise StoreError('Webtextdaten oder Formatangabe überschreiten die Verarbeitungsgrenze.')
    with tempfile.TemporaryDirectory(prefix='local-agent-webtext-', dir='/private/tmp') as name:
        root = Path(name).resolve(); source = root/'source.txt'; source.write_bytes(body); os.chmod(source, 0o600)
        argv = ['/usr/bin/sandbox-exec']
        for key, value in dict(PYTHON=PYTHON, PYTHON_HOME=PYTHON.parent.parent, MODULES=ROOT/'scripts/local_agent', MODULE_PARENT=ROOT/'scripts', WORKER=worker, INPUT=source).items():
            argv += ['-D', key+'='+str(value)]
        argv += ['-f', str(profile), str(PYTHON), '-I', '-S', '-B', str(worker), str(source), content_type]
        env = dict(PATH='/usr/bin:/bin', HOME=str(root), TMPDIR=str(root), LANG='en_US.UTF-8', PYTHONDONTWRITEBYTECODE='1')
        try: code, out, _ = await process(argv, root, env, 5, output_limit=192*1024, rss_limit=256*1024*1024, disk_root=root)
        except asyncio.TimeoutError: raise StoreError('Webtextextraktion hat ihr Zeitlimit erreicht; Parserprozess wurde beendet.') from None
        try: value = json.loads(out.decode('utf-8'), parse_constant=reject_constant)
        except (ValueError, UnicodeError): raise StoreError('Kein gültiger Webtextbericht vom geschützten Parser.') from None
        if code or not isinstance(value, dict) or set(value) != {'text','title','truncated','media_type'}:
            raise StoreError('Webtext konnte innerhalb der geschützten Verarbeitungsgrenzen nicht gelesen werden.')
        if (not isinstance(value['text'],str) or not value['text'].strip() or len(value['text'].encode())>MAX_TEXT or
            not isinstance(value['title'],str) or len(value['title'].encode())>160 or type(value['truncated']) is not bool or
            value['media_type'] not in {'text/plain','text/html'}):
            raise StoreError('Ungültiger begrenzter Webtextbericht.')
        return value
