"""Command line: start the app, set up the Mac, the bank access and the backups, maintenance.

Every command and every help text is German. `python -m kassensturz --help` lists them all.
"""

from __future__ import annotations

import gc
import logging
import os
import socket
import stat
import sys
import webbrowser
from pathlib import Path
from typing import Optional

from .cli_parser import GermanParser
from .config import ConfigError, dev_refusal, load_config

log = logging.getLogger("kassensturz")

__all__ = ["GermanParser", "build_parser", "entry", "main"]


# -- German command line ----------------------------------------------------------------------------


def build_parser() -> GermanParser:
    parser = GermanParser(prog="kassensturz", description="Kassensturz – dein privates Haushaltsbuch, nur lesend.")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="App starten (Standard, wenn du keinen Befehl angibst)")
    serve.add_argument("--host", help="Adresse (nur die Testversion darf eine Netzwerk-Adresse nutzen)")
    serve.add_argument("--port", type=int, help="Anschluss (Port)")
    serve.add_argument("--open", action="store_true", help="Browser öffnen (nur in der Entwicklung)")
    check = sub.add_parser("check", help="Selbstprüfung des Macs: zeigt, was in Ordnung ist und was du tun musst")
    check.add_argument("--alle", action="store_true", help="Jede Prüfung einzeln zeigen, auch die in Ordnung")
    export = sub.add_parser("export", help="Alle Umsätze als CSV-Datei speichern (nur hier am Mac; unverschlüsselt)")
    export.add_argument("datei", nargs="?", help="Zieldatei, z. B. ~/Downloads/kassensturz.csv")
    export.add_argument("--jahr", type=int, help="Nur ein Jahr, z. B. --jahr 2026")
    sub.add_parser("sicherung", help="Jetzt eine verschlüsselte Sicherung schreiben")
    restore = sub.add_parser("wiederherstellen", help="Eine verschlüsselte Sicherung zurückspielen (ersetzt die jetzigen Daten)")
    restore.add_argument("datei", help="Die Sicherungsdatei (.kbak)")
    bank = sub.add_parser("bank", help="Bankzugang (Enable Banking, nur lesen) am Mac einrichten")
    bank.add_argument("--weitere", action="store_true", help="Weitere DKB-Verbindung mit demselben Schlüssel")
    bank.add_argument("--neuer-schluessel", dest="neuer_schluessel", action="store_true",
                      help="Neues Schlüsselpaar erzeugen (nach einer Wiederherstellung oder zum Wechseln)")
    umstieg = sub.add_parser("umstieg", help="Umstiegs-Liste zeigen; „erledigt“ hakt Punkte ab")
    umstieg.add_argument("aktion", nargs="?", choices=["erledigt"], help="Punkte der Liste abhaken")
    sub.add_parser("demo", help="Beispieldaten laden (nur ohne echte Konten)")
    sub.add_parser("reset-password", help="Passwort zurücksetzen (der gespeicherte Bankzugang wird gelöscht)")
    sub.add_parser("refresh", help="Alles neu auswerten")
    from . import cli_auth, cli_yahoo

    cli_auth.register(sub)
    cli_yahoo.register(sub)
    try:
        from . import cli_setup
    except ImportError:  # the setup lane's commands are optional in a stripped copy
        cli_setup = None
    if cli_setup is not None:
        cli_setup.register(sub)
    return parser


def entry(argv: list[str] | None = None) -> int:
    """The program's real entry: `python -m kassensturz` (the LaunchAgent) and the `kassensturz` command
    (the wrapper of `kassensturz setup`). Terminal commands log through the same redacting handlers as the
    server (security-model §3.14); `serve` installs its own. ``main()`` itself changes no global logging
    state, so tests can call it."""
    argv = sys.argv[1:] if argv is None else list(argv)
    args = build_parser().parse_args(argv)  # --help and errors end here, before anything is set up
    if (args.command or "serve") != "serve":
        terminal_logging()
    return main(argv)


