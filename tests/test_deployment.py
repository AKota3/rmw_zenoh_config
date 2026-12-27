import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('deployment', ROOT / 'scripts/read-deployment.py')
deployment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deployment)

class DeploymentTests(unittest.TestCase):
    def test_validation_rejects_unknown_missing_and_executable_values(self):
        with tempfile.TemporaryDirectory() as directory:
            env = Path(directory) / 'test.env'
            for text in ('SERVER=192.168.1.70\n',
                         'SERVER=192.168.1.70\nROS_DOMAIN_ID=233\n',
                         'SERVER=$(touch sentinel)\nROS_DOMAIN_ID=35\n',
                         'SERVER=192.168.1.70\nROS_DOMAIN_ID=35\nRUN_USER=bad\n'):
                env.write_text(text)
                with self.assertRaises(ValueError):
                    deployment.read_deployment(env)
            env.write_text('SERVER="192.168.1.71" # comment\nROS_DOMAIN_ID=13\n')
            self.assertEqual(deployment.read_deployment(env)['ROS_DOMAIN_ID'], '13')

    def test_update_reapplies_saved_profile_and_preserves_install_identity(self):
        # Run only the actual pre-service portion in an isolated tree; never
        # touch /etc, /usr/local or systemd during the test.
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            (repo / 'scripts').mkdir()
            (repo / 'profiles').mkdir()
            (repo / 'config').mkdir()
            installed = repo / 'installed'
            installed.mkdir()
            for name in ('read-deployment.py', 'merge-profiles.py', 'generate-acl.py'):
                shutil.copy(ROOT / 'scripts' / name, repo / 'scripts' / name)
            script = (ROOT / 'scripts/manage.sh').read_text()
            script = script[:script.index('\nesac') + len('\nesac')]
            script = '\n'.join(line for line in script.splitlines() if not line.startswith('[[ $EUID'))
            script = script.replace('config=/etc/zenoh/rmw_zenoh_config', f'config="{installed}"\ngetent() {{ return 0; }}')
            target = repo / 'scripts/manage.sh'
            target.write_text(script)
            runtime = installed / 'deployment.env'
            runtime.write_text('ROLE=vehicle\nRUN_USER=original_user\nSERVER=192.168.1.70\nDOMAIN_ID=35\n')
            profile = installed / 'deny-profile.json'
            profile.write_text('{"deny_actions":["/original/action"]}\n')
            router = installed / 'router.json5'
            router.write_text('original router')
            local = repo / 'config/deployment.env'
            def run(*args):
                return subprocess.run(['bash', str(target), *args], capture_output=True, text=True)
            # No local env: keep old deployment untouched.
            before = runtime.read_text()
            self.assertNotEqual(run('update').returncode, 0)
            self.assertEqual(runtime.read_text(), before)
            local.write_text('SERVER=192.168.1.71\nROS_DOMAIN_ID=13\n')
            # Legacy installs cannot infer names from the previously merged JSON.
            self.assertNotEqual(run('update').returncode, 0)
            self.assertEqual(runtime.read_text(), before)
            source_profile = repo / 'profiles/test.json'
            source_profile.write_text('{"deny":{"topics":["/robot/state"]}}')
            self.assertEqual(run('update', 'test').returncode, 0)
            self.assertEqual((installed / 'selected-profiles').read_text().strip(), 'test')
            self.assertIn('RUN_USER=original_user', runtime.read_text())
            self.assertIn('ROLE=vehicle', runtime.read_text())
            self.assertIn('ROS_DOMAIN_ID=13', runtime.read_text())
            self.assertIn('SERVER=192.168.1.71', runtime.read_text())
            self.assertEqual(json.loads(profile.read_text())['deny']['topics'], ['/robot/state'])
            self.assertEqual(router.read_text(), 'original router')
            # No DEVICE needed again; both local env and selected JSON are reapplied.
            local.write_text('SERVER="192.168.1.99 192.168.20.245 192.168.1.99"\nROS_DOMAIN_ID=99\nLISTEN=0.0.0.0\n')
            source_profile.write_text('{"deny":{"services":["/robot/reset"]}}')
            self.assertEqual(run('update').returncode, 0)
            self.assertIn(r'SERVER=192.168.1.99\ 192.168.20.245', runtime.read_text())
            self.assertIn('LISTEN=0.0.0.0', runtime.read_text())
            self.assertIn('ROS_DOMAIN_ID=99', runtime.read_text())
            self.assertIn('RUN_USER=original_user', runtime.read_text())
            self.assertIn('ROLE=vehicle', runtime.read_text())
            self.assertEqual(json.loads(profile.read_text())['deny']['services'], ['/robot/reset'])
            applied_env, applied_profile = runtime.read_text(), profile.read_text()
            # Invalid selection fails before either installed file is changed.
            local.write_text('SERVER=192.168.1.88\nROS_DOMAIN_ID=88\n')
            self.assertNotEqual(run('update', 'unknown').returncode, 0)
            self.assertEqual(runtime.read_text(), applied_env)
            self.assertEqual(profile.read_text(), applied_profile)
            source_profile.write_text('{"invalid":[]}')
            self.assertNotEqual(run('update').returncode, 0)
            self.assertEqual(runtime.read_text(), applied_env)
            self.assertEqual(profile.read_text(), applied_profile)
            self.assertNotEqual(run('apply-profile', 'test').returncode, 0)


