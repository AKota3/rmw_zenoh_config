import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from capture_processes import ProcessSampler

class ProcessTests(unittest.TestCase):
    def make_proc(self, root, start='100'):
        p = root / '123'; p.mkdir(exist_ok=True)
        if not (p / 'exe').is_symlink(): (p / 'exe').symlink_to('/opt/ros/planner_server')
        fields = ['S'] + ['0'] * 18 + [start]
        (p / 'stat').write_text('123 (planner server) ' + ' '.join(fields))
        (p / 'status').write_text('Threads: 1')
        t = p / 'task' / '123'; t.mkdir(parents=True, exist_ok=True)
        for name in ('stat', 'status', 'wchan', 'schedstat'): (t / name).write_text('sample')
        return p

    def test_discovers_and_samples_threads(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); self.make_proc(root)
            sample = ProcessSampler(root=root).sample()['processes']['123']
            self.assertEqual(sample['start_ticks'], '100')
            self.assertEqual(sample['threads']['123']['wchan'], 'sample')
            self.assertIn('unavailable', sample['io'])

    def test_pid_reuse_does_not_mix_counters(self):
        with tempfile.TemporaryDirectory() as d, patch('capture_processes.time.monotonic', return_value=1):
            root = Path(d); self.make_proc(root)
            sampler = ProcessSampler(root=root); sampler.sample()
            self.make_proc(root, '200')
            self.assertEqual(sampler.sample()['processes']['123']['event'], 'pid_reused')

    def test_unselected_process_is_not_sampled(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); self.make_proc(root)
            self.assertEqual(ProcessSampler(names=['other'], root=root).sample()['processes'], {})