def terminal_logging() -> None:
    """Redacting handlers for a Terminal command: the owner's Terminal and `logs/terminal.log` in the data
    folder (only when it exists; never in a development copy that points at the real data folder)."""
    from . import logsetup

    data_dir = None
    try:
        config = load_config()
        if dev_refusal(config) is None:
            data_dir = config.data_dir
    except ConfigError:
        data_dir = None
    try:
        logsetup.setup_terminal(data_dir)
    except OSError:
        logsetup.setup_terminal(None)  # no log file, but the Terminal output is still redacted


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        from . import cli_setup

        code = cli_setup.dispatch(args)
    except ImportError:
        code = None
    if code is not None:
        return code
    try:
        config = load_config()
    except ConfigError as exc:
        print(str(exc))
        return 2
    refusal = dev_refusal(config)
    if refusal:
        print(refusal)
        return 2
    command = args.command or "serve"

    if command == "serve":
        return serve(config, host=getattr(args, "host", None), port=getattr(args, "port", None),
                     open_browser=bool(getattr(args, "open", False)))

    os.umask(0o077)
    from . import cli_auth

    if command in ("passwort", "auto-entsperren", "notfall", "entsperren", "reset-password"):
        return cli_auth.run(command, args, config)
    if command == "yahoo":
        # The Yahoo receipts fetcher (build-plan §4): set up only here; it runs as its own process.
        from . import cli_yahoo

        return cli_yahoo.run(args, config)
    if command == "bank":
        from .cli_bank import run

        return run(config, weitere=args.weitere, neuer_schluessel=args.neuer_schluessel)
    if command == "check":
        from . import selfcheck

        return selfcheck.terminal(config, alle=bool(getattr(args, "alle", False)))
    if command == "export":
        from . import export

        return export.command(config, args.datei, args.jahr)
    if command == "sicherung":
        import getpass

        from . import backup

        return backup.command_backup(config, ask=getpass.getpass)
    if command == "wiederherstellen":
        from . import backup

        return backup.command_restore(config, args.datei)

    from . import security_migration
    from .db import Database
    from .engine.taxonomy import seed_categories

    db = Database(config.db_path)
    mac_mode = getattr(config, "mode", None) == "mac"
    db.no_sample_data = mac_mode  # never sample data next to real accounts on the Mac (api-contract §3.13)
    if command == "umstieg":
        if db.security_migration_pending:
            print("Die Umstellung auf die Nur-Lesen-Version hat noch nicht stattgefunden. Am Mac: kassensturz setup")
            return 2
        if args.aktion == "erledigt":
            return security_migration.walk_todos(db)
        items = security_migration.open_todos(db)
        if not items:
            print("Alle Punkte der Umstiegs-Liste sind erledigt.")
            return 0
        for number, item in enumerate(items, 1):
            print(f"  {number}. {'[dringend] ' if item.get('urgent') else ''}{item['text']}")
        print("Abhaken: kassensturz umstieg erledigt")
        return 1
    if security_migration.pending(db, mac_mode=mac_mode) and command != "reset-password":
        print("Bitte zuerst die Umstellung abschließen: kassensturz setup")
        return 2
    seed_categories(db)
    if command == "demo":
        if mac_mode or db.scalar("SELECT 1 FROM accounts WHERE demo=0 LIMIT 1"):
            print("Beispieldaten gibt es nur in einer Testversion ohne echte Konten.")
            return 2
        from .demo import load_demo

        print(load_demo(db))
    elif command == "refresh":
        from .engine.pipeline import refresh

        print(refresh(db, full=True))
    return 0


# -- serve -------------------------------------------------------------------------------------------


class StartError(Exception):
    """The server must not start (exit 2). The message is German."""


