"""Vault, keychain and key rotation (security-model §3.9, §3.10)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from cryptography.fernet import Fernet, InvalidToken
from fastapi.testclient import TestClient

from kassensturz import cli_auth, keychain, macos, push, security
from kassensturz.config import Config
from kassensturz.db import Database
from kassensturz.security import Security

from .auth_helpers import PASSWORD, fast_scrypt, owner, subscribe

NEW_PASSWORD = "ein-ganz-neues-passwort"


class FakeKeychain:
    """The login keychain of a Mac, in memory."""

    def __init__(self, available: bool = True):
        self.key = None
        self._available = available

    def available(self):
        return self._available

    def store(self, key):
        self.key = bytes(key)
        return True

    def read(self):
        return self.key

    def present(self):
        return self.key is not None

    def delete(self):
        had = self.key is not None
        self.key = None
        return "deleted" if had else "absent"


class RecordingSecurityTool(macos.Runner):
    """`/usr/bin/security` as seen through macos.Runner: remembers what it was given."""

    def __init__(self):
        self.calls = []
        self.items = {}

    def run(self, argv, *, timeout=10, input_text=None, interactive=False, cwd=None, env=None):
        args = tuple(str(a) for a in argv)
        self.calls.append((args, input_text))
        if args[:2] == (macos.SECURITY, "-i"):
            command = input_text or ""
            key = command.split('-w "', 1)[1].split('"', 1)[0]
            account = command.split('-a "', 1)[1].split('"', 1)[0]
            self.items[account] = key
            return macos.RunResult(args, 0)
        if args[:2] == (macos.SECURITY, "find-generic-password"):
            account = args[args.index("-a") + 1]
            if account not in self.items:
                return macos.RunResult(args, 44, "", "The specified item could not be found in the keychain.")
            return macos.RunResult(args, 0, self.items[account] + "\n" if "-w" in args else "keychain: ...")
        if args[:2] == (macos.SECURITY, "delete-generic-password"):
            account = args[args.index("-a") + 1]
            if self.items.pop(account, None) is None:
                return macos.RunResult(args, 44, "", "The specified item could not be found in the keychain.")
            return macos.RunResult(args, 0)
        return macos.RunResult(args, None, error="missing")


def mac_keychain(runner=None, account="max"):
    return keychain.Keychain(runner or RecordingSecurityTool(), account=account, platform="darwin", exists=lambda _p: True)


# -- the keychain item -------------------------------------------------------------------------------


def test_the_key_goes_to_the_keychain_on_stdin_never_in_argv():
    tool = RecordingSecurityTool()
    chain = mac_keychain(tool)
    key = Fernet.generate_key()
    assert chain.store(key) is True
    assert chain.read() == key and chain.present() is True
    for argv, stdin in tool.calls:
        assert key.decode() not in " ".join(argv)
        assert all(os.path.isabs(argv[0]) for _ in [0])
    writes = [c for c in tool.calls if c[0] == (macos.SECURITY, "-i")]
    assert len(writes) == 1 and key.decode() in writes[0][1]
    assert '-s "Kassensturz Tresor"' in writes[0][1] and '-a "max"' in writes[0][1] and " -U " in writes[0][1]
    assert chain.delete() == "deleted" and chain.read() is None and chain.delete() == "absent"


def test_the_keychain_refuses_odd_values():
    tool = RecordingSecurityTool()
    assert mac_keychain(tool).store(b'abc" -w "x') is False  # not a vault key: nothing is written
    assert not mac_keychain(tool, account='max"; delete-keychain').available()
    assert not mac_keychain(tool, account="").available()
    assert tool.calls == []


def test_a_mismatching_read_back_is_a_failure():
    class Forgetful(RecordingSecurityTool):
        def run(self, argv, **kwargs):
            result = super().run(argv, **kwargs)
            self.items.clear()  # the write did not stick
            return result

    assert mac_keychain(Forgetful()).store(Fernet.generate_key()) is False


def test_without_a_mac_keychain_it_says_so_clearly(tmp_path):
    linux = keychain.Keychain(RecordingSecurityTool(), account="max", platform="linux", exists=lambda _p: True)
    assert not linux.available() and linux.read() is None and linux.store(Fernet.generate_key()) is False
    assert linux.delete() == "unavailable"
    db = Database(":memory:")
    assert keychain.status(db, linux)["state"] == "unavailable"
    assert keychain.status(db, None)["text"] == keychain.UNAVAILABLE
    assert keychain.default(Config(data_dir=tmp_path)) is None  # dev mode: the key stays in memory
    mac = Config(data_dir=tmp_path)
    mac.mode = "mac"
    assert isinstance(keychain.default(mac), keychain.Keychain)
    lines = []
    assert cli_auth.auto_entsperren(Config(data_dir=tmp_path), "an", say=lines.append, db=db) == 2
    assert lines == [keychain.UNAVAILABLE]
    db.close()


# -- rotation ----------------------------------------------------------------------------------------


def _blob_connection(db, sec, secret="geheimer-bankschluessel"):
    return db.execute("INSERT INTO connections(type, name, config, vault_blob, status, created_at) "
                      "VALUES('enablebanking', 'DKB', '{}', ?, 'ok', '2026-11-01T00:00:00Z')",
                      (sec.encrypt({"secrets": {"private_key": secret}, "state": {}}),)).lastrowid


def test_rotation_reencrypts_everything_and_the_old_key_opens_nothing(db, monkeypatch):
    sec, _session = owner(db, monkeypatch)
    connection = _blob_connection(db, sec)
    vapid = push.keys(db, sec)
    old_key = sec.current_key()
    result = sec.rotate_vault_key(PASSWORD)
    assert result["reencrypted"] == 2 and result["lost"] == 0
    new_key = sec.current_key()
    assert new_key != old_key
    blob = bytes(db.scalar("SELECT vault_blob FROM connections WHERE id=?", (connection,)))
    with pytest.raises(InvalidToken):
        Fernet(old_key).decrypt(blob)
    with pytest.raises(InvalidToken):
        Fernet(old_key).decrypt(db.get_setting("vapid")["private_blob"].encode())
    assert json.loads(Fernet(new_key).decrypt(blob))["secrets"]["private_key"] == "geheimer-bankschluessel"
    assert push.keys(db, sec) == vapid  # same push key, new wrapping
    assert Security(db).unwrap_vault_key(PASSWORD) == new_key
    assert db.get_setting("vault")["check"] == security.key_check(new_key)


def test_a_running_server_notices_a_rotation_in_the_terminal(db, monkeypatch):
    chain = FakeKeychain()
    server, _session = owner(db, monkeypatch)
    server.keychain = chain
    db.set_setting("auto_unlock", True)
    terminal = Security(db, keychain=chain)
    terminal.rotate_vault_key(PASSWORD)  # writes the new key to the keychain (auto-unlock is on)
    assert chain.key == terminal.current_key()
    assert server.unlocked is False  # its old key is gone for good
    with pytest.raises(security.VaultLocked):
        server.encrypt({"x": 1})
    assert server.try_auto_unlock(force=True) is True and server.current_key() == chain.key
    chain.key = Fernet.generate_key()  # a foreign key in the keychain is never taken
    server.lock()
    assert server.try_auto_unlock(force=True) is False


def test_change_password_rotates_and_signs_out_everywhere(db, monkeypatch):
    vault = subscribe(db, monkeypatch)
    connection = _blob_connection(db, vault)
    old_key = vault.current_key()
    with pytest.raises(security.PasswordPolicyError):
        vault.change_password(PASSWORD, PASSWORD)  # policy first: "lang-genug-1" is fine, but identical
    with pytest.raises(security.PasswordPolicyError):
        vault.change_password(PASSWORD, "unbelievable")
    with pytest.raises(security.AuthError):
        vault.change_password("falsch-falsch-1", NEW_PASSWORD)
    vault.change_password(PASSWORD, NEW_PASSWORD)
    with pytest.raises(security.AuthError):
        Security(db).verify_password(PASSWORD)
    Security(db).verify_password(NEW_PASSWORD)
    assert db.get_setting("sessions") == {} and push.subscriptions(db) == []
    with pytest.raises(InvalidToken):
        Fernet(old_key).decrypt(bytes(db.scalar("SELECT vault_blob FROM connections WHERE id=?", (connection,))))


def test_reset_forgets_everything_only_the_password_opened(db, monkeypatch):
    chain = FakeKeychain()
    vault = subscribe(db, monkeypatch)
    vault.keychain = chain
    chain.key = vault.current_key()
    _blob_connection(db, vault)
    vault.reset()
    assert db.get_setting("auth") is None and db.get_setting("vault") is None and db.get_setting("vapid") is None
    assert db.get_setting("sessions") is None and push.subscriptions(db) == []
    assert db.scalar("SELECT vault_blob FROM connections") is None and chain.key is None
    assert vault.unlocked is False


def test_no_key_file_anywhere(tmp_path, monkeypatch):
    fast_scrypt(monkeypatch)
    db = Database(tmp_path / "kassensturz.sqlite")
    chain = FakeKeychain()
    sec = Security(db, keychain=chain)
    sec.set_password(PASSWORD)
    assert keychain.enable(db, keychain=chain, password=PASSWORD, say=lambda _l: None) == 0
    sec.rotate_vault_key(PASSWORD)
    assert keychain.disable(db, keychain=chain, password=PASSWORD, say=lambda _l: None) == 0
    db.close()
    assert not any(p.name == ".vaultkey" for p in Path(tmp_path).rglob("*"))
    for module in ("security.py", "keychain.py", "cli_auth.py", "emergency.py"):
        source = (Path(security.__file__).parent / module).read_text(encoding="utf-8")
        assert "vaultkey" not in source and ".write_bytes(" not in source, module


# -- auto-unlock in the Terminal and at server start ------------------------------------------------------


def test_auto_unlock_on_and_off_in_the_terminal(db, monkeypatch):
    fast_scrypt(monkeypatch)
    sec = Security(db)
    sec.set_password(PASSWORD)
    _blob_connection(db, sec)
    chain = FakeKeychain()
    lines = []
    asked = iter(["falsch-falsch-1", PASSWORD])
    assert keychain.enable(db, keychain=chain, ask=lambda _p: next(asked), say=lines.append) == 0
    assert "Falsches Passwort." in lines and lines[-1] == keychain.TEXT_ON
    assert chain.key == Security(db).unwrap_vault_key(PASSWORD) and db.get_setting("auto_unlock") is True
    assert keychain.status(db, chain, probe=True)["state"] == "on"
    old_key = chain.key
    assert keychain.disable(db, keychain=chain, password=PASSWORD, say=lines.append) == 0
    assert chain.key is None and db.get_setting("auto_unlock") is False
    with pytest.raises(InvalidToken):  # the key that sat in the keychain opens nothing any more
        Fernet(old_key).decrypt(bytes(db.scalar("SELECT vault_blob FROM connections")))
    assert keychain.status(db, chain)["state"] == "off"


def test_setup_asks_once(db, monkeypatch):
    fast_scrypt(monkeypatch)
    Security(db).set_password(PASSWORD)
    chain = FakeKeychain()
    assert keychain.setup_interactive(db, None, password=PASSWORD, ask_line=lambda _p: "", say=lambda _l: None,
                                      keychain=chain) == 0
    assert chain.key and db.get_setting("auto_unlock") is True
    assert keychain.setup_interactive(db, None, password=PASSWORD, ask_line=lambda _p: "nein", say=lambda _l: None,
                                      keychain=chain) == 0
    assert chain.key is None and db.get_setting("auto_unlock") is False
    lines = []
    assert keychain.setup_interactive(db, None, password=PASSWORD, say=lines.append,
                                      keychain=FakeKeychain(available=False)) == 0
    assert lines == [keychain.UNAVAILABLE]


def test_setup_question_repeats_unclear_answers_and_uses_the_setups_confirm(db, monkeypatch):
    fast_scrypt(monkeypatch)
    Security(db).set_password(PASSWORD)
    chain = FakeKeychain()
    answers = iter(["jaa", "nein"])
    prompts, lines = [], []

    def ask_line(prompt):
        prompts.append(prompt)
        return next(answers)

    assert keychain.setup_interactive(db, None, password=PASSWORD, ask_line=ask_line, say=lines.append, keychain=chain) == 0
    assert prompts == ["Automatisch weiter abrufen? (ja/nein, Enter = ja) "] * 2 and "Bitte „ja“ oder „nein“ eingeben." in lines
    assert db.get_setting("auto_unlock") is False
    asked = []
    assert keychain.setup_interactive(db, None, password=PASSWORD, ask_line=lambda _p: pytest.fail("not asked"),
                                      confirm=lambda prompt, default=False: asked.append((prompt, default)) or True,
                                      say=lambda _l: None, keychain=chain) == 0
    assert asked == [("Automatisch weiter abrufen?", True)] and chain.key


def test_the_server_unlocks_from_the_keychain_at_start(tmp_path, monkeypatch):
    from .test_auth import HOST, mac_app

    chain = FakeKeychain()
    monkeypatch.setattr(keychain, "default", lambda _config=None: chain)
    db = Database(":memory:")
    app, db = mac_app(tmp_path, monkeypatch, db=db)
    chain.key = Security(db).unwrap_vault_key("ein-ganz-neues-passwort")
    db.set_setting("auto_unlock", True)
    assert app.state.ks.security.unlocked is False
    with TestClient(app, base_url=f"https://{HOST}"):
        assert app.state.ks.security.unlocked is True
        assert push.public_key(db)  # the push key is made inside the vault right away
    db.close()


# -- Terminal commands -------------------------------------------------------------------------------


def test_kassensturz_passwort(db, monkeypatch, tmp_path):
    fast_scrypt(monkeypatch)
    sec = Security(db)
    sec.set_password(PASSWORD)
    lines = []
    answers = iter(["falsch-falsch-1", PASSWORD, "unbelievable", NEW_PASSWORD, "tippfehler-123", NEW_PASSWORD, NEW_PASSWORD])
    assert cli_auth.passwort(Config(data_dir=tmp_path), ask=lambda _p: next(answers), say=lines.append, security=sec) == 0
    out = "\n".join(lines)
    assert "Falsches Passwort." in out and "häufigsten" in out and "stimmen nicht überein" in out
    Security(db).verify_password(NEW_PASSWORD)
    same = iter([NEW_PASSWORD, NEW_PASSWORD] * 5)
    assert cli_auth.passwort(Config(data_dir=tmp_path), ask=lambda _p: next(same), say=lines.append, security=sec) == 1
    assert "unterscheiden" in lines[-2]


def test_password_hooks_of_other_lanes_get_both_passwords(db, monkeypatch, tmp_path):
    import sys
    import types

    received = {}
    module = types.SimpleNamespace(on_password_change=lambda **kw: received.update(kw) or 0)
    monkeypatch.setitem(sys.modules, "kassensturz.backup", module)
    fast_scrypt(monkeypatch)
    sec = Security(db)
    sec.set_password(PASSWORD)
    answers = iter([PASSWORD, NEW_PASSWORD, NEW_PASSWORD])
    assert cli_auth.passwort(Config(data_dir=tmp_path), ask=lambda _p: next(answers), say=lambda _l: None, security=sec) == 0
    assert received["old_password"] == PASSWORD and received["new_password"] == NEW_PASSWORD
    assert received["db"] is db and callable(received["say"])
