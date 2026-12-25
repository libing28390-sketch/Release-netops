"""Combined alert notification supervisor (outbox relay + Celery worker).

Runs both ``alert_delivery_relay`` (PostgreSQL outbox + ticket notifications)
and the single Celery worker consuming ``alert_notify_critical`` and
``alert_notify_normal`` inside one container. Fail-closed: if either child
exits unexpectedly, the sibling is terminated and the process exits non-zero so
Docker restarts the container cleanly.
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time

logger = logging.getLogger("alert_notify_worker")
_stopping = False


def _handle_signal(signum: int, _frame: object) -> None:
    global _stopping
    if not _stopping:
        logger.info("Received signal %s; shutting down alert worker children", signum)
        _stopping = True


def _build_commands() -> list[tuple[str, list[str]]]:
    concurrency = str(max(1, int(os.environ.get("ALERT_WORKER_CONCURRENCY", "2"))))
    log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
    return [
        ("relay", [sys.executable, "-m", "alert_delivery_relay"]),
        (
            "celery",
            [
                "celery",
                "-A",
                "celery_app:app",
                "worker",
                "--queues=alert_notify_critical,alert_notify_normal",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
                f"--concurrency={concurrency}",
                "--prefetch-multiplier=1",
                "--max-tasks-per-child=200",
                "--soft-time-limit=50",
                "--time-limit=60",
                f"--loglevel={log_level}",
            ],
        ),
    ]


def _terminate_children(children: list[tuple[str, subprocess.Popen[bytes]]], grace_seconds: float = 65.0) -> None:
    for name, proc in children:
        if proc.poll() is None:
            logger.info("Sending SIGTERM to %s (pid=%s)", name, proc.pid)
            try:
                proc.terminate()
            except OSError:
                pass
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        if all(proc.poll() is not None for _, proc in children):
            return
        time.sleep(0.25)
    for name, proc in children:
        if proc.poll() is None:
            logger.warning("Force-killing unresponsive %s (pid=%s)", name, proc.pid)
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    children: list[tuple[str, subprocess.Popen[bytes]]] = []
    try:
        for name, cmd in _build_commands():
            proc = subprocess.Popen(cmd)
            logger.info("Started %s (pid=%s)", name, proc.pid)
            children.append((name, proc))

        while not _stopping:
            for name, proc in children:
                rc = proc.poll()
                if rc is not None:
                    logger.error("Child %s exited unexpectedly with code %s; stopping container", name, rc)
                    _terminate_children(children)
                    return rc if rc != 0 else 1
            time.sleep(0.5)
    finally:
        _terminate_children(children)

    logger.info("Alert notification worker stopped cleanly")
    return 0


if __name__ == "__main__":
    sys.exit(main())