def bind_listener(config) -> socket.socket:
    """Mac mode: our own listening socket, before any request can arrive (security-model §3.5).

    - ``socket``: ``<data>/run/ks.sock`` in a 0700 folder, the socket 0600. A stale socket file is
      replaced; a socket somebody answers on means another server runs → refuse.
    - ``tcp``: exactly ``127.0.0.1:<port>``. A taken port, or another process listening on it, → refuse.
    """
    from . import macos, tailnet

    if config.transport == "socket":
        path = Path(tailnet.socket_bind_path(config.socket_file))
        if len(os.fsencode(path)) >= 104:  # sun_path holds 104 bytes on macOS (108 on Linux)
            raise StartError(f"Der Pfad der Datei-Verbindung ist zu lang ({path}). Kassensturz startet nicht. "
                             "Am Mac: kassensturz setup --tcp")
        folder = path.parent
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = os.lstat(folder)
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or \
                (hasattr(os, "getuid") and info.st_uid != os.getuid()):
            raise StartError(f"Der Ordner {folder} ist kein eigener, normaler Ordner. Kassensturz startet nicht.")
        os.chmod(folder, 0o700)
        if os.path.lexists(path):
            if not stat.S_ISSOCK(os.lstat(path).st_mode):
                raise StartError(f"An der Stelle {path} liegt etwas anderes als die Datei-Verbindung von Kassensturz.")
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            probe.settimeout(1.0)
            try:
                probe.connect(str(path))
                raise StartError("Kassensturz läuft schon (die Datei-Verbindung antwortet). Kein zweiter Start.")
            except OSError:
                os.unlink(path)  # nobody answers: left over from the last run
            finally:
                probe.close()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o177)
        try:
            sock.bind(str(path))
        finally:
            os.umask(old)
        os.chmod(path, 0o600)
        sock.listen(128)
        return sock
    port = int(config.port)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # a restart right after a stop
    try:
        sock.bind(("127.0.0.1", port))
    except OSError:
        sock.close()
        raise StartError(f"Der Anschluss {port} ist belegt. Läuft noch ein altes Kassensturz oder ein anderes Programm "
                         "darauf? Kassensturz startet nicht.") from None
    sock.listen(128)
    if sys.platform == "darwin":
        listeners = macos.Tools(tailscale=config.tailscale).listeners(port)
        if listeners and any(item.pid != os.getpid() for item in listeners):
            sock.close()
            raise StartError(f"Ein anderes Programm hört ebenfalls auf dem Anschluss {port}. Kassensturz startet nicht.")
    return sock


def notify_start_failure(config) -> None:
    """SHOULD (security-model §3.5): a content-free push „Kassensturz konnte nicht starten“, if the vault key
    is in the keychain. At most once an hour."""
    import time

    try:
        from . import keychain as keychain_module, push
        from .db import Database
        from .security import Security

        db = Database(config.db_path)
        try:
            last = db.get_setting("start_failure_push_at")
            if isinstance(last, (int, float)) and time.time() - last < 3600:
                return
            security = Security(db, keychain=keychain_module.default(config))
            if security.try_auto_unlock(force=True) and push.send(db, "start_failure", push.SECURITY_PAGE, vault=security):
                db.set_setting("start_failure_push_at", time.time())
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - the start failed already; the log says why
        log.exception("Mitteilung „Kassensturz konnte nicht starten“ nicht gesendet")


# While a worker thread evaluates (an import, a refresh), a waiting thread — the event loop answering another request —
# gets the interpreter after at most 1 ms instead of Python's 5 ms. A request needs several such turns, so a parallel
# GET /api/auth/state then waits well under 50 ms instead of about 100 ms. Without contention it changes nothing.
SWITCH_INTERVAL = 0.001


def responsive_threads() -> None:
    """Before the server starts: short interpreter turns, and the objects of the start (modules, the app) moved out of
    the garbage collector's way, so a full collection during an import stops every thread for a few milliseconds
    instead of about 40."""
    sys.setswitchinterval(SWITCH_INTERVAL)
    gc.collect()
    gc.freeze()


