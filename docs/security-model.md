# Kassensturz – Sicherheitsmodell für „Weg 1"

**Status:** decided, amended after the red-team review (§7), ready for implementation · 2026-12-01
**Scope:** the real installation on the owner's MacBook (macOS), reached from his iPhone through Tailscale. The Render test copy and Docker are demo-only and outside these guarantees (§3.20).
**Audience:** section 1 and the owner's checklists in section 4 are written in German for the owner. Everything else is in English for the engineers who build it (same convention as `docs/ui-guide.md` and `docs/design-spec.md`).
**Precedence:** for anything security-related this document wins over `docs/design-spec.md`: data sources and connectors, login and lock, sessions, exports and backups, push texts, what the phone stores, outbound requests, which texts from third parties appear where. Known conflicts are listed in §3.21. It does not plan styling.

Keywords: **MUST** = required before real bank data goes into the new version. **SHOULD** = expected; build it unless a measured reason says otherwise.

Confidence of external facts is marked where it matters: *verified* (read in source code or primary documentation), *likely* (seen through secondary sources or search snippets), *unsure* (must be checked on the real devices, §6).

---

## 0. Decisions at a glance

1. **Nothing in Kassensturz can move money or trade.** The three connectors that hold such credentials (FinTS with PIN, DKB web login, Trade Republic web session) are **deleted from the code**, not switched off by a flag. So is the server-driven "confirm in your bank app / enter TAN" prompt UI. Stored secrets are wiped by a one-time migration that also removes the database column, so an old program version cannot store a PIN again. The IMAP e-mail connector is removed as well (§3.1, §3.2).
2. **The only live bank access is a PSD2 read-only consent** (account information, AIS) for DKB through a production Enable Banking app in restricted personal mode. Its HTTP client can only call an anchored allowlist of read paths. The consent renewal is offered only in its last 14 days. Trade Republic is CSV-only (§3.4).
3. **Credentials never travel over the network.** The Enable Banking key pair is generated on the Mac in the Terminal; the private key never exists as a file (§3.3).
4. **Kassensturz accepts connections only on the Mac itself** — preferably on a Unix socket only the owner's macOS user can open, otherwise on a dedicated loopback port. It answers only requests forwarded by `tailscale serve` from **pinned devices** (the iPhone; the Mac only if enabled) of the owner's Tailscale user. Funnel, TCP forwards and any other handler on the host block the app, checked every minute (§3.5).
5. **Login:** a strong app password (at least 12 characters, blocklist), filled by Face ID from iCloud Keychain. After 5 minutes without real input the app wipes the screen and the server locks the session. Sensitive actions need a fresh confirmation (step-up). Setting, changing and resetting the password happens only in the Mac's Terminal (§3.6, §3.7).
6. **At rest:** FileVault is mandatory; without it Kassensturz shows no data. Connector secrets stay in the password-wrapped vault; its key for unattended syncing lives in the **login keychain**, never in a file. The whole database is **not** encrypted by the app; the reasons are in §3.9.
7. **The phone stores no financial data.** Only the app shell is cached. Logging out wipes caches, storage and the device's push subscription; every start removes foreign service workers and stale push subscriptions (§3.12).
8. **Push texts are fixed texts chosen on the phone.** The service worker never shows free text from a push payload; amounts are opt-in. A notification can only open Kassensturz itself (§3.11).
9. **No full data export over the network.** Backups are written on the Mac, encrypted with a key that depends only on the app password (not on the Mac's keychain) and without any bank key. The CSV export exists only in the Terminal (§3.13).
10. **Emergency lock** ("Notfall-Sperre") from any signed-in device: it ends all sessions and push subscriptions, locks the vault and ends the bank consent (or says that it could not, and how to finish it). Only the Terminal on the Mac lifts it (§3.18).
11. **The server runs in a macOS sandbox** that denies it the rest of the owner's home folder (browser cookies, SSH keys, other downloads) (§3.22).
12. **Self-check** in the app and as `kassensturz check`. Critical failures put the server into a blocked state that serves no data (§4.7).
13. **No self-update, no build step on the real installation.** Installs use `uv sync --locked --no-install-project`; updates accept only signed, newer tags, checked by the installed version's guard rails before any new code runs (§3.17).
14. **Third-party text is marked as such.** Hinweis titles and error messages use fixed wording; IBANs are masked in the app (§3.23).

---

## 1. Was Kassensturz kann und was nicht

*Für dich, in einfachen Worten. Hier steht nur, was durch den Aufbau gilt, sobald der Plan umgesetzt ist, nicht durch Glück oder gute Absicht.*

### 1.1 Das Versprechen

- **Kassensturz kann kein Geld bewegen.** Im Programm gibt es keine Überweisung, keine Lastschrift, keine Wertpapier-Order, keinen Sparplan, keine Auszahlung, keinen Überweisungs-QR-Code und keinen Sprung in eine Bank-App. Ein automatischer Test schlägt Alarm, sobald jemand so etwas einbaut.
- **Kassensturz fragt dich nie nach PIN, TAN, SMS-Code oder Bank-Passwort** und fordert dich nie auf, etwas in einer Bank-App zu bestätigen – außer bei der Freigabe, die du selbst startest (siehe unten). Das Programmteil, das früher solche Fragen gestellt hat, ist gelöscht.
- **Kassensturz hat keinen Schlüssel, mit dem man Geld bewegen könnte.** Es speichert keine DKB-PIN, kein Online-Banking-Passwort, keine Trade-Republic-PIN oder -Sitzung und kein E-Mail-Passwort. Die Umstellung löscht die alten Daten und entfernt sogar das Datenbankfeld dafür, sodass auch eine alte Kassensturz-Version dort nichts mehr speichern kann.
- **Der Bankzugang ist nur eine Lese-Freigabe** für deine DKB-Konten über die offizielle PSD2-Schnittstelle (Enable Banking). Sie gilt höchstens 180 Tage. Erneuern kann man sie nur mit **deiner** Bestätigung in der DKB-App, und Kassensturz bietet das Erneuern nur in den letzten 14 Tagen an (oder wenn keine Freigabe besteht). Beenden kannst du sie jederzeit. Trade Republic liest Kassensturz nur aus CSV-Dateien.
- **Zugangsschlüssel entstehen nur am Mac, im Terminal.** Kassensturz erzeugt den Enable-Banking-Schlüssel selbst und legt ihn direkt im Tresor ab. Über das Netz lässt sich kein Bankzugang anlegen, ändern oder umleiten.
- **Aus dem Internet ist Kassensturz nicht erreichbar.** Es nimmt Verbindungen nur auf dem Mac selbst an. Über Tailscale kommen nur die Geräte heran, die du am Mac freigegeben hast (dein iPhone; den Mac selbst nur, wenn du willst). Ein neues Gerät in deinem Tailscale-Konto kommt erst heran, wenn du es am Mac freigibst.
- **Öffentliche oder zusätzliche Freigaben sperren Kassensturz.** Jede Minute prüft es, ob auf seiner Adresse nur es selbst freigegeben ist. Findet es Tailscale Funnel, eine Weiterleitung oder etwas anderes dort – oder kann es das nicht prüfen –, zeigt es keine Daten.
- **Über das Netz sieht ohne dein Kassensturz-Passwort niemand Daten.** Am iPhone setzt Face ID das Passwort ein. Nach 5 Minuten ohne Tippen löscht die App die Anzeige und verlangt das Passwort wieder; Abfragen im Hintergrund halten sie nicht offen.
- **Passwort festlegen, ändern und zurücksetzen geht nur am Mac im Terminal.** Ein Dieb mit deinem entsperrten iPhone kann es nicht ändern.
- **Einen vollständigen Export gibt es nur am Mac im Terminal.** In der App kann niemand alle Umsätze auf einmal herunterladen.
- **Ohne FileVault zeigt Kassensturz keine Daten.**
- **Auf dem iPhone speichert Kassensturz keine Finanzdaten.** Gespeichert ist nur die App selbst. Beim Abmelden löscht Kassensturz alles, was es auf dem Gerät hatte.
- **Mitteilungen verraten nichts und lassen sich nicht fälschen.** Die App auf dem iPhone zeigt nur ihre eigenen festen Texte („Neuer Hinweis" usw.), auch wenn jemand eine Mitteilung mit anderem Text schickt. Beträge nur, wenn du es einschaltest. Ein Tipp öffnet immer nur Kassensturz.
- **Sicherungen** schreibt der Mac selbst, verschlüsselt. Öffnen kann sie nur dein Kassensturz-Passwort – nicht das Mac-Passwort, nicht der Schlüsselbund. Sie enthalten keinen Bankschlüssel.
- **Kassensturz läuft in einer Sandbox.** Es kommt nicht an deine übrigen Dateien heran (Browser-Anmeldungen, SSH-Schlüssel, Downloads). Ohne Sandbox zeigt es keine Daten.
- **Volle IBANs zeigt die App nicht**, nur `DE…1234`. Hinweise und Fehlermeldungen enthalten keine Texte, die Fremde gewählt haben; Überweisungstexte stehen sichtbar als „Text des Absenders" da.
- **Der Apple-Pay-Link kann nur Zahlungen eintragen, nichts lesen.**
- **Notfall-Sperre:** Von jedem deiner Geräte aus beendest du mit einem Tipp alle Anmeldungen und Mitteilungen und sperrst den Tresor. Die Bankfreigabe beendet sie gleich mit, wenn der Tresor offen ist; sonst sagt sie dir das und beendet sie nach Eingabe deines Passworts. Weiter geht es danach nur am Mac im Terminal.
- **Selbstprüfung:** In den Einstellungen unter „Sicherheit" und am Mac mit `kassensturz check`.
- **Kein heimliches Update.** Kassensturz aktualisiert sich nie selbst. Updates nimmt es nur als signierte, neuere Version an, und die schon installierte Version prüft die neue, bevor irgendetwas davon läuft.

### 1.2 Was dafür wegfällt

- **DKB über FinTS** und **DKB-Web-Login**: entfernt. Beide brauchten dein Banking-Passwort, mit dem man auch überweisen kann. Ersatz: PSD2 (Enable Banking) für Giro- und Gemeinschaftskonto, CSV-Import für die Visa-Karte.
- **Trade Republic live**: entfernt, auch über PSD2. Die TR-Freigabe hätte dich alle 90 Tage deine TR-PIN auf einer weitergeleiteten Webseite eintippen lassen – genau das, was ein Betrüger will. Ersatz: der CSV-Transaktionsexport aus der TR-App (Depot und Verrechnungskonto).
- **E-Mail-Belege**: in Weg 1 aus. Ein App-Passwort öffnet immer das ganze Postfach. Bereits erkannte Belege bleiben.
- **Bank-Abfragen „Bitte in der App bestätigen" / „TAN eingeben" in Kassensturz**: entfernt.
- **WLAN-Modus**: entfernt. Unterwegs und zu Hause geht alles über Tailscale.
- **„Komplette Sicherung" und CSV-Export in der App**: entfernt. Ersatz: verschlüsselte Sicherungen auf dem Mac, Export am Mac mit `kassensturz export`.
- **Passwort ändern in der App**: entfernt. Ersatz: `kassensturz passwort` am Mac.
- **Kassensturz am Mac im Browser**: standardmäßig aus (Browser-Erweiterungen könnten mitlesen). Einschaltbar, dann nur als Safari-Web-App im Dock.
- **Apple Pay über eine Textdatei in iCloud Drive**: aus. Der Kurzbefehl schickt direkt an Kassensturz.

### 1.3 Was bleibt (ehrlich)

Nichts ist zu 100 % sicher. Das hier kann trotz allem passieren:

- **Wer deinen Mac entsperrt in der Hand hat** oder **Schadsoftware unter deinem Benutzer** laufen lässt, kann deine Finanzdaten lesen und dir in Kassensturz gefälschte Seiten zeigen. Die Sandbox schützt vor einem gekaperten Kassensturz, nicht vor Schadsoftware, die schon auf dem Mac ist. Geld bewegen kann so jemand nur, wenn **du** in der DKB-App einen Betrag bestätigst – deshalb Regel 1.
- **Wer dein iPhone samt Code hat**, kommt in Kassensturz, wenn der Schlüsselbund sich mit dem Code öffnen lässt (der „Schutz für gestohlene Geräte" verhindert das unterwegs). Dann sieht er die Übersicht, bis du das iPhone in Tailscale entfernst. Exportieren, Passwort ändern oder Geld bewegen kann er nicht.
- **Enable Banking** sieht als regulierter Kontoinformationsdienst alle abgerufenen Kontodaten. **Apple** sieht Zeitpunkte von Mitteilungen. **Tailscale** sieht, wann welches Gerät mit welchem spricht – und Tailscale steuert die Namensauflösung und die Zertifikate deiner Mac-Adresse. Ein gekapertes Tailscale könnte dein iPhone auf eine gefälschte Seite mit gültigem Zertifikat lenken; Tailnet Lock schützt vor fremden Geräten, nicht davor.
- **Stiehlt jemand den Enable-Banking-Schlüssel**, kann er deine Konten lesen, bis du die Freigabe beendest oder die Application löschst. Falls die Application Zahlungen anstoßen kann (das prüfen wir, §6 V17), könnte er eine Zahlung vorbereiten – ausführen kann sie nur deine Bestätigung mit Betrag und Empfänger in der DKB-App.
- **Alte Kopien von früher** (Time Machine, Schnappschüsse, heruntergeladene Sicherungen) enthalten Bank-PINs, Passwörter und TR-Sitzungen, falls du FinTS, DKB-Web, Trade Republic oder E-Mail früher eingerichtet hattest. Eine noch gültige TR-Sitzung könnte handeln. Deshalb änderst du diese Zugangsdaten einmal; `kassensturz check` bleibt rot, bis du das am Mac bestätigst (§4.8).
- **Gibt es weitere Benutzer, Gastzugang, Docker oder virtuelle Maschinen auf dem Mac**, können deren Programme sich als Kassensturz ausgeben, solange Kassensturz nicht läuft, oder es direkt ansprechen. Mit dem Unix-Socket (§6 V15) geht das nicht; ohne ihn bleibt dein Passwort die Hürde. Die Selbstprüfung warnt.
- **Ein bösartiges Update**, das du selbst freigibst und das die Prüfungen nicht erkennen, könnte Daten ausleiten. Fremde .command-Dateien nie öffnen.
- **Ein schwaches Kassensturz-Passwort** könnte aus einer gestohlenen Sicherung offline erraten werden. Alte Sicherungsversionen in Time Machine oder iCloud bleiben mit dem Passwort lesbar, das damals galt.
- **Exportierte CSV-Dateien** sind unverschlüsselt.
- **Mit IBAN und Namen** können Betrüger Lastschriften einreichen, ganz ohne Kassensturz (deine IBAN steht auf jeder Rechnung). Kassensturz warnt bei einem neuen Lastschrift-Gläubiger; zurückholen kannst du sie 8 Wochen lang, ohne Mandat 13 Monate.
- **Texte von Fremden** (Verwendungszweck, Händlername) erscheinen in deiner Umsatzliste. Sie sind als „Text des Absenders" markiert, können aber trotzdem Lügen enthalten.
- **Das Gemeinschaftskonto** enthält auch die Daten deiner Freundin. Zeig ihr die Regeln 1, 2 und 9.
- **Ist der Mac aus, im Ruhezustand oder abgemeldet**, ist Kassensturz nicht erreichbar. Das ist gewollt.
- Einige Annahmen über Enable Banking, iOS, macOS und Tailscale sind nur „wahrscheinlich" und werden am echten Gerät geprüft (§6). Fällt eine durch, steht dort, was stattdessen gilt.

### 1.4 Deine Regeln

1. **Bestätige in der DKB- oder TR-App nie etwas, das du nicht gerade selbst ausgelöst hast.** Bei der Kassensturz-Freigabe zeigt die DKB-App nur einen **Zugriff auf Kontoinformationen**, nie einen Betrag, einen Empfänger oder eine Überweisung. Steht dort ein Betrag: **ablehnen**, dann Notfall-Sperre. Kassensturz bietet die Freigabe nur in den letzten 14 Tagen vor Ablauf an; eine Aufforderung zu einem anderen Zeitpunkt ist falsch.
2. **Kassensturz fragt nie nach PIN, TAN, SMS-Code oder Bank-Passwort.** Fragt „Kassensturz" danach, ist es nicht Kassensturz: nichts eingeben, Notfall-Sperre.
3. **Mac:** FileVault an, Bildschirmsperre sofort, keine automatische Anmeldung, **keine weiteren Benutzer und kein Gastzugang**, Time-Machine-Backup verschlüsselt.
4. **iPhone:** „Schutz für gestohlene Geräte" an; Mitteilungsvorschau für Kassensturz auf „Wenn entsperrt".
5. **Tailscale:** nur dein eigenes Konto, mit Zwei-Faktor-Schutz und Tailnet Lock. Auf der Mac-Adresse nichts anderes freigeben (kein weiteres `tailscale serve` oder `funnel`), den Mac mit niemandem teilen.
6. **Kassensturz-Passwort:** mindestens 12 Zeichen, nirgends sonst verwendet (auch nicht in der Testversion), nur im iCloud-Schlüsselbund.
7. **DKB-Passwort im iCloud-Schlüsselbund speichern.** Bietet Safari es auf einer „DKB"-Seite nicht an, ist es nicht die DKB.
8. **Updates nur mit `update-mac.command`.** Nie eine .command-Datei öffnen, die dir jemand schickt, und nie eine alte Kassensturz-Version starten.
9. **Banken, Kassensturz und Enable Banking rufen nie an** und schicken keine Links zum Bestätigen. Das gilt auch für deine Freundin.

### 1.5 Notfall

| Was ist passiert? | Sofort | Danach |
|---|---|---|
| iPhone verloren oder gestohlen | Auf einem beliebigen Gerät `login.tailscale.com` öffnen → das iPhone entfernen. Ab da kommt es nicht mehr an den Mac. „Wo ist?" → als verloren markieren. | Am Mac: `kassensturz notfall`, dann `kassensturz geraete entfernen <name>`. Neues iPhone: in Tailscale anmelden, `kassensturz geraete hinzufuegen`. |
| Mac gestohlen | „Wo ist?" → sperren oder löschen. In Tailscale den Mac entfernen. Im Enable-Banking-Kontrollzentrum die Application löschen. Damit ist der Schlüssel wertlos. | Daten sind durch FileVault geschützt, wenn der Mac aus oder gesperrt war. |
| Verdacht auf Schadsoftware am Mac | In der App „Notfall-Sperre". Im Enable-Banking-Kontrollzentrum die Application löschen. | Mac prüfen oder neu aufsetzen. Kassensturz-Passwort und Mac-Passwort ändern. Neue Application anlegen. |
| In der DKB-App steht ein Betrag oder Empfänger, oder eine Anfrage kam, ohne dass du etwas ausgelöst hast | **Ablehnen.** In Kassensturz „Notfall-Sperre". | DKB informieren. Am Mac `kassensturz check`. |
| „Kassensturz" fragt nach PIN, TAN oder Code | **Nichts eingeben.** Notfall-Sperre. | Am Mac `kassensturz check`; Mac prüfen. |
| Hinweis „Neue Lastschrift von einem unbekannten Gläubiger" | Prüfen, ob du sie kennst. | Falls nicht: bei der DKB zurückholen (8 Wochen, ohne Mandat 13 Monate) und melden. |
| Notfall-Sperre meldet „Bankfreigabe nicht beendet" | Passwort eingeben, wenn die App danach fragt, oder im Enable-Banking-Kontrollzentrum die Application löschen. | — |

---

## 2. Threat model

**Assets.** A1: the ability to move money or trade (after this plan Kassensturz holds none, and must not train or prime the owner to give it away). A2: financial data (balances, bookings, holdings, contracts, the partner's joint-account data). A3: credentials Kassensturz holds (app password hash, vault key, Enable Banking private key and session, VAPID key, backup private key, wallet token hash, session tokens). A4: integrity of the data and of what the app tells the owner. A5: availability.

**Trust boundary.** Trusted: the owner, his unlocked Mac user session, his iPhone while it is in his hand, Apple's OS security, the regulated AISP (Enable Banking) for data in transit, Tailscale for name resolution and certificates (stated as a residual risk). Not trusted: everything on the network, other tailnet nodes, other macOS users and containers on the Mac, web pages, text chosen by third parties (purpose texts, merchant names, provider error messages), file contents, dependencies beyond the pinned lockfile, new program versions until checked.

| # | Attacker | What they could get today | Mitigation in this plan | Residual risk |
|---|---|---|---|---|
| T1 | **Lost/stolen iPhone, locked**, passcode unknown | PWA cookie (90 days); a forensic extraction could lift cookie plus Tailscale node key | No financial data on the phone (§3.12). 30-day session plus 5-minute idle lock (§3.7). Owner removes the device in Tailscale and in `kassensturz geraete` (§1.5). | A forensic attacker with cookie and node key must still guess the app password online, which the throttle limits. Low. |
| T2 | **Stolen iPhone with known passcode / grabbed unlocked** | Full read for 90 days, CSV and full DB download, connection changes | Idle lock; autofill behind Face ID, with Stolen Device Protection biometrics away from familiar places (*likely*). No export, no password change and no backup in the app (§3.7, §3.13). Step-up for connection changes and new push devices. Kill switch: Tailscale admin console, Notfall-Sperre. | If the thief gets past the keychain, he reads the overview screen by screen until the device is removed. No export, no money movement. |
| T3 | **Stolen Mac, powered off** | Nothing if FileVault is on; otherwise the plaintext DB and `.vaultkey` | FileVault mandatory, blocked mode without it (§3.9). No key file (§3.10). | Low. |
| T4 | **Stolen Mac, sleeping or at the lock screen** | Same as T3 plus a running process | Immediate lock on wake (owner setting, checked best effort). Owner removes the Mac from Tailscale and deletes the EB application (§1.5). | Hardware attacks out of scope. Low. |
| T5 | **Mac used or stolen while logged in and unlocked** | Everything the user can read | Short display sleep and immediate lock (§4.1). Nothing money-capable stored. Notfall-Sperre from the phone. | **Full data leak possible.** No money movement through Kassensturz. |
| T6 | **Malware running as the owner on the Mac** | DB, keychain item, program code; it can change the UI, e.g. swap the consent link | Nothing money-capable stored. Backups independent of the keychain (§3.13). Self-check detects config changes. Owner rule 1: an AIS consent never shows an amount, so a swapped payment approval is recognisable in the DKB app. | **Full data leak possible.** The sandbox (§3.22) does not help: the plist and profile are user-writable. Malware can also attack the owner's banking outside Kassensturz. |
| T7 | **Another device of the owner's Tailscale user** (old iPad, work laptop, a NAS joined with an auth key, a node added after an IdP takeover) | The login page; a lookalike on another `*.tailX.ts.net` host where iCloud Keychain may offer the password (*likely*, V22) | **Device allowlist:** only pinned devices pass the gate, by Tailscale IP mapped to a pinned StableID (§3.5). New nodes of the owner → warn. Tailnet Lock MUST (§4.2). Device approval. Passkeys bound to the exact host SHOULD (§3.6). | A phished password is useless from an unpinned node. Without passkeys, the owner can still be phished on a lookalike host. |
| T8 | **Someone on the same Wi-Fi** | WLAN mode: plain HTTP, sniffable password and cookie | No network listener; WLAN mode removed (§3.5). WireGuard. macOS firewall on. | None from Kassensturz. |
| T9 | **The internet** | Nothing unless Funnel, a TCP forward or a port forward is set | Socket or loopback only. Funnel removed in the tailnet policy, rejected per request, and any Funnel entry, TCP handler or extra handler on the host blocks the app within 60 s; an unverifiable serve state also blocks (§3.5, §4.7). | The machine name is in public CT logs (*verified*); a neutral name hides the purpose. |
| T10 | **Malicious bank text, CSV, Shortcut payload** (rendering) | XSS if rendering slipped; resource exhaustion | Escaping `html` template (audited), strict CSP (§3.8), a test that pins every raw HTML sink, size caps (§3.16), formula neutralisation, parameterised SQL. | A new escaping bug would be contained by the CSP. Low. |
| T11 | **Malicious web page on the phone or the Mac** | CSRF, DNS rebinding, reading responses | `X-Kassensturz` header plus Origin check; `SameSite=Strict` `__Host-` cookie; exact Host pinning; no CORS; `frame-ancestors 'none'` (§3.7, §3.8). | None found. |
| T12 | **Compromised dependency, malicious update, GitHub takeover, installer pipe** | Code execution as the owner: data read, exfiltration, reading the owner's other money sessions | Fewer dependencies. `uv sync --locked --no-install-project` (no build backend runs). Pinned uv tarball with hash. Signed, newer tags only; the installed version's guard-rail scan runs against the new tree first (§3.17). Sandbox limits what a compromised process can read (§3.22). Outbound allowlist in Kassensturz's own HTTP layer (§3.16). | A malicious change that passes the scan and that the owner approves can leak data (inside the sandbox: Kassensturz's own data). Never money without the owner's SCA. |
| T13 | **Tailscale** (coordination server, DERP, ts.net DNS, cert issuance) | Without Tailnet Lock: inject a node, or give the Mac's address a different key and intercept the phone's TLS with a valid certificate | WireGuard end-to-end; Tailnet Lock MUST and blocking when off (§4.2, §4.7). | Tailscale controls MagicDNS and the `ts.net` zone; a compromised coordination server could still point the name elsewhere and obtain a certificate. Optional CT monitoring by the owner detects new certificates. Metadata is visible to Tailscale. |
| T14 | **Enable Banking, or a thief of the EB key** | All AIS data; with the key, reads until consent expiry; possibly a payment *initiation* through EB's own `/payments` if the app has PIS (*unsure*) | Restricted production app, accounts linked in the Control Panel (*likely*). Key generated on the Mac, never a file (§3.3). Self-check of the application's capabilities (§3.4, V17). Revoke via `DELETE /sessions/{id}` and by deleting the application. | EB sees the data. A payment would still need the owner's SCA with amount and payee (dynamic linking, *verified*), which rule 1 covers. |
| T15 | **Apple** (Web Push, iCloud) | Push metadata; iCloud Drive files | Content-free push (§3.11). iCloud Apple Pay file removed (§3.15). No export in the app. | Push timing. iCloud copies of `.kbak` files are ciphertext. |
| T16 | **Old copies**: Time Machine, APFS snapshots, exported `kassensturz-backup-*.sqlite`, temp copies | Old DBs with the FinTS PIN, DKB password, TR PIN and session cookies (which can still trade until TR expires them), IMAP password (mailbox → password resets → PayPal pulling via SEPA), plus `.vaultkey` if auto-unlock was ever on | Migration in `kassensturz setup` decrypts the old state once to print a concrete per-credential to-do list, then wipes (§3.2). The `migration` check stays red with a weekly push until the owner confirms each change in the Terminal. A new password must differ from the old one. Installer offers to delete local snapshots. | Old Time Machine backups keep old data until deleted; the credential changes make the secrets useless. Until then, a stolen TM disk can be dangerous. |
| T17 | **Approval priming and consent-renewal swap** (fake "confirm in your bank app" UI, a swapped consent link, a lookalike page, a fake push) | Today Kassensturz's syncs ask for app approvals and TANs regularly | Prompt UI deleted, guard-rail tests forbid it (§3.2). Renewal offered only in the last 14 days or with no valid consent, decided by the server's own state (§3.4). Service worker shows only fixed texts (§3.11). Owner rules 1, 2, 7, 9. | A compromised Mac (T6) or EB could still show a fake renewal; recognising an amount in the DKB app is the last line. |
| T18 | **A stolen session leaves persistence** (push subscription, wallet token) | Both survived logout-everywhere (*verified*, audit) | Endpoint allowlist; subscriptions bound to sessions and wiped on logout-everywhere and Notfall-Sperre; adding a push device needs step-up and notifies the other devices; wallet token stored as a hash (§3.11, §3.15). | None known. |
| T19 | **Other local software on the Mac**: other macOS users, guest, Docker containers, VMs, dev servers, an old Kassensturz copy | Bind the port while Kassensturz is down and phish the password on the genuine origin; forge all gate headers on loopback | Unix socket in a 0700 directory, no TCP listener (§3.5, if V15 holds). Otherwise a dedicated port no old copy or demo uses, listener PID check, exit on a taken port. Self-check warns about other users, guest, Docker, VMs. Old copies moved to the Trash by the installer. | In the TCP fallback, local software of another user can impersonate Kassensturz while it is down, and only the password protects against local header forging. |
| T20 | **Third-party text inside the trusted overview** (1-cent transfer with a "hotline" text, crafted merchant names, EB error text) | Shown verbatim in Hinweis titles and error messages | Fixed Hinweis titles and error texts; third-party text only in labelled fields; a Hinweis for tiny incoming transfers with text (§3.23). | The owner still sees sender texts in the booking list, labelled. |
| T21 | **Leaked IBAN and name → SEPA direct-debit fraud** | Full IBANs and names of owner, partner and counterparties in API responses | Masked IBANs in the API, explicit field allowlists, no owner address; a Hinweis and generic push for debits from a new creditor ID (§3.23). | IBANs are semi-public anyway. Fraudulent debits are refundable (8 weeks; 13 months without mandate) only if noticed. |
| T22 | **An old program version on the migrated data** (habit, "the new version is broken, start the old one", an old tag) | Old code re-offers PIN forms, a LAN bind, plaintext backups and TAN relay | `connections.secrets` column dropped, so old code cannot store a secret; old copies and LaunchAgents moved to the Trash; old code is not behind `tailscale serve` (socket or a new port); updates refuse older tags (§3.2, §3.17). | An old copy the installer did not find could still serve data on the LAN if started; it cannot store a bank credential. |
| T23 | **Backup theft** (unencrypted TM disk or NAS, iCloud) | Today: plaintext DB downloads | Backups encrypted to a key pair whose private half is wrapped only by the app password; no vault key, no EB key, no session in backups; re-encrypted on password change (§3.13). Self-check warns on an unencrypted TM destination. | Offline guessing of the app password; old file versions in TM/iCloud keep the old password. |
| T24 | **Code inside Kassensturz reaching the owner's other money sessions** (browser cookies of a broker or PayPal, SSH keys, GitHub tokens) | Everything in the home folder outside TCC | Process sandbox: deny by default, allow only program, runtime, data and backup folders and named CLIs; outbound TCP 443 only (§3.22). | Depends on `sandbox-exec` (deprecated, V18). |

---

## 3. Architecture decisions

### 3.1 Data sources (one decision per source)

| Source | Decision | Credential stored | Can it move money or trade? |
|---|---|---|---|
| DKB Girokonto | **Enable Banking AIS** (production app, restricted mode). Primary path. | EB application private key (vault) + EB session id (vault) | No. AIS consent only (`access.valid_until`); no PIS code path; a payment would need the bank's SCA with dynamic linking. |
| DKB Gemeinschaftskonto | Enable Banking AIS if DKB returns it when linking accounts in the EB Control Panel (*unsure*); otherwise **CSV import** from DKB web banking. | Same as above, or none | No. |
| DKB Visa | **CSV import** (DKB 2023 format, already parsed). Check once whether EB lists a CARD account; use it if so. Never fall back to storing DKB web or FinTS credentials. | None | No. |
| Trade Republic Verrechnungskonto | **CSV import only** of the TR "Transaktionsexport". No EB connection for TR: its consent flow would train entering the TR phone number and PIN on a redirected page every 90 days (§7, R12). | None | No. |
| Trade Republic Depot | **CSV import** of the TR Transaktionsexport; holdings computed from the trade history (SHOULD, `tr-csv-holdings`). Values: last known price from the export or manual entry. | None | No. |
| Kassenbelege per E-Mail | **Off in Weg 1.** The IMAP connector is deleted; existing receipts stay; the parsing helpers move to `engine/receipts.py`. A later re-enable is a separate decision. | None | — |
| Apple Pay | **Shortcut webhook** `POST /api/hooks/wallet/<token>` through the tailnet. Write-only. The iCloud Drive text file is removed in mac mode (§3.15). | Token **hash** only | No. Integrity only (A4). |
| Manual accounts, CSV from other banks | Unchanged. | None | No. |

### 3.2 Removing money-capable code: code removal, not a flag

**Decision: delete the code.** Delete `kassensturz/connectors/fints_dkb.py`, `kassensturz/connectors/dkb_web.py` and `kassensturz/connectors/traderepublic.py`, and the IMAP connector class plus its network code in `kassensturz/connectors/email_imap.py`. Remove them from `sync.CONNECTORS`. Remove the `fints` and `websockets` dependencies and the `dkb-web` extra from `pyproject.toml`, and re-lock `uv.lock`. Remove the `.dkb-web` handling in `start.command`.

**Delete the approval and TAN prompt machinery too (MUST).** `Job.waiting`, `Job.done_waiting`, `Job.ask`, the `prompt` field in `/api/jobs`, `POST /api/jobs/{id}/answer`, and the prompt branch in `kassensturz/web/lib/jobs.js` (the "DKB-App öffnen … Warte auf deine Bestätigung" sheet, the `<img>` "TAN-Grafik", the `autocomplete="one-time-code"` input). Years of syncs taught the owner that Kassensturz legitimately asks for these; any code that can publish a job prompt could otherwise phish a TAN, an approval or an SMS code.

**Why not a build flag:** a flag leaves money-capable code and its dependencies installed and one environment variable away. "By construction" needs the code to be absent. The git history keeps it.

**Guard rails (tests in `tests/test_security_model.py`, MUST):**
- `test_only_read_only_connectors`: `set(CONNECTORS) == {"enablebanking"}`.
- `test_no_money_moving_code`: scans `kassensturz/**/*.py` for forbidden imports (`fints`, `dkb_robo`, `selenium`, `websockets`, `pytr`, `imaplib`, `smtplib`) and tokens (`/payments`, `simpleCreateOrder`, `sepa_transfer`, `sepa_debit`, `createSavingsPlan`, `payout`, `cancelOrder`, `def ask`, `.waiting(`, `EPC069`, `GiroCode`, `BCD\n`).
- `test_no_prompt_ui`: scans `kassensturz/web/**` for `one-time-code`, `\bTAN\b` (case-sensitive, so "Tankstelle" passes), `photoTAN`, `/answer`, `prompt.kind`, bank-app URL schemes, and `-App öffnen` outside the consent sheet in `pages/verbindungen.js`.
- `test_lockfile_has_no_banking_write_libs`: `uv.lock` contains no `fints`, `sepaxml`, `mt-940`, `dkb-robo`, `seleniumbase`, `selenium` or `curl-cffi`, and `websockets` is no direct dependency.
- These tests are also the update gate: `update-mac.command` runs the **installed** copy of them against a new tree (§3.17).

**Migration of existing installations (MUST).** It runs only inside `kassensturz setup` in the Terminal, never at server start. Until it has run, a mac-mode server stays in blocked mode `migration` and serves no data. Steps, idempotent, in one transaction where SQLite allows:
1. The installer has stopped any running old server and old LaunchAgent (§4.5).
2. Ask for the **current** password and unwrap the old vault (or use `.vaultkey` if present). Decrypt each removed connection's `secrets` and `state` once, in memory, only to build the owner's to-do list: per type the concrete action (FinTS or DKB web → change the DKB password and PIN; Trade Republic → the session cookie's expiry date if parseable, "in der TR-App alle Geräte und Web-Sitzungen abmelden, PIN ändern", V20; IMAP → the mail host, "App-Passwort widerrufen", "PayPal und andere Dienste mit dieser Adresse: Zwei-Faktor an"). Print types, dates and hosts only, never secret values. Record `had_keyfile` if `.vaultkey` existed (then every item is urgent, because Time Machine may hold the key next to the DB).
3. For every `connections` row whose `type` is not `enablebanking`: wipe `secrets` and `state`, detach its accounts (`accounts.connection_id = NULL`), delete the row and its `sync_log` rows.
4. Move the remaining EB blobs to a new column `connections.vault_blob`, then `ALTER TABLE connections DROP COLUMN secrets` (SQLite 3.35+, *likely* in the uv-managed Python) and raise `user_version`. Old program code skips migrations below its own version and fails its INSERT, so it can never store a PIN again on this database.
5. Store `settings.security_migration = {date, removed: [types], had_secrets, had_keyfile, todos: [{id, text, done: false}]}`.
6. Delete `data_dir/.netzwerk`, `data_dir/.dkb-web` and `data_dir/.vaultkey`.
7. Clear all sessions and push subscriptions. Rotate the VAPID keys and the wallet token (hash only).
8. `PRAGMA secure_delete=ON` (on every connection from now on), then `VACUUM` and `PRAGMA wal_checkpoint(TRUNCATE)`.
9. Delete stale `kassensturz-backup-*.sqlite` files in direct subfolders of `tempfile.gettempdir()` older than one hour.
10. Ask for a **new** password (policy §3.6). Refuse it if it verifies against the old hash: old copies are protected only by the old password. Rotate the vault key, create the backup key pair (§3.13).

`kassensturz umstieg erledigt` walks through the open to-dos one by one ("Erledigt? ja/nein"). Only this command marks them done; there is no dismiss button in the app.

Acceptance: a fixture DB with one row of each removed type (secrets encrypted, a plaintext marker such as `+4917012345678` in `config`) → after migration no such rows exist, the marker bytes are absent from `.sqlite` and `-wal`, `connections` has no `secrets` column, an INSERT with a `secrets` column fails, accounts and bookings remain with `connection_id IS NULL`, the to-do list names each removed type, a new password equal to the old one is refused, a second run changes nothing, and the server answers 503 `migration` before the migration has run.

### 3.3 No credentials over the network

- The web API **never accepts a secret value**. `POST /api/connections` is removed. `PATCH /api/connections/{id}` accepts only `name` and `auto_sync`. Any `values` field returns 400.
- Enable Banking connections are created only in the Mac's Terminal: `kassensturz bank`. It **generates an RSA-4096 key pair itself**, stores the private key directly in the vault and writes only the public certificate (`~/Kassensturz-Daten/eb-zertifikat.pem`, harmless) for upload in the EB Control Panel (*likely* supported, V16). It then asks for the application id and makes one test call (`GET /aspsps`). The private key never exists as a file, so it cannot linger in Downloads, iCloud's "Zuletzt gelöscht", Time Machine or APFS snapshots.
- Fallback only if V16 fails (EB insists on browser-generated keys): download the `.pem` on the Mac into `~/Kassensturz-Daten/import/` (excluded from Time Machine); `kassensturz bank` reads it from there, overwrites and deletes it. Never on the iPhone.
- `kassensturz bank --weitere` adds a second DKB connection with the same key. `kassensturz bank --neuer-schluessel` replaces the key pair after a rotation or a restore.
- The redirect URL is not a setting. In mac mode it is always `https://<pinned-host>/api/eb/callback`.
- The web UI may: show status and consent expiry, start the consent (only in the renewal window, §3.4), sync, revoke the consent, rename, toggle auto-sync, and delete (with step-up). The manual "paste the URL" completion (`POST /api/connections/{id}/authorize/complete`) is removed; only the callback with a valid `state` completes a consent.

### 3.4 Enable Banking hardening

- **Path allowlist in `EBClient.call`** (MUST). Exact method plus an anchored regex: `GET ^/aspsps$`, `POST ^/auth$`, `POST ^/sessions$`, `GET|DELETE ^/sessions/{id}$`, `GET ^/accounts/{uid}/(balances|transactions|details)$`, `GET ^/application$`, where `{id}` and `{uid}` match `[A-Za-z0-9-]{1,64}` (no `.`, `%` or `/`, so a stored uid like `x/../../payments/abc` cannot normalise into a payment path). Anything else raises before any network I/O. `net.py` checks method and path again for the EB host, so a second HTTP client cannot get around it. Tests: `call("POST", "/payments")`, `call("POST", "/payments/x/submit")` and `call("GET", "/accounts/x%2F..%2F..%2Fpayments/balances")` raise; the `/auth` body has exactly the keys `access, aspsp, state, redirect_url, psu_type`, and `access` has exactly `valid_until`.
- **Production only, no payments.** Production app in restricted mode with the accounts linked in the Control Panel (*likely*). The self-check `eb_app` calls `GET /application` (*unsure*, V17): sandbox environment, an unexpected redirect URL, or any reported payment (PIS) capability that the Control Panel can switch off → block. If EB personal apps cannot exclude PIS at all, the check is `warn` and residual risk T14 applies as written.
- **Renewal window (MUST).** `POST /api/connections/{id}/authorize` returns 409 unless the server's own EB state shows no valid session, or a consent that expires within 14 days or has expired. The UI shows the button only then. Any other "please confirm" moment is by construction not from Kassensturz (owner rule 1).
- **Consent sheet text (MUST, in `verbindungen.js`):** "Bei dieser Freigabe zeigt die DKB-App nur einen Zugriff auf Kontoinformationen – nie einen Betrag, einen Empfänger oder eine Überweisung. Steht dort ein Betrag: ablehnen und hier die Notfall-Sperre wählen." The exact wording of the DKB screen is recorded in V17.
- **Consent length:** read `maximum_consent_validity` from `/aspsps` (180 days for DKB, *likely*). A Hinweis and a generic push go out 14 days before expiry. At expiry the sync stops with "Freigabe abgelaufen".
- **Authorization URL check:** the URL returned by `POST /auth` must be `https://` and its host must end in `.enablebanking.com` (*unsure*, V4). This stops bugs and stored-value tricks; it does not stop a compromised Kassensturz process (T6), which is why the DKB-screen rule exists.
- **`state`:** 128-bit random, single use, expires after 30 minutes, consumed only by the callback.
- **Callback page and errors:** fixed German messages chosen by `error` code. `EBError` maps EB responses to fixed German texts by HTTP status and EB error code; EB's own `message` and `error_description` go only to the redacted log, never to `last_error`, API errors or pages (§3.23).
- **Revoke ("Freigabe beenden"):** `DELETE /sessions/{session_id}`, then wipe `session_id`, `accounts`, `valid_until` and `auth_state`. Part of the Notfall-Sperre.
- **Pagination guard:** stop when a `continuation_key` repeats. Dedupe defensively when `entry_reference` and `transaction_id` are empty.
- **Rate:** clamp `sync_hours` to at least 6 (PSD2 RTS Art. 36(5): four unattended accesses per 24 hours).

### 3.5 Network: socket or loopback only, Tailscale Serve, device and identity gate

**Transport (MUST).**
- **Preferred: Unix socket.** If V15 shows that the installed `tailscale serve` can proxy to a Unix socket, uvicorn listens only on `~/Kassensturz-Daten/run/ks.sock` (directory 0700, socket 0600) and opens **no TCP port**. Publishing: `tailscale serve --bg --https=443 unix:<absolute socket path>` (syntax *unsure*). Only processes of the owner's macOS user (and root) can connect; other users, Docker containers, VMs and old copies listening on 8484 cannot, and no TCP or Funnel-TCP forward can reach the app.
- **Fallback: dedicated loopback port.** `127.0.0.1:48484`, a port no old version, demo or Docker setup uses (they use 8484; the demo moves to 8585, §3.20). The serve target is the literal `http://127.0.0.1:48484`, never `localhost`. If the port is taken at start, the server exits with status 2 and logs it; SHOULD: a content-free push "Kassensturz konnte nicht starten" if the keychain item allows it. The self-check `bind` requires that the listener on the port is our own PID (`lsof` shows PIDs of the same user; a listener we cannot attribute is a fail).
- In every mode except the test instance, a non-loopback `--host` or `KASSENSTURZ_HOST` makes `kassensturz serve` print a German error and exit 2. `--cert` and `--key` go away. `start.command` loses the WLAN question.
- uvicorn runs with `proxy_headers=False`; Kassensturz resolves the forwarding headers itself, unit-testable with `TestClient(client=("127.0.0.1", 50000), base_url="https://<host>")`.

**What Tailscale Serve guarantees.** HTTPS ends at Tailscale on the Mac. `tailscale serve` strips and resets the `X-Forwarded-*` and `Tailscale-*` headers and keeps the original Host (*verified* in `ipn/ipnlocal/serve.go`). That is true only for web handlers: in TCP or TLS-terminated-TCP mode the client writes those headers itself. Hence the serve check below.

**Pinned values** (written by `kassensturz setup` from `tailscale status --json`, stored in `settings.tailnet`): `host` = `Self.DNSName` without the trailing dot; `owner_login` = the `LoginName` of `Self.UserID`; `self_ips` = `Self.TailscaleIPs`; **`devices`** = the list of allowed devices `{stable_id, name, ips}`. Setup lists the owner's nodes and asks which ones may use Kassensturz (default: the iPhone only). `kassensturz geraete` lists them; `kassensturz geraete hinzufuegen` and `kassensturz geraete entfernen <name>` change the list, only in the Terminal. The Mac itself is **not** on the list by default (browser extensions could read the page, §7 R26); adding it prints the warning and the advice to use Safari's "Zum Dock hinzufügen" web app (V19).

**Network gate** (a middleware that runs first; MUST in mac mode). A request is served only if all of these hold, otherwise 403 with an empty body:
1. The connection arrived on our Unix socket, or (fallback) the TCP peer is loopback.
2. `Host` equals the pinned host (no port, case-insensitive).
3. `X-Forwarded-Proto` equals `https`.
4. `X-Forwarded-For` holds exactly one address, and it belongs to a pinned device (or to `self_ips` if the Mac is pinned).
5. No `Tailscale-Funnel-Request` header (any casing, `_` variants included).
6. `Tailscale-User-Login`, decoded if RFC 2047 Q-encoded, equals the pinned owner login. Exception only when the Mac is pinned and the client address is one of `self_ips` and V1 shows that local traffic carries no identity.
7. The last successful `serve` check (below) is younger than 2 minutes. Otherwise 503 `{"blocked": "serve_unverified"}`.
8. Not in blocked or remote-locked mode (503 or 423 with a reason code).

Conditions 2–6 are only as trustworthy as whatever connects: a process that can open the socket (the owner's user) or the loopback port (any local user or container in the fallback) can write them. Then only the app password protects. This is stated in §1.3 and is why the socket is preferred.

Only `GET /api/health` is answered for a direct local connection **without** forwarding headers (`{"ok": true}`, nothing else); the CLI uses it.

**Serve check (every 60 s and at start, MUST).** `tailscale serve status --json` must show exactly one handler for our host: web, `<host>:443`, path `/`, target our socket (or `http://127.0.0.1:48484`). Block when: any other handler exists on our host name (another path such as `/dev`, or another port — cookies are not port-isolated), any TCP or TLS-terminated-TCP handler exists anywhere, any handler on any host targets our socket or port, any `AllowFunnel` entry is true, or the output cannot be read or parsed. A second handler on the same origin would run script with the owner's cookie outside Kassensturz's CSP and could leave a service worker behind (§3.12).

**Device check (every 60 s).** Each pinned device's StableID must still hold its pinned IPs, and no pinned IP may now belong to another node; otherwise block until `kassensturz geraete` is run. A new node of the owner's user that is not pinned → warn ("Neues Gerät in deinem Tailscale: <name>").

Tests (MUST): a request missing any single condition gets 403; Funnel header → 403 with a valid identity; Host `attacker.tail1234.ts.net` → 403 (audit probe); an unpinned tailnet IP with a valid identity → 403; IPv6 tailnet client of a pinned device OK; a serve check older than 2 minutes → 503; a serve JSON fixture with a `/dev` path, a TCP handler or a Funnel entry → block; `/api/health` from a bare local connection OK and not from a tailnet client; `serve --host 0.0.0.0` exits 2.

### 3.6 Login

- **First factor is the network** (a pinned device of the owner, §3.5). **Second is the app password.** Both are always required.
- **Password policy (MUST):** at least 12 characters, at most 1024; rejected if it appears (case-insensitive) in the bundled list of the 10,000 most common passwords (`kassensturz/data/common-passwords.txt`, SecLists, MIT) or contains "kassensturz". An existing shorter password still logs in, but blocked mode `password_change` holds until `kassensturz passwort` is run on the Mac.
- **Setting, changing and resetting only in the Terminal (MUST in mac mode):** `kassensturz setup`, `kassensturz passwort` and `kassensturz reset-password` read the password twice with `getpass`. `POST /api/auth/setup` and any password-change endpoint return 403 in mac mode ("Am Mac: Terminal → kassensturz passwort"). A thief with the phone cannot lock the owner out or re-key future backups. Setup warns: "Nicht dasselbe Passwort wie in der Testversion."
- **Face ID:** iCloud Keychain password autofill; hidden `username` field with the fixed value `kassensturz` and `autocomplete="username"`, password with `autocomplete="current-password"`.
- **Passkeys (WebAuthn): SHOULD, next after the MUSTs** (was [P2]). RP ID = the exact pinned host, so a lookalike on another `*.tailX.ts.net` host cannot use it, unlike password autofill, which may match the whole tailnet domain (V22). Use `py_webauthn`, pinned in `uv.lock`.
- **Throttle:** per pinned device (the `X-Forwarded-For` address must belong to one, so it cannot be rotated) and a global cap of 60 failures per 15 minutes. Check `Content-Length` before reading and cap the stream at 4 KB. SHOULD: after 10 failures within 15 minutes, a generic push "Ungewöhnlich viele Fehlversuche bei der Anmeldung".
- `/api/auth/state` returns only `setup`, `logged_in`, `locked`, `blocked` (reason code or null) and `test_instance`.

### 3.7 Sessions, idle lock, step-up, cookies

- **Cookie:** in mac mode `__Host-ks_session` with `Secure; HttpOnly; Path=/; SameSite=Strict`, no `Domain`, `Max-Age=2592000` (30 days). If Strict fails in the home-screen PWA (V6), switch to `Lax`; header and Origin checks keep CSRF closed. Dev and test-instance keep `ks_session`.
- **Server-side session record:** `{created, seen, last_auth, step_up_at, label, device, push_endpoint}`. Session tokens stay stored as SHA-256 hashes.
- **Idle lock (MUST), server side:** if `now - seen > 5 min`, every data endpoint returns 401 `{"locked": true}`. **`seen` is updated only by requests carrying `X-Kassensturz-Activity: 1`**, which the client sets only on user-initiated requests, never on `/api/jobs*`, `/api/auth/state` or any polling or auto-refresh. An open tab or a 1-second job poll can therefore not keep a session alive. `POST /api/auth/unlock` checks the password and sets `seen` and `last_auth`. SHOULD: minutes configurable (1–15); lengthening needs step-up.
- **Idle lock (MUST), client side:** the client tracks the last real input (pointer, touch, keyboard). After 5 minutes, and on `visibilitychange` to visible or `pageshow` when more than 5 minutes have passed, it wipes the view DOM and all in-memory data **before** removing the privacy cover, then shows the unlock form. A PWA resumed from the app switcher hours later shows nothing readable.
- **Device session maximum:** 30 days, then a full login.
- **Step-up (MUST):** `now - step_up_at ≤ 120 s`, otherwise 403 `{"step_up": true}`; the client asks for the password (Face ID), calls `POST /api/auth/confirm`, retries once: EB authorize, delete and rename; regenerating the Apple Pay link; switching on amounts in push texts; adding a push device; lengthening the idle lock; bulk deletes; deleting a connection together with its data.
- **Not available over the network at all:** password change, full CSV export, backups, adding devices, lifting the Notfall-Sperre (Terminal only).
- **No step-up for protective actions:** logout, logout everywhere, revoking a session or push device, EB revoke, Notfall-Sperre.
- **Session list (MUST):** devices with label, pinned tailnet device name, last use and "Abmelden".
- **Logout everywhere:** delete all sessions and all push subscriptions; rotate the wallet token (checkbox, default on).
- **CSRF:** every non-GET/HEAD request under `/api/` except `/api/hooks/` needs `X-Kassensturz: 1` **and** an `Origin` equal to `https://<pinned-host>` when present. No CORS. No state-changing GETs (`GET /api/wallet` and `GET /api/push` create nothing).
- **Deep links after login:** restored only if the hash starts with `#/` and matches a known route.

### 3.8 Security headers and CSP

On every response, including `sw.js` and the EB callback page (MUST):

```
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=(), bluetooth=(), serial=(), hid=()
Cross-Origin-Opener-Policy: same-origin
Cross-Origin-Resource-Policy: same-origin
Strict-Transport-Security: max-age=31536000        (only when X-Forwarded-Proto is https; no includeSubDomains, no preload)
Cache-Control: no-store                            (all /api/ responses)
```

- `style-src 'unsafe-inline'` stays because the UI uses `style` attributes. Scripts stay strict: remove the inline `onclick` handlers (`web/app.js:168`, `web/app.js:247`); the redesign must not add any.
- `img-src data:` stays for charts; the prompt UI that could show a `data:` TAN image is deleted (§3.2).
- A test pins the allowlist of `raw(`, `innerHTML` and `insertAdjacentHTML` call sites in `web/**`; a new unescaped sink fails CI.
- `POST /api/auth/logout`, logout everywhere and the Notfall-Sperre respond with `Clear-Site-Data: "cache", "storage"` (V8); the client also wipes (§3.12).

### 3.9 Encryption at rest

**FileVault is mandatory (MUST).** At start and every 10 minutes the server runs `/usr/bin/fdesetup status`. Unless the output contains `FileVault is On.`, blocked mode.

**What Kassensturz encrypts itself:** the vault (`connections.vault_blob`: EB private key, EB session) and the VAPID private key: Fernet with a random 256-bit vault key, wrapped by scrypt(password). Backups use their own key pair (§3.13).

**Stored only as hashes:** the wallet token, session tokens, the app password.

**Decision on whole-database encryption: no, not in this plan.** SQLCipher adds a fragile native dependency. App-level whole-file encryption would need its key on the same Mac for unattended syncing (login keychain), readable by malware as the owner (§3.10), so the gain over FileVault is limited to file grabbers and backup disks, which are covered by the Time Machine exclusion, encrypted backups and no plaintext credentials. Revisit only for a signed app with a Secure Enclave key.

**Other at-rest measures (MUST):**
- `PRAGMA secure_delete=ON` on every connection. `VACUUM` after migration, connection deletion and `reset`. `wal_checkpoint(TRUNCATE)` on shutdown.
- Permissions 0700 (dirs) and 0600 (DB, WAL, SHM, logs, backups, socket). The plist sets `Umask` 077. The self-check verifies them.
- `tmutil addexclusion ~/Kassensturz-Daten` (*likely* without root, V14); verified with `tmutil isexcluded`.
- `sync_log.message` stores the friendly German message, never `str(exc)`.

### 3.10 Vault key and auto-unlock policy

- **No key file (MUST).** `data_dir/.vaultkey` is never written or read; the migration deletes it.
- **Mac mode:** the vault key lives in the **login keychain** (service `Kassensturz Tresor`, account = the macOS user), written through `/usr/bin/security -i` with the command on **stdin** (never argv), read with `security find-generic-password -s … -a … -w` (V9). The LaunchAgent runs in the Aqua session, where the login keychain is unlocked.
- **Honest limit:** any process of the same user can read this item without a prompt. It holds only the key to a read-only bank consent and the VAPID key. **Backups do not depend on it** (§3.13), so a cracked copy of the keychain from Time Machine does not open them.
- **Switching it** happens only in the Terminal: `kassensturz auto-entsperren an|aus`. No web toggle.
- **Key rotation (MUST):** on password change, auto-unlock off, migration and `kassensturz entsperren`: new vault key, re-encrypt every `vault_blob` and the VAPID key in one transaction, wrap with the (new) password, update the keychain item. Test: the old key decrypts nothing afterwards.
- **Dev mode:** vault key in memory only.

### 3.11 Push notifications

- **Server sends kinds, not texts (MUST).** `push.send(kind, url, amount_cents=None)`. The payload carries `kind`, `url` and, only when `push_details` is on and the subscription is confirmed (below), an integer `amount_cents`. No free text is ever sent.
- **The service worker shows only its own texts (MUST).** `sw.js` holds the table: title always "Kassensturz"; insight → "Neuer Hinweis", weekend note → "Deine Wochenend-Übersicht ist da", consent expiry → "Bankfreigabe bald erneuern", failed logins → "Ungewöhnlich viele Fehlversuche bei der Anmeldung", security check → "Sicherheitsprüfung braucht dich", new push device → "Neues Gerät für Mitteilungen angemeldet", new creditor → "Neue Lastschrift von einem unbekannten Gläubiger", start failure → "Kassensturz konnte nicht starten", test → "So sehen Mitteilungen aus". An unknown or missing kind shows "Neuer Hinweis". `title` and `body` in a payload are ignored. With an amount it formats the number itself ("Neuer Hinweis: 49,99 €"). Someone who holds an old VAPID key and an old subscription can therefore not put his own words on the lock screen. This applies to every push the redesign adds.
- **Amounts opt-in:** `push_details` default off; switching on needs step-up.
- **URL:** the payload `url` must match `^/#/[A-Za-z0-9/_?=&.%-]*$` on the server; `sw.js` resolves it against `self.location.origin` through an exported `safeTarget()` and opens it only if same-origin with path `/`, else `/#/start`.
- **Endpoint allowlist (MUST):** only `https://` endpoints on `web.push.apple.com`, `fcm.googleapis.com`, `updates.push.services.mozilla.com` or `*.notify.windows.com`.
- **Binding and new devices:** every subscription stores its session id and is deleted with it; logout everywhere and Notfall-Sperre delete all. Adding a subscription needs step-up and sends "Neues Gerät für Mitteilungen angemeldet" to the existing ones. A new subscription receives no amounts until it is confirmed on the Sicherheit page.
- **Stale subscriptions (MUST, client):** on every app start the client compares `subscription.options.applicationServerKey` with the public key from `GET /api/push` and asks `POST /api/push/check {endpoint}` whether the server knows it; if either fails it calls `subscription.unsubscribe()`. `enablePush()` always unsubscribes before subscribing. After the migration the old subscription (still valid at Apple for the old VAPID key) is removed the first time the owner opens the new app (to-do item in §4.8).
- **Keys:** VAPID private key in the vault; rotated at the migration. Pushes only while the vault is unlocked.
- **iOS:** preview "Wenn entsperrt" (§4.4). Permission only from a button. Every push shows a notification inside `event.waitUntil()`.

### 3.12 What the phone stores (no offline snapshot)

**Decision: no financial data on the phone.** If the Mac cannot be reached the app shows "Mac nicht erreichbar" and the time of the last contact, nothing else.

MUST:
- `sw.js` caches only a **static allowlist** of shell paths and never `/api/`.
- All data under `/api/` with `Cache-Control: no-store`.
- Client storage allowlist: `localStorage` keys `ks-theme` and the stored deep-link hash. No IndexedDB. A test greps `web/**/*.js` for `localStorage.setItem`, `indexedDB` and `caches.open`.
- **Foreign service workers:** on every start `app.js` calls `navigator.serviceWorker.getRegistrations()` and unregisters any registration whose `scriptURL` is not exactly `<origin>/sw.js` or whose scope is not `/`.
- **Logout wipes:** unsubscribe push (server and browser), delete Cache Storage, clear `localStorage` and `sessionStorage`, unregister the service worker, reload. The server sends `Clear-Site-Data`.
- **Idle lock:** client-side wipe as in §3.7.
- SHOULD: on `visibilitychange` to hidden, a neutral cover (V11).

### 3.13 Backups and exports

- **`GET /api/export/backup` and `GET /api/export/transactions.csv` are removed (MUST).** No full data export exists over the network. The app shows "Export am Mac: Terminal → kassensturz export".
- **`kassensturz export <datei>`** (Terminal): CSV with formula neutralisation, file mode 0600, IBANs in full, a warning that the file is unencrypted.
- **Encrypted backups on the Mac (MUST):** daily at the first scheduler tick after 03:00 and on `kassensturz sicherung`. `~/Kassensturz-Sicherungen/kassensturz-YYYY-MM-DD.kbak` (0600; the folder is in Time Machine on purpose). Keep 14 daily and 12 monthly.
  - **Key:** at setup Kassensturz generates a **backup X25519 key pair**. The public key is stored in clear (`settings.backup.public_key`), so the unattended daily backup needs no secret. The private key is stored only wrapped by scrypt(app password). **Neither the vault key nor the keychain is involved**: a backup is exactly as strong as the app password, not the weaker of the app password and the Mac login password.
  - **Format:** a JSON header (`format`, `version`, `created`, `key_id`, an ephemeral X25519 public key, scrypt parameters and salt, the password-wrapped backup private key, a 96-bit nonce), followed by AES-256-GCM ciphertext under a key derived with HKDF-SHA256 from the X25519 shared secret. The plaintext is a consistent in-memory copy (SQLite backup API into `:memory:`, `Connection.serialize()`), so no plaintext touches the disk. Only `cryptography`.
  - **Excluded:** `sessions`, `push_subscriptions`, `pushed_keys`, `security_migration`, the vault record, every `connections.vault_blob` (EB private key and session) and the VAPID key. After a restore the owner runs `kassensturz bank --neuer-schluessel` and gives a new consent.
  - **Password change (`kassensturz passwort`):** generate a new backup key pair, decrypt every retained `.kbak` with the old private key and re-encrypt it to the new one (atomic replace), then write a fresh backup. On `reset-password` the old password is unknown: old files stay under it, and `kassensturz check` lists them as "mit altem Passwort". Copies already in Time Machine or iCloud keep the old password (residual risk).
  - **Restore only in the Terminal:** `kassensturz wiederherstellen <datei>` asks for the password valid when the backup was made, verifies, stops the agent, replaces the DB atomically, starts it.
- The UI row "Komplette Sicherung" becomes: "Sicherungen legt der Mac jeden Tag verschlüsselt an. Letzte: <Datum>."

### 3.14 Logging

- `data_dir/logs/kassensturz.log`, rotating 1 MB × 3, mode 0600, level WARNING. launchd `StandardOutPath` and `StandardErrorPath` → `data_dir/logs/launchd.log`.
- **The redaction filter is attached to every handler** (the file handler and a stderr handler), not to the root logger: a filter on the root logger is skipped for records from child loggers such as `kassensturz.sync` (*verified* in a probe). uvicorn runs with `log_config=None` so its loggers propagate into these handlers. `sys.excepthook` and `threading.excepthook` log through `logging`; `logging.captureWarnings(True)`.
- Redaction: IBANs → `DE…1234`, anything after `/api/hooks/wallet/` → `…`, push endpoints → host only, EB account uids and continuation keys in URLs, `Bearer` tokens, cookie values, PEM blocks, 20+-character base64url runs → `[entfernt]`.
- Job tracebacks go only to the log. No access log. Never log request bodies.
- Test: records from `logging.getLogger("kassensturz.sync")` and `"uvicorn.error"` containing an IBAN appear redacted in both `kassensturz.log` and the stderr stream.

### 3.15 Apple Pay webhook

- **Token stored as hash (MUST):** `settings.wallet_token_hash = sha256(token)`, constant-time comparison. The full link is shown **once**, after "Link erneuern" (step-up). `GET /api/wallet` has no path.
- Behind the network gate (pinned devices only), 20 KB body cap, 60 requests per hour.
- **iCloud file path off in mac mode;** `wallet_file` cannot be set over the network; `tick()` imports only from inside the data dir.
- Fake events can only create Apple Pay rows and pending bookings (integrity, A4).

### 3.16 Outbound connections and input limits

- **One HTTP helper with a host allowlist (MUST)**, `kassensturz/net.py`: `api.enablebanking.com` (with the method-and-path check of §3.4) and the push hosts from §3.11. TLS verification on, timeouts set. It does not bind a malicious dependency; the sandbox's outbound rule (TCP 443 only, §3.22) is the outer layer.
- **Input caps before reading (MUST):** auth 4 KB, JSON 256 KB, CSV upload 20 MB, wallet hook 20 KB.

### 3.17 Dependencies, install, updates, no self-update

- **The program folder is a git checkout** made by the installer at a signed tag (`~/Kassensturz-Programm`). Never unzip over it; `update-mac.command` refuses a folder without `.git`.
- **uv** comes from a pinned release tarball whose sha256 is written into `install-mac.command`; nothing is piped from the internet into `sh`.
- **No build step:** `uv sync --locked --no-dev --no-install-project --python 3.12`. `--locked` fails if `uv.lock` does not match; `--no-install-project` means no build backend (hatchling, which `uv.lock` does not pin) is ever fetched or run. The server starts as `.venv/bin/python -E -s -m kassensturz serve` with the program folder as working directory. The Terminal command `kassensturz` is a generated wrapper in `~/.local/bin` (the installer adds that folder to `PATH` in `~/.zprofile`) that runs the same interpreter the same way.
- **Signed, newer tags only (MUST):** tags are signed with the owner's release SSH key (not stored on GitHub, not in the repo). Its public half is written at install into `~/.config/kassensturz/allowed_signers` (outside the repo and the data dir). `update-mac.command` runs `git -c gpg.format=ssh -c gpg.ssh.allowedSignersFile=… verify-tag <tag>` and refuses unsigned tags and tags not newer than the installed one.
- **The installed version checks the new one before any new code runs (MUST):** after fetching, `update-mac.command` copies the **installed** guard-rail scanner and `tests/test_security_model.py` to a temp folder and runs them against an exported copy of the new tree (`git archive`, nothing from it imported or executed): forbidden imports and tokens, new outbound hosts, any change to `[build-system]`, the setup scripts or the sandbox profile, new or changed packages in `uv.lock`. It prints the summary and requires the owner to type `ja`. Only then: checkout, `uv sync`, restart, `kassensturz check`. The script body is wrapped in `main() { … }; main "$@"; exit` so a half-downloaded file never runs.
- **No self-update (MUST):** `docker-entrypoint.py` refuses to update when `KASSENSTURZ_MODE=mac` or the DB holds a non-demo account; mac mode ignores `KASSENSTURZ_AUTO_UPDATE`.
- **Old copies (MUST, installer):** it searches `~` (depth ≤ 4, excluding `~/Kassensturz-Programm`, `~/Library` and the Trash) for folders with a `pyproject.toml` named `kassensturz`, and for old LaunchAgents, login items and Docker containers named kassensturz, lists them, and moves them to the Trash after confirmation. `kassensturz check` (Terminal) repeats the search and warns.
- The self-check compares installed package versions with `uv.lock` and warns on a difference.

### 3.18 Emergency lock and revocation

**Notfall-Sperre** (`POST /api/emergency` from any signed-in owner device, no step-up; or `kassensturz notfall`). Each step runs independently and **reports its own result**:
1. `DELETE /sessions/{id}` at Enable Banking for every EB connection; wipe session id and accounts. Needs the vault key. If the vault is locked, this step reports `bank: not_revoked`.
2. Delete all sessions and all push subscriptions.
3. Rotate the wallet token.
4. Drop the vault key from memory and delete the keychain item.
5. Set `settings.remote_lock = {since, by}`. The gate answers tailnet requests with 423 `{"blocked": "remote_lock"}`.
6. Log the event; show it on the Sicherheit page later.

The response lists every step's result. If step 1 failed, the phone shows "Bankfreigabe konnte nicht beendet werden" with two ways to finish: enter the password (`POST /api/emergency/bank`, the only data endpoint answered during the remote lock: it unwraps the key, sends the DELETE and drops the key again), or delete the application in the EB Control Panel. `kassensturz notfall` asks for the password when the vault is locked. `kassensturz check` keeps showing an unfinished step 1.

`kassensturz entsperren` (Terminal, asks for the password): clears `remote_lock`, rotates the vault key, writes the keychain item again if auto-unlock is on. The EB consent must be given again.

**Logout everywhere** = steps 2 and 3 (checkbox, default on).

External kill switches (documented in §1.5): Tailscale admin console, EB Control Panel, consent revocation at the bank if offered (*unsure*), Find My.

### 3.19 Fail-closed behaviour

| Situation | Behaviour |
|---|---|
| FileVault off | Blocked mode: no data, no sync. |
| Sandbox not active (canary readable) | Blocked mode. |
| Migration not yet run | Blocked mode `migration` until `kassensturz setup`. |
| A listener on our port that is not our PID, or a non-loopback listener | Startup refuses (exit 2); self-check blocks if detected later. |
| Serve state: Funnel, any TCP handler, any other handler on our host, or unreadable | Blocked mode until it is gone. |
| Last successful serve check older than 2 minutes | Gate answers 503 `serve_unverified`. |
| Tailscale host, owner login or a pinned device's IP changed | Blocked mode until `kassensturz setup` / `kassensturz geraete`. |
| Tailnet Lock off | Blocked mode (warn only if V13 shows it is unavailable on the plan). |
| Tailscale CLI not available | Serve state unverifiable → blocked. |
| Mac asleep, off, logged out | Unreachable. |
| EB consent expired | Sync stops; renewal offered. |
| Vault locked | Data visible after login; syncing and EB revoke wait for the password. |
| Notfall-Sperre | 423 until `kassensturz entsperren`. |

### 3.20 Modes

`Config.mode` ∈ `mac` | `dev` | `test-instance`.
- `mac`: everything in this document. `load_config()` picks `mac` when `sys.platform == "darwin"` and no test-instance flag is set; the plist also sets `KASSENSTURZ_MODE=mac`.
- `dev`: tests and development; loopback only; `/api/auth/setup` works; no keychain; no FileVault gate. `Config(...)` constructed in tests defaults to `dev`.
- `test-instance` (Render demo, Docker): the only mode that may bind a non-loopback address. **It refuses to start (exit 2)** when the DB holds any non-demo account or connection, when `sys.platform == "darwin"` and the data dir is `~/Kassensturz-Daten`, or when the port is the mac port. It disables CSV import, manual accounts with an IBAN and the wallet hook, so real data cannot land there by mistake. It uses a fixed demo password printed on its login page; `KASSENSTURZ_INITIAL_PASSWORD` is removed from `render.yaml`, the README and `config.prepare_hosted`. `docker-compose.yml` is demo-only, publishes `127.0.0.1:8585:8484` and sets `KASSENSTURZ_AUTO_UPDATE=0`. **The guarantees in this document do not apply to it.**

### 3.21 Conflicts with `docs/design-spec.md` (this document wins)

- §2.8 "Multibanking (DKB, Trade Republic, PSD2, FinTS, CSV, E-Mail, Apple Pay)": FinTS, DKB web, Trade Republic live (including TR via PSD2) and E-Mail are gone. The connect assistant for Trade Republic shows only the CSV export guide. DKB shows "Am Mac einrichten" for a new EB connection and the CSV guide for the Visa card.
- §5.12.2 connect assistant, step 3 "Freigeben": the rows "Waiting (`prompt.kind === "wait"`)", "Code / TAN" ("Code eingeben", `autocomplete="one-time-code"`, `POST /api/jobs/{id}/answer`) and "Choice" are removed; only "Running, no prompt" and the result remain. §4.29 `lib/jobs.js`: `watchJob` keeps polling for progress, but no prompt is rendered and its polling never refreshes the idle timer (§3.7).
- §7.1 migration 4: `owner_address` is not added; the cancellation letter keeps the placeholder „[Straße Hausnummer] / [PLZ Ort]".
- Full IBANs are not shown in the app (masked `DE…1234`).
- Hinweis titles use fixed wording without third-party names (§3.23).
- "Belege aus dem Postfach": hidden in Weg 1; existing receipts stay.
- "Import & Export": no CSV export and no backup download in the app; text from §3.13.
- "App lock": plus the server-side idle lock and the client-side wipe (§3.7). Passkeys move up to SHOULD.
- Einstellungen › Sicherheit hosts the self-check, sessions, pinned devices (read-only), Notfall-Sperre with per-step results, and the migration to-dos. Password change is the text "Am Mac ändern: Terminal → kassensturz passwort". The auto-unlock switch is a read-only status line.
- Einstellungen › Mitteilungen: "Beträge in Mitteilungen zeigen" (default off, step-up) and the iOS preview hint.
- Every push the redesign adds is a `kind` from §3.11.

### 3.22 Process sandbox (MUST, if V18 holds)

The LaunchAgent starts the server as `/usr/bin/sandbox-exec -f ~/Kassensturz-Programm/macos/kassensturz.sb <python> -E -s -m kassensturz serve`. The profile denies everything by default and allows only:
- reading the program folder, the uv-managed Python runtime, system libraries and frameworks, `~/.config/kassensturz`;
- reading and writing `~/Kassensturz-Daten` and `~/Kassensturz-Sicherungen`;
- executing only `/usr/bin/security`, `/usr/bin/fdesetup`, `/usr/sbin/lsof`, `/usr/bin/tmutil`, the Tailscale CLI path, `/usr/libexec/ApplicationFirewall/socketfilterfw`, `/usr/bin/csrutil`, `/usr/bin/defaults`, `/usr/sbin/sysadminctl`, `/usr/bin/dscl`;
- the Mach services those need (securityd, tailscaled IPC; exact list from V18);
- network: listening on our socket or loopback port; outbound TCP to remote port 443 only.

A compromised dependency inside Kassensturz then cannot read browser cookie stores (a logged-in broker or PayPal session), SSH keys, GitHub tokens or old downloads, and cannot talk to anything but HTTPS. The self-check `sandbox` tries to read a canary file the installer created at `~/.kassensturz-canary` (outside the allowed paths) and must get a permission error; otherwise blocked mode. `sandbox-exec` is deprecated but present (*unsure*, V18). It protects against a compromised Kassensturz process, not against malware already on the Mac (the plist and profile are user-writable, T6). Checks that need the whole home folder (old copies) run only in `kassensturz check` in the Terminal.

### 3.23 Data minimisation and third-party text (MUST)

- **Explicit field allowlists** for every API serializer; no `SELECT a.*` or `t.*` straight into a response; raw bank JSON is never returned.
- **IBANs masked** in every API response (`DE…1234`) for the owner, the joint account and counterparties. Full IBANs only in the Terminal (`kassensturz export`). Inputs may accept a full IBAN; reading it back is masked.
- **No `owner_address`** or other address data.
- **Hinweis titles use fixed wording.** A counterparty, merchant or contract name appears only in a separate field `subject` (max. 40 characters), which the UI renders as data ("Betrifft: …"), never inside a sentence that reads like a system message. Example: title "Größere Ausgabe", subject "REWE".
- **Purpose texts** are returned as `sender_text` and shown under the label "Text des Absenders".
- **EB and other provider errors** are mapped to fixed German texts (§3.4).
- **New creditor:** a booking with a SEPA creditor id never seen before creates a Hinweis "Neue Lastschrift von einem unbekannten Gläubiger" with the refund instructions from §1.5, and a content-free push.
- **Mini transfers:** an incoming payment under 1 € from an unknown counterparty with a purpose text creates a Hinweis "Mini-Überweisung mit Text – ein typischer Betrugstrick. Ruf keine Nummer daraus an."

---

## 4. Mac setup and self-check

### 4.1 Einmalig am Mac (Checkliste für dich)

Ziel: so wenige Klicks wie möglich. Das Installationsprogramm prüft jeden Punkt und sagt dir, wenn etwas fehlt.

1. **FileVault an:** Systemeinstellungen → Datenschutz & Sicherheit → FileVault → Einschalten (ist meist schon an).
2. **Bildschirmsperre:** Systemeinstellungen → Sperrbildschirm → „Passwort erforderlich …": **Sofort**. „Display bei Netzbetrieb ausschalten nach": **5 Minuten**.
3. **Keine automatische Anmeldung**, **keine weiteren Benutzer**, **Gastbenutzer aus:** Systemeinstellungen → Benutzer:innen & Gruppen.
4. **Nicht einschlafen am Strom:** Systemeinstellungen → Batterie → Optionen → „Ruhezustand bei Netzbetrieb verhindern, wenn das Display aus ist": **an**.
5. **Firewall an:** Systemeinstellungen → Netzwerk → Firewall → an.
6. **Time Machine verschlüsselt:** Ist deine Backup-Platte nicht verschlüsselt, in den Time-Machine-Einstellungen die Platte entfernen und mit „Backup verschlüsseln" neu hinzufügen.
7. **Kein Docker und keine virtuellen Maschinen** auf diesem Mac, solange die Selbstprüfung davor warnt.
8. **Tailscale installieren:** die Standalone-Version von tailscale.com/download (nicht zusätzlich die App-Store-Version). Mit einem Konto mit Zwei-Faktor-Schutz anmelden.
9. **Kassensturz installieren:** `install-mac.command` doppelklicken (beim ersten Mal: Rechtsklick → Öffnen). Es holt Kassensturz selbst nach `~/Kassensturz-Programm`, prüft die Signatur, findet alte Kassensturz-Ordner und legt sie nach deiner Bestätigung in den Papierkorb. Es fragt nach:
   - deinem bisherigen Kassensturz-Passwort (falls es schon Daten gibt) und zeigt dir danach deine persönliche Umstiegs-Liste (§4.8),
   - deinem **neuen** Kassensturz-Passwort (zweimal, mindestens 12 Zeichen, anders als das alte),
   - welche Tailscale-Geräte Kassensturz benutzen dürfen (normalerweise nur dein iPhone),
   - ob Kassensturz nach einem Neustart automatisch weiter abrufen soll (empfohlen: ja),
   - ob es die lokalen Time-Machine-Schnappschüsse löschen soll (empfohlen: ja; braucht einmal dein Mac-Passwort).
10. **Optional:** LuLu (objective-see.org) und Kassensturz (Python) nur zu `api.enablebanking.com` und `web.push.apple.com` hinauslassen.

### 4.2 Einmalig in der Tailscale-Verwaltung (login.tailscale.com)

1. **Mac umbenennen**, *bevor* HTTPS eingeschaltet wird: ein neutraler Name ohne deinen Namen und ohne „kassensturz" (z. B. `mbp-7f3a`). Der Name erscheint in öffentlichen Zertifikatslisten. Später nicht mehr ändern.
2. **DNS:** MagicDNS **an**, HTTPS Certificates **an**.
3. **Access controls** (Syntax *likely*; der Editor prüft sie):
   ```json
   {
     "grants": [
       { "src": ["autogroup:member"], "dst": ["autogroup:self"], "ip": ["tcp:443"] }
     ],
     "nodeAttrs": [],
     "ssh": []
   }
   ```
   Es gibt **keinen** Eintrag mit `"funnel"`.
4. **Device approval: an.** Mac und iPhone einmal bestätigen.
5. **Tailnet Lock: Pflicht.** Das Installationsprogramm führt dich durch (Anleitung tailscale.com/kb/1226). Die „Disablement Secrets" ausdrucken oder im Passwort-Manager ablegen, **nicht** auf dem Mac. Ohne Tailnet Lock zeigt Kassensturz keine Daten (es sei denn, die Prüfung V13 zeigt, dass es im kostenlosen Plan nicht geht).
6. **Key expiry** an lassen. Kassensturz erinnert dich 14 Tage vorher.
7. Den Mac mit **niemandem teilen** und auf seiner Adresse **nichts anderes** mit `tailscale serve` oder `funnel` freigeben.
8. **Optional:** einen kostenlosen Zertifikats-Wächter (z. B. crt.sh-Benachrichtigung oder Cert Spotter) für den Namen deines Macs einrichten. Meldet er ein neues Zertifikat, das du nicht erwartest: Notfall-Sperre.

### 4.3 Einmalig bei Enable Banking

1. Am Mac im Terminal: `kassensturz bank`. Es erzeugt den Schlüssel selbst und legt die Datei `eb-zertifikat.pem` (nur der öffentliche Teil, harmlos) in `~/Kassensturz-Daten`. Es zeigt dir auch die Redirect-URL.
2. Auf enablebanking.com ein kostenloses Konto anlegen → Control Panel → **neue Application, Umgebung PRODUCTION** (nie Sandbox), neutraler Name. Das Zertifikat hochladen. Redirect-URL genau eintragen: `https://<dein-mac>.<dein-tailnet>.ts.net/api/eb/callback`.
3. Prüfen, dass die Application **nur Kontoinformationen** (AIS) kann, keine Zahlungen (PIS). Falls es einen Schalter dafür gibt: Zahlungen aus.
4. **„Activate by linking accounts":** das DKB-Girokonto verknüpfen, ebenso das Gemeinschaftskonto, wenn es angeboten wird. Schau dir dabei genau an, was die DKB-App anzeigt: Zugriff auf Kontoinformationen, **kein Betrag** – so sieht es bei Kassensturz immer aus.
5. Zurück im Terminal: die App-ID eingeben. `kassensturz bank` macht einen Test-Abruf.
6. In Kassensturz auf dem iPhone: Konten → DKB → „Bei der Bank freigeben" → in der DKB-App bestätigen (nur Kontoinformationen, kein Betrag).

### 4.4 Einmalig am iPhone

1. Tailscale aus dem App Store, mit **demselben** Konto anmelden. „VPN On Demand" einschalten, falls angeboten.
2. Am Mac: `kassensturz geraete hinzufuegen` und das iPhone auswählen (falls das Installationsprogramm es noch nicht kannte).
3. In Safari `https://<dein-mac>.<dein-tailnet>.ts.net` öffnen → Teilen → „Zum Home-Bildschirm".
4. Kassensturz **vom Home-Bildschirm** öffnen, anmelden, „Passwort sichern" wählen. Ab dann füllt Face ID es aus.
5. Mitteilungen in Kassensturz einschalten (Knopf). In iOS: Einstellungen → Mitteilungen → Kassensturz → Vorschauen zeigen: **„Wenn entsperrt"**.
6. Einstellungen → Face ID & Code → **Schutz für gestohlene Geräte: an**.
7. Apple-Pay-Kurzbefehl: „Link erneuern" tippen und den einmal angezeigten Link in den Kurzbefehl kopieren.
8. Dein **DKB-Passwort** im iCloud-Schlüsselbund speichern, falls noch nicht geschehen (Regel 7).

### 4.5 What `install-mac.command` and `kassensturz setup` do (technical)

1. Script body wrapped in `main`. Check macOS, then `fdesetup status` (stop with instructions if FileVault is off).
2. Find the Tailscale CLI (`/Applications/Tailscale.app/Contents/MacOS/Tailscale`, else `tailscale` on `PATH`); `tailscale status --json`: running, MagicDNS on, HTTPS certificate domain present.
3. Stop and unload any old Kassensturz LaunchAgent and server; search for old copies and move them to the Trash after confirmation (§3.17).
4. Download the pinned uv release tarball, verify its embedded sha256, install it to `~/.local/bin`.
5. `git clone` the repository into `~/Kassensturz-Programm`; write `~/.config/kassensturz/allowed_signers` (release public key embedded in the installer); `git verify-tag` the newest tag and check it out; refuse otherwise.
6. `uv sync --locked --no-dev --no-install-project --python 3.12`; write the `kassensturz` wrapper (§3.17).
7. `kassensturz setup`: pin host, owner login, self IPs; list the owner's nodes and pin the chosen devices (§3.5); run the migration with the old password if an old DB exists (§3.2) and print the to-do list; ask for the new password (policy §3.6, differs from the old one, warn about reuse with the test copy); create the vault and the backup key pair; ask about auto-unlock and write the keychain item (§3.10).
8. `tmutil addexclusion ~/Kassensturz-Daten`; create `~/Kassensturz-Daten/run` (0700), `~/Kassensturz-Daten/import` (0700), `~/Kassensturz-Sicherungen` (0700) and the sandbox canary `~/.kassensturz-canary`. Offer `sudo tmutil deletelocalsnapshots /` (V21) and explain that pre-migration Time Machine backups should be deleted, or all old credentials changed first.
9. Check whether the Time Machine destination is encrypted (V21); warn if not.
10. V15 decides the transport: `tailscale serve --bg --https=443 unix:<socket>` if supported, else `tailscale serve --bg --https=443 http://127.0.0.1:48484`. Verify with `tailscale serve status --json` exactly as the serve check in §3.5.
11. Tailnet Lock: `tailscale lock status`; if off, guide through enabling it (MUST unless V13 shows it is unavailable).
12. Write and load the LaunchAgent (§4.6) with `launchctl bootstrap gui/$(id -u) …`; wait for `/api/health`.
13. Run `kassensturz check` and print the result in plain German; print the URL for the iPhone.

`start.command` becomes a thin helper: if the agent is installed, `launchctl kickstart -k gui/$(id -u)/de.kassensturz.server` and print the URL; otherwise start `install-mac.command`. `uninstall-mac.command` unloads the agent, removes our serve handler, deletes the keychain item and keeps the data unless the owner types "löschen".

### 4.6 LaunchAgent

`~/Library/LaunchAgents/de.kassensturz.server.plist`, generated by `kassensturz/setup_mac.py` (paths absolute, no shell):

| Key | Value |
|---|---|
| `Label` | `de.kassensturz.server` |
| `ProgramArguments` | `[/usr/bin/sandbox-exec, -f, <program>/macos/kassensturz.sb, <program>/.venv/bin/python, -E, -s, -m, kassensturz, serve]` |
| `EnvironmentVariables` | `KASSENSTURZ_MODE=mac`, `KASSENSTURZ_DATA=~/Kassensturz-Daten` (expanded), `PATH=/usr/bin:/bin:/usr/sbin:/sbin` |
| `WorkingDirectory` | `~/Kassensturz-Programm` |
| `RunAtLoad` | true |
| `KeepAlive` | `{SuccessfulExit: false}`; blocked mode keeps the process alive |
| `ThrottleInterval` | 30 |
| `Umask` | 63 (= 077) |
| `ProcessType` | `Standard` |
| `LimitLoadToSessionType` | `Aqua` |
| `StandardOutPath`, `StandardErrorPath` | `~/Kassensturz-Daten/logs/launchd.log` |

Test (MUST): the generated plist starts with `/usr/bin/sandbox-exec`, contains no `--host`, no `0.0.0.0`, no `uv run`, no `docker-entrypoint`, no `KASSENSTURZ_TEST_INSTANCE`, and sets `KASSENSTURZ_MODE=mac`.

### 4.7 Self-check

`kassensturz/selfcheck.py`; every command with an absolute path and a 10-second timeout; output parsed defensively (format changes → `unknown`, never `ok`). Runs at start, every 10 minutes (the `serve` and `devices` checks every 60 s), and on demand. Shown in `kassensturz check` (exit 0 ok, 1 warn, 2 blocking) and at Einstellungen › Sicherheit via `GET /api/security/status`: `{id, status: ok|warn|fail|unknown, title, detail, fix}` in German. Effects: **block** = blocked mode (503 with the id); **red** = fail shown on the start page and a weekly content-free push, not blocking; **warn**.

| id | Check | How | Effect |
|---|---|---|---|
| `mode` | Running mode is `mac` | `Config.mode` | block |
| `sandbox` | Canary outside the profile is unreadable | open `~/.kassensturz-canary` → must fail with EPERM | block |
| `filevault` | FileVault on | `/usr/bin/fdesetup status` | block |
| `bind` | Socket mode: our socket, directory 0700, no TCP listener of ours. Fallback: the only listener on 48484 is our PID, on loopback | `os.stat`, `/usr/sbin/lsof -nP -a -iTCP:48484 -sTCP:LISTEN` | block |
| `tailscale` | Running, pinned owner, host unchanged | `tailscale status --json` | block |
| `devices` | Pinned StableIDs still hold their IPs; no pinned IP on another node | `tailscale status --json` | block; new unpinned node of the owner → warn |
| `serve` | Exactly one web handler `<host>:443` `/` → our target; nothing else on our host; no TCP handler; nothing else targets us; no Funnel | `tailscale serve status --json`, every 60 s | block (also when unreadable) |
| `peers` | No devices of other users, no shared-in users | `Peer[*].UserID` | warn |
| `tailnet_lock` | Tailnet Lock on | `tailscale lock status` | block (warn if V13 negative) |
| `node_key` | Mac key expiry more than 14 days away | `Self.KeyExpiry` | warn |
| `local_users` | No other user accounts (UniqueID ≥ 501), guest off, no Docker or VM software running | `dscl . -list /Users UniqueID`, `defaults read /Library/Preferences/com.apple.loginwindow GuestEnabled`, process list | warn |
| `connectors` | Only `enablebanking`; no `secrets` column | DB | block |
| `eb_consent` | Consent valid, more than 14 days left | DB | warn |
| `eb_app` | Production, expected redirect URL, no payment capability | `GET /application` (V17) | block / unknown |
| `vault` | No `.vaultkey`; auto-unlock status (info) | filesystem, keychain presence | block if the file exists |
| `files` | Permissions | `os.stat` | warn (and repair) |
| `timemachine` | Data dir excluded; TM destination encrypted | `tmutil isexcluded`, V21 | warn |
| `backup` | Last backup younger than 48 h; no retained backup under an old key | `~/Kassensturz-Sicherungen` | warn |
| `macos` | Firewall on; automatic login off; SIP on; screen lock immediate | as before (V10) | warn / unknown |
| `packages` | Installed versions equal `uv.lock` | `importlib.metadata` vs `tomllib` | warn |
| `push` | Endpoints on the allowlist; unconfirmed devices (info) | DB | warn |
| `emergency` | Last Notfall-Sperre finished step 1 | settings | red |
| `migration` | Owner to-do list (§4.8) done | settings; only `kassensturz umstieg erledigt` clears it | red |
| `old_copies` | No other Kassensturz folder or LaunchAgent (Terminal only, outside the sandbox) | file search | warn |

Blocked mode: the server keeps running, refuses every data endpoint and the scheduler with 503 `{"blocked": "<id>"}` (gate conditions 1–6 apply first), and answers `/api/auth/state` with the reason; the phone shows a full-screen explanation and the fix.

### 4.8 Umstieg von der jetzigen Installation (einmalig, für dich)

`kassensturz setup` erledigt den technischen Teil (§3.2) und druckt dir danach eine **persönliche Liste**, nur mit dem, was bei dir wirklich eingerichtet war. Typische Punkte:

1. **FinTS oder DKB-Web-Login war eingerichtet:** im DKB-Banking Passwort und PIN ändern.
2. **Trade Republic live war verbunden:** in der TR-App alle Geräte und Web-Sitzungen abmelden (wo genau, steht nach Prüfung V20 hier; sonst den TR-Support fragen) und die PIN ändern. Bis dahin könnte eine alte Sitzung aus einer alten Kopie noch handeln.
3. **E-Mail-Belege waren eingerichtet:** das App-Passwort beim Mail-Anbieter widerrufen; bei PayPal und allen Diensten, die diese Adresse nutzen, Zwei-Faktor-Schutz einschalten.
4. **Alte Sicherungsdateien löschen:** `kassensturz-backup-*.sqlite` auf dem iPhone (Dateien → Downloads/iCloud Drive), am Mac (Downloads) und danach „Zuletzt gelöscht" leeren.
5. **Time Machine:** Sicherungen von vor der Umstellung löschen, oder erst alle Punkte oben erledigen. Lokale Schnappschüsse löscht das Installationsprogramm auf Wunsch.
6. **iCloud Drive → Ordner „Kassensturz" → `applepay.txt` löschen**, falls vorhanden.
7. **Kassensturz einmal auf dem iPhone öffnen** (die neue Version entfernt dabei die alte Mitteilungs-Anmeldung) und Mitteilungen neu einschalten; den **Apple-Pay-Kurzbefehl** mit dem neuen Link versehen.
8. **Enable Banking** neu einrichten wie in §4.3.

Abhaken geht nur am Mac: `kassensturz umstieg erledigt`. Bis dahin ist `kassensturz check` rot, die App zeigt ein Banner und du bekommst einmal pro Woche eine Erinnerung.

### 4.9 Updates (für dich)

`update-mac.command` doppelklicken. Es holt die neueste Version, prüft ihre Signatur, lässt die **installierte** Version die neue prüfen und zeigt dir, was sich ändert. Erst wenn du `ja` tippst, installiert es, startet Kassensturz neu und macht die Selbstprüfung. Ältere oder unsignierte Versionen lehnt es ab. Nie: fremde Skripte oder .command-Dateien ausführen, eine ZIP-Datei über den Programmordner entpacken, `KASSENSTURZ_AUTO_UPDATE` setzen oder das Docker-Image auf dem Mac nutzen.

*For engineers:* a release is a tag signed with the owner's release SSH key (§3.17). Unsigned tags are never installed.

---

## 5. Work items

Areas: **backend** = `kassensturz/**/*.py` + `tests/`; **web-shared** = `web/app.js`, `web/lib/*`, `web/sw.js`, `web/styles.css`; **web-page** = `web/pages/*`; **setup** = scripts, sandbox profile, installer; **docs**.

Order: remove-money-connectors → migrate-removed-connections → network-gate → auth-sessions → vault-keychain-rotation → sandbox-profile, then the rest in parallel. Web items depend on the API shapes of their backend counterparts. Nothing goes live with real data before `device-verification` has resolved V13, V15, V16, V17 and V18.

| Key | Pri | Area | Title | Files | Acceptance |
|---|---|---|---|---|---|
| `remove-money-connectors` | must | backend | Delete FinTS, DKB web, TR live, IMAP connectors and the job prompt machinery | `kassensturz/connectors/fints_dkb.py`, `dkb_web.py`, `traderepublic.py`, `email_imap.py` → `kassensturz/engine/receipts.py`, `kassensturz/sync.py`, `kassensturz/jobs.py`, `kassensturz/api/app.py`, `pyproject.toml`, `uv.lock`, `tests/test_connectors.py`, `tests/test_security_model.py` | §3.2 guard-rail tests pass, including the prompt and EPC tokens; `/api/jobs` has no `prompt`; `uv lock --check` passes |
| `migrate-removed-connections` | must | backend | Migration inside `kassensturz setup`: to-do list, wipe, drop `secrets` column, new password | `kassensturz/db.py`, `kassensturz/security_migration.py`, `kassensturz/__main__.py`, `kassensturz/api/app.py`, `tests/test_migration.py` | §3.2 fixture test (marker gone, column gone, INSERT with `secrets` fails, to-dos per type, same password refused, idempotent, 503 `migration` before) |
| `no-secrets-over-network` | must | backend | No secret input via the API; `kassensturz bank` generates the key pair; manual paste path removed | `kassensturz/api/app.py`, `kassensturz/sync.py`, `kassensturz/__main__.py`, `kassensturz/cli_bank.py`, `tests/test_api.py`, `tests/test_cli.py` | POST `/api/connections` 404/405; PATCH `values` 400; `/authorize/complete` 404; CLI test: private key only in the vault, only a certificate file written |
| `eb-hardening` | must | backend | Anchored path allowlist, renewal window, fixed error texts, application check, revoke, guards | `kassensturz/connectors/enablebanking.py`, `kassensturz/sync.py`, `kassensturz/api/app.py`, `kassensturz/engine/insights.py`, `kassensturz/selfcheck.py`, `tests/test_connectors.py`, `tests/test_api.py` | §3.4 tests incl. encoded traversal; authorize 409 outside the window; EB message never in `last_error` |
| `network-gate` | must | backend | Socket or dedicated-port transport, device allowlist, identity/Host/Funnel gate, serve freshness | `kassensturz/config.py`, `kassensturz/__main__.py`, `kassensturz/netgate.py`, `kassensturz/tailnet.py`, `kassensturz/api/app.py`, `tests/test_netgate.py` | §3.5 matrix incl. unpinned IP 403, stale serve 503, port taken exit 2 |
| `auth-sessions` | must | backend | Password policy, Terminal-only password set/change/reset, cookie, activity-based idle lock, step-up, session list | `kassensturz/security.py`, `kassensturz/api/app.py`, `kassensturz/__main__.py`, `kassensturz/data/common-passwords.txt`, `tests/test_auth.py`, `tests/test_api.py` | §3.6/§3.7 tests; polling without the activity header does not refresh `seen` |
| `vault-keychain-rotation` | must | backend | No key file; keychain via stdin; rotation; VAPID in the vault | `kassensturz/security.py`, `kassensturz/keychain.py`, `kassensturz/push.py`, `kassensturz/sync.py`, `tests/test_security.py` | Key never in argv; old key decrypts nothing; no `.vaultkey` |
| `revoke-everywhere` | must | backend | Session-bound push, logout everywhere, Notfall-Sperre with per-step results, bank revoke with password, `entsperren` | `kassensturz/security.py`, `kassensturz/push.py`, `kassensturz/api/app.py`, `kassensturz/__main__.py`, `tests/test_revoke.py` | Locked vault → `bank: not_revoked`, then `/api/emergency/bank` with the password sends DELETE |
| `push-privacy` | must | backend | Kind-only payloads, endpoint allowlist, new-device step-up and notice, endpoint check | `kassensturz/push.py`, `kassensturz/api/app.py`, `kassensturz/engine/insights.py`, `tests/test_push.py` | Payload has no `title`/`body`; attacker endpoint 400; new subscription without step-up 403 |
| `security-headers` | must | backend | CSP and headers on every response incl. `sw.js`; Clear-Site-Data | `kassensturz/api/app.py`, `tests/test_api.py` | Header test on `/`, `/sw.js`, `/api/overview`, `/api/eb/callback` |
| `encrypted-backups` | must | backend | X25519 backups independent of the keychain, no bank key inside, re-encrypt on password change | `kassensturz/backup.py`, `kassensturz/api/app.py`, `kassensturz/sync.py`, `kassensturz/__main__.py`, `tests/test_backup.py` | Restore without the vault key works with the password only; no `vault_blob` in the plaintext; old key cannot open files after a password change |
| `terminal-export` | must | backend | Remove the CSV export route; `kassensturz export` | `kassensturz/api/app.py`, `kassensturz/__main__.py`, `kassensturz/export.py`, `tests/test_cli.py`, `tests/test_api.py` | `/api/export/transactions.csv` 404; CLI writes a 0600 file |
| `logging-redaction` | must | backend | Handler-level redaction, uvicorn and excepthooks routed | `kassensturz/logsetup.py`, `kassensturz/jobs.py`, `kassensturz/sync.py`, `kassensturz/__main__.py`, `tests/test_logging.py` | §3.14 child-logger test in file and stderr |
| `self-check` | must | backend | All checks of §4.7, 60-s serve/devices loop, blocked and red states | `kassensturz/selfcheck.py`, `kassensturz/__main__.py`, `kassensturz/api/app.py`, `kassensturz/sync.py`, `tests/test_selfcheck.py` | Fixture outputs: each block case exit 2 and 503; garbled → `unknown` |
| `outbound-allowlist` | must | backend | Single HTTP helper with host and EB path checks; input caps | `kassensturz/net.py`, `kassensturz/connectors/enablebanking.py`, `kassensturz/push.py`, `kassensturz/api/app.py`, `tests/test_net.py` | Non-listed host raises; EB `/payments` through `net.py` raises |
| `wallet-hardening` | must | backend | Token hash, shown once, rate limit, iCloud file off | `kassensturz/api/app.py`, `kassensturz/connectors/wallet.py`, `kassensturz/sync.py`, `tests/test_api.py`, `tests/test_connectors.py` | As before |
| `data-minimisation` | must | backend | Field allowlists, masked IBANs, fixed Hinweis titles with `subject`, new-creditor and mini-transfer Hinweise | `kassensturz/api/app.py`, `kassensturz/engine/insights.py`, `kassensturz/engine/format.py`, `tests/test_api.py`, `tests/test_engine.py` | No full IBAN in any API response; no title contains a counterparty name |
| `modes-no-self-update` | must | backend | Modes; test-instance refusals; demo port 8585; no Render initial password | `kassensturz/config.py`, `docker-entrypoint.py`, `Dockerfile`, `docker-compose.yml`, `render.yaml`, `tests/test_hosted.py` | Test-instance with a real account or on darwin's default dir exits 2; compose `127.0.0.1:8585:8484` |
| `tr-csv-holdings` | should | backend | Holdings from the TR Transaktionsexport | `kassensturz/connectors/csv_import.py`, `kassensturz/engine/wealth.py`, `tests/test_connectors.py` | Correct quantities; re-import adds nothing |
| `login-lock-ui` | must | web-shared | Face ID autofill, client-side idle wipe, activity header, step-up retry, blocked screens | `kassensturz/web/app.js`, `kassensturz/web/lib/api.js` | View DOM empty after 5 min without input; polling never sends the activity header |
| `remove-prompt-ui` | must | web-shared | Delete the job prompt renderer | `kassensturz/web/lib/jobs.js` | `test_no_prompt_ui` passes |
| `csp-ready-shell` | must | web-shared | No inline handlers, no external resources, pinned raw-HTML sinks | `kassensturz/web/app.js`, `tests/test_security_model.py` | Grep tests pass; no CSP violations |
| `logout-wipe` | must | web-shared | Logout wipes everything on the device | `kassensturz/web/app.js`, `kassensturz/web/lib/push.js`, `kassensturz/web/sw.js` | Web Inspector check |
| `sw-hardening` | must | web-shared | Fixed texts by kind, `safeTarget`, cache allowlist, foreign SW and stale subscription cleanup | `kassensturz/web/sw.js`, `kassensturz/web/app.js`, `kassensturz/web/lib/push.js` | Node tests for `safeTarget` and the text table |
| `privacy-cover` | should | web-shared | Cover on background | `kassensturz/web/app.js`, `kassensturz/web/styles.css` | V11 |
| `security-page` | must | web-page | Self-check, sessions, pinned devices, Notfall-Sperre results, migration status, "Am Mac ändern" | `kassensturz/web/pages/mehr.js`, `kassensturz/web/pages/mehr.css` | No password form, no auto-unlock toggle, no dismiss for migration |
| `connections-readonly-ui` | must | web-page | EB status, renewal only in the window, DKB-screen text, CSV guides, no TR EB | `kassensturz/web/pages/verbindungen.js` | No secret fields; button hidden outside the window |
| `export-ui` | must | web-page | No CSV export or backup in the app; status text | `kassensturz/web/pages/mehr.js` | No `/api/export/` in `web/` |
| `notifications-ui` | must | web-page | Amount switch (step-up), iOS preview hint, device confirmation | `kassensturz/web/pages/mehr.js` | Default off |
| `applepay-ui` | must | web-page | Link once after "Link erneuern" | `kassensturz/web/pages/verbindungen.js` | Reload never shows a link |
| `third-party-text-ui` | must | web-page | "Text des Absenders" label, Hinweis `subject` as data, masked IBANs | `kassensturz/web/pages/buchungen.js`, `kassensturz/web/pages/start.js` | Labels present; subject never in a title |
| `installer` | must | setup | §4.5 end to end | `install-mac.command`, `kassensturz/setup_mac.py`, `kassensturz/__main__.py`, `tests/test_setup_mac.py` | Mocked tests; on the real Mac `kassensturz check` green |
| `sandbox-profile` | must | setup | `kassensturz.sb`, plist start, canary | `macos/kassensturz.sb`, `kassensturz/setup_mac.py`, `kassensturz/selfcheck.py`, `tests/test_setup_mac.py` | V18 on the Mac; canary unreadable inside |
| `start-command` | must | setup | No WLAN mode | `start.command`, `start.bat` | No `0.0.0.0`, `.netzwerk`, `.dkb-web` |
| `update-uninstall` | must | setup | Signed newer tags, installed-copy scan, `ja`, uninstall | `update-mac.command`, `uninstall-mac.command`, `kassensturz/update_scan.py`, `tests/test_update_scan.py` | Refuses unsigned, older and dirty; a new tree with `import fints` is refused before any code from it runs |
| `readme-security` | must | docs | README for Weg 1; Render/Docker demo-only without an initial password | `README.md` | No instruction stores a bank PIN, a mail password, a LAN bind or a real password on Render |
| `device-verification` | must | docs | Run §6 on the real Mac and iPhone | `docs/security-model.md` | Every row has a result and, where needed, a follow-up |

---

## 6. To verify on the real devices

These assumptions shape the implementation but could not be tested here. The results go into this table (`device-verification`).

| # | Assumption | Why it matters | If false |
|---|---|---|---|
| V1 | A request from the Mac's own browser arrives with `X-Forwarded-For` = a Mac tailnet IP, with or without identity | Gate condition 6, only if the Mac is pinned | Keep the Mac off the device list |
| V2 | `tailscale status --json` (incl. peers' `StableID`, `TailscaleIPs`, `UserID`), `tailscale serve status --json` (incl. TCP handlers and paths) and `tailscale lock status` work from the user session and inside the sandbox | Self-check, device pinning | Parse what exists; unreadable serve state blocks |
| V3 | `tailscale serve --bg --https=443 <target>` syntax | Installer | Use the documented syntax |
| V4 | EB accepts the `ts.net` callback; `/auth` returns an `https://…enablebanking.com` URL; `GET /application` exists | §3.4 | Adjust the host check; `eb_app` becomes `unknown` plus a manual Control Panel check |
| V5 | DKB returns the joint account and/or Visa through EB restricted mode | §3.1 | CSV import |
| V6 | `SameSite=Strict` `__Host-` cookie survives a PWA cold start | §3.7 | `Lax` |
| V7 | Face ID autofill in the standalone PWA with the hidden username field | §3.6 | Visible field; passkeys earlier |
| V8 | Safari honours `Clear-Site-Data` | §3.12 | Client wipe covers it |
| V9 | `security -i` from stdin without prompt; reading from the LaunchAgent without prompt | §3.10 | `keyring` macOS backend; never argv |
| V10 | `sysadminctl -screenLock status` without admin | `macos` | `unknown` plus manual instruction |
| V11 | App-switcher snapshot taken after `visibilitychange` | `privacy-cover` | Residual risk; client-side wipe still applies on return |
| V12 | Removing the `funnel` nodeAttr makes `tailscale funnel` fail | §4.2 | The serve check blocks anyway |
| V13 | Tailnet Lock works on the free plan with the Mac (and, if possible, the iPhone) as trusted keys | §4.2, `tailnet_lock` block | `tailnet_lock` becomes warn; T7/T13 residuals as without Tailnet Lock |
| V14 | `tmutil addexclusion` without admin | §3.9 | Ask for the admin password once |
| V15 | `tailscale serve` (Standalone, its tailscaled/system extension) can proxy HTTPS to a Unix socket in a 0700 folder in the owner's home | §3.5 transport | TCP fallback on 48484 with the PID check; T19 residual stays |
| V16 | The EB Control Panel accepts an uploaded certificate for a locally generated key | §3.3 | `.pem` download on the Mac into `~/Kassensturz-Daten/import/` only |
| V17 | The restricted personal EB application cannot initiate payments (or PIS can be switched off), and the DKB app's AIS consent screen shows no amount or payee; record its exact wording | §3.4, rule 1 | `eb_app` warn; residual risk T14 as written; rule 1 wording adjusted to the real screen |
| V18 | `sandbox-exec` with the profile runs Python, uvicorn on the socket, the named CLIs (incl. Tailscale IPC and securityd), and denies the canary, `~/.ssh` and browser profiles | §3.22 | **Stop before real data** and decide: a dedicated standard macOS user for the server (separate design), or accept T24 as a residual risk with the owner rule "no logged-in broker or PayPal web sessions on this Mac" |
| V19 | A Safari "Zum Dock hinzufügen" web app runs without extensions and with its own cookies | Mac access, if enabled | Keep the Mac off the device list |
| V20 | Where the TR app lets the owner sign out other devices and web sessions | §4.8 to-do | Tell the owner to ask TR support |
| V21 | `tmutil deletelocalsnapshots /` works; the TM destination's encryption is detectable (`tmutil destinationinfo`, `diskutil`) | §4.5, `timemachine` | Manual instruction; check shows `unknown` |
| V22 | iCloud Keychain offers the saved password on other hosts of the same `*.tailX.ts.net` | T7, passkey priority | If not, passkeys can stay SHOULD at lower priority |

---

## 7. Red-team review: what changed

Two red-team passes attacked the first version of this plan. Attacks the plan already stopped (CSRF, rebinding, a stolen session planting a key, Kassensturz calling a payment path, LAN sniffing, stored XSS) are not repeated here. These amendments were adopted:

| # | Attack that survived the first plan | Amendment |
|---|---|---|
| R1 | Swapped consent link at the 180-day renewal; a key thief using EB's own `/payments` | Renewal only in the window (§3.4); DKB-screen rule (§1.4 rule 1, consent sheet); `eb_app` check and V17; locally generated key (§3.3); DKB password in iCloud Keychain (rule 7) |
| R2 | Old program copy or old tag on migrated data | `secrets` column dropped; old copies to the Trash; socket or new port; older tags refused (§3.2, §3.17) |
| R3 | Old credentials still valid at the providers (TR cookies, mailbox) | Migration in `setup` with a concrete to-do list, red check, weekly push, new password ≠ old (§3.2, §4.8) |
| R4 | Old VAPID key plus never-unsubscribed iPhone subscription puts any text on the lock screen | `sw.js` shows only its own texts; stale subscriptions removed on app start (§3.11) |
| R5 | Port squatting (demo container, other users) and TCP-mode serve handlers forging headers | Unix socket preferred; dedicated port and PID check; serve check every 60 s, block on any TCP or extra handler, fail closed when stale (§3.5) |
| R6 | Server-driven TAN and "confirm in your bank app" UI survived | Prompt machinery deleted; tests forbid it (§3.2) |
| R7 | Malicious update: no trust anchor, tests from the new tree, build backend runs | Git checkout, signed newer tags, installed-copy scan before any new code, `--no-install-project`, hashed uv tarball (§3.17) |
| R8 | Code inside Kassensturz reading the owner's browser sessions and SSH keys | Process sandbox (§3.22) |
| R9 | Tailscale control plane MITM without Tailnet Lock | Tailnet Lock MUST and blocking; CT watch as owner option (§4.2) |
| R10 | Leaked IBAN and names → direct-debit fraud | Masked IBANs, no address, new-creditor Hinweis (§3.23) |
| R11 | Third-party text inside system-looking messages | Fixed titles and error texts, labelled sender text, mini-transfer Hinweis (§3.23) |
| R12 | TR via EB trains entering the TR PIN on a redirected page | TR is CSV-only (§3.1) |
| R13 | Backups openable via the login keychain from Time Machine | X25519 backup key wrapped only by the app password; no EB key in backups; TM encryption check (§3.13) |
| R14 | Local processes forge every gate header; XFF rotation beats the throttle | Guarantee corrected; device pinning makes XFF non-rotatable; socket (§3.5, §3.6) |
| R15 | Any device of the owner's Tailscale user passes; autofill across `*.ts.net` | Device allowlist; passkeys SHOULD (§3.5, §3.6) |
| R16 | Second serve handler on the same origin | Any other handler on the host blocks; foreign service workers unregistered (§3.5, §3.12) |
| R17 | Full CSV export with the passcode | Export only in the Terminal (§3.13) |
| R18 | Thief changes the app password from the phone | Password change only in the Terminal (§3.6) |
| R19 | Notfall-Sperre cannot revoke EB with a locked vault but reports success | Per-step results, password path to finish (§3.18) |
| R20 | EB `.pem` lingering in Downloads, iCloud, TM | Key generated in the Terminal (§3.3) |
| R21 | Old backups readable with a leaked old password | Re-encrypt retained backups on password change (§3.13) |
| R22 | Password reuse with the public Render copy | No initial password on Render; demo password; setup warning (§3.20) |
| R23 | Test-instance flag reopening a LAN bind on real data | Test-instance refuses real data and the Mac's data dir (§3.20) |
| R24 | Redaction filter on the root logger misses child loggers, uvicorn, stderr | Filter on every handler; uvicorn and excepthooks routed (§3.14) |
| R25 | Stale screen and polling defeat the idle lock | Client-side input timer; `seen` only on user activity (§3.7) |
| R26 | Browser extensions on the Mac read the UI | Mac access off by default (§3.5) |
| R27 | Persistence through a newly added push device | Step-up and notice for new devices (§3.11) |

Not adopted, with reason: a Chrome extension policy profile (Mac access is off by default instead); a per-TCP-peer throttle bucket (device pinning makes the client address meaningful); CT monitoring inside Kassensturz (it would be a new outbound host; the owner can use an external watcher).
