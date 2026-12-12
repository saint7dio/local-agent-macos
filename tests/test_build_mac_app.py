"""Exercise installer refusals against isolated user Applications directories."""
import os
import plistlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'build_mac_app.sh'


class BuildPreflightTests(unittest.TestCase):
    def setUp(self):
        if not Path('/usr/bin/xcrun').exists():
            self.skipTest('macOS build preflight')
        self.temp = tempfile.TemporaryDirectory(prefix='local agent installer ')
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.repo = base / 'repository with spaces'
        self.repo.mkdir()
        self.home = base / 'isolated-user'
        self.home.mkdir()
        shutil.copy2(SCRIPT, self.repo / SCRIPT.name)
        for directory in ('config', 'examples', 'scripts'):
            shutil.copytree(SCRIPT.parent / directory, self.repo / directory,
                            ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(SCRIPT.parent / 'desktop', self.repo / 'desktop',
                        ignore=shutil.ignore_patterns('build'))
        self.destination = self.home / 'Applications/Local Agent.app'

    def run_builder(self, **extra):
        env = {'HOME': str(self.home), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', **extra}
        return subprocess.run(['/bin/bash', str(self.repo / SCRIPT.name)],
                              env=env, capture_output=True, text=True, timeout=30)

    def test_foreign_app_preserved_and_not_compiled(self):
        info = self.destination / 'Contents/Info.plist'
        info.parent.mkdir(parents=True)
        data = plistlib.dumps({'CFBundleIdentifier': 'unrelated.application'})
        info.write_bytes(data)
        result = self.run_builder()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('andere App', result.stderr)
        self.assertEqual(info.read_bytes(), data)
        self.assertEqual(list((self.repo / 'desktop/build').glob('.run.*')), [])

    def test_symbolic_destination_is_rejected(self):
        unrelated = self.home / 'unrelated'
        unrelated.mkdir()
        (unrelated / 'sentinel').write_text('preserve')
        self.destination.parent.mkdir()
        self.destination.symlink_to(unrelated, target_is_directory=True)
        result = self.run_builder()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('symbolische', result.stderr)
        self.assertEqual((unrelated / 'sentinel').read_text(), 'preserve')

    def test_missing_sources_fail_before_install(self):
        (self.repo / 'scripts/run_tests.py').unlink()
        result = self.run_builder()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Quelldatei fehlt', result.stderr)
        self.assertFalse(self.destination.exists())

    def test_unsupported_icon_is_rejected(self):
        icon = self.home / 'icon.svg'
        icon.write_text('<svg/>')
        result = self.run_builder(LOCAL_AGENT_ICON=str(icon))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PNG oder ICNS', result.stderr)
        self.assertFalse(self.destination.exists())


class BuildTransactionTests(unittest.TestCase):
    setUp = BuildPreflightTests.setUp
    @unittest.skipUnless(os.environ.get('LOCAL_AGENT_INSTALL_INTEGRATION') == '1', 'opt-in native build integration')
    def test_real_build_with_spaces_rolls_back_after_injected_install_failure(self):
        # Run the production installer against an isolated Applications folder.
        # Inject precisely one failure after its backup, before the final rename.
        script = self.repo / SCRIPT.name
        text = script.read_text()
        marker = '/usr/bin/python3 - "$staged_app" "$installed_app"'
        self.assertEqual(text.count(marker), 1)
        script.write_text(text.replace(marker, 'fail "Injected installation failure"\n' + marker))
        info = self.destination / 'Contents/Info.plist'
        info.parent.mkdir(parents=True)
        data = plistlib.dumps({'CFBundleIdentifier': 'local.agent.desktop'})
        info.write_bytes(data)
        sentinel = self.destination / 'keep-original'
        sentinel.write_text('original app remains recoverable')
        env = {'HOME': str(self.home), 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LOCAL_AGENT_NO_OPEN': '1'}
        result = subprocess.run(['/bin/bash', str(script)], env=env, capture_output=True, text=True, timeout=240)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Native checks passed', result.stdout)
        self.assertIn('Injected installation failure', result.stderr)
        self.assertEqual(info.read_bytes(), data)
        self.assertEqual(sentinel.read_text(), 'original app remains recoverable')
        self.assertEqual(list(self.destination.parent.glob('.local-agent-install.*')), [])
