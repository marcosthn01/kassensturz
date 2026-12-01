"""The Terminal side: German argparse everywhere, redacting logs for every command, and a development copy
that never opens the Mac's real data folder (security-model §3.14, §3.20; build-plan §1.8)."""

from __future__ import annotations

import io
import logging
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from kassensturz import cli_setup, config as config_module, logsetup
from kassensturz.__main__ import build_parser
from kassensturz.config import Config, dev_refusal, is_real_data_dir

ROOT = Path(__file__).resolve().parent.parent
IBAN = "DE89370400440532013000"
ENGLISH = ("usage:", "positional arguments", "optional arguments", "options:", "show this help", "error:",
           "invalid choice", "the following arguments", "unrecognized arguments")


def _help_text(parser, args, capsys) -> str:
    with pytest.raises(SystemExit) as caught:
        parser.parse_args(args)
    assert caught.value.code in (0, 2)
    out = capsys.readouterr()
    return out.out + out.err


def _commands(parser) -> list:
    sub = next(a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction")
    return sorted(sub.choices)


# -- German argparse ---------------------------------------------------------------------------------


@pytest.mark.parametrize("make", [build_parser, cli_setup.build_parser], ids=["kassensturz", "cli_setup"])
def test_every_parser_and_command_speaks_german(make, capsys):
    parser = make()
    texts = [_help_text(parser, ["--help"], capsys), _help_text(parser, ["gibt-es-nicht"], capsys)]
    for command in _commands(parser):
        texts.append(_help_text(parser, [command, "--help"], capsys))
    for text in texts:
        for word in ENGLISH:
            assert word not in text, (word, text)
        assert "Aufruf:" in text
    joined = "\n".join(texts)
    assert "Befehle:" in joined and "Optionen:" in joined and "Diese Hilfe zeigen" in joined
    assert "Das habe ich nicht verstanden" in joined


def test_every_option_and_positional_has_german_help():
    for parser in (build_parser(), cli_setup.build_parser()):
        sub = next(a for a in parser._actions if a.__class__.__name__ == "_SubParsersAction")
        for name, command in sub.choices.items():
            for action in command._actions:
                if action.help == "==SUPPRESS==":
                    continue
                assert action.help, (name, action.dest)


@pytest.mark.parametrize("argv", [
    ["-m", "kassensturz", "--help"],
    ["-m", "kassensturz.cli_setup", "--help"],  # the installer's own entry point
    ["-m", "kassensturz.cli_setup", "setup", "--help"],
    ["-m", "kassensturz.cli_setup", "falsch"],
    ["-I", str(ROOT / "kassensturz" / "update_scan.py"), "--help"],
    ["-I", str(ROOT / "kassensturz" / "update_scan.py")],  # missing --neu
], ids=["main", "cli_setup", "cli_setup-setup", "cli_setup-error", "update_scan", "update_scan-error"])
def test_the_real_entry_points_print_german(argv, tmp_path):
    env = {**os.environ, "HOME": str(tmp_path), "KASSENSTURZ_MODE": "dev", "KASSENSTURZ_DATA": str(tmp_path / "d")}
    done = subprocess.run([sys.executable, *argv], cwd=tmp_path if argv[0] == "-I" else ROOT, capture_output=True,
                          text=True, timeout=60, env=env)
    text = done.stdout + done.stderr
    assert done.returncode in (0, 2), text
    for word in ENGLISH:
        assert word not in text, (word, text)
    assert "Aufruf:" in text
    assert not (tmp_path / "d").exists()  # --help and errors set nothing up


# -- logging of Terminal commands --------------------------------------------------------------------


@pytest.fixture
def restore_logging():
    root = logging.getLogger()
    saved = (root.handlers[:], root.level, sys.excepthook, threading.excepthook)
    access = logging.getLogger("uvicorn.access")
    access_state = (access.disabled, access.propagate)
    yield
    for handler in root.handlers[:]:
        if getattr(handler, logsetup._MARK, False):
            root.removeHandler(handler)
            handler.close()
    root.handlers[:] = saved[0]
    root.setLevel(saved[1])
    sys.excepthook, threading.excepthook = saved[2], saved[3]
    access.disabled, access.propagate = access_state
    logging.captureWarnings(False)


def test_terminal_logging_redacts_into_its_own_file_and_the_terminal(tmp_path, restore_logging):
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir(mode=0o700)
    stream = io.StringIO()
    handlers = logsetup.setup_terminal(data, stream=stream)
    logging.getLogger("kassensturz.bank").warning("Abruf für %s fehlgeschlagen", IBAN)
    for handler in handlers:
        handler.flush()
    log_file = data / "logs" / "terminal.log"
    assert stream.getvalue().strip() == "Abruf für DE…3000 fehlgeschlagen"  # plain German line in the Terminal
    text = log_file.read_text(encoding="utf-8")
    assert IBAN not in text and "DE…3000" in text and "kassensturz.bank" in text
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
    assert not (data / "logs" / "kassensturz.log").exists()  # the server's file is the server's
    assert all(any(isinstance(f, logsetup.RedactingFilter) for f in h.filters) for h in handlers)


def test_terminal_logging_never_creates_or_follows_the_data_folder(tmp_path, restore_logging):
    missing = tmp_path / "gibt-es-nicht"
    handlers = logsetup.setup_terminal(missing, stream=io.StringIO())
    assert not missing.exists() and not any(isinstance(h, logsetup.PrivateRotatingFileHandler) for h in handlers)
    real = tmp_path / "echt"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    handlers = logsetup.setup_terminal(link, stream=io.StringIO())
    assert not any(isinstance(h, logsetup.PrivateRotatingFileHandler) for h in handlers) and not (real / "logs").exists()
    data = tmp_path / "daten"
    data.mkdir()
    (data / "logs").symlink_to(real)
    handlers = logsetup.setup_terminal(data, stream=io.StringIO())
    assert not any(isinstance(h, logsetup.PrivateRotatingFileHandler) for h in handlers)


def test_main_itself_changes_no_global_logging_state(tmp_path, monkeypatch):
    """Tests call main() directly; only the real entry installs handlers and hooks."""
    from kassensturz.__main__ import main

    monkeypatch.setenv("KASSENSTURZ_MODE", "dev")
    monkeypatch.setenv("KASSENSTURZ_DATA", str(tmp_path / "d"))
    before = (sys.excepthook, threading.excepthook, logging.getLogger().handlers[:])
    assert main(["umstieg"]) == 0
    assert (sys.excepthook, threading.excepthook, logging.getLogger().handlers[:]) == before


RUN_ENTRY = r"""
import logging, sys
import kassensturz.engine.pipeline as pipeline
def noisy(db, today=None, full=False):
    logging.getLogger("kassensturz.sync").warning("Konto DE89370400440532013000 nicht lesbar")
    return {}
pipeline.refresh = noisy
from kassensturz.__main__ import entry
sys.exit(entry(["refresh"]))
"""


def test_a_terminal_command_logs_redacted(tmp_path):
    data = tmp_path / "d"
    data.mkdir(mode=0o700)
    env = {**os.environ, "HOME": str(tmp_path), "KASSENSTURZ_MODE": "dev", "KASSENSTURZ_DATA": str(data)}
    done = subprocess.run([sys.executable, "-c", RUN_ENTRY], cwd=ROOT, capture_output=True, text=True, timeout=120, env=env)
    assert done.returncode == 0, done.stderr
    assert IBAN not in done.stderr and "Konto DE…3000 nicht lesbar" in done.stderr
    text = (data / "logs" / "terminal.log").read_text(encoding="utf-8")
    assert IBAN not in text and "DE…3000" in text


RUN_SETUP_ENTRY = r"""
import logging, sys
from kassensturz import cli_setup, setup_mac
def noisy(ctx):
    logging.getLogger("kassensturz.setup").warning("Fehler bei DE89370400440532013000")
ctx = setup_mac.default_context()
ctx.platform = "darwin"
setup_mac.default_context = lambda: ctx
setup_mac.cleanup_old = noisy
sys.exit(cli_setup.entry(["alte-kopien"]))
"""


def test_the_installer_entry_logs_redacted(tmp_path):
    data = tmp_path / "Kassensturz-Daten"
    data.mkdir(mode=0o700)
    env = {**os.environ, "HOME": str(tmp_path)}
    done = subprocess.run([sys.executable, "-c", RUN_SETUP_ENTRY], cwd=ROOT, capture_output=True, text=True, timeout=120,
                          env=env)
    assert done.returncode == 0, done.stderr
    assert IBAN not in done.stderr and "Fehler bei DE…3000" in done.stderr
    assert "DE…3000" in (data / "logs" / "terminal.log").read_text(encoding="utf-8")


def test_the_entry_points_are_the_real_mains():
    assert "sys.exit(entry())" in (ROOT / "kassensturz" / "__main__.py").read_text(encoding="utf-8")
    assert "sys.exit(entry())" in (ROOT / "kassensturz" / "cli_setup.py").read_text(encoding="utf-8")
    from kassensturz import setup_mac

    assert 'getattr(m, "entry", m.main)' in setup_mac.wrapper_text(setup_mac.Paths(Path("/Users/max")))


# -- a development copy never opens the Mac's real data folder ---------------------------------------------


@pytest.fixture
def mac_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(config_module.Path, "home", classmethod(lambda cls: tmp_path))
    return tmp_path


def test_dev_mode_refuses_the_real_data_folder(mac_home):
    real = mac_home / "Kassensturz-Daten"
    assert dev_refusal(Config(data_dir=real), platform="darwin")
    assert dev_refusal(Config(data_dir=str(mac_home / "x" / ".." / "Kassensturz-Daten")), platform="darwin")
    assert dev_refusal(Config(data_dir=real), platform="linux") is None  # no Mac installation there
    assert dev_refusal(Config(data_dir=mac_home / "dev-daten"), platform="darwin") is None
    assert dev_refusal(Config(data_dir=real, mode="mac"), platform="darwin") is None
    real.mkdir()
    link = mac_home / "verknuepft"
    link.symlink_to(real)
    assert dev_refusal(Config(data_dir=link), platform="darwin")
    sneaky = mac_home / "anders"
    sneaky.mkdir()
    (sneaky / "kassensturz.sqlite").symlink_to(real / "kassensturz.sqlite")
    assert is_real_data_dir(sneaky) and dev_refusal(Config(data_dir=sneaky), platform="darwin")
    text = dev_refusal(Config(data_dir=real), platform="darwin")
    assert "KASSENSTURZ_DATA" in text and "Entwicklungsmodus" in text


@pytest.mark.parametrize("command", [["serve"], ["demo"], ["refresh"], ["export"], ["passwort"]])
def test_main_refuses_dev_mode_on_the_real_data_folder(mac_home, monkeypatch, capsys, command):
    from kassensturz.__main__ import main

    monkeypatch.setenv("KASSENSTURZ_MODE", "dev")
    monkeypatch.delenv("KASSENSTURZ_DATA", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert main(command) == 2
    assert "Entwicklungsmodus" in capsys.readouterr().out
    assert not (mac_home / "Kassensturz-Daten" / "kassensturz.sqlite").exists()
