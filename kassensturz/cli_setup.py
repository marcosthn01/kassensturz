"""Terminal commands of the Mac installation (setup lane).

    kassensturz setup [--tcp]                  einrichten oder erneut einrichten (security model §4.5)
    kassensturz geraete                        freigegebene Geräte zeigen und abgleichen (§3.5)
    kassensturz geraete hinzufuegen            ein weiteres eigenes Gerät freigeben
    kassensturz geraete entfernen <name>       ein Gerät sperren (geht auch ohne Tailscale)
    kassensturz update [--version vX.Y.Z]      neue Version holen, prüfen, nach „ja“ installieren
    kassensturz update --zurueck               zur aufbewahrten vorherigen Version
    kassensturz update-pruefen <ordner>        nur die Update-Prüfung auf einen Ordner anwenden
    kassensturz alte-kopien                    alte Kassensturz-Kopien suchen
    kassensturz deinstallieren                 Kassensturz vom Mac entfernen (Daten bleiben)

``register(subparsers)`` adds these to the parser of ``kassensturz/__main__.py`` (wired by the backend
lane); ``dispatch(args)`` runs one and returns its exit code, or None if the command is not ours.
The installer scripts call ``python -E -s -m kassensturz.cli_setup <command>`` directly, so they do
not depend on that wiring.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional

from . import setup_mac
from .cli_parser import GermanParser

ATTR = "_kassensturz_setup_command"


def register(subparsers: Any) -> list:
    """Add the setup lane's commands. Names that already exist are left alone. Returns the added names."""
    existing = set(getattr(subparsers, "choices", None) or {})
    added: list = []

    def add(name: str, **kwargs: Any) -> Optional[argparse.ArgumentParser]:
        if name in existing:
            return None
        parser = subparsers.add_parser(name, **kwargs)
        parser.set_defaults(**{ATTR: name})
        added.append(name)
        return parser

    setup = add("setup", help="Kassensturz am Mac einrichten (auch erneut, wenn sich etwas geändert hat)")
    if setup is not None:
        setup.add_argument("--tcp", action="store_true",
                           help=f"Statt der Datei-Verbindung den Anschluss {setup_mac.PORT} nur auf diesem Mac nutzen")
        setup.add_argument("--quelle", choices=["git", "archiv"], help=argparse.SUPPRESS)
        setup.add_argument("--version", dest="quelle_version", help=argparse.SUPPRESS)
        setup.add_argument("--commit", dest="quelle_commit", help=argparse.SUPPRESS)
        setup.add_argument("--archiv-sha256", dest="quelle_sha256", help=argparse.SUPPRESS)
    devices = add("geraete", help="Geräte, die Kassensturz öffnen dürfen: zeigen, hinzufügen, entfernen")
    if devices is not None:
        devices.add_argument("aktion", nargs="?", choices=["hinzufuegen", "entfernen"],
                             help="„hinzufuegen“ oder „entfernen“; ohne Angabe: die Liste zeigen")
        devices.add_argument("name", nargs="?", help="Name des Geräts (bei „entfernen“)")
    update = add("update", help="Neue Version holen, prüfen und nach deinem „ja“ installieren")
    if update is not None:
        update.add_argument("--zurueck", action="store_true", help="Zur aufbewahrten vorherigen Version zurück")
        update.add_argument("--version", dest="ziel_version", help="Eine bestimmte Version, z. B. v1.4.0")
    check = add("update-pruefen", help="Nur prüfen: eine neue Version in einem Ordner, ohne sie auszuführen")
    if check is not None:
        check.add_argument("neu", help="Ordner der neuen Version")
        check.add_argument("--installiert", help="Ordner der installierten Version (Standard: ~/Kassensturz-Programm)")
        check.add_argument("--json", action="store_true", help="Ergebnis als JSON")
    add("alte-kopien", help="Alte Kassensturz-Kopien suchen und in den Papierkorb legen")
    add("deinstallieren", help="Kassensturz von diesem Mac entfernen (deine Daten bleiben, außer du tippst „löschen“)")
    return added


