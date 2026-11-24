# Continuous Zenoh diagnostics

Install on Ubuntu 22.04 from the repository:

```sh
sudo install -m 0644 config/zenoh-capture.conf /etc/zenoh-capture.conf
sudo nano /etc/zenoh-capture.conf
make capture-install
make capture-status
```

The first command is for initial setup only. Do not overwrite an existing customized configuration. `make capture-install` creates a missing configuration automatically, installs the collector and enables/starts `zenoh-capture.service`. No router or ROS service is restarted. Root is used for journal, socket ownership and process diagnostics; files are private (umask 0077). Copy incident evidence out of the managed directory before analysis/long-term preservation.

Defaults:

| Key | Default | Meaning |
| --- | --- | --- |
| LOG_DIR | /var/log/zenoh-capture | Dedicated absolute output directory |
| MAX_TOTAL_BYTES | 51539607552 | 48 GiB folder budget |
| MIN_FREE_BYTES | 5368709120 | Keep at least 5 GiB free on the filesystem |
| SPLIT_BYTES | 33554432 | 32 MiB segments |
| CHECK_SECONDS | 10 | Storage check interval |
| PEER_RETENTION_SECONDS | 300 | Probe disconnected peers for five minutes |
| PROCESS_NAMES | planner_server,lifecycle_manager | Executable basenames for extra thread samples; empty disables |
| REQUIRED_MOUNT | empty | Optional mountpoint that must exist before/during capture |

Configuration is parsed as plain key=value data, not executed as shell code. After editing, run `sudo systemctl restart zenoh-capture.service`. `make capture-update` preserves configuration, updates installed code, and restarts capture only if it was running. `make capture-stop` stops recording; `make capture-start` resumes. `make capture-uninstall` removes the service but preserves logs and configuration. Router `make update` and capture updates are intentionally separate.

## Storage

Existing capture streams remain: router and kernel journals, raw TCP, per-peer TCP counters/pings, interface counters, process summaries, host/router performance, collector health, startup metadata and configuration snapshots. The original 16-file retention limit is removed in both Bash and Python writers. Files rotate at 32 MiB with unique `.closed-*` suffixes. Active filenames retain their previous names. Individual oversized lines remain intact, so one record can exceed a segment size.

All sessions created by this version share the folder budget, including those from previous boots. On each check, closed files are deleted oldest rotation first until both limits are met. Active writers hold locks and are never deleted. This is a soft bound: growth during the check interval and outstanding records can temporarily exceed it. Budgets below 16 segment sizes are rejected. If only protected files remain and the limit cannot be met, capture fails explicitly and systemd retries; it does not discard active evidence silently. Free space can also be consumed by other software, so it is not a disk quota guarantee.

A session marker identifies directories owned by this collector. Old-format directories without this marker and unrelated files are counted but never deleted automatically. Use a fresh dedicated directory for this version and keep old incident logs outside it. The collector does not follow symlinks for deletion. A directory lock prevents two supervisors recording into the same output root. After a stopped/crashed session, unlocked active files are finalized on restart. Metadata remains until the last recording in its session has been removed. Timestamps in names use JST; record timestamps use UTC/monotonic time. Rotation ordering follows wall-clock timestamps, so a clock rollback can affect chronological deletion order.

The journal reports storage totals, available space and deleted filenames. The folder budget covers files within LOG_DIR, not the system journal or original ROS logs. Capacity is logical file bytes; filesystem allocation overhead is covered separately by the free-space check. No age-based deletion occurs. 48 GiB holds 24 hours only if average generation is at most about 2 GiB/hour; measure actual retention after deployment.

For a USB volume set REQUIRED_MOUNT to the mountpoint and LOG_DIR below it. The collector checks the mount before creating directories and at each storage check. It does not mount a volume itself. Configure the OS mount separately for boot-time use. Missing storage causes retry, not deliberate fallback to another directory.

## Additional diagnosis

`ros-processes.jsonl` samples configured process and thread `/proc` counters every collector cycle (nominally one second), including CPU time, memory, scheduling wait counters, thread states and wchan. Processes are rediscovered every five seconds, using executable basename, PID and start time. The full sample includes a collection duration. No debugger, signals to target processes or ROS requests are used. Composed nodes must be monitored by their container executable name; per-node attribution within a shared process is not possible. Kernel permissions or disabled scheduler statistics may make fields unavailable. This is not a stack trace or a copy of application logs.

`network-context.jsonl` records addresses, routes, neighbors and time synchronization every 60 seconds. All existing intervals remain. The collector records overruns rather than trying to catch up with rapid sampling. Actual cadence can exceed one second when commands are slow. Process CPU percentages can be calculated from successive stat CPU ticks and elapsed time; use the recorded `clock_ticks_per_second`.

The previous hard-coded ping targets remain for compatibility; dynamic TCP peer detection also continues. Camera/AP/switch collection is not added.

## Verification

Run `make check`. Tests cover shared rotation, cross-session capacity eviction, active locks, unknown directories, free-space pressure, restart recovery, UTF-8 records, configuration validation and collector failure propagation, plus existing routing and metrics tests.

On deployment also verify systemd start/stop/reboot, root permissions, disk-full/missing-volume behavior, and collection CPU/load on the actual Linux host. These integration/load checks cannot be inferred from unit tests on macOS.
