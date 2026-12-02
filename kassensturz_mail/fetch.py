"""One run of the Yahoo receipts fetcher (build-plan §4), and the read-only login test of the setup.

A run: open the spool folder, read the app password from its own file (``secret``), log in, open INBOX read-only,
search each allowlisted sender since the last run, read at most ``MAX_MAILS`` new mails of at most 2 MB
each (``BODY.PEEK[]``), turn receipts into spool files, write ``status.json`` and ``state.json``, log out.
The whole run stops after ``MAX_SECONDS``; what is left continues next time.

``status.json`` holds only fixed codes (``CODES``) and counts, never mail text or the address.
"""

from __future__ import annotations

import imaplib
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from . import parse, secret, spool
from . import senders as sender_list
from .imap import MAX_MAIL_BYTES, MailError, ReadOnlyMailbox

# Fixed result codes. kassensturz/mail_import.py has one German sentence for each (tested).
CODES = (
    "ok",              # run complete
    "partial",         # stopped at a limit (200 mails, 60 s, full spool); the next run continues
    "not_configured",  # no address or no app password file
    "keychain",        # (older versions) the keychain did not answer as expected
    "secret",          # the app password file or its folder is not private (a link, another owner, open rights)
    "login_failed",    # Yahoo refused the address or the app password
    "tls",             # certificate or host name check failed
    "network",         # Yahoo not reachable
    "timeout",         # Yahoo did not answer in time
    "not_read_only",   # Yahoo did not confirm the read-only opening; nothing was read
    "server",          # an unexpected answer from Yahoo
    "senders",         # the sender list is broken
    "spool_full",      # 500 receipts wait for Kassensturz (blocked mode?)
    "spool_unsafe",    # the spool folder is a link or not ours
    "internal",        # an unexpected error in the fetcher
    "stuck",           # the time limit hit on the same mail as in the run before: that mail is skipped now
)
MAX_MAILS = 200

MAX_SECONDS = 60
FIRST_RUN_DAYS = 60
OVERLAP_DAYS = 1
STATUS_FORMAT = "kassensturz-abholer"


