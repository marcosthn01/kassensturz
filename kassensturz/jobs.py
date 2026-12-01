"""Background jobs (a bank sync) whose progress the web page follows.

A job runs in its own thread and reports short progress lines. It never asks the user anything:
there is no prompt, no answer channel and no code input (security-model §3.2). Years of syncs
taught the owner that Kassensturz may ask for bank approvals and codes; any code that could
publish such a question could also phish one, so the machinery is gone, not switched off.

What a finished job shows is always a fixed German sentence: a `JobError`, `NeedsUser` or
`Cancelled` message from Kassensturz's own code. Anything else becomes a generic sentence and
the details go to the log only.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Callable, Optional

log = logging.getLogger("kassensturz.jobs")

UNEXPECTED = "Unerwarteter Fehler. Die Einzelheiten stehen im Protokoll am Mac."


class NeedsUser(Exception):
    """The owner has to act outside the job (give a new consent at the bank)."""


class Cancelled(Exception):
    pass


class JobError(Exception):
    """A failure whose text is a fixed German sentence meant for the owner."""


class Job:
    def __init__(self, title: str, *, interactive: bool, connection_id: Optional[int] = None):
        self.id = uuid.uuid4().hex[:12]
        self.title = title
        self.interactive = interactive  # started by the owner (True) or by the scheduler
        self.connection_id = connection_id
        self.status = "running"
        self.log: list[str] = []
        self.result: Any = None
        self.error: Optional[str] = None
        self.started_at = time.time()
        self.finished_at: Optional[float] = None
        self._cancel = threading.Event()

    # -- called by connectors ---------------------------------------------------------------

    def say(self, message: str) -> None:
        self.log.append(message)
        del self.log[:-40]

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled("Abgebrochen.")

    def sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            self.check()
            time.sleep(min(0.5, max(0.0, end - time.time())))

    # -- called by the API ------------------------------------------------------------------

    def cancel(self) -> None:
        self._cancel.set()

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "log": self.log[-8:],
            "result": self.result,
            "error": self.error,
            "connection_id": self.connection_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class JobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(self, title: str, fn: Callable[[Job], Any], *, interactive: bool = True, connection_id: Optional[int] = None) -> Job:
        job = Job(title, interactive=interactive, connection_id=connection_id)
        with self._lock:
            now = time.time()
            self._jobs = {k: j for k, j in self._jobs.items() if not j.finished_at or now - j.finished_at < 3600}
            self._jobs[job.id] = job

        def run() -> None:
            try:
                job.result = fn(job)
                job.status = "done"
            except Cancelled as exc:
                job.status, job.error = "cancelled", str(exc)
            except NeedsUser as exc:
                job.status, job.error = "needs_user", str(exc)
            except JobError as exc:
                job.status, job.error = "error", str(exc) or UNEXPECTED
            except Exception:  # details only in the log, never in the API
                job.status, job.error = "error", UNEXPECTED
                log.exception("Vorgang „%s“ fehlgeschlagen", title)
            finally:
                job.finished_at = time.time()

        threading.Thread(target=run, name=f"job-{job.id}", daemon=True).start()
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def running_for(self, connection_id: int) -> Optional[Job]:
        for job in list(self._jobs.values()):
            if job.connection_id == connection_id and job.finished_at is None:
                return job
        return None

    def active(self) -> list[Job]:
        return [j for j in list(self._jobs.values()) if j.finished_at is None]
