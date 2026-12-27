#!/usr/bin/env python3
"""Run the passive collector with one folder lock and a configurable disk budget."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from capture_storage import MARKER, RotatingLog, prune

DEFAULTS = dict(LOG_DIR='/var/log/zenoh-capture', MAX_TOTAL_BYTES=48 * 1024**3,
                MIN_FREE_BYTES=5 * 1024**3, SPLIT_BYTES=32 * 1024**2,
                CHECK_SECONDS=10, PEER_RETENTION_SECONDS=300, REQUIRED_MOUNT='',
                PROCESS_NAMES='planner_server,lifecycle_manager')

def configuration(path):
    result = DEFAULTS.copy()
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            key, sep, value = line.partition('=')
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if not sep or key not in result:
                raise ValueError('Unknown configuration entry: ' + key)
            result[key] = int(value) if isinstance(DEFAULTS[key], int) else value
    for key in ('MAX_TOTAL_BYTES', 'SPLIT_BYTES', 'CHECK_SECONDS'):
        if result[key] <= 0:
            raise ValueError(key + ' must be positive')
    if result['MIN_FREE_BYTES'] < 0 or not 0 <= result['PEER_RETENTION_SECONDS'] <= 86400:
        raise ValueError('Invalid free-space or peer retention setting')
    if result['MAX_TOTAL_BYTES'] < result['SPLIT_BYTES'] * 16:
        raise ValueError('Budget must leave room for active streams (at least 16 segments)')
    if not Path(result['LOG_DIR']).is_absolute():
        raise ValueError('LOG_DIR must be absolute')
    return result


def seal(root, wait_seconds=0):
    """After all previous collectors have stopped, make their files deletable."""
    deadline = time.monotonic() + wait_seconds
    for session in root.iterdir():
        if session.is_symlink() or not session.is_dir() or not (session / MARKER).is_file():
            continue
        for path in session.iterdir():
            if path.is_symlink() or not path.is_file() or path.name in (MARKER, 'metadata.txt', 'deployment.env', 'deny-profile.json', 'router.json5', 'ros-env.sh') or '.closed-' in path.name:
                continue
            with path.open('rb') as handle:
                while True:
                    try:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise RuntimeError('A previous collector still has an open file: ' + str(path))
                        time.sleep(min(0.05, remaining))
                stamp = path.stat().st_mtime_ns
                path.rename(path.with_name(path.name + f'.closed-{stamp:020d}-recovered'))
        (session / MARKER).write_text(json.dumps({'version': 1, 'finished': True}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('duration', nargs='?', type=int, default=0)
    parser.add_argument('output', nargs='?')
    parser.add_argument('retention', nargs='?', type=int)
    parser.add_argument('--config', type=Path, default=Path('/etc/zenoh-capture.conf'))
    args = parser.parse_args()
    cfg = configuration(args.config)
    if not 0 <= args.duration <= 86400:
        parser.error('duration must be 0..86400')
    if args.output:
        cfg['LOG_DIR'] = str(Path(args.output).absolute())
    if args.retention is not None:
        if not 0 <= args.retention <= 86400:
            parser.error('retention must be 0..86400')
        cfg['PEER_RETENTION_SECONDS'] = args.retention
    mount = cfg['REQUIRED_MOUNT']
    if mount and not os.path.ismount(mount):
        raise RuntimeError('Required filesystem is not mounted: ' + mount)
    root = Path(cfg['LOG_DIR'])
    if mount and Path(mount).resolve() not in (root.resolve(), *root.resolve().parents):
        raise ValueError('LOG_DIR must be within REQUIRED_MOUNT')
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / '.capture.lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    seal(root)
    state = prune(root, cfg['MAX_TOTAL_BYTES'], cfg['MIN_FREE_BYTES'])
    if state['over_limit']:
        raise RuntimeError('Insufficient storage; no deletable managed logs remain')
    env = dict(os.environ, CAPTURE_SUPERVISED='1', CAPTURE_SPLIT_BYTES=str(cfg['SPLIT_BYTES']),
               CAPTURE_PROCESS_NAMES=cfg['PROCESS_NAMES'])
    child = subprocess.Popen(['bash', str(Path(__file__).with_name('zenoh-capture.sh')),
                              str(args.duration), str(root), str(cfg['PEER_RETENTION_SECONDS'])], env=env)
    stopped = False
    def stop(*_):
        nonlocal stopped
        stopped = True
        child.terminate()
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        while child.poll() is None:
            try:
                child.wait(timeout=cfg['CHECK_SECONDS'])
                break
            except subprocess.TimeoutExpired:
                pass
            if mount and not os.path.ismount(mount):
                raise RuntimeError('Required filesystem disappeared')
            state = prune(root, cfg['MAX_TOTAL_BYTES'], cfg['MIN_FREE_BYTES'])
            # Operational status goes to journal; it is not another unbounded file.
            print(json.dumps({'storage': state}), flush=True)
            if state['over_limit']:
                raise RuntimeError('Storage budget cannot be met with closed files')
    finally:
        if child.poll() is None:
            child.terminate()
        try:
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
        # Bash can exit before pipeline grandchildren release their writer locks.
        # Bound the total grace period, retaining locked files on timeout.
        seal(root, wait_seconds=5)
        prune(root, cfg['MAX_TOTAL_BYTES'], cfg['MIN_FREE_BYTES'])
    return 0 if stopped else child.returncode

if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        print('capture supervisor: ' + str(exc), file=sys.stderr)
        sys.exit(1)
