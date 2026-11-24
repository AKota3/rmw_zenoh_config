"""Read selected processes without tracing, signals, or ROS calls."""
import os
from pathlib import Path
import time

class ProcessSampler:
    def __init__(self, names=None, root='/proc'):
        self.names = set(names or os.environ.get('CAPTURE_PROCESS_NAMES', 'planner_server,lifecycle_manager').split(','))
        self.root = Path(root)
        self.targets = {}
        self.next_scan = 0

    @staticmethod
    def read(path):
        try:
            return path.read_text().strip()
        except OSError as exc:
            return 'unavailable: ' + str(exc)

    @staticmethod
    def identity(stat):
        # comm may contain spaces or parentheses. Field 22 is starttime.
        return stat.rsplit(')', 1)[1].split()[19]

    def sample(self):
        now = time.monotonic()
        if now >= self.next_scan:
            targets = {}
            for path in self.root.iterdir():
                if not path.name.isdigit():
                    continue
                try:
                    name = Path(os.readlink(path / 'exe')).name
                    if name not in self.names:
                        continue
                    start = self.identity((path / 'stat').read_text())
                    targets[path.name] = (name, start)
                except (OSError, IndexError):
                    continue
            self.targets = targets
            self.next_scan = now + 5
        result = {}
        for pid, (name, start) in list(self.targets.items()):
            path = self.root / pid
            try:
                stat = (path / 'stat').read_text().strip()
                if self.identity(stat) != start:
                    result[pid] = {'event': 'pid_reused', 'previous_start': start}
                    del self.targets[pid]
                    continue
                entry = {'name': name, 'start_ticks': start, 'stat': stat,
                         'status': self.read(path / 'status'), 'io': self.read(path / 'io'), 'threads': {}}
                for thread in (path / 'task').iterdir():
                    entry['threads'][thread.name] = {f: self.read(thread / f) for f in ('stat', 'schedstat', 'wchan', 'status')}
                result[pid] = entry
            except (OSError, IndexError) as exc:
                result[pid] = {'event': 'unavailable', 'start_ticks': start, 'error': str(exc)}
        return {'processes': result, 'sample_seconds': time.monotonic() - now}
