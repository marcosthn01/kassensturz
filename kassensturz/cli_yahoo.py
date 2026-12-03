"""`kassensturz yahoo …`: the Yahoo receipts fetcher, set up and looked after only in the Mac's Terminal
(docs/build-plan.md §4, security-model §3.24).

    kassensturz yahoo einrichten   Yahoo-Adresse und App-Passwort eingeben (nur hier im Terminal), die
                                   Anmeldung nur lesend prüfen, das Passwort in den eigenen Ordner des
                                   Belege-Programms legen (nur es darf ihn lesen), den Hintergrunddienst starten
    kassensturz yahoo entfernen    Hintergrunddienst, App-Passwort und wartende Belege löschen
    kassensturz yahoo status       zeigen, ob und wann das Belege-Programm zuletzt gelaufen ist
    kassensturz yahoo jetzt        einmal sofort abrufen

The app password goes only to two places, never in a command line: the fetcher's login test (``python …
kassensturz_mail pruefen`` inside its sandbox, on stdin) and one 0600 file in the fetcher's own 0700 folder
``~/Library/Application Support/Kassensturz-Abholer`` (security-model §3.24), written atomically without
following links (:func:`kassensturz.setup_mac.write_mail_secret`). The server's sandbox denies that folder, and
the fetcher's sandbox has no keychain access: neither process holds both the vault key and the app password.
This module never reads it back; only the fetcher does. ``kassensturz/`` never imports ``kassensturz_mail``:
the fetcher always runs as its own process. An app password of an older installation in the login keychain
is deleted, never read.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from . import macos, mail_import, setup_mac

ACTIONS = ("einrichten", "entfernen", "status", "jetzt")
APP_PASSWORD = re.compile(r"[A-Za-z0-9]{12,64}\Z")
FIRST_RUN_WAIT = 90  # seconds: a run takes at most 60
POLL = 3.0
RESULT_CODES = tuple(mail_import.TEXTS)

INTRO = (
    "Das Belege-Programm liest Kaufbelege von Shops wie Amazon, PayPal oder Apple aus deinem Yahoo-Postfach, damit "
    "Kassensturz sie deinen Buchungen zuordnen kann. Es kann nur lesen: Es sendet keine Mail, löscht und verschiebt "
    "nichts und markiert nichts als gelesen. Es liest nur Mails der Absender auf seiner Liste und speichert davon nur "
    "Händler, Betrag, Datum, Bestellnummer und Betreff – nie die ganze Mail."
)
HOW_TO = (
    "Du brauchst dafür ein App-Passwort von Yahoo, nicht dein normales Yahoo-Passwort. So bekommst du es: "
    "login.yahoo.com öffnen → Kontoinformationen → Kontosicherheit → „App-Passwort generieren“ (oder „App-Passwörter "
    "verwalten“) → als Namen „Kassensturz“ eingeben → „Passwort generieren“. Yahoo zeigt dir dann 16 Buchstaben. Die "
    "Schritte stehen auch in der Anleitung, Schritt 18."
)
WHERE = (
    "Das App-Passwort gibst du nur hier im Terminal ein. Es kommt in einen eigenen, geschützten Ordner auf deinem Mac, "
    "den nur das Belege-Programm lesen darf; Kassensturz selbst kommt nie heran. Widerrufen kannst du es jederzeit bei Yahoo."
)
REVOKE = (
    "Widerrufe das App-Passwort jetzt auch bei Yahoo: login.yahoo.com → Kontoinformationen → Kontosicherheit → "
    "App-Passwörter → „Kassensturz“ entfernen."
)
SANDBOX_WHY = (
    "Die Sandbox lässt das Belege-Programm nur mit Yahoo sprechen (Anschluss 993) und nur in seinen Beleg-Ordner "
    "schreiben; an deine Kassensturz-Daten und deine übrigen Dateien kommt es darin nicht heran."
)


# -- the command line ------------------------------------------------------------------------------


def register(subparsers: Any) -> None:
    yahoo = subparsers.add_parser(
        "yahoo", help="Belege aus deinem Yahoo-Postfach (nur lesen): einrichten, entfernen, Status, jetzt abrufen")
    yahoo.add_argument("aktion", choices=ACTIONS,
                       help="einrichten (App-Passwort eingeben), entfernen, status oder jetzt (einmal sofort abrufen)")


def run(args: Any, config: Any, ctx: Optional[setup_mac.Context] = None) -> int:
    ctx = ctx or setup_mac.default_context()
    action = getattr(args, "aktion", None)
    if getattr(config, "mode", None) != "mac" or ctx.platform != "darwin":
        ctx.ui.say("Die E-Mail-Belege aus Yahoo gibt es nur in der Installation auf deinem Mac.")
        return 2
    try:
        same = Path(config.data_dir).resolve() == ctx.paths.data.resolve()
    except OSError:
        same = False
    if not same:
        ctx.ui.say(f"Das Belege-Programm arbeitet nur mit dem Datenordner {ctx.paths.data}. Ist KASSENSTURZ_DATA gesetzt? "
                   "Dann im Terminal ohne diese Angabe noch einmal.")
        return 2
    handler = {"einrichten": set_up, "entfernen": remove, "status": show_status, "jetzt": fetch_now}.get(action)
    if handler is None:
        ctx.ui.say("Unbekannte Aktion. Möglich: " + ", ".join(ACTIONS))
        return 2
    try:
        return handler(ctx)
    except setup_mac.SetupError as exc:
        ctx.ui.say(str(exc))
        return 2


# -- pieces ----------------------------------------------------------------------------------------


def read_address(ctx: setup_mac.Context) -> Optional[str]:
    for _ in range(3):
        address = ctx.ui.question("Deine Yahoo-Adresse: ").strip()
        if setup_mac.MAIL_ADDRESS.fullmatch(address):
            return address
        ctx.ui.say("Das sieht nicht nach einer E-Mail-Adresse aus (z. B. max.muster@yahoo.de).")
    return None


def read_app_password(ctx: setup_mac.Context) -> Optional[str]:
    for _ in range(3):
        password = "".join(ctx.ui.secret("App-Passwort von Yahoo (wird nicht angezeigt): ").split())
        if APP_PASSWORD.fullmatch(password):
            return password
        ctx.ui.say("Ein App-Passwort von Yahoo besteht aus Buchstaben (meist 16), ohne Sonderzeichen. Dein normales "
                   "Yahoo-Passwort funktioniert hier nicht.")
    return None


def login_probe(ctx: setup_mac.Context, params: dict, sandbox: bool, address: str, password: str) -> Optional[str]:
    """Run the fetcher's read-only login test (`pruefen`) as its own process. The address and the password
    go to it as JSON on stdin. Returns its result code, or None when it did not start properly."""
    paths = ctx.paths
    argv = setup_mac.mail_argv(paths, params, sandbox, "pruefen")
    result = ctx.tools.run(argv, input_text=json.dumps({"address": address, "password": password}), timeout=60,
                           cwd=paths.program)
    for line in reversed((result.stdout or "").splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("result") in RESULT_CODES:
            return data["result"]
        break
    return None


def login_test(ctx: setup_mac.Context, address: str, password: str) -> tuple:
    """(result code or None when the owner stopped, sandbox used, reason the sandbox could not be used)."""
    ui, paths, tools = ctx.ui, ctx.paths, ctx.tools
    params = setup_mac.mail_sandbox_params(paths)
    try:
        wanted = setup_mac.profile_params(paths.mail_profile.read_text(encoding="utf-8"))
    except OSError:
        raise setup_mac.SetupError(f"Die Sandbox-Regeln des Belege-Programms fehlen ({paths.mail_profile}). Die Installation "
                                   "ist unvollständig: kassensturz update oder install-mac.command.") from None
    if wanted != set(setup_mac.MAIL_PARAMS) or wanted - set(params):
        raise setup_mac.SetupError("Die Sandbox-Regeln des Belege-Programms passen nicht zu dieser Einrichtung.")
    ui.say("Ich prüfe die Anmeldung bei Yahoo – nur lesend, ohne etwas zu verändern …")
    if tools.exists(macos.SANDBOX_EXEC):
        code = login_probe(ctx, params, True, address, password)
        if code is not None:
            return code, True, None
        reason = "Das Belege-Programm ließ sich in seiner Sandbox nicht starten."
    else:
        reason = "Auf diesem Mac gibt es „sandbox-exec“ nicht."
    waiver = setup_mac.sandbox_waiver(paths.home)
    ui.say(reason)
    if waiver:
        ui.say(f"Kassensturz läuft auf diesem Mac schon ohne Sandbox (deine Entscheidung vom "
               f"{setup_mac.german_date(waiver['since'])}). Das Belege-Programm läuft dann ebenfalls ohne.")
    else:
        ui.say(SANDBOX_WHY + " Ohne sie kann es weiterhin nur lesen; die Selbstprüfung zeigt das dann gelb an.")
        if not ui.confirm("Das Belege-Programm ohne Sandbox einrichten?", default=False):
            ui.say("Abgebrochen. Es wurde nichts gespeichert.")
            return None, False, reason
    return login_probe(ctx, params, False, address, password) or "internal", False, reason


def store_app_password(paths: setup_mac.Paths, address: str, password: str) -> bool:
    """Into the fetcher's own file (0600 in a 0700 folder outside everything the server may read), written
    atomically without following links. True when the file is there afterwards."""
    if not setup_mac.MAIL_ADDRESS.fullmatch(address) or not APP_PASSWORD.fullmatch(password):
        return False
    return setup_mac.write_mail_secret(paths, password)


def write_settings(paths: setup_mac.Paths, address: str, sandbox: bool, reason: Optional[str]) -> None:
    data = {"format": "kassensturz-yahoo", "version": 1, "address_masked": mail_import.mask_address(address),
            "configured_at": setup_mac.now_iso(), "sandbox": sandbox}
    if not sandbox:
        data.update(sandbox_declined_at=setup_mac.now_iso(), sandbox_reason=(reason or "")[:200])
    setup_mac.write_private_json(paths.mail_config, data)


def prepare_spool(paths: setup_mac.Paths) -> None:
    spool = paths.spool
    if os.path.islink(spool) or (os.path.lexists(spool) and not spool.is_dir()):
        raise setup_mac.SetupError(f"An der Stelle {spool} liegt etwas anderes als ein Ordner. Bitte entfernen.")
    spool.mkdir(mode=0o700, exist_ok=True)
    os.chmod(spool, 0o700)


def wait_for_run(ctx: setup_mac.Context, since: datetime, seconds: float = FIRST_RUN_WAIT) -> Optional[dict]:
    """The fetcher's status once it has run after ``since``; None after ``seconds``."""
    end = ctx.clock() + seconds
    while True:
        report = mail_import.read_fetcher_status(ctx.paths.data)
        if report is not None and report["last_run"] >= since:
            return report
        if ctx.clock() >= end:
            return None
        ctx.sleep(POLL)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=1)