class TimeLimit(Exception):
    """Raised by the hard time limit of ``kassensturz_mail.__main__`` (an alarm signal)."""


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _int(value, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else default


def _since(state: dict, today: date) -> date:
    try:
        day = date.fromisoformat(state.get("since") or "")
    except (TypeError, ValueError):
        return today - timedelta(days=FIRST_RUN_DAYS)
    day = min(day, today)
    return max(day - timedelta(days=OVERLAP_DAYS), today - timedelta(days=FIRST_RUN_DAYS))


def run_once(folder: Path, address: str, *, password_reader: Callable[[str], str] = secret.read_password,
             factory: Callable = imaplib.IMAP4_SSL, context=None, senders: Optional[tuple] = None,
             clock: Callable[[], float] = time.monotonic, now: Optional[Callable[[], datetime]] = None,
             today: Optional[date] = None) -> dict:
    """One run. Returns the status it wrote (or, for an unsafe spool folder, could not write)."""
    now = now or (lambda: datetime.now(timezone.utc))
    started = now()
    today = today or datetime.now().date()
    deadline = clock() + MAX_SECONDS
    folder = Path(folder)
    status = {"format": STATUS_FORMAT, "version": 1, "last_run": _iso(started), "finished": None,
              "last_success": None, "result": "internal", "read": 0, "found": 0, "skipped": 0, "unverified": 0,
              "too_large": 0, "more": False}
    try:
        spool.prepare(folder)
    except spool.SpoolError:
        status.update(result="spool_unsafe", finished=_iso(now()))
        return status
    spool.remove_stale_tmp(folder)
    previous = spool.read_json(folder, spool.STATUS_NAME) or {}
    if isinstance(previous.get("last_success"), str) and len(previous["last_success"]) <= 40:
        status["last_success"] = previous["last_success"]
    state = spool.read_json(folder, spool.STATE_NAME) or {}
    new_state: Optional[dict] = None
    box: Optional[ReadOnlyMailbox] = None
    result, more = "ok", False
    current_uid: Optional[int] = None  # the mail being read right now (for the time limit)
    try:
        allowed = senders if senders is not None else sender_list.load()
        room = spool.MAX_PENDING - spool.pending(folder)
        if room <= 0:
            raise MailError("spool_full")
        password = password_reader(address)
        box = ReadOnlyMailbox(factory, context=context)
        box.open(address, password)
        del password
        since = _since(state, today)
        last_uid = _int(state.get("last_uid"))
        same_box = box.uidvalidity is not None and state.get("uidvalidity") == box.uidvalidity
        found: set = set()
        for sender in allowed:
            if clock() >= deadline:
                raise TimeLimit()
            found.update(box.search(since, sender.domain))
        todo = sorted(u for u in found if not same_box or u > last_uid)
        if not same_box:
            last_uid = 0
        if len(todo) > MAX_MAILS:
            todo, more = todo[:MAX_MAILS], True
        sizes = box.sizes(todo)
        # Progress is kept after every mail, so a run stopped by the hard time limit loses nothing.
        old_since = state.get("since") if isinstance(state.get("since"), str) else None
        new_state = {"uidvalidity": box.uidvalidity, "last_uid": last_uid,
                     "since": old_since or (today - timedelta(days=FIRST_RUN_DAYS)).isoformat()}
        for uid in todo:
            if clock() >= deadline or room <= 0:
                more = True
                break
            size = sizes.get(uid)
            if size is not None and size > MAX_MAIL_BYTES:
                status["too_large"] += 1
                new_state["last_uid"] = uid
                continue
            current_uid = uid
            raw = box.body(uid)
            status["read"] += 1
            if raw is None or len(raw) >= MAX_MAIL_BYTES:
                status["too_large" if raw else "skipped"] += 1
                new_state["last_uid"] = uid
                current_uid = None
                continue
            parsed = contained_parse(raw, allowed, today=today, fallback_id=f"{box.uidvalidity}:{uid}")
            del raw
            if isinstance(parsed, parse.Skipped):
                status["unverified" if parsed.reason == "unverified" else "skipped"] += 1
            elif spool.write_receipt(folder, parse.record(parsed, _iso(now()))):
                status["found"] += 1
                room -= 1
            new_state["last_uid"] = uid
            current_uid = None
        if not more:
            new_state["since"] = today.isoformat()
    except TimeLimit:
        more = True
        if new_state is not None and current_uid is not None:
            # Stopped by the hard time limit inside one mail. The second time on the same mail it is skipped,
            # so one mail can never stall the receipts for good, and the self-check hears of it (`stuck`).
            if _int(state.get("stuck_uid")) == current_uid:
                new_state["last_uid"] = current_uid
                status["skipped"] += 1
                result = "stuck"
            else:
                new_state["stuck_uid"] = current_uid
    except MailError as exc:
        result = exc.code if exc.code in CODES else "internal"
    except sender_list.SendersError:
        result = "senders"
    except spool.SpoolError:
        result = "spool_unsafe"
    except Exception:  # noqa: BLE001 - only the code leaves this process, never a mail's text
        result = "internal"
    finally:
        if box is not None:
            box.close()
    if result == "ok" and more:
        result = "partial"
    if result in ("ok", "partial"):
        status["last_success"] = _iso(started)
    status.update(result=result, more=more, finished=_iso(now()))
    try:
        if new_state is not None:
            spool.write_json(folder, spool.STATE_NAME, new_state)
        spool.write_json(folder, spool.STATUS_NAME, status)
    except (OSError, spool.SpoolError):
        status["result"] = "spool_unsafe"
    return status


def contained_parse(raw: bytes, allowed: tuple, *, today: date, fallback_id: str):
    """parse.parse_message for one mail, contained: a mail that is nested too deeply, or that makes the parser fail
    in any way (RecursionError, UnicodeError, ValueError …), is skipped like any other unusable mail, so it can
    never end the run before `last_uid` passes it. Only the kind of failure is counted, never the mail's text."""
    try:
        return parse.parse_message(raw, allowed, today=today, fallback_id=fallback_id)
    except TimeLimit:
        raise
    except Exception:  # noqa: BLE001 - RecursionError, UnicodeError, ValueError, …: this mail only
        return parse.Skipped("not_receipt")


def check_login(address: str, password: str, *, factory: Callable = imaplib.IMAP4_SSL, context=None) -> str:
    """`kassensturz yahoo einrichten`: log in and open INBOX read-only, nothing else. Returns a code."""
    box = ReadOnlyMailbox(factory, context=context)
    try:
        box.open(address, password)
        return "ok"
    except MailError as exc:
        return exc.code if exc.code in CODES else "internal"
    except Exception:  # noqa: BLE001
        return "internal"
    finally:
        box.close()