def _source(args: argparse.Namespace) -> Optional[dict]:
    source = getattr(args, "quelle", None)
    if not source:
        return None
    tag = getattr(args, "quelle_version", None)
    commit = getattr(args, "quelle_commit", None)
    sha = getattr(args, "quelle_sha256", None)
    if tag and not setup_mac.update_scan.parse_version(tag):
        raise SystemExit("Ungültige Version.")
    if commit and not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SystemExit("Ungültige Commit-Kennung.")
    if sha and not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise SystemExit("Ungültige Prüfsumme.")
    return {"source": source, "tag": tag, "commit": commit, "sha256": sha}


def dispatch(args: argparse.Namespace, ctx: Optional[setup_mac.Context] = None) -> Optional[int]:
    """Run the command if it is one of ours; otherwise return None."""
    name = getattr(args, ATTR, None)
    if name is None:
        return None
    os.umask(0o077)
    if name == "update-pruefen":
        installed = getattr(args, "installiert", None)
        ui = ctx.ui if ctx is not None else setup_mac.TerminalUI()
        paths = ctx.paths if ctx is not None else setup_mac.Paths(Path.home())
        default = paths.program
        base = Path(installed) if installed else (default if default.is_dir() else None)
        code = setup_mac.scan_command(ui, Path(args.neu), base, as_json=bool(getattr(args, "json", False)))
        if paths.state_file.is_file():  # an installed Mac: looking at a new version counts for the 60-day tip
            state = setup_mac.load_state(paths)
            setup_mac.note_update_check(state)
            try:
                setup_mac.save_state(paths, state)
            except OSError:
                pass
        return code
    ctx = ctx or setup_mac.default_context()
    try:
        if name == "setup":
            return setup_mac.run_setup(ctx, force_tcp=bool(args.tcp), source=_source(args))
        if name == "geraete":
            if args.aktion == "entfernen" and not args.name:
                ctx.ui.say("Welches Gerät? Beispiel: kassensturz geraete entfernen iphone-15")
                return 2
            return setup_mac.devices_command(ctx, args.aktion, args.name)
        if name == "update":
            if args.zurueck:
                return setup_mac.run_rollback(ctx)
            return setup_mac.run_update(ctx, version=args.ziel_version)
        if name == "alte-kopien":
            if ctx.platform != "darwin":
                ctx.ui.say("Das geht nur am Mac.")
                return 2
            setup_mac.cleanup_old(ctx)
            return 0
        if name == "deinstallieren":
            return setup_mac.run_uninstall(ctx)
    except KeyboardInterrupt:
        ctx.ui.say("\nAbgebrochen.")
        return 130
    except setup_mac.SetupError as exc:
        ctx.ui.say(str(exc))
        return 2
    return None


def build_parser() -> GermanParser:
    parser = GermanParser(prog="kassensturz", description="Kassensturz am Mac einrichten")
    register(parser.add_subparsers(dest="command"))
    return parser


def main(argv: Optional[list] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, ATTR, None) is None:
        parser.print_help()
        return 2
    result = dispatch(args)
    return 2 if result is None else result


def entry(argv: Optional[list] = None) -> int:
    """The installer's entry (`python -m kassensturz.cli_setup setup`): like `kassensturz.__main__.entry`, the
    commands log through the redacting handlers (security-model §3.14). ``main()`` changes no global state."""
    argv = sys.argv[1:] if argv is None else list(argv)
    build_parser().parse_args(argv)  # --help and errors end here
    from . import logsetup

    try:
        logsetup.setup_terminal(setup_mac.Paths(Path.home()).data)
    except OSError:
        logsetup.setup_terminal(None)
    return main(argv)


if __name__ == "__main__":
    sys.exit(entry())
