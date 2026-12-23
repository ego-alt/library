"""What the download worker (jobs.py) is asked to run, and what it last did.

Pages and imports ask for a job to run soon by touching a request file the
worker looks for every few seconds, so a click on "Search all" doesn't wait for
a request to finish. Nothing here needs the worker, so anything can import it."""

import json
import os
import time
from contextlib import suppress

from flask import current_app

from ..config import DATA_DIR
from ..utils import replacing

JOBS = ("downloads", "convert", "refresh", "search")


def state_dir() -> str:
    return current_app.config.get("WORKER_STATE_DIR") or DATA_DIR


def _state_path() -> str:
    return os.path.join(state_dir(), "downloads-worker.json")


def _request_path(job: str) -> str:
    return os.path.join(state_dir(), f"downloads-run-{job}")


def request_run(job: str, delay: float = 0) -> None:
    """Ask the worker to run a job at its next look (within TICK seconds), or
    no sooner than `delay` seconds from now (time to take a request back).
    An earlier request wins over a later one."""
    if job not in JOBS:
        raise ValueError(job)
    os.makedirs(state_dir(), exist_ok=True)
    when = time.time() + delay
    current = requested_at(job)
    if current is not None and current <= when:
        return
    with open(_request_path(job), "w") as f:
        f.write(str(when))


def requested_at(job: str) -> float | None:
    """When a requested run is due, or None if there's no request."""
    try:
        with open(_request_path(job)) as f:
            text = f.read().strip()
    except OSError:
        return None
    try:
        return float(text) if text else 0.0
    except ValueError:
        return 0.0


def clear_request(job: str) -> None:
    with suppress(OSError):
        os.remove(_request_path(job))


def status() -> dict:
    """What the worker last did: {job: {"at", "ok", "message"}, "alive": bool}."""
    try:
        with open(_state_path()) as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    beat = state.get("heartbeat")
    state["alive"] = bool(beat) and time.time() - beat < 5 * 60
    state["pending"] = [job for job in JOBS if requested_at(job) is not None]
    return state


def save_state(state: dict) -> None:
    with replacing(_state_path()) as partial, open(partial, "w") as f:
        json.dump(state, f)
