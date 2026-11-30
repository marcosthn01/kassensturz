"""Command line: start the app, load sample data, reset the password."""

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
    sub.add_parser("demo", help="Beispieldaten laden")
    sub.add_parser("reset-password", help="Passwort zurücksetzen (gespeicherte Bank-Zugangsdaten werden gelöscht)")
    sub.add_parser("refresh", help="Alles neu auswerten")
    args = parser.parse_args(argv)
    config = load_config()
    command = args.command or "serve"

    if command == "serve":
        import uvicorn

        from .api.app import create_app

        host = getattr(args, "host", None) or config.host
        port = getattr(args, "port", None) or config.port
        config.host, config.port = host, port
        url = f"http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}"
        print(f"Kassensturz läuft: {url}   (Beenden mit Strg+C)")
        if getattr(args, "open", False):
            webbrowser.open(url)
        uvicorn.run(create_app(config), host=host, port=port, log_level="warning")
        return 0

    from .db import Database
    from .engine.taxonomy import seed_categories

    db = Database(config.db_path)
    seed_categories(db)
    if command == "demo":
        from .demo import load_demo

        print(load_demo(db))
    elif command == "refresh":
        from .engine.pipeline import refresh

        print(refresh(db, full=True))
    elif command == "reset-password":
        from .security import Security

        answer = input("Passwort zurücksetzen? Gespeicherte Bank-Zugangsdaten werden gelöscht. (ja/nein) ")
        if answer.strip().lower() != "ja":
            return 1
        Security(db, keyfile=config.data_dir / ".vaultkey").reset()
        print("Erledigt. Beim nächsten Öffnen legst du ein neues Passwort fest.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
