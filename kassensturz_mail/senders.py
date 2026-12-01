"""The allowlist of receipt senders (kassensturz_mail/senders.txt).

The fetcher searches only for mails from these domains (IMAP ``FROM``) and, because ``FROM`` matches
any part of the header, checks the parsed sender address again: its domain must be one of the listed
domains or a sub-domain of one. A broken line stops the fetcher (``senders``), so a typo can never
widen what it reads.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

SENDERS_FILE = Path(__file__).with_name("senders.txt")
MAX_FILE = 64 * 1024
MAX_SENDERS = 100
DOMAIN = re.compile(r"(?=.{4,100}\Z)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+\Z",
                    re.ASCII)
LABEL = re.compile(r"[0-9A-Za-zÄÖÜäöüß][0-9A-Za-zÄÖÜäöüß .&'+-]{0,39}\Z")


class SendersError(Exception):
    """The list is missing, unreadable or has a broken line."""


@dataclass(frozen=True)
class Sender:
    domain: str
    label: str


def parse(text: str) -> tuple:
    found: dict = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        domain = parts[0].lower()
        label = " ".join(parts[1].split()) if len(parts) == 2 else ""
        if not DOMAIN.fullmatch(domain) or not LABEL.fullmatch(label):
            raise SendersError(f"Zeile {number} der Absenderliste ist ungültig.")
        found.setdefault(domain, Sender(domain, label))
    if not found or len(found) > MAX_SENDERS:
        raise SendersError("Die Absenderliste ist leer oder zu lang.")
    return tuple(found.values())


def load(path: Optional[Path] = None) -> tuple:
    try:
        with open(path or SENDERS_FILE, "rb") as handle:
            data = handle.read(MAX_FILE + 1)
    except OSError as exc:
        raise SendersError("Die Absenderliste fehlt.") from exc
    if len(data) > MAX_FILE:
        raise SendersError("Die Absenderliste ist zu groß.")
    try:
        return parse(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise SendersError("Die Absenderliste ist kein UTF-8-Text.") from exc


def match(domain: str, senders: tuple) -> Optional[Sender]:
    """The listed sender for a mail's domain (exact or a sub-domain), the most specific one; else None."""
    domain = (domain or "").lower().rstrip(".")
    if not DOMAIN.fullmatch(domain):
        return None
    best = None
    for sender in senders:
        if domain == sender.domain or domain.endswith("." + sender.domain):
            if best is None or len(sender.domain) > len(best.domain):
                best = sender
    return best
