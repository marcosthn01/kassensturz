"""Apple Pay payments sent by an iOS Shortcut ("Transaktion" automation).

The Shortcut passes the amount as text in the phone's format ("12,34 €"), so everything here
is parsed from text. The way in is ``POST /api/hooks/wallet/<token>`` through the tailnet; the link can
only write payments, never read (security-model §3.15). Only a hash of the token is stored.

The old way through a text file in iCloud Drive is off (security-model §1.2, §3.15): Kassensturz reads
a payment file only from inside its own data folder (``<data>/applepay.txt``), never from iCloud and never
from a path a client could set.
"""

from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ..db import Database
from ..engine.matching import record_wallet_event
from ..engine.text import parse_amount, squash, strip_bidi

_AMOUNT_TEXT = re.compile(r"(-?\d{1,3}(?:[.\s]\d{3})*(?:[.,]\d{1,2})|-?\d+(?:[.,]\d{1,2})?)\s*(€|EUR|\$|USD|CHF|£)?", re.I)
_MERCHANT_TEXT = re.compile(r"(?:\bbei\b|\bat\b|\ban\b|\bfür\b)\s+(.+?)(?:\s+(?:mit|with|bezahlt|paid|um)\b|[.,]|$)", re.I)


def _pick(data: dict, *keys: str) -> Any:
    lowered = {str(k).strip().lower(): v for k, v in data.items()}
    for key in keys:
        if lowered.get(key) not in (None, ""):
            return lowered[key]
    return None


def parse_payload(payload: Any) -> Optional[dict]:
    """Understand what the Shortcut sent. Returns merchant, amount (positive cents), card, time."""
    if isinstance(payload, (bytes, bytearray)):
        payload = payload.decode("utf-8", errors="replace")
    if isinstance(payload, str):
        text = payload.strip()
        try:
            payload = json.loads(text)
        except ValueError:
            parts = [p.strip() for p in text.split("|")]
            if len(parts) >= 3:
                payload = {"date": parts[0], "merchant": parts[1], "amount": parts[2], "card": parts[3] if len(parts) > 3 else ""}
            else:
                payload = {"text": text}
    if not isinstance(payload, dict):
        return None
    amount_raw = _pick(payload, "amount", "betrag", "summe", "value")
    merchant = _pick(payload, "merchant", "händler", "haendler", "shop", "name")
    card = _pick(payload, "card", "karte", "card or pass", "karte oder ausweis", "pass") or ""
    when_raw = _pick(payload, "date", "datum", "time", "zeit", "timestamp")
    text = " ".join(str(_pick(payload, k) or "") for k in ("title", "subtitle", "body", "text", "message")).strip()
    cents = parse_amount(str(amount_raw)) if amount_raw not in (None, "") else None
    if cents is None and text:
        match = _AMOUNT_TEXT.search(text)
        cents = parse_amount(match.group(0)) if match else None
    if not merchant and text:
        match = _MERCHANT_TEXT.search(text)
        merchant = match.group(1) if match else text[:60]
    if not cents:
        return None
    when = datetime.now()
    if when_raw:
        try:
            when = datetime.fromisoformat(str(when_raw).strip().replace("Z", "+00:00"))
            if when.tzinfo:
                when = when.astimezone().replace(tzinfo=None)
        except ValueError:
            from ..engine.text import parse_date

            day = parse_date(str(when_raw))
            if day:
                when = datetime.fromisoformat(day + "T12:00:00")
    # Third-party text without direction marks (QA-11).
    return {"merchant": squash(strip_bidi(str(merchant or "Apple Pay")))[:80] or "Apple Pay", "amount_cents": abs(cents),
            "card": squash(strip_bidi(str(card)))[:60], "when": when}


def ingest(db: Database, payload: Any) -> Optional[dict]:
    parsed = parse_payload(payload)
    if parsed is None:
        return None
    raw = payload if isinstance(payload, dict) else {"text": str(payload)[:500]}
    return record_wallet_event(db, merchant=parsed["merchant"], amount_cents=parsed["amount_cents"], card=parsed["card"],
                               when=parsed["when"], raw=raw)


MAX_FILE_SIZE = 2 * 1024 * 1024
FILE_NAME = "applepay.txt"


def wallet_file(data_dir: Optional[Path]) -> Optional[Path]:
    """The only payment file Kassensturz reads: ``<data>/applepay.txt`` (no setting, no iCloud)."""
    return Path(data_dir) / FILE_NAME if data_dir is not None else None


def import_file(db: Database, data_dir: Optional[Path] = None) -> int:
    """Read new lines of ``<data>/applepay.txt``. A link, a folder or anything outside the data folder is
    ignored. Returns the number of payments recorded."""
    path = wallet_file(data_dir)
    if path is None:
        return 0
    try:
        info = os.lstat(path)
    except OSError:
        return 0
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_SIZE:
        return 0
    try:
        if not path.resolve().is_relative_to(Path(data_dir).resolve()):
            return 0
    except OSError:
        return 0
    state = db.get_setting("wallet_file_state", {}) or {}
    size = info.st_size
    offset = int(state.get("offset", 0)) if state.get("path") == str(path) else 0
    if size < offset:
        offset = 0  # the file was emptied or replaced
    if size == offset:
        return 0
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return 0
    with os.fdopen(fd, "rb") as handle:
        handle.seek(offset)
        chunk = handle.read(MAX_FILE_SIZE)
    complete, _, rest = chunk.rpartition(b"\n")
    if not complete and not chunk.endswith(b"\n"):
        return 0
    count = 0
    for line in complete.decode("utf-8", errors="replace").splitlines():
        if line.strip() and ingest(db, line.strip()):
            count += 1
    db.set_setting("wallet_file_state", {"path": str(path), "offset": offset + len(complete) + 1})
    return count