def serve(config, *, host: Optional[str] = None, port: Optional[int] = None, open_browser: bool = False) -> int:
    import uvicorn

    from . import logsetup
    from .config import host_refusal, prepare_hosted, test_instance_refusal
    from .security import AuthError

    os.umask(0o077)  # new files (database, backups, socket) are readable only by you
    if port is not None:
        config.port = int(port)
    host = host or config.host
    refusal = host_refusal(config, host)
    if refusal:
        print(refusal)
        return 2
    config.host = host
    # Redaction on every handler before anything logs (security-model §3.14).
    logsetup.setup(config.data_dir)
    if config.mode == "test-instance":
        from .db import Database

        config.data_dir.mkdir(parents=True, exist_ok=True)
        db = Database(config.db_path)
        try:
            refusal = test_instance_refusal(config, db)
        finally:
            db.close()
        if refusal:
            print(refusal)
            log.error("Die Testversion startet nicht: %s", refusal)
            return 2
    for line in prepare_password(config):
        print(line)
    try:
        lines = prepare_hosted(config)
    except AuthError as exc:
        print(f"KASSENSTURZ_INITIAL_PASSWORD: {exc}")
        return 2
    for line in lines:
        print(line)
    from .api.app import create_app

    if config.mode == "mac":
        try:
            sock = bind_listener(config)
        except (StartError, OSError) as exc:
            text = str(exc) if isinstance(exc, StartError) else "Kassensturz konnte seine Verbindung nicht öffnen."
            print(text)
            log.error("Start verweigert: %s", text)
            notify_start_failure(config)
            return 2
        where = "über die Datei-Verbindung" if config.transport == "socket" else f"auf 127.0.0.1:{config.port}"
        print(f"Kassensturz läuft {where}; erreichbar über Tailscale auf deinen freigegebenen Geräten.")
        # proxy_headers=False: netgate.py reads the headers of `tailscale serve` itself (§3.5).
        server = uvicorn.Server(uvicorn.Config(create_app(config), log_level="warning", proxy_headers=False,
                                               log_config=None, access_log=False))
        responsive_threads()
        try:
            server.run(sockets=[sock])
        finally:
            sock.close()
            if config.transport == "socket":
                from . import tailnet

                path = tailnet.socket_bind_path(config.socket_file)
                try:
                    if stat.S_ISSOCK(os.lstat(path).st_mode):
                        os.unlink(path)  # a clean stop leaves nothing behind
                except OSError:
                    pass
        return 0
    url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{config.port}"
    print(f"Kassensturz läuft: {url}   (Beenden mit Strg+C)")
    if open_browser and config.mode == "dev":
        webbrowser.open(url)
    # A test copy sits behind its hosting service's proxy (HTTPS ends there); a dev copy trusts no header.
    behind_proxy = config.mode == "test-instance"
    responsive_threads()
    # log_config=None: uvicorn's loggers propagate into the redacting handlers; no access log.
    uvicorn.run(create_app(config), host=host, port=config.port, log_level="warning", proxy_headers=behind_proxy,
                forwarded_allow_ips=config.trusted_proxies if behind_proxy else None, log_config=None, access_log=False)
    return 0


def prepare_password(config) -> list[str]:
    """The first password from the environment, before the server starts.

    - Mac mode: never. The password is set only in the Terminal (security-model §3.6), so
      KASSENSTURZ_INITIAL_PASSWORD is ignored there.
    - A test copy on the internet never waits for "whoever comes first" (build-plan §1.4):
      KASSENSTURZ_INITIAL_PASSWORD, else the public demo password shown on its login page.
    - A development copy takes KASSENSTURZ_INITIAL_PASSWORD as it is (demo servers, screenshots).
    The policy is for the real installation; these copies hold no real data."""
    import os

    if getattr(config, "mode", None) == "mac":
        if os.environ.pop("KASSENSTURZ_INITIAL_PASSWORD", None):
            return ["KASSENSTURZ_INITIAL_PASSWORD wird auf dem Mac nicht beachtet. Passwort: kassensturz passwort"]
        return []
    if not config.test_instance and not os.environ.get("KASSENSTURZ_INITIAL_PASSWORD"):
        return []
    from .db import Database
    from .security import Security, test_instance_password

    config.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(config.db_path)
    try:
        security = Security(db)
        if security.is_set_up():
            return []
        password, demo = test_instance_password()
        security.set_password(password, policy=False, demo=demo and config.test_instance)
        return ["Demo-Passwort gesetzt (steht auf der Anmeldeseite)" if demo and config.test_instance
                else "Passwort aus KASSENSTURZ_INITIAL_PASSWORD gesetzt"]
    finally:
        db.close()


def reset_credentials(db, data_dir, security=None) -> None:
    """Forget the password and everything only it could open: the vault (bank keys and consents, the push
    key), every session and push device, the keychain item."""
    from pathlib import Path

    from .security import Security

    (security or Security(db)).reset()
    keyfile = Path(data_dir) / ".vaultkey"
    if keyfile.is_file() or keyfile.is_symlink():
        keyfile.unlink()
    try:
        db.vacuum()
    except Exception:  # noqa: BLE001 - a busy database: secure_delete has zeroed the pages already
        pass


if __name__ == "__main__":
    sys.exit(entry())
