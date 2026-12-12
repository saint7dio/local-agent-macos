"""Export a committed source snapshot without working data or Git history."""
import argparse
import io
from pathlib import Path
import re
import subprocess
import tarfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]
PATHS = (
    '.gitignore', 'LICENSE', 'RELEASE-README.md', 'RELEASE-NOTES.md', 'TYPECHECKER-NOTICES.md',
    'build_mac_app.sh', 'Build Mac App.command', 'Start.command', 'Stop.command',
    'config', 'desktop/Info.plist', 'desktop/Sources', 'desktop/Resources', 'desktop/Tools',
    'scripts', 'examples', 'tests', 'requirements-dev.txt', 'requirements-aider-macos-arm64.lock',
    'evidence/outside-sentinel.txt',
)
PRIVATE_MARKERS = re.compile(rb'/Users[/]|\.chatgpt-projects[/]|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')
FIXTURES = {
    'tests/fixtures/documents/Excelbeispiel.xlsx',
    'tests/fixtures/documents/Quellenbeispiel.pdf',
    'tests/fixtures/documents/Scanbeispiel.pdf',
    'tests/fixtures/documents/Wordbeispiel.docx',
}


def export(destination):
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    snapshot = subprocess.check_output(['git', 'archive', revision, '--', *PATHS], cwd=ROOT)
    files = []
    with tarfile.open(fileobj=io.BytesIO(snapshot)) as archive:
        for member in archive:
            # The internal backend journal links to private QA evidence.
            if member.isdir() or member.name == 'scripts/local_agent/README.md':
                continue
            if not member.isfile():
                raise ValueError(f'Export enthält eine Sonderdatei: {member.name}')
            with archive.extractfile(member) as entry:
                data = entry.read()
            if member.name not in FIXTURES:
                data.decode('utf-8')
                if PRIVATE_MARKERS.search(data):
                    raise ValueError(f'Export enthält einen privaten Pfad oder Schlüsselmarker: {member.name}')
            name = 'README.md' if member.name == 'RELEASE-README.md' else member.name
            files.append((name, data, member.mode))
    with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_DEFLATED) as result:
        for name, data, mode in files:
            entry = zipfile.ZipInfo(f'local-agent/{name}')
            entry.create_system = 3
            entry.external_attr = (0o100000 | mode) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            result.writestr(entry, data)
        result.writestr('local-agent/SOURCE-REVISION.txt', revision + '\n')
    print(f'{destination}: {len(files)} Dateien aus {revision}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    export(parser.parse_args().destination)
