#!/usr/bin/env python3
"""Watch ACL interfaces while Zenoh manages central connections."""
import argparse
import json
import os
import signal
import subprocess
import sys
import time


def route_interface(server):
    result = subprocess.run(["ip", "-j", "-4", "route", "get", server],
                            check=True, capture_output=True, text=True, timeout=5)
    routes = json.loads(result.stdout)
    if len(routes) == 1 and routes[0].get("type") not in ("unreachable", "blackhole", "prohibit"):
        return routes[0].get("dev")
    return None


def stop_child(child):
    if child.poll() is not None:
        return
    try:
        os.killpg(child.pid, signal.SIGINT)
        child.wait(timeout=8)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        child.wait()
    except ProcessLookupError:
        child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("Router command is required")
    expected_interfaces = set()
    override = os.environ.get("ZENOH_CONFIG_OVERRIDE", "")
    for item in override.split(";"):
        if item.startswith("access_control="):
            acl = json.loads(item.split("=", 1)[1])
            expected_interfaces.update(acl["subjects"][0]["interfaces"])
    servers = args.server.split()
    child = subprocess.Popen(command, start_new_session=True)
    stopping = False

    def handle_stop(signum, frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGINT, handle_stop)
    signal.signal(signal.SIGTERM, handle_stop)
    next_probe = time.monotonic() + 10
    try:
        while child.poll() is None:
            if stopping:
                return 0
            if expected_interfaces and time.monotonic() >= next_probe:
                for server in servers:
                    try:
                        current_interface = route_interface(server)
                    except (OSError, ValueError, subprocess.SubprocessError) as error:
                        print(f"ACL route check unavailable for {server}: {error}", file=sys.stderr)
                        continue
                    if current_interface and current_interface not in expected_interfaces:
                        print("ACL interface changed; restarting router to regenerate ACL", file=sys.stderr)
                        return 1
                next_probe = time.monotonic() + 10
            time.sleep(0.2)
        return child.returncode if child.returncode >= 0 else 1
    finally:
        stop_child(child)


if __name__ == "__main__":
    sys.exit(main())
