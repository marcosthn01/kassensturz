"""Start of the fetcher process. Two commands, both German, both without a mail's text in any output:

    abholen   one run (the LaunchAgent de.kassensturz.mail calls this every 30 minutes);
              address from KASSENSTURZ_YAHOO_ADDRESS, spool folder from KASSENSTURZ_MAIL_SPOOL
    pruefen   the read-only login test of `kassensturz yahoo einrichten`: reads
              {"address": …, "password": …} as JSON from stdin (never from the command line)
              and prints {"result": <code>}

The LaunchAgent starts it inside macos/kassensturz-mail.sb as
    python -I -B -c "<start code: entry(sys.argv[2:])>" <program folder> abholen
Output is one line with the result code; a crash prints only the kind of error (``entry``).
"""

from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path
from typing import Optional

from . import fetch, spool

HARD_LIMIT = fetch.MAX_SECONDS + 15  # seconds; the run stops itself after MAX_SECONDS
MAX_STDIN = 4096


def _quiet_excepthook(kind, _value, _traceback) -> None:
    # A traceback could quote a header; only the kind of error is printed.
    print(f"Yahoo-Abholer: unerwarteter Fehler ({getattr(kind, '__name__', 'Fehler')})", file=sys.stderr)


def _alarm(_signum, _frame) -> None:
    raise fetch.TimeLimit()


def run_fetch() -> int:
    address = os.environ.get("KASSENSTURZ_YAHOO_ADDRESS", "").strip()
    folder = Path(os.environ.get("KASSENSTURZ_MAIL_SPOOL") or spool.default_spool())
    armed = hasattr(signal, "SIGALRM")
    if armed:
        previous = signal.signal(signal.SIGALRM, _alarm)
        signal.alarm(HARD_LIMIT)  # the run stops itself after MAX_SECONDS; this is the backstop
    try:
        status = fetch.run_once(folder, address)
    finally:
        if armed:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous if previous is not None else signal.SIG_DFL)
    print(f"Yahoo-Abholer: {status['result']} ({status['found']} neue Belege)")
    return 0 if status["result"] in ("ok", "partial") else 1


def run_check(stdin=None) -> int:
    stream = stdin if stdin is not None else sys.stdin
    try:
        data = json.loads(stream.read(MAX_STDIN) or "{}")
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("address"), str) or not isinstance(data.get("password"), str):
        print(json.dumps({"result": "not_configured"}))
        return 1
    code = fetch.check_login(data["address"], data["password"])
    data.clear()
    print(json.dumps({"result": code}))
    return 0 if code == "ok" else 1


def entry(argv: Optional[list] = None) -> int:
    """The process start (LaunchAgent, login test): a crash prints only the kind of error."""
    sys.excepthook = _quiet_excepthook
    return main(argv)


def main(argv: Optional[list] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else ""
    if command == "abholen" and len(args) == 1:
        return run_fetch()
    if command == "pruefen" and len(args) == 1:
        return run_check()
    print("Aufruf: python -m kassensturz_mail abholen|pruefen  (startet normalerweise der Hintergrunddienst)",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(entry())
