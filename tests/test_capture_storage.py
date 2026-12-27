import fcntl
import importlib.util
import json
import os
from pathlib import Path
import sys
import subprocess
import shutil
import tempfile
import time
import signal
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from capture_storage import MARKER, RotatingLog, prune
spec = importlib.util.spec_from_file_location('capture_supervisor', SCRIPTS / 'capture-supervisor.py')
supervisor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(supervisor)

class StorageTests(unittest.TestCase):
    def session(self, root, name):
        path = root / name
        path.mkdir()
        (path / MARKER).write_text('{}')
        return path

    def test_global_budget_across_sessions_oldest_first(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            a, b = self.session(root, 'a'), self.session(root, 'b')
            old = a / 'a.closed-0001'; old.write_bytes(b'x' * 100)
            new = b / 'b.closed-0002'; new.write_bytes(b'y' * 100)
            active = b / 'active.log'; active.write_bytes(b'z' * 50)
            result = prune(root, 160, 0)
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
            self.assertTrue(active.exists())
            self.assertFalse(result['over_limit'])

    def test_locked_segment_not_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); s = self.session(root, 'a')
            p = s / 'x.closed-0001'; p.write_bytes(b'x' * 100)
            with p.open('rb') as h:
                fcntl.flock(h, fcntl.LOCK_EX | fcntl.LOCK_NB)
                result = prune(root, 1, 0)
                self.assertTrue(p.exists())
                self.assertTrue(result['over_limit'])

    def test_unmanaged_and_symlink_not_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); s = root / 'legacy'; s.mkdir()
            p = s / 'x.closed-0001'; p.write_bytes(b'x' * 100)
            self.session(root, 'managed').joinpath('link.closed-0000').symlink_to(p)
            self.assertTrue(prune(root, 1, 0)['over_limit'])
            self.assertTrue(p.exists())

    def test_free_space_triggers_pruning(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); s = self.session(root, 'a')
            p = s / 'x.closed-0001'; p.write_bytes(b'x' * 100)
            fs = type('FS', (), {'f_bavail': 0, 'f_frsize': 4096})()
            with patch('capture_storage.os.statvfs', return_value=fs):
                result = prune(root, 1000000, 1)
            self.assertFalse(p.exists())
            self.assertTrue(result['over_limit'])

    def test_restart_seals_active_and_keeps_metadata_until_empty(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); s = self.session(root, 'a')
            (s / 'router.log').write_bytes(b'x' * 100)
            (s / 'metadata.txt').write_text('context')
            supervisor.seal(root)
            self.assertFalse((s / 'router.log').exists())
            self.assertTrue((s / 'metadata.txt').exists())
            prune(root, 1, 0)
            self.assertFalse(s.exists())

    def test_rotation_retains_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'log'
            log = RotatingLog(p, limit=4)
            log.write('α\nβ\nγ\n'); log.close()
            content = ''.join(f.read_text() for f in sorted(Path(d).glob('log.closed-*'))) + p.read_text()
            self.assertEqual(content, 'α\nβ\nγ\n')

    def test_config_defaults_and_validation(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'conf'
            self.assertEqual(supervisor.configuration(p)['MAX_TOTAL_BYTES'], 48 * 1024**3)
            p.write_text('MAX_TOTAL_BYTES=0\n')
            with self.assertRaises(ValueError): supervisor.configuration(p)
            p.write_text('UNKNOWN=abc\n')
            with self.assertRaises(ValueError): supervisor.configuration(p)

    def test_live_writer_prevents_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); s = self.session(root, 'a')
            log = RotatingLog(s / 'live.log')
            try:
                with self.assertRaises(RuntimeError): supervisor.seal(root)
            finally: log.close()

    def test_shutdown_wait_is_bounded_and_preserves_locked_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); s = self.session(root, 'a')
            log = RotatingLog(s / 'live.log')
            log.write('keep\n')
            try:
                with self.assertRaises(RuntimeError):
                    supervisor.seal(root, wait_seconds=0.1)
                self.assertEqual((s / 'live.log').read_text(), 'keep\n')
                self.assertNotIn('finished', (s / MARKER).read_text())
            finally:
                log.close()

class SupervisorIntegrationTests(unittest.TestCase):
    def test_stop_waits_for_grandchild_writer_before_sealing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in ('capture-supervisor.py', 'capture_storage.py'):
                shutil.copy(SCRIPTS / name, root / name)
            # The shell exits immediately on TERM; its writer remains alive briefly.
            (root / 'writer.py').write_text(
                'import sys, time\nfrom pathlib import Path\n'
                'from capture_storage import RotatingLog\n'
                's = Path(sys.argv[1])\n'
                'log = RotatingLog(s / "tcp.log")\n'
                'log.write("before\\n")\n'
                '(s / "ready").touch()\n'
                'while not (s / "release").exists(): time.sleep(0.01)\n'
                'time.sleep(0.3)\nlog.write("after\\n")\nlog.close()\n')
            (root / 'zenoh-capture.sh').write_text(
                'mkdir -p "$2/session"\n'
                'echo {} > "$2/session/.capture-session.json"\n'
                'trap \'touch "$2/session/release"; exit 0\' TERM\n'
                '"$TEST_PYTHON" "$(dirname "$0")/writer.py" "$2/session" &\n'
                'wait\n')
            cfg = root / 'conf'
            cfg.write_text('LOG_DIR=' + str(root / 'logs') + '\nMIN_FREE_BYTES=0\n')
            proc = subprocess.Popen(
                [sys.executable, str(root / 'capture-supervisor.py'), '--config', str(cfg)],
                env=dict(os.environ, TEST_PYTHON=sys.executable),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            session = root / 'logs/session'
            try:
                deadline = time.monotonic() + 5
                while not (session / 'ready').exists():
                    if time.monotonic() >= deadline:
                        self.fail('writer did not start')
                    time.sleep(0.01)
                proc.send_signal(signal.SIGTERM)
                _, stderr = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, stderr)
                logs = list(session.glob('tcp.log.closed-*'))
                self.assertEqual(len(logs), 1)
                self.assertEqual(logs[0].read_text(), 'before\nafter\n')
                self.assertTrue(json.loads((session / MARKER).read_text())['finished'])
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate()
                if session.exists():
                    (session / 'release').touch()

    def test_child_failure_propagates_and_logs_survive_restart(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in ('capture-supervisor.py', 'capture_storage.py'):
                shutil.copy(SCRIPTS / name, root / name)
            (root / 'zenoh-capture.sh').write_text(
                'mkdir -p "$2/session-$RANDOM"\n'
                'for session in "$2"/session-*; do :; done\n'
                'echo {} > "$session/.capture-session.json"\n'
                'echo sample >> "$session/router.log"\nexit 7\n')
            cfg = root / 'conf'
            cfg.write_text('LOG_DIR=' + str(root / 'logs') + '\nMIN_FREE_BYTES=0\n')
            for _ in range(2):
                result = subprocess.run([sys.executable, str(root / 'capture-supervisor.py'), '--config', str(cfg)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 7, result.stderr)
            self.assertEqual(len(list((root / 'logs').glob('*/router.log.closed-*'))), 2)

if __name__ == '__main__': unittest.main()
