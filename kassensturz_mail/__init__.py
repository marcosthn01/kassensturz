"""Kassensturz' Yahoo receipts fetcher: a separate process that can only read (docs/build-plan.md §4).

The server (``kassensturz/``) never imports this package and never holds a mail credential. The fetcher
runs on its own: the LaunchAgent ``de.kassensturz.mail`` starts it every 30 minutes inside the sandbox
``macos/kassensturz-mail.sb`` (outbound only TCP 993 and DNS, writing only the spool folder). It reads
the Yahoo app password from the login keychain, opens INBOX with EXAMINE (read-only), looks only for the
senders in ``senders.txt`` since its last run, reads those mails with BODY.PEEK[] and writes one small
JSON file per receipt to ``~/Kassensturz-Daten/mail-spool/``. Raw mails are never stored. The server
imports and deletes these files (kassensturz/mail_import.py) and links them to bookings.

Modules: ``imap`` (the read-only client), ``parse`` (pure parsing), ``senders`` (the allowlist),
``spool`` (the only writer), ``secret`` (the keychain read), ``fetch`` (one run), ``__main__`` (start).
"""

__version__ = "1"