# -- the actions -----------------------------------------------------------------------------------


def set_up(ctx: setup_mac.Context) -> int:
    ui, paths, tools = ctx.ui, ctx.paths, ctx.tools
    ui.heading("Belege aus deinem Yahoo-Postfach")
    if not paths.venv_python.exists() or not paths.data.is_dir():
        ui.say("Kassensturz ist auf diesem Mac noch nicht eingerichtet. Zuerst: kassensturz setup")
        return 2
    ui.say(INTRO)
    ui.say("")
    ui.say(HOW_TO)
    ui.say(WHERE)
    settings = setup_mac.mail_settings(paths)
    old_address = setup_mac.mail_agent_address(paths)
    if settings is not None:
        ui.say(f"Das Belege-Programm ist schon eingerichtet ({settings.get('address_masked', '…')}). Du kannst es neu "
               "einrichten, zum Beispiel mit einem neuen App-Passwort.")
        if not ui.confirm("Neu einrichten?", default=False):
            ui.say("Nichts verändert.")
            return 1
    address = read_address(ctx)
    if address is None:
        ui.say("Abgebrochen. Es wurde nichts gespeichert.")
        return 1
    password = read_app_password(ctx)
    if password is None:
        ui.say("Abgebrochen. Es wurde nichts gespeichert.")
        return 1
    code, sandbox, reason = login_test(ctx, address, password)
    if code is None:
        return 1
    if code != "ok":
        ui.say(mail_import.TEXTS.get(code, mail_import.UNKNOWN_TEXT) if code != "login_failed" else (
            "Yahoo hat die Anmeldung abgelehnt. Prüfe die Adresse und das App-Passwort; ein neues App-Passwort "
            "bekommst du in der Yahoo-Kontosicherheit."))
        ui.say("Es wurde nichts gespeichert.")
        return 1
    ui.say("Die Anmeldung klappt, und Yahoo hat das Postfach nur zum Lesen geöffnet.")
    stored = store_app_password(paths, address, password)
    del password
    if not stored:
        ui.say(f"Das App-Passwort ließ sich nicht speichern. Liegt an der Stelle {paths.mail_secret_dir} etwas "
               "anderes als ein eigener Ordner? Dann bitte entfernen und noch einmal: kassensturz yahoo einrichten")
        return 1
    ui.say("Das App-Passwort liegt jetzt im geschützten Ordner des Belege-Programms.")
    # An app password of an older installation in the login keychain is deleted (never read): nothing lingers.
    for item in {old_address, address} - {None}:
        setup_mac.delete_mail_secret(tools, item)
    if setup_mac.delete_mail_secret(tools) == "deleted":
        ui.say("Das alte App-Passwort im Schlüsselbund ist gelöscht.")
    prepare_spool(paths)
    write_settings(paths, address, sandbox, reason)
    started = _now()
    if not setup_mac.install_mail_agent(ctx, address, sandbox):
        return 1
    ui.say("Der Hintergrunddienst läuft. Ich warte auf den ersten Abruf (höchstens etwa eine Minute) …")
    report = wait_for_run(ctx, started)
    info = mail_import.status(paths.data, home=paths.home)
    ui.heading("Fertig" if report is not None and info["state"] == "ok" else "Eingerichtet")
    ui.say(info["text"] if report is not None else "Der erste Abruf läuft noch. Schau gleich nach: kassensturz yahoo status")
    ui.say("Das Belege-Programm schaut alle 30 Minuten nach neuen Belegen, solange der Mac wach ist und du angemeldet bist. "
           "Kassensturz ordnet sie danach deinen Buchungen zu.")
    ui.say("Status: kassensturz yahoo status   Sofort abrufen: kassensturz yahoo jetzt   Entfernen: kassensturz yahoo entfernen")
    return 0 if report is not None and info["state"] == "ok" else 1