class ListenerTests(unittest.TestCase):
    def test_router_endpoints(self):
        script = (ROOT / 'scripts/start-rmw-zenoh-router').read_text()
        block = script[script.index('if [[ "$ROLE"'):script.index('# Allow short')]
        for role, listen, expected in (
                ('central', '', ['0.0.0.0']),
                ('vehicle', '', ['127.0.0.1']),
                ('control', '0.0.0.0', ['0.0.0.0']),
                ('control', '192.168.13.10', ['192.168.13.10', '127.0.0.1'])):
            command = 'ROLE=$1; LISTEN=$2; SERVER=192.168.0.10\n' + block + 'echo "$ZENOH_CONFIG_OVERRIDE"'
            result = subprocess.check_output(['bash', '-ec', command, '_', role, listen], text=True)
            opts = dict(item.split('=', 1) for item in result.strip().split(';'))
            self.assertEqual(json.loads(opts['listen/endpoints']), ['tcp/' + ip + ':7447' for ip in expected])
            self.assertEqual(json.loads(opts['connect/endpoints']),
                             [] if role == 'central' else ['tcp/192.168.0.10:7447'])

    def test_auto_listener(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / 'deployment.env'
            env.write_text('SERVER=192.168.0.10\nLISTEN=auto\nROS_DOMAIN_ID=35\n')
            for role in ('central', 'control', 'vehicle'):
                expected = '0.0.0.0' if role == 'central' else '127.0.0.1'
                self.assertEqual(deployment.read_deployment(env, role)['LISTEN'], expected)

    def test_listener(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / 'deployment.env'
            base = 'SERVER=192.168.0.10\nROS_DOMAIN_ID=35\n'
            env.write_text(base)
            for role in ('vehicle', 'control'):
                self.assertEqual(deployment.read_deployment(env, role)['LISTEN'], '127.0.0.1')
            env.write_text('SERVER=""\nROS_DOMAIN_ID=35\n')
            self.assertEqual(deployment.read_deployment(env, 'central')['LISTEN'], '0.0.0.0')
            with self.assertRaises(ValueError):
                deployment.read_deployment(env, 'control')
            for value in ('bad', '0.0.0.0:7447', '224.0.0.1', '""'):
                env.write_text(base + 'LISTEN=' + value)
                with self.assertRaises(ValueError):
                    deployment.read_deployment(env, 'control')


class DefaultProfileTests(unittest.TestCase):
    def test_control_default_and_explicit_overrides(self):
        script = (ROOT / 'scripts/manage.sh').read_text().split('case "${1:-}" in', 1)[0]
        script = '\n'.join(line for line in script.splitlines()
                           if not line.startswith('[[ $EUID') and not line.startswith('cd '))
        for role, device, devices, expected in (
                ('control', '', '', 'control'),
                ('control', 'control01', '', 'control01'),
                ('control', '', 'd37pxi zx200', ''),
                ('vehicle', '', '', ''),
                ('central', '', '', '')):
            command = script + '\nROLE=$1; device=$2; devices=$3; set_default_profile; printf "%s" "$device"'
            result = subprocess.run(['bash', '-c', command, 'test', role, device, devices],
                                    capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout, expected)
