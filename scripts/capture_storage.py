"""Shared segmented storage. Only explicitly marked capture sessions are managed."""
import fcntl
import json
import os
from pathlib import Path
import time
import uuid

MARKER = '.capture-session.json'

class RotatingLog:
    def __init__(self, path, limit=None, count=None):
        self.path = Path(path)
        self.limit = limit or int(os.environ.get('CAPTURE_SPLIT_BYTES', 32 * 1024**2))
        self.file = self.path.open('ab')
        fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.size = self.file.tell()

    def write(self, text):
        for line in text.encode('utf-8', errors='replace').splitlines(keepends=True):
            if self.size and self.size + len(line) > self.limit:
                # Rename while locked; quota management cannot unlink an open writer.
                suffix = f'.closed-{time.time_ns():020d}-{uuid.uuid4().hex[:8]}'
                self.path.rename(self.path.with_name(self.path.name + suffix))
                self.file.close()
                self.file = self.path.open('ab')
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.size = 0
            self.file.write(line)
            self.size += len(line)
        self.file.flush()

    def close(self):
        self.file.close()


def prune(root, max_bytes, min_free_bytes):
    """Count all regular files; delete only closed segments in managed sessions."""
    root = Path(root)
    total = 0
    candidates = []
    for session in root.iterdir():
        if session.is_symlink() or not session.is_dir():
            if session.is_file():
                total += session.stat().st_size
            continue
        managed = (session / MARKER).is_file() and not (session / MARKER).is_symlink()
        for path in session.rglob('*'):
            if path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            total += stat.st_size
            if managed and '.closed-' in path.name:
                # Rotation time is in the filename; never sort by mutable mtime.
                candidates.append((path.name.split('.closed-', 1)[1], path, stat.st_size))
    fs = os.statvfs(root)
    free = fs.f_bavail * fs.f_frsize
    removed = []
    for _, path, size in sorted(candidates):
        if total <= max_bytes and free >= min_free_bytes:
            break
        try:
            with path.open('rb') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                path.unlink()
            total -= size
            removed.append(str(path.relative_to(root)))
            fs = os.statvfs(root)
            free = fs.f_bavail * fs.f_frsize
        except (FileNotFoundError, BlockingIOError):
            continue
    # Remove metadata only after all recordings in an inactive session are gone.
    for session in root.iterdir():
        if session.is_symlink() or not session.is_dir() or not (session / MARKER).is_file():
            continue
        files = list(session.iterdir())
        metadata = {MARKER, 'metadata.txt', 'deployment.env', 'deny-profile.json', 'router.json5', 'ros-env.sh'}
        if files and all(p.name in metadata and p.is_file() and not p.is_symlink() for p in files) and (session / MARKER).read_text().find('finished') >= 0:
            for p in files:
                total -= p.stat().st_size
                p.unlink()
            session.rmdir()
    return {'bytes': total, 'free_bytes': free, 'removed': removed,
            'over_limit': total > max_bytes or free < min_free_bytes}

if __name__ == '__main__':
    import sys
    log = RotatingLog(sys.argv[1])
    try:
        for line in sys.stdin:
            log.write(line)
    finally:
        log.close()