def remove(ctx: setup_mac.Context) -> int:
    ui = ctx.ui
    ui.heading("E-Mail-Belege aus Yahoo entfernen")
    if not ui.confirm("Das Belege-Programm entfernen? Sein App-Passwort wird von diesem Mac gelöscht.", default=False):
        ui.say("Abgebrochen. Nichts verändert.")
        return 1
    for line in setup_mac.remove_mail(ctx):
        ui.say(line)
    ui.say("Belege, die Kassensturz schon übernommen hat, bleiben bei deinen Buchungen.")
    ui.say(REVOKE)
    return 0


def show_status(ctx: setup_mac.Context) -> int:
    ui, paths, tools = ctx.ui, ctx.paths, ctx.tools
    ui.heading("Belege aus deinem Yahoo-Postfach")
    info = mail_import.status(paths.data, home=paths.home)
    if not info["configured"]:
        ui.say(info["text"])
        ui.say("Einrichten: " + mail_import.SETUP_COMMAND)
        return 1
    loaded = tools.agent_state(setup_mac.MAIL_LABEL).state == "loaded"
    key = "present" if setup_mac.mail_secret_present(paths) else "absent"
    ui.say(f"Postfach: {info['address'] or '…'}")
    ui.say("Hintergrunddienst: läuft alle 30 Minuten." if loaded else
           "Hintergrunddienst: nicht geladen. Neu einrichten: kassensturz yahoo einrichten")
    ui.say({"present": "App-Passwort: liegt im geschützten Ordner des Belege-Programms.",
            "absent": "App-Passwort: fehlt. Neu einrichten: kassensturz yahoo einrichten"}[key])
    ui.say("Sandbox: an." if info["sandbox"] else "Sandbox: aus (deine Entscheidung bei der Einrichtung).")
    ui.say(info["text"])
    waiting = mail_import.pending_count(paths.data)
    if waiting:
        ui.say(f"Warten auf Kassensturz: {waiting} Beleg(e). Kassensturz übernimmt sie, sobald es läuft und nicht gesperrt ist.")
    healthy = loaded and key == "present" and info["state"] in ("ok", "waiting")
    return 0 if healthy else 1


def fetch_now(ctx: setup_mac.Context) -> int:
    ui, paths, tools = ctx.ui, ctx.paths, ctx.tools
    ui.heading("Yahoo-Belege jetzt abrufen")
    if setup_mac.mail_settings(paths) is None or not paths.mail_plist.is_file():
        ui.say("Das Belege-Programm ist nicht eingerichtet. Am Mac im Terminal: kassensturz yahoo einrichten")
        return 2
    started = _now()
    result = tools.agent_kickstart(setup_mac.MAIL_LABEL)
    if not result.ok:
        ui.say("Das Belege-Programm ließ sich nicht starten. Richte es neu ein: kassensturz yahoo einrichten")
        return 1
    ui.say("Das Belege-Programm ruft jetzt ab (höchstens etwa eine Minute) …")
    report = wait_for_run(ctx, started)
    if report is None:
        ui.say("Noch keine Antwort vom Belege-Programm. Schau gleich nach: kassensturz yahoo status")
        return 1
    info = mail_import.status(paths.data, home=paths.home)
    ui.say(info["text"])
    return 0 if info["state"] == "ok" else 1
