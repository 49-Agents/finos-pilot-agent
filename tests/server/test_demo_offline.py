"""Exercise the demo over loopback in an isolated, networkless test container."""
import filecmp
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / 'demo'
PLUGIN = next((ROOT / 'plugin' / 'agent-kit').glob('*/plugin.json'))


class DemoOffline(unittest.TestCase):
    def test_a_half_is_rounded_up(self):
        code = ('from render import number; from rounding import rounded; '
                'print(rounded(0.125, 2), rounded(-0.125, 2), rounded(2.675, 2), rounded(0.5), number(0.125))')
        said = subprocess.run([sys.executable, '-c', code], cwd=DEMO, capture_output=True, text=True, check=True).stdout
        self.assertEqual(said.split(), ['0.13', '-0.13', '2.68', '1', '0.13'])

    def test_all_packs_and_widget_modes(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            subprocess.run([sys.executable, str(DEMO / 'test/prepare.py'), str(work)], check=True)
            expected = DEMO / 'truth'
            made = work / 'truth-invented'
            self.assertEqual(sorted(p.name for p in expected.iterdir()), sorted(p.name for p in made.iterdir()))
            for path in expected.iterdir():
                self.assertTrue(filecmp.cmp(path, made / path.name, shallow=False), path.name)
            for label, pack, mode, roll, truth in (
                ('kit', DEMO / 'packs/invented', 'kit', '0', expected),
                ('builtin', DEMO / 'packs/invented', 'builtin', '0', expected),
                ('tiny', work / 'tiny', 'kit', '0', work / 'truth-tiny'),
                ('made-up', work / 'made-up', 'builtin', '0', work / 'truth-made-up'),
                ('rolled', DEMO / 'packs/invented', 'kit', '1', None),
            ):
                with self.subTest(label=label):
                    with socket.socket() as sock:
                        sock.bind(('127.0.0.1', 0))
                        port = sock.getsockname()[1]
                    env = os.environ | {'DEMO_PACK': str(pack), 'WIDGET_TYPES': mode, 'DEMO_ROLL': roll}
                    server = subprocess.Popen([sys.executable, '-m', 'uvicorn', '--app-dir', str(DEMO), 'app:app',
                                               '--host', '127.0.0.1', '--port', str(port)], env=env,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    try:
                        command = [sys.executable, str(DEMO / 'test/check.py'), '--base', f'http://127.0.0.1:{port}',
                                   '--plugin', str(PLUGIN)]
                        if truth:
                            command.extend(['--truth', str(truth)])
                        else:
                            command.append('--rolled')
                        result = subprocess.run(command, capture_output=True, text=True, timeout=40)
                        print(result.stdout, end='')
                        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    finally:
                        server.terminate()
                        try:
                            server.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            server.kill()
                            server.wait()


if __name__ == '__main__':
    unittest.main()
