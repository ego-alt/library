"""The download worker: one background thread that follows downloads, imports
new files, refreshes comic series and searches for wanted books and issues.

Gunicorn runs several processes; each starts the thread on its first request,
and a file lock lets only one of them work (another takes over if it dies).
What it's asked to run, and what it last did, are in schedule.py.
"""

import fcntl
import logging
import os
import threading
import time
from datetime import datetime, timezone

from .. import settings
from ..comics import downloads as comic_downloads
from ..comics import files as comic_files
from ..comics.series import due_for_refresh, refresh_series
from ..models import db
from . import pipeline
from .schedule import (
    JOBS,
    clear_request,
    request_run,
    requested_at,
    save_state,
    state_dir,
    status,
)

logger = logging.getLogger(__name__)

TICK = 5  # seconds between looks at the request files
EVERY = {
    "downloads": 60,
    "convert": 15 * 60,  # comic pages to WebP; also asked for after each add
    "refresh": 30 * 60,
    # "search" comes from settings (search_interval_hours).
}

_started = False
_start_lock = threading.Lock()


def run_job(job: str) -> str:
    """Run one job now, in this thread. Returns a sentence about what it did."""
    if job == "downloads":
        active = pipeline.check_downloads()
        return f"{active} download{'s' if active != 1 else ''} in progress."
    if job == "convert":
        # Only when the Pi isn't busy (a burst of uploads, a deploy, another
        # app's job): it waits and tries again, so the work catches up later.
        if _busy():
            request_run("convert", delay=60)
            return "Waiting: the Pi is busy."
        done, more = comic_files.convert_next(limit=1, pause=0.2)
        if more:
            request_run("convert")
        return f"Converted {done} issue{'s' if done != 1 else ''} to WebP." if done else "Every comic is in WebP."
    if job == "refresh":
        due = due_for_refresh()
        new, errors = 0, []
        for series in due:
            try:
                new += refresh_series(series)
            except Exception as e:
                db.session.rollback()
                errors.append(f"{series.name}: {e}")
        # A series just followed (or one with new issues) may want some now.
        if new and comic_downloads.wanted_issues():
            request_run("search")
        if errors:
            raise RuntimeError("; ".join(errors[:3]))
        return f"Refreshed {len(due)} series; {new} new issue{'s' if new != 1 else ''}."
    if job == "search":
        if not settings.get("indexers"):
            return "No indexers yet."
        grabbed = pipeline.search_wanted()
        return f"Found {grabbed} to download." if grabbed else "Nothing new found."
    raise ValueError(job)


# A load average above this (the Pi has four cores) counts as busy.
BUSY_LOAD = 3.0


def _busy() -> bool:
    try:
        return os.getloadavg()[0] > BUSY_LOAD
    except OSError:
        return False


def _lower_priority() -> None:
    """This thread at the lowest CPU priority (on Linux, niceness is per
    thread), so background work never slows pages or other apps."""
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
    except (AttributeError, OSError):
        pass


def _loop(app) -> None:
    with app.app_context():
        os.makedirs(state_dir(), exist_ok=True)
        lock_file = open(os.path.join(state_dir(), "downloads-worker.lock"), "w")
    while True:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(60)
    logger.info("Download worker running in process %s", os.getpid())
    _lower_priority()
    with app.app_context():
        state = status()
    state.pop("alive", None)
    state.pop("pending", None)
    while True:
        now = time.time()
        with app.app_context():
            try:
                search_every = float(settings.get("search_interval_hours") or 6) * 3600
            except Exception:
                search_every = 6 * 3600
            for job in JOBS:
                interval = EVERY.get(job, search_every)
                last = state.get(job, {}).get("ts", 0)
                due_at = requested_at(job)
                requested = due_at is not None and due_at <= now
                if not requested and now - last < interval:
                    continue
                if requested:
                    clear_request(job)
                try:
                    message, ok = run_job(job), True
                except Exception as e:
                    logger.exception("Download job %s failed", job)
                    message, ok = str(e), False
                    db.session.rollback()
                finally:
                    db.session.remove()
                state[job] = {
                    "ts": time.time(),
                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "ok": ok,
                    "message": message,
                }
                if job == "downloads":
                    state["clients"] = dict(pipeline.client_problems)
            state["heartbeat"] = time.time()
            try:
                save_state(state)
            except OSError:
                pass
        time.sleep(TICK)


def start(app) -> None:
    """Start the worker thread in this process, once."""
    global _started
    if _started or app.config.get("TESTING") or not app.config.get("DOWNLOADS_WORKER"):
        return
    with _start_lock:
        if _started:
            return
        _started = True
        threading.Thread(target=_loop, args=(app,), daemon=True, name="downloads-worker").start()
