#!/usr/bin/env python3
"""Validate local deployment values without executing the env file as shell code."""
import ipaddress
from pathlib import Path
import shlex
import sys


def read_deployment(path, role=None):
    values = {}
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, separator, text = line.partition("=")
        key = key.strip()
        if not separator or key not in ("SERVER", "ROS_DOMAIN_ID", "LISTEN"):
            raise ValueError(f"Line {number}: only SERVER/ROS_DOMAIN_ID/LISTEN are supported")
        if key in values:
            raise ValueError(f"Duplicate key: {key}")
        words = shlex.split(text, comments=True)
        if len(words) != 1:
            raise ValueError(f"Line {number}: expected one value")
        values[key] = words[0]
    if not {"SERVER", "ROS_DOMAIN_ID"} <= values.keys():
        raise ValueError("SERVER and ROS_DOMAIN_ID are both required")
    values["SERVER"] = " ".join(dict.fromkeys(str(ipaddress.IPv4Address(ip)) for ip in values["SERVER"].split()))
    if not values["SERVER"] and role != "central":
        raise ValueError("SERVER requires at least one IPv4 address")
    default = "0.0.0.0" if role == "central" else "127.0.0.1"
    setting = values.get("LISTEN", "auto")
    listen = ipaddress.IPv4Address(default if setting == "auto" else setting)
    if listen.is_multicast or str(listen) == "255.255.255.255":
        raise ValueError("LISTEN requires a local IPv4 address or 0.0.0.0")
    values["LISTEN"] = str(listen)
    domain = values["ROS_DOMAIN_ID"]
    if not domain.isascii() or not domain.isdecimal() or not 0 <= int(domain) <= 232:
        raise ValueError("ROS_DOMAIN_ID must be an integer between 0 and 232")
    values["ROS_DOMAIN_ID"] = str(int(domain))
    return values


if __name__ == "__main__":
    try:
        for key, value in read_deployment(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None).items():
            print(f"{key}={shlex.quote(value)}")
    except (OSError, ValueError) as error:
        print(f"Invalid deployment env: {error}", file=sys.stderr)
        sys.exit(1)
