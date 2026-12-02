"""One lock for every evaluation run (security of the data, not of the network): `refresh()` and the Hinweise
update never run twice at the same time — not from two requests, not from a request and a bank sync."""

from __future__ import annotations

import threading

PIPELINE_LOCK = threading.RLock()

__all__ = ["PIPELINE_LOCK"]
