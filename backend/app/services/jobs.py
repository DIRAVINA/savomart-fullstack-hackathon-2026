"""Tiny in-process background job runner.

Long work (Overpass downloads, scoring, LLM) runs on a thread pool; the request returns
immediately and the UI polls the row's status/stage/progress. Because every completed
stage persists its data (OSM rows, caches), a retry after a failure resumes cheaply.
On startup, rows left 'running' by a crash/redeploy are marked failed so the user can retry.
For multi-instance production this would move to a real queue (RQ/Celery/Arq)."""

import logging
import traceback
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("jobs")
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")  # small: free hosts have 512 MB
SYNC = {"enabled": False}  # tests run jobs inline


def submit(fn, *args):
    if SYNC["enabled"]:
        _run(fn, *args)
        return

    _pool.submit(_run, fn, *args)


def _run(fn, *args):
    try:
        fn(*args)
    except Exception:  # the job itself records user-facing errors; this is a last resort
        log.error("job %s%s crashed:\n%s", fn.__name__, args, traceback.format_exc())
