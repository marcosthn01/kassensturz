"""Command line: start the app, set up the bank access, follow the switch to read-only, maintenance."""

from __future__ import annotations

import argparse
import sys
import webbrowser

from .config import load_config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kassensturz", description="Privates Haushaltsbuch")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="App starten (Standard)")
    serve.add_argument("--host", help="Adresse, z. B. 0.0.0.0 für Zugriff vom Handy im WLAN")
    serve.add_argument("--port", type=int)
    serve.add_argument("--open", action="store_true", help="Browser öffnen")
    serve.add_argument("--cert", help="TLS-Zertifikat (PEM) für https")
    serve.add_argument("--key", help="Privater Schlüssel (PEM) zum Zertifikat")
    bank = sub.add_parser("bank", help="Bankzugang (Enable Banking, nur lesen) am Mac einrichten")
    bank.add_argument("--weitere", action="store_true", help="Weitere DKB-Verbindung mit demselben Schlüssel")
    bank.add_argument("--neuer-schluessel", dest="neuer_schluessel", action="store_true",
                      help="Neues Schlüsselpaar erzeugen (nach einer Wiederherstellung oder zum Wechseln)")
    umstieg = sub.add_parser("umstieg", help="Umstiegs-Liste zeigen; „erledigt“ hakt Punkte ab")
    umstieg.add_argument("aktion", nargs="?", choices=["erledigt"], help="Punkte der Liste abhaken")
    sub.add_parser("demo", help="Beispieldaten laden")
    sub.add_parser("reset-password", help="Passwort zurücksetzen (der gespeicherte Bankzugang wird gelöscht)")
    sub.add_parser("refresh", help="Alles neu auswerten")
    args = parser.parse_args(argv)
    config = load_config()
    command = args.command or "serve"

    if command == "serve":
        import os

        import uvicorn

        os.umask(0o077)  # new files (database, backups) are readable only by you

        from .api.app import create_app

        from .config import prepare_hosted

        for line in prepare_hosted(config):
            print(line)
        host = getattr(args, "host", None) or config.host
        port = getattr(args, "port", None) or config.port
        config.host, config.port = host, port
        tls = bool(getattr(args, "cert", None) and getattr(args, "key", None))
        url = f"{'https' if tls else 'http'}://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}"
        print(f"Kassensturz läuft: {url}   (Beenden mit Strg+C)")
        if getattr(args, "open", False):
            webbrowser.open(url)
        behind_proxy = config.trusted_proxies != "127.0.0.1"  # HTTPS ends at the hosting service's proxy
        if host not in ("127.0.0.1", "localhost") and not tls and not behind_proxy:
            print("Hinweis: Im WLAN läuft die Verbindung unverschlüsselt. Nur im eigenen Heimnetz nutzen, unterwegs Tailscale.")
        options = {"ssl_certfile": args.cert, "ssl_keyfile": args.key} if tls else {}
        uvicorn.run(create_app(config), host=host, port=port, log_level="warning", proxy_headers=True,
                    forwarded_allow_ips=config.trusted_proxies, **options)
        return 0

    import os

    os.umask(0o077)
    if command == "bank":
        from .cli_bank import run

        return run(config, weitere=args.weitere, neuer_schluessel=args.neuer_schluessel)

    from . import security_migration
    from .db import Database
    from .engine.taxonomy import seed_categories

    db = Database(config.db_path)
    mac_mode = getattr(config, "mode", None) == "mac"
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
        from .demo import load_demo

        print(load_demo(db))
    elif command == "refresh":
        from .engine.pipeline import refresh

        print(refresh(db, full=True))
    elif command == "reset-password":
        answer = input("Passwort zurücksetzen? Der gespeicherte Bankzugang wird gelöscht. (ja/nein) ")
        if answer.strip().lower() != "ja":
            return 1
        reset_credentials(db, config.data_dir)
        print("Erledigt. Danach legst du ein neues Passwort fest; den Bankzugang richtest du mit „kassensturz bank“ neu ein.")
    return 0


def reset_credentials(db, data_dir) -> None:
    """Forget the password and everything only it could open: the vault and every session."""
    from pathlib import Path

    with db.transaction():
        db.execute("DELETE FROM settings WHERE key IN ('auth', 'vault', 'sessions', 'auto_unlock')")
        if "vault_blob" in db.columns("connections"):
            db.execute("UPDATE connections SET vault_blob=NULL, consent_until=NULL, status='new' WHERE type<>'demo'")
        if "secrets" in db.columns("connections"):
            db.execute("UPDATE connections SET secrets=NULL, state=NULL, status='new'")
    keyfile = Path(data_dir) / ".vaultkey"
    if keyfile.is_file() or keyfile.is_symlink():
        keyfile.unlink()
    try:
        db.vacuum()
    except Exception:  # noqa: BLE001 - a busy database: secure_delete has zeroed the pages already
        pass


if __name__ == "__main__":
    sys.exit(main())
