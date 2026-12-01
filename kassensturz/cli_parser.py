"""argparse in German: every heading, the help option and every error of the Terminal commands.

Used by `kassensturz` (``kassensturz/__main__.py``) and by the installer's own entry point
``python -m kassensturz.cli_setup``. ``kassensturz/update_scan.py`` keeps its own copy, because it runs as a
single file with ``python -I`` and imports nothing from the package. Standard library only.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, NoReturn

USAGE = "Aufruf: "
POSITIONALS = "Angaben"
OPTIONALS = "Optionen"
COMMANDS = "Befehle"
COMMAND_METAVAR = "<befehl>"
HELP = "Diese Hilfe zeigen"


def not_understood(prog: str) -> str:
    return f"{prog}: Das habe ich nicht verstanden (unbekannter Befehl oder falsche Angabe). Hilfe: {prog} --help\n"


class GermanFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        return super().add_usage(usage, actions, groups, prefix=USAGE if prefix is None else prefix)


class GermanParser(argparse.ArgumentParser):
    """argparse with German headings, a German -h and German errors (no English UI words).

    Sub-commands made with ``add_subparsers().add_parser(...)`` are GermanParsers as well (argparse uses the
    parent's class), so their headings and help are German too."""

    def __init__(self, *args: Any, **kwargs: Any):
        kwargs.setdefault("formatter_class", GermanFormatter)
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self._positionals.title = POSITIONALS
        self._optionals.title = OPTIONALS
        self.add_argument("-h", "--help", "--hilfe", action="help", default=argparse.SUPPRESS, help=HELP)

    def add_subparsers(self, **kwargs: Any):
        kwargs.setdefault("title", COMMANDS)
        kwargs.setdefault("metavar", COMMAND_METAVAR)
        return super().add_subparsers(**kwargs)

    def error(self, message: str) -> NoReturn:  # noqa: D401 - argparse API
        # argparse's own message is English; the German sentence replaces it.
        self.print_usage(sys.stderr)
        self.exit(2, not_understood(self.prog.split()[0] if self.prog else "kassensturz"))
