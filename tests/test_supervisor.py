import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

spec = importlib.util.spec_from_file_location('supervisor', Path(__file__).parents[1] / 'scripts/supervise-router.py')
supervisor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(supervisor)

class SupervisorTests(unittest.TestCase):
    def run_watcher(self, route_results):
        child = MagicMock(pid=12345)
        child.poll.side_effect = [None] * ((len(route_results)+1)//2) + [0, 0]
        child.returncode = 0
        ticks = iter(range(0, 1000, 11))
        override = 'mode="router";access_control={"subjects":[{"interfaces":["enp5s0","eth1"]}]}'
        with patch.object(sys, 'argv', ['supervisor', '--server', '192.168.1.70 192.168.20.245', '--', 'router']), \
             patch.dict(supervisor.os.environ, {'ZENOH_CONFIG_OVERRIDE': override}), \
             patch.object(supervisor, 'route_interface', side_effect=route_results), \
             patch.object(supervisor.subprocess, 'Popen', return_value=child), \
             patch.object(supervisor.signal, 'signal'), \
             patch.object(supervisor.time, 'monotonic', side_effect=lambda: next(ticks)), \
             patch.object(supervisor.time, 'sleep'):
            result = supervisor.main()
            return result

    def test_missing_routes_do_not_stop_router(self):
        self.assertEqual(self.run_watcher([OSError('no route')] * 4), 0)

    def test_unchanged_interface_does_not_trigger_tcp_probe(self):
        self.assertEqual(self.run_watcher(['enp5s0', 'eth1'] * 2), 0)

    def test_changed_interface_requests_restart(self):
        self.assertEqual(self.run_watcher(['enp5s0', 'wlan0']), 1)
