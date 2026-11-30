"""Background jobs that can stop and ask the user something (a TAN, an app approval).

A sync runs in its own thread. When the bank wants a confirmation, the job publishes a prompt;
the web page polls the job, shows the prompt and posts the answer back. Jobs started by the
scheduler run unattended: a prompt there ends the job with NeedsUser instead of waiting.
"""

from __future__ import annotations

import queue
import threading
import time
import traceback
import uuid
from typing import Any, Callable, Optional


class NeedsUser(Exception):
    """An unattended run needs the user (a new login, a TAN)."""


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, title: str, *, interactive: bool, connection_id: Optional[int] = None):
        self.id = uuid.uuid4().hex[:12]
        self.title = title
        self.interactive = interactive
        self.connection_id = connection_id
        self.status = "running"
        self.log: list[str] = []
        self.prompt: Optional[dict] = None
        self.result: Any = None
        self.error: Optional[str] = None
        self.started_at = time.time()
        self.finished_at: Optional[float] = None
        self._answers: "queue.Queue[Optional[str]]" = queue.Queue()
        self._cancel = threading.Event()

    # -- called by connectors ---------------------------------------------------------------

    def say(self, message: str) -> None:
        self.log.append(message)
        del self.log[:-40]

    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled("Abgebrochen.")

    def waiting(self, message: str, **extra: Any) -> None:
        """Show a message the user acts on elsewhere (approve in the bank's app). No answer needed."""
        if not self.interactive:
            raise NeedsUser(message)
        self.prompt = {"kind": "wait", "message": message, **extra}
        self.status = "waiting"

    def done_waiting(self) -> None:
        if self.prompt and self.prompt.get("kind") == "wait":
            self.prompt = None
            self.status = "running"

    def ask(self, message: str, *, kind: str = "text", options: Optional[list] = None, image: Optional[str] = None,
            secret: bool = False, timeout: float = 600, **extra: Any) -> str:
        if not self.interactive:
            raise NeedsUser(message)
        while not self._answers.empty():
            self._answers.get_nowait()
        self.prompt = {"kind": kind, "message": message, "options": options, "image": image, "secret": secret, **extra}
        self.status = "waiting"
        deadline = time.time() + timeout
        try:
            while True:
                self.check()
                try:
                    answer = self._answers.get(timeout=0.5)
                except queue.Empty:
                    if time.time() > deadline:
                        raise Cancelled("Keine Eingabe innerhalb der Zeit.") from None
                    continue
                if answer is None:
                    raise Cancelled("Abgebrochen.")
                return answer
        finally:
            self.prompt = None
            self.status = "running"

    def sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while time.time() < end:
            self.check()
            time.sleep(min(0.5, max(0.0, end - time.time())))

    # -- called by the API ------------------------------------------------------------------

    def answer(self, value: Optional[str]) -> None:
        self._answers.put(value)

    def cancel(self) -> None:
        self._cancel.set()
        self._answers.put(None)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "log": self.log[-8:],
            "prompt": self.prompt,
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
            except Exception as exc:  # shown to the user, details go to the log
                job.status, job.error = "error", str(exc) or exc.__class__.__name__
                job.log.append(traceback.format_exc(limit=3))
            finally:
                job.prompt = None
                job.finished_at = time.time()

        threading.Thread(target=run, name=f"job-{job.id}", daemon=True).start()
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def running_for(self, connection_id: int) -> Optional[Job]:
        for job in self._jobs.values():
            if job.connection_id == connection_id and job.finished_at is None:
                return job
        return None

    def active(self) -> list[Job]:
        return [j for j in self._jobs.values() if j.finished_at is None]
