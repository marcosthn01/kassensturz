# Kassensturz – Sicherheitsmodell für „Weg 1"

**Status:** decided, ready for implementation · 2026-12-01
**Scope:** the real installation on the owner's MacBook (macOS), reached from his iPhone through Tailscale. The Render test copy and Docker are demo-only and outside these guarantees (§3.20).
**Audience:** section 1 and the owner's checklists in section 4 are written in German for the owner. Everything else is in English for the engineers who build it (same convention as `docs/ui-guide.md` and `docs/design-spec.md`).
**Precedence:** for anything security-related this document wins over `docs/design-spec.md`: data sources and connectors, login and lock, sessions, exports and backups, push texts, what the phone stores, outbound requests. Known conflicts are listed in §3.21. It does not plan styling.

Keywords: **MUST** = required before real bank data goes into the new version. **SHOULD** = expected; build it unless a measured reason says otherwise.

Confidence of external facts is marked where it matters: *verified* (read in source code or primary documentation), *likely* (seen through secondary sources or search snippets), *unsure* (must be checked on the real devices, §6).

---

## 0. Decisions at a glance

1. **Nothing in Kassensturz can move money or trade.** The three connectors that hold such credentials (FinTS with PIN, DKB web login, Trade Republic web session) are **deleted from the code**, not switched off by a flag. Their stored secrets are wiped by a one-time migration. The IMAP e-mail connector is removed as well (§3.1).
2. **The only live bank access is a PSD2 read-only consent** (account information, AIS) through a production Enable Banking app in restricted personal mode. Its HTTP client can only call an allowlist of read paths. A test fails if a payment path appears (§3.4).
3. **Credentials never travel over the network.** The Enable Banking key is imported only in the Mac's Terminal. No API endpoint accepts a secret (§3.3).
4. **Kassensturz listens only on 127.0.0.1** and refuses to start otherwise. It answers only requests forwarded by `tailscale serve` from a device of the owner's own Tailscale user, and it always rejects Funnel traffic. The LAN ("WLAN") mode is removed (§3.5).
5. **Login:** a strong app password (at least 12 characters, blocklist), filled by Face ID from iCloud Keychain. After 5 minutes without use the session locks and needs the password again. Sensitive actions need a fresh confirmation (step-up). Setting and resetting the password happens only in the Mac's Terminal (§3.6, §3.7).
6. **At rest:** FileVault is mandatory; without it Kassensturz shows no data. Connector secrets stay in the password-wrapped vault. The vault key for unattended syncing lives in the **login keychain**, never in a file. The whole database is **not** encrypted by the app; the reasons are in §3.9.
7. **The phone stores no financial data.** Only the app shell is cached. Logging out wipes caches, storage and the device's push subscription (§3.12).
8. **Push texts are content-free by default.** Amounts are opt-in. A notification can only open Kassensturz itself (§3.11).
9. **No plaintext database ever leaves the Mac over the network.** Backups are written on the Mac, encrypted. A CSV export needs a step-up and shows a warning (§3.13).
10. **Emergency lock** ("Notfall-Sperre"), available from any signed-in device: it revokes the bank consent and all sessions and push subscriptions, and locks the vault. Only the Terminal on the Mac lifts it (§3.18).
11. **Self-check** in the app and as `kassensturz check`: FileVault, loopback binding, serve, Funnel, Tailscale identity, connector allowlist, file permissions, backups, consent expiry. Critical failures put the server into a blocked state that serves no data (§4.7).
12. **No self-update on the real installation.** Installs use `uv sync --locked` with hashes from `uv.lock`; updates are deliberate (§3.17).

---

## 1. Was Kassensturz kann und was nicht

*Für dich, in einfachen Worten. Hier steht nur, was durch den Aufbau gilt, sobald der Plan umgesetzt ist, nicht durch Glück oder gute Absicht.*

### 1.1 Das Versprechen

- **Kassensturz kann kein Geld bewegen.** Im Programm gibt es keine Überweisung, keine Lastschrift, keine Wertpapier-Order, keinen Sparplan und keine Auszahlung. Ein automatischer Test schlägt Alarm, sobald jemand so etwas einbaut.
- **Kassensturz hat keinen Schlüssel, mit dem man Geld bewegen könnte.** Es speichert keine DKB-PIN, kein Online-Banking-Passwort, keine Trade-Republic-PIN, keine Trade-Republic-Sitzung und kein E-Mail-Passwort. Selbst wer Kassensturz komplett knackt, findet nichts, womit er überweisen oder handeln kann.
- **Der Bankzugang ist nur eine Lese-Freigabe.** Kassensturz liest DKB-Konten über die offizielle PSD2-Schnittstelle (Enable Banking). Diese Freigabe kann nur Kontostände und Umsätze lesen. Sie gilt höchstens 180 Tage (bei Trade Republic 90). Erneuern kann man sie nur, wenn **du** in der DKB-App bestätigst. Beenden kannst du sie jederzeit.
- **Zugangsschlüssel richtest du nur am Mac ein, im Terminal.** Über das Netz lässt sich kein Bankzugang anlegen, ändern oder umleiten, auch nicht mit einer gestohlenen Anmeldung.
- **Aus dem Internet ist Kassensturz nicht erreichbar.** Es hört nur auf den Mac selbst (127.0.0.1). Dein iPhone kommt über Tailscale hin, und zwar nur Geräte, die mit **deinem** Tailscale-Konto angemeldet sind. Öffentliche Freigaben (Tailscale Funnel) lehnt Kassensturz immer ab. In fremden WLANs (Café, Hotel) sieht niemand etwas.
- **Über das Netz sieht ohne dein Kassensturz-Passwort niemand Daten.** Am iPhone setzt Face ID das Passwort aus dem Schlüsselbund ein. Nach 5 Minuten ohne Nutzung sperrt sich die App wieder.
- **Ohne FileVault zeigt Kassensturz keine Daten.** Ist die Festplattenverschlüsselung des Macs aus, bleibt die App gesperrt und sagt dir, warum.
- **Auf dem iPhone speichert Kassensturz keine Finanzdaten.** Gespeichert ist nur die App selbst (Aussehen und Code); Ausnahme sind nur CSV-Dateien, die du selbst exportierst. Beim Abmelden löscht Kassensturz alles, was es auf dem Gerät hatte, auch die Anmeldung für Mitteilungen.
- **Mitteilungen verraten nichts.** Standardmäßig steht darin nur „Neuer Hinweis" oder Ähnliches, keine Beträge, keine Händler, keine Namen. Apple kann den Inhalt nicht lesen. Ein Tipp auf eine Mitteilung öffnet immer nur Kassensturz, nie eine fremde Seite.
- **Eine unverschlüsselte Kopie deiner Datenbank kann man nicht herunterladen.** Sicherungen schreibt der Mac selbst, verschlüsselt mit deinem Passwort. Eine CSV-Datei exportierst du nur nach erneuter Bestätigung.
- **Der Apple-Pay-Link kann nur Zahlungen eintragen, nichts lesen.** In der Datenbank liegt er nur als Prüfsumme.
- **Notfall-Sperre:** Von jedem deiner Geräte aus beendest du mit einem Tipp die Bankfreigabe, alle Anmeldungen und alle Mitteilungen. Weiter geht es danach nur am Mac im Terminal.
- **Selbstprüfung:** In den Einstellungen unter „Sicherheit" und am Mac mit `kassensturz check` siehst du jederzeit, ob alles sicher eingestellt ist (FileVault, Tailscale, keine öffentliche Freigabe, nur Lese-Zugänge).
- **Kein heimliches Update.** Kassensturz aktualisiert sich auf deinem Mac nie selbst. Es installiert Pakete nur in genau den geprüften Versionen.

### 1.2 Was dafür wegfällt

- **DKB über FinTS** und **DKB-Web-Login**: entfernt. Beide brauchten dein Banking-Passwort, mit dem man auch überweisen kann. Ersatz: PSD2 (Enable Banking) für Giro- und Gemeinschaftskonto, CSV-Import für die Visa-Karte.
- **Trade Republic live**: entfernt. Die Web-Sitzung, die Kassensturz dafür speichern musste, kann auch Wertpapiere kaufen und verkaufen. Ersatz: der CSV-Transaktionsexport aus der TR-App (Depot und Verrechnungskonto) und, wenn du willst, das Verrechnungskonto über PSD2.
- **E-Mail-Belege**: in Weg 1 aus. Ein App-Passwort öffnet immer das ganze Postfach, inklusive Senden und Passwort-Zurücksetzen bei anderen Diensten. Bereits erkannte Belege bleiben.
- **WLAN-Modus** (`http://192.168…:8484`): entfernt. Unterwegs und zu Hause geht alles über Tailscale.
- **„Komplette Sicherung" zum Herunterladen**: entfernt. Ersatz: verschlüsselte Sicherungen auf dem Mac.
- **Apple Pay über eine Textdatei in iCloud Drive**: aus. Der Kurzbefehl schickt direkt an Kassensturz.

### 1.3 Was bleibt (ehrlich)

Nichts ist zu 100 % sicher. Das hier kann trotz allem passieren:

- **Wer deinen Mac entsperrt in der Hand hat** oder **Schadsoftware unter deinem Benutzer** laufen lässt, kann deine Finanzdaten lesen. Geld bewegen kann er über Kassensturz trotzdem nicht. Schutz: kurze Bildschirmsperre, starkes Mac-Passwort, nur Software aus vertrauenswürdigen Quellen.
- **Wer dein iPhone samt Code hat**, kommt in Kassensturz, wenn er Face ID umgeht oder der Schlüsselbund sich mit dem Code öffnen lässt (der „Schutz für gestohlene Geräte" verhindert das unterwegs). Dann sieht er Daten, bis du das iPhone in Tailscale entfernst. Bewegen kann er auch hier nichts.
- **Enable Banking** sieht als regulierter Kontoinformationsdienst alle abgerufenen Kontodaten. **Apple** und **Tailscale** sehen nur Metadaten (wann, wie oft), keine Inhalte.
- **Stiehlt jemand den Enable-Banking-Schlüssel**, kann er bis zum Widerruf deine Kontodaten lesen, aber nicht bezahlen.
- **Alte Kopien von früher** (Time Machine, heruntergeladene Sicherungen) können Bank-PINs und Passwörter enthalten, falls du FinTS, DKB-Web, Trade Republic oder E-Mail früher eingerichtet hattest. Deshalb änderst du diese einmal (§4.8).
- **Ein bösartiges Software-Update** (eine Python-Bibliothek, dein GitHub-Konto) könnte Daten ausleiten. Dagegen helfen nur fest gepinnte Versionen und bewusstes Aktualisieren.
- **Ein schwaches Kassensturz-Passwort** könnte aus einer gestohlenen verschlüsselten Sicherung offline erraten werden. Deshalb mindestens 12 Zeichen, am besten vier zufällige Wörter.
- **Exportierte CSV-Dateien** sind unverschlüsselt und liegen danach außerhalb von Kassensturz (z. B. in iCloud Drive).
- **Das Gemeinschaftskonto** enthält auch die Umsätze deiner Freundin. Für sie gelten dieselben Schutzmaßnahmen und Restrisiken. Sag es ihr.
- **Phishing gegen deine Bank-App** bleibt ein Risiko außerhalb von Kassensturz. Kassensturz löst nach diesem Umbau **nie** eine Freigabe in der DKB- oder TR-App aus, außer wenn du selbst die 180-Tage-Freigabe erneuerst.
- **Ist der Mac aus, im Ruhezustand oder abgemeldet**, ist Kassensturz nicht erreichbar. Das ist gewollt: Im Zweifel ist es zu.
- Einige Annahmen über Enable Banking, iOS und Tailscale sind nur „wahrscheinlich" und werden am echten Gerät geprüft (§6).

### 1.4 Deine sechs Regeln

1. **Bestätige in der DKB- oder TR-App nie etwas, das du nicht gerade selbst ausgelöst hast.** Kassensturz fragt dort nie nach, außer bei der Erneuerung alle 180 Tage, die du selbst startest.
2. **FileVault an, Bildschirmsperre sofort, keine automatische Anmeldung** am Mac.
3. **Am iPhone „Schutz für gestohlene Geräte" einschalten** (Einstellungen → Face ID & Code) und die Mitteilungsvorschau für Kassensturz auf „Wenn entsperrt" stellen.
4. **Tailscale nur mit deinem eigenen Konto**, mit Zwei-Faktor-Schutz. Teile den Mac mit niemandem in Tailscale.
5. **Kassensturz-Passwort**: mindestens 12 Zeichen, nirgends sonst verwendet, nur im iCloud-Schlüsselbund gespeichert.
6. **Updates nur bewusst** (§4.9), nie aus einer Quelle, die du nicht kennst.

### 1.5 Notfall

| Was ist passiert? | Sofort | Danach |
|---|---|---|
| iPhone verloren oder gestohlen | Auf einem beliebigen Gerät `login.tailscale.com` öffnen → das iPhone entfernen. Ab da kommt es nicht mehr an den Mac. „Wo ist?" → als verloren markieren. | Am Mac: `kassensturz notfall` (oder in der App auf einem anderen Gerät „Notfall-Sperre"). Neues iPhone: neu anmelden. |
| Mac gestohlen | „Wo ist?" → sperren oder löschen. In Tailscale den Mac entfernen. Im Enable-Banking-Kontrollzentrum die Application löschen. Damit ist der Schlüssel wertlos. | Daten sind durch FileVault geschützt, wenn der Mac aus oder gesperrt war. |
| Verdacht auf Schadsoftware am Mac | In der App „Notfall-Sperre". | Mac prüfen oder neu aufsetzen. Kassensturz-Passwort und Mac-Passwort ändern. Neue Enable-Banking-Application anlegen. |
| Unbekannte Freigabe-Anfrage in der DKB-App | **Ablehnen.** Sie kommt nicht von Kassensturz. | DKB informieren. |

---

## 2. Threat model

**Assets.** A1: the ability to move money or trade (after this plan Kassensturz holds none). A2: financial data (balances, bookings, holdings, contracts, the partner's joint-account data). A3: credentials Kassensturz holds (app password hash, vault key, Enable Banking private key and session, VAPID key, wallet token hash, session tokens). A4: integrity of the data (fake bookings, altered rules). A5: availability.

**Trust boundary.** Trusted: the owner, his unlocked Mac user session, his iPhone while it is in his hand, Apple's OS security, the regulated AISP (Enable Banking) for data in transit. Not trusted: everything on the network, other tailnet nodes, web pages, file contents, dependencies beyond the pinned lockfile.

| # | Attacker | What they could get today | Mitigation in this plan | Residual risk |
|---|---|---|---|---|
| T1 | **Lost/stolen iPhone, locked**, passcode unknown | PWA cookie (90 days); a forensic extraction could lift cookie plus Tailscale node key | No financial data on the phone (§3.12). 30-day session plus 5-minute idle lock: a lifted cookie alone shows nothing without the password (§3.7). Owner removes the device in the Tailscale admin console (§1.5). Tailscale key expiry stays on. | A forensic attacker with the cookie and node key must still guess the app password online, which the throttle limits. Low. |
| T2 | **Stolen iPhone with known passcode / grabbed unlocked** | Today: full read for 90 days, CSV and full DB backup download, the means to change connections | Idle lock needs the app password; iCloud Keychain autofill is behind Face ID, and with Stolen Device Protection it needs biometrics away from familiar places (*likely*). Step-up for export and connection changes (§3.7). No backup download (§3.13). Nothing money-capable exists. Kill switch: Tailscale admin console, Notfall-Sperre (§3.18). | If the thief gets past the keychain (passcode fallback while SDP is off, or at a familiar location), they can read data until the device is removed from the tailnet. No money movement. |
| T3 | **Stolen Mac, powered off** | Today: nothing, *if* FileVault is on; otherwise the plaintext DB and the `.vaultkey` file | FileVault is mandatory; the app enters blocked mode without it (§3.9). No key file (§3.10). | Brute force of the Mac password against FileVault on Apple silicon is rate-limited by the Secure Enclave. Low. |
| T4 | **Stolen Mac, sleeping or at the lock screen** | Same as T3 plus a running process; DMA/cold-boot attacks | Password required immediately on wake (owner setting, checked best effort). Kassensturz is only reachable through the tailnet, so the thief cannot use the network path without a tailnet device and the app password. Owner removes the Mac from Tailscale and deletes the EB application (§1.5). | Hardware attacks on a locked Apple-silicon Mac are out of scope. Low. |
| T5 | **Mac used or stolen while logged in and unlocked** | Everything readable by the user: DB, logs, keychain items readable through `/usr/bin/security`, the program folder | Short display sleep and immediate lock (§4.1). Nothing money-capable stored. Notfall-Sperre from the phone. | **Full data leak possible.** No money movement through Kassensturz. Stated honestly in §1.3. |
| T6 | **Malware running as the owner on the Mac** | DB file, keychain item (no prompt, see §3.10), program code (can be modified to capture the app password at the next login), local API with forged Tailscale headers | Nothing money-capable stored or reachable. Data dir excluded from Time Machine, backups encrypted. Program folder outside TCC-protected and synced folders. Self-check detects config changes (Funnel, bind, connectors). LuLu as an optional outbound firewall (§4.1, SHOULD). | **Full data leak possible.** No code-signing or Secure Enclave key without a signed native app. Malware could also attack the owner's banking outside Kassensturz. |
| T7 | **Another device in the tailnet**: a future partner device, a shared node, a tagged server, a device added through a compromised Tailscale/IdP account | Today: the login page (the password is then the only barrier); any `*.ts.net` Host accepted | Identity gate: only `Tailscale-User-Login` equal to the pinned owner login passes. Shared users, tagged nodes and identity-less requests are rejected before any page is served (§3.5). Tailscale policy: grants only `autogroup:member → autogroup:self` on tcp:443; device approval; Tailnet Lock (§4.2). | A compromised IdP account without Tailnet Lock could add a device under the owner's identity; that device still needs the app password. Tailnet Lock removes this. |
| T8 | **Someone on the same Wi-Fi** (café, hotel, home guest) | Today, in WLAN mode: the login page over plain HTTP, sniffable password and cookie | Loopback-only bind, enforced at start; WLAN mode removed (§3.5). All phone traffic is WireGuard-encrypted inside Tailscale. macOS firewall on. | None from Kassensturz. Other macOS services (AirDrop, sharing) are the owner's general Mac hygiene. |
| T9 | **The internet** | Today: nothing unless Funnel or a port forward is set; nothing in the app objects | Loopback bind. Funnel removed in the tailnet policy (owner) **and** rejected in the app (`Tailscale-Funnel-Request`, no identity), **and** detected by the self-check, which blocks (§3.5, §4.7). | The machine name appears in public Certificate Transparency logs (*verified*); a neutral name hides the purpose. It is not reachable. |
| T10 | **Malicious bank text, e-mail text, CSV, Shortcut payload** (counterparty names, remittance info, file contents) | XSS if rendering slipped; resource exhaustion | All rendering through the escaping `html` template (audited), plus a strict CSP (§3.8). Size caps checked before reading (§3.16). CSV export neutralises formulas (audited). Parameterised SQL (audited). No HTML mail rendering, no PDF parsing. | A new XSS bug in the redesign would be contained by the CSP (no inline script, no external connections). Low. |
| T11 | **Malicious web page opened on the phone or the Mac** (the browser is inside the tailnet) | CSRF, DNS rebinding, login brute force, reading responses | Custom header `X-Kassensturz: 1` plus Origin check on every state-changing request; `SameSite=Strict` cookie, which in the PWA lives in a separate cookie jar from Safari anyway; exact Host pinning defeats rebinding; no CORS; `frame-ancestors 'none'` (§3.7, §3.8). | None found. |
| T12 | **Compromised dependency**, malicious PyPI update, GitHub account takeover, `curl \| sh` installer | Code execution inside the server: full data read, exfiltration | Fewer dependencies (FinTS, sepaxml, mt-940, websockets, dkb-robo, selenium and curl-cffi go away). `uv sync --locked` with hashes. No self-update. Updates only by an owner-chosen tag (§3.17). Outbound allowlist in Kassensturz's own HTTP layer (§3.16). Optional LuLu. | A malicious pinned dependency, or a malicious update the owner chooses to pull, can exfiltrate data. Never money. |
| T13 | **Tailscale** (coordination server, DERP relays, cert issuance) | Without Tailnet Lock: inject a node; DERP sees only ciphertext | WireGuard end-to-end; TLS cert private key stays on the Mac; Tailnet Lock means new nodes need a signature from the owner's devices (§4.2). | Without Tailnet Lock, a compromised coordination server could add a node; it still needs the app password. Metadata (who talks to whom, when) is visible to Tailscale. |
| T14 | **Enable Banking** | All AIS data in transit; a stolen EB application key reads linked accounts until the consent expires | Restricted production app: only accounts linked in the Control Panel (*likely*). AIS only; PIS needs a PISP licence (*likely*) and the bank's SCA with dynamic linking (*verified*). Revoke via `DELETE /sessions/{id}` and by deleting the application (§3.4). | EB sees the data (regulated AISP, Finnish FIN-FSA). A compromise of EB leaks data, not money. |
| T15 | **Apple** (Web Push service, iCloud) | Push payload content (no; RFC 8291 encrypted, *verified*); metadata; iCloud Drive files (Apple Pay text file, exported CSV) | Content-free push by default (§3.11). iCloud Apple Pay file path removed (§3.15). Exports warn. iCloud Keychain holds the password end-to-end encrypted (*verified*). | Push metadata (timing). Exports the owner chooses to store in iCloud Drive are not end-to-end encrypted unless Advanced Data Protection is on. |
| T16 | **Old copies**: Time Machine, APFS snapshots, exported `kassensturz-backup-*.sqlite` on the phone or in iCloud, leftover temp copies in `$TMPDIR` | Old DBs with encrypted FinTS PIN, DKB password, TR PIN and cookies, IMAP password, plus `.vaultkey` if auto-unlock was ever on, which decrypts them | The migration wipes the secrets in the live DB and deletes stale temp copies (§3.2). The owner changes the affected passwords and PINs and deletes old export files (§4.8). The data dir is excluded from Time Machine from now on. | Old Time Machine snapshots keep old data until they age out; the credential changes make old secrets useless. |
| T17 | **Approval fatigue / social engineering** against the DKB or TR app | Today: Kassensturz's FinTS, DKB-web and TR syncs ask for app approvals regularly, which trains the owner to approve prompts | After removal, Kassensturz never triggers an approval except the owner-initiated consent renewal. Owner rule 1 (§1.4). | Phishing outside Kassensturz remains. |
| T18 | **A stolen session leaves persistence** (push subscription to an attacker endpoint, wallet token) | *Verified* in the audit probe: both survived logout-everywhere | Push endpoint allowlist; subscriptions bound to sessions; wiped on logout-everywhere, password change and Notfall-Sperre; wallet token stored as a hash and shown only at creation (§3.11, §3.15). | None known. |
| T19 | **A local process on the Mac reaches 127.0.0.1:8484** and forges proxy and identity headers | Same as a tailnet client: the login page | It still needs a session or the password; throttle; same-user processes already fall under T6. | Covered by T6. |

---

## 3. Architecture decisions

### 3.1 Data sources (one decision per source)

| Source | Decision | Credential stored | Can it move money or trade? |
|---|---|---|---|
| DKB Girokonto | **Enable Banking AIS** (production app, restricted mode). Primary path. | EB application private key (vault) + EB session id (vault) | No. AIS consent only (`access.valid_until`); no PIS code path; a payment would need the bank's SCA with dynamic linking. |
| DKB Gemeinschaftskonto | Enable Banking AIS if DKB returns it when linking accounts in the EB Control Panel (*unsure*); otherwise **CSV import** from DKB web banking. | Same as above, or none | No. |
| DKB Visa | **CSV import** (DKB 2023 format, already parsed). Check once whether EB lists a CARD account; use it if so. Never fall back to storing DKB web or FinTS credentials. | None | No. |
| Trade Republic Verrechnungskonto | **CSV import** of the TR "Transaktionsexport" (in-app, beta). **SHOULD**: an optional second EB AIS connection for the balance (90-day consent, poor transaction data per user reports). | None, or the EB key | No. |
| Trade Republic Depot | **CSV import** of the TR Transaktionsexport; holdings computed from the trade history (SHOULD, see work item `tr-csv-holdings`). Values: last known price from the export or manual entry. No live price feed in this plan. PSD2 does not cover depots (*likely*). | None | No. |
| Kassenbelege per E-Mail | **Off in Weg 1.** The IMAP connector is deleted; existing receipts stay; the parsing helpers move to `engine/receipts.py`. A later re-enable is a separate decision and only for a dedicated receipts-only mailbox fed by a forwarding filter, never one used as a login or recovery address anywhere. Free Yahoo accounts cannot auto-forward (*verified*). | None | — |
| Apple Pay | **Shortcut webhook** `POST /api/hooks/wallet/<token>` through the tailnet. Write-only. The iCloud Drive text file is removed in mac mode (§3.15). | Token **hash** only | No. It can only add Apple Pay events (integrity, A4). |
| Manual accounts, CSV from other banks | Unchanged. | None | No. |

### 3.2 Removing money-capable connectors: code removal, not a flag

**Decision: delete the code.** Delete `kassensturz/connectors/fints_dkb.py`, `kassensturz/connectors/dkb_web.py` and `kassensturz/connectors/traderepublic.py`, and the IMAP connector class plus its network code in `kassensturz/connectors/email_imap.py`. Remove them from `sync.CONNECTORS`. Remove the `fints` and `websockets` dependencies and the `dkb-web` extra from `pyproject.toml`, and re-lock `uv.lock`. Remove the `.dkb-web` handling in `start.command`.

**Why not a build flag:** a flag leaves money-capable code and its dependencies (`fints` has `sepa_transfer` and `sepa_debit`; `sepaxml` builds pain.001 messages) installed and one environment variable away. Anyone who can edit the plist or the settings could switch it back on. "By construction" needs the code to be absent. The git history keeps it.

**Guard rails (tests, MUST):**
- `tests/test_security_model.py::test_only_read_only_connectors`: `set(CONNECTORS) == {"enablebanking"}`.
- `test_no_money_moving_code`: scans `kassensturz/**/*.py` for forbidden imports (`fints`, `dkb_robo`, `selenium`, `websockets`, `pytr`, `imaplib`, `smtplib`) and forbidden tokens (`/payments`, `simpleCreateOrder`, `sepa_transfer`, `sepa_debit`, `createSavingsPlan`, `payout`, `cancelOrder`). It fails on any hit.
- `test_lockfile_has_no_banking_write_libs`: `uv.lock` contains no package named `fints`, `sepaxml`, `mt-940`, `dkb-robo`, `seleniumbase`, `selenium` or `curl-cffi`, and `kassensturz` no longer lists `websockets` as a direct dependency.
- Remove `POST /api/jobs/{id}/answer` (it existed for TAN and app-approval prompts, which no remaining connector asks).

**Migration of existing installations (MUST, runs once at the first start of the new version, inside one transaction, idempotent):**
1. For every `connections` row whose `type` is not `enablebanking`: set `secrets = NULL` and `state = NULL` (this wipes PINs, passwords, TR cookies and device seed, FinTS client data with owner names and account numbers, and IMAP UIDs). Detach its accounts (`accounts.connection_id = NULL`), so balances, bookings, positions and receipts stay as manual or CSV data. Then delete the connection row and its `sync_log` rows (they hold raw error texts).
2. Store `settings.security_migration = {"date", "removed": [types], "had_secrets": bool}`. The app shows it on the Sicherheit page and as a Hinweis; `kassensturz check` prints it with the owner's to-do list (§4.8).
3. Delete `data_dir/.netzwerk`, `data_dir/.dkb-web` and `data_dir/.vaultkey` (the vault key moves to the keychain, §3.10).
4. Clear all sessions (every device logs in again) and all push subscriptions. Rotate the VAPID keys (the old private key sits in old backups). Rotate the wallet token (store only its hash, §3.15).
5. Enable `PRAGMA secure_delete=ON` (on every connection from now on), then `VACUUM` and `PRAGMA wal_checkpoint(TRUNCATE)`, so the old secret blobs and the plaintext phone number and login name in `config` disappear from the file and the WAL.
6. Delete stale plaintext backups left by aborted downloads: files matching `kassensturz-backup-*.sqlite` in direct subfolders of `tempfile.gettempdir()` that are older than one hour.
7. Rotate the vault key and re-encrypt the remaining secrets at the next password entry (`kassensturz setup` or the first login), §3.10.

Acceptance: a fixture DB with one row of each removed type (secrets encrypted, a plaintext marker such as `+4917012345678` in `config`) → after migration no such rows exist, the bytes of the marker are absent from the `.sqlite` and `-wal` files, accounts and bookings are still there with `connection_id IS NULL`, and the notice exists. Running it twice changes nothing.

### 3.3 No credentials over the network

- The web API **never accepts a secret value**. `POST /api/connections` is removed. `PATCH /api/connections/{id}` accepts only `name` and `auto_sync`. Any `values` field returns 400.
- Enable Banking connections are created only in the Mac's Terminal: `kassensturz bank`. It asks for the application id and the `.pem` path (drag the file into the Terminal window), validates that the file holds an RSA private key, stores it in the vault, makes one test call (`GET /aspsps`), and offers to delete the `.pem` file. `kassensturz bank --weitere` adds a second bank (e.g. Trade Republic) with the same key. `kassensturz bank --neuer-schluessel` replaces the key after a rotation in the EB Control Panel.
- The redirect URL is not a setting. In mac mode it is always `https://<pinned-host>/api/eb/callback`.
- The web UI may: show status and consent expiry, start the consent ("Bei der Bank freigeben"), complete it, sync, revoke the consent, rename, toggle auto-sync, and delete (with step-up).

Result: a stolen session cannot plant, replace or redirect a bank key, and the private key never sits in the phone's Downloads or iCloud Drive.

### 3.4 Enable Banking hardening

- **Path allowlist in `EBClient.call`** (MUST). Allowed: `GET /aspsps`, `POST /auth`, `POST /sessions`, `GET /sessions/{id}`, `DELETE /sessions/{id}`, `GET /accounts/{uid}/balances`, `GET /accounts/{uid}/transactions`, `GET /accounts/{uid}/details`, `GET /application`. Anything else raises before any network I/O. Tests: `call("POST", "/payments")` and `call("POST", "/payments/x/submit")` raise; the `/auth` body has exactly the keys `access, aspsp, state, redirect_url, psu_type`, and `access` has exactly `valid_until`.
- **Production only.** Set up a production app in restricted mode and link the accounts in the Control Panel (*likely*: the free personal mode is restricted to linked accounts). SHOULD: call `GET /application` (*unsure* whether it exists in this form) and show environment and redirect URLs in the self-check; refuse if it reports a sandbox app.
- **Consent length:** keep reading `maximum_consent_validity` from `/aspsps` (180 days for DKB, 90 for TR, *likely*). A Hinweis and a generic push go out 14 days before expiry. At expiry the sync stops with "Freigabe abgelaufen" (fails closed).
- **Authorization URL check:** the URL returned by `POST /auth` must be `https://` and its host must end in `.enablebanking.com` (*unsure* about the exact host; verify on the first real response and widen to https-only if EB redirects straight to a bank domain). Otherwise refuse.
- **`state`:** 128-bit random, single use, expires after 30 minutes. The callback deletes it on use.
- **Callback page:** fixed German messages chosen by `error` code. `error_description` and exception texts are never reflected (audit finding).
- **Revoke ("Freigabe beenden"):** `DELETE /sessions/{session_id}` (*likely* in the OpenAPI), then wipe `session_id`, `accounts`, `valid_until` and `auth_state`. Part of the Notfall-Sperre.
- **Pagination guard:** stop when a `continuation_key` repeats. Dedupe defensively when `entry_reference` and `transaction_id` are empty (TR): date + amount + hash of the remaining fields.
- **Rate:** clamp `sync_hours` to at least 6. PSD2 RTS Art. 36(5) allows an AISP four unattended accesses per 24 hours; more risks 429s or blocks.

### 3.5 Network: loopback only, Tailscale Serve, identity gate

**Binding (MUST).**
- `kassensturz serve` binds `127.0.0.1:8484` only. In every mode except the test instance, a non-loopback `--host` or `KASSENSTURZ_HOST` makes it print a German error and exit with status 2. The `--cert` and `--key` options go away.
- `start.command` loses the WLAN question; `.netzwerk` is ignored and deleted. The Dockerfile and `docker-compose.yml` become demo-only (§3.20).
- uvicorn runs with `proxy_headers=False` in mac mode; Kassensturz resolves the forwarding headers itself (below), so it is unit-testable with `TestClient(client=("127.0.0.1", 50000), base_url="https://<host>")`.

**Publishing.** `tailscale serve --bg --https=443 http://127.0.0.1:8484` (exact CLI syntax *likely*; the installer verifies the result with `tailscale serve status --json`). HTTPS ends at Tailscale on the Mac. `tailscale serve` strips and resets the `X-Forwarded-*` and `Tailscale-*` headers and keeps the original Host (*verified* in `ipn/ipnlocal/serve.go`: `addProxyForwardedHeaders`, `addTailscaleIdentityHeaders`, `delHeaderVariants`).

**Pinned values** (written by `kassensturz setup` from `tailscale status --json`, stored in `settings.tailnet`): `host` = `Self.DNSName` without the trailing dot; `owner_login` = the `LoginName` of `Self.UserID`; `self_ips` = `Self.TailscaleIPs`. If Tailscale later reports a different host or login, the self-check fails and blocks until `kassensturz setup` runs again on the Mac.

**Network gate** (a middleware that runs first; MUST in mac mode). A request is served only if all of these hold, otherwise 403 with an empty body and no detail:
1. The TCP peer is loopback (`127.0.0.1` or `::1`).
2. `Host` equals the pinned host (no port, case-insensitive).
3. `X-Forwarded-Proto` equals `https`.
4. `X-Forwarded-For` holds exactly one address inside `100.64.0.0/10` or `fd7a:115c:a1e0::/48`. That address becomes the client for throttling and the session list.
5. No `Tailscale-Funnel-Request` header (any casing, `_` variants included).
6. `Tailscale-User-Login`, decoded if RFC 2047 Q-encoded, equals the pinned owner login. Exception: when the client address is one of `self_ips`, the request comes from the Mac itself; Tailscale may send no identity for local-machine traffic (comment in `serve.go`; *unsure*, test in §6). WireGuard stops other peers from using the Mac's own source address.
7. The server is not in blocked or remote-locked mode (§3.18, §4.7). In those modes, requests that passed 1–6 get 503 or 423 with a reason code, so the owner's phone can show why.

Only `GET /api/health` is answered for a loopback peer **without** forwarding headers (it returns `{"ok": true}` and nothing else); the CLI self-check uses it.

Tests (MUST): a request missing any single condition gets 403; Funnel header → 403 even with a valid identity; a wrong Host such as `attacker.tail1234.ts.net` → 403 (this is the audit probe, which today returns 200); IPv6 tailnet client OK; `/api/health` from the bare loopback OK and not from a tailnet client with a foreign identity.

**Defence in depth outside the app:** Funnel removed from the tailnet policy (§4.2), `tailscale serve status --json` checked every 10 minutes by the self-check (§4.7).

### 3.6 Login

- **First factor is the network** (owner's tailnet device, gate in §3.5). **Second is the app password.** Both are always required.
- **Password policy (MUST):** at least 12 characters, at most 1024; rejected if it appears (case-insensitive) in a bundled list of the 10,000 most common passwords (`kassensturz/data/common-passwords.txt`, from SecLists, MIT) or contains "kassensturz". The setup text suggests four random words. An existing shorter password still logs in, but the next screen forces a change before any data is shown.
- **Setup and reset only in the Terminal (MUST in mac mode):** `kassensturz setup` and `kassensturz reset-password` read the new password twice with `getpass`. `POST /api/auth/setup` returns 403 in mac mode ("Am Mac einrichten: Terminal → kassensturz setup"). This removes the audit finding that after `reset-password` the first tailnet client could claim the instance.
- **Face ID:** through iCloud Keychain password autofill. The login and unlock forms have a hidden `username` field with the fixed value `kassensturz` and `autocomplete="username"`, plus the password field with `autocomplete="current-password"`. The owner saves the password once; afterwards Face ID fills it. No new dependency.
- **Passkeys (WebAuthn):** SHOULD, later ([P2] in the design spec). RP ID = pinned host. Use `py_webauthn`, pinned in `uv.lock`. A passkey would replace typing, not the lock. Out of scope now because iCloud Keychain autofill gives the same Face ID UX with less code.
- **Throttle:** keep per-client (now the tailnet IP) and global limits. Check `Content-Length` before reading the body and cap the stream at 4 KB (audit: a 50 MB body was read before the 413). SHOULD: after 10 failed attempts within 15 minutes, send a generic push "Ungewöhnlich viele Fehlversuche bei der Anmeldung".
- `/api/auth/state` returns only `setup`, `logged_in`, `locked` (idle lock), `blocked` (reason code or null) and `test_instance`. It no longer reveals whether the vault is unlocked.

### 3.7 Sessions, idle lock, step-up, cookies

- **Cookie:** in mac mode `__Host-ks_session` with `Secure; HttpOnly; Path=/; SameSite=Strict`, no `Domain`, `Max-Age=2592000` (30 days). The `__Host-` prefix keeps other machines in the same `ts.net` tailnet site from setting or shadowing it (`ts.net` is on the Public Suffix List, *verified*). If Strict fails to survive a cold start of the standalone PWA on the real iPhone (*unsure*, §6), switch to `Lax`; the custom-header and Origin checks keep CSRF closed either way. In dev and test-instance modes keep `ks_session` as today.
- **Server-side session record:** `{created, seen, last_auth, step_up_at, label, client_ip, push_endpoint}`. Session tokens stay stored as SHA-256 hashes.
- **Idle lock (MUST):** if `now - seen > 5 min`, every data endpoint returns 401 `{"locked": true}`. The client clears the view DOM and shows the unlock form (password with Face ID autofill). `POST /api/auth/unlock` checks the password and sets `seen` and `last_auth`. Logging in again costs one Face ID glance. SHOULD: make the minutes configurable (1–15); shortening needs no confirmation, lengthening needs step-up.
- **Device session maximum:** 30 days (was 90), then a full login.
- **Step-up (MUST):** these actions need `now - step_up_at ≤ 120 s`, otherwise 403 `{"step_up": true}`; the client asks for the password (Face ID), calls `POST /api/auth/confirm`, then retries: CSV export; EB authorize, delete and rename; regenerating the Apple Pay link; switching on amounts in push texts; changing the idle-lock minutes upwards; deleting accounts or bookings in bulk; deleting a connection together with its data.
- **No step-up for protective actions:** logout, logout everywhere, revoking a session or push device, EB revoke, Notfall-Sperre. Annoying if a thief does it, never harmful.
- **Session list (MUST):** Sicherheit page lists devices (label derived from the user agent, plus the tailnet device name from `tailscale whois <ip>` as a SHOULD), last use and a "Abmelden" button per device.
- **Logout everywhere and password change:** delete all sessions except the current one (password change) or all (logout everywhere), delete all push subscriptions. Password change also rotates the vault key (§3.10).
- **CSRF (keep and extend):** every non-GET/HEAD request under `/api/` except `/api/hooks/` needs `X-Kassensturz: 1` **and** an `Origin` header equal to `https://<pinned-host>` when present. No CORS middleware. State-changing GETs are not allowed: `GET /api/wallet` and `GET /api/push` must no longer create a token or keys on first read.
- **Deep links after login:** the hash stored before the login screen (design spec §2.5) is restored only if it starts with `#/` and matches a known route.

### 3.8 Security headers and CSP

On every response (MUST):

```
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
Referrer-Policy: same-origin
Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=(), bluetooth=(), serial=(), hid=()
Cross-Origin-Opener-Policy: same-origin
Cross-Origin-Resource-Policy: same-origin
Strict-Transport-Security: max-age=31536000        (only when X-Forwarded-Proto is https; no includeSubDomains, no preload)
Cache-Control: no-store                            (all /api/ responses, as today)
```

- `style-src 'unsafe-inline'` stays because the UI uses `style` attributes. Scripts stay strict: remove the two inline `onclick` handlers (`web/app.js:168`, `web/app.js:247`); the redesign must not add any. The design spec already forbids runtime CDNs and external requests, which matches `default-src 'self'`.
- `POST /api/auth/logout`, logout everywhere and the Notfall-Sperre respond with `Clear-Site-Data: "cache", "storage"` (Safari support *unsure*, so the client also wipes, §3.12).
- The EB callback page gets the same headers.

### 3.9 Encryption at rest

**FileVault is mandatory (MUST).** At start and every 10 minutes the server runs `/usr/bin/fdesetup status`. Unless the output contains `FileVault is On.`, it enters blocked mode: no data endpoint answers, the scheduler does not sync, and the phone shows "FileVault ist aus – Kassensturz zeigt keine Daten". On Apple silicon the volume key is then bound to the user password and the Secure Enclave (*verified*).

**What Kassensturz encrypts itself:** the vault (connector secrets and state: EB private key, EB session), now also the VAPID private key. Fernet with a random 256-bit vault key, wrapped by scrypt(password) as today.

**Stored only as hashes:** the wallet token (SHA-256, §3.15) and, as today, session tokens.

**Decision on whole-database encryption: no, not in this plan.**
- *SQLCipher* would add a native dependency maintained outside the Python core (a fragile build on macOS updates). Rejected.
- *App-level whole-file encryption* (SQLite in memory, `serialize()`/`deserialize()`, sealed with AES-GCM from `cryptography`) is possible with the standard library, but it brings a crash window for manual edits, a rewrite of the `Database` class, and above all it **needs its key on the same Mac** for unattended syncing (login keychain). Malware running as the owner can read that keychain item through `/usr/bin/security` or the same Python without a prompt (§3.10), so the gain over FileVault would be limited to generic file grabbers and backup disks. Those two are covered more simply: the data dir is excluded from Time Machine, backups are encrypted (§3.13), and the DB holds no credentials in plaintext.
- Revisit only if Kassensturz becomes a signed app that can keep a key in the Secure Enclave, or if the owner accepts entering the password after every Mac restart (then the key could live in RAM only).

**Other at-rest measures (MUST):**
- `PRAGMA secure_delete=ON` on every connection (deleted rows are overwritten). `VACUUM` after migration, connection deletion and `reset`. `wal_checkpoint(TRUNCATE)` on shutdown.
- Permissions stay 0700 (dir) and 0600 (DB, WAL, SHM, logs, backups). The launchd plist sets `Umask` 077. The self-check verifies them.
- The installer runs `tmutil addexclusion ~/Kassensturz-Daten` (sticky exclusion; no root needed for user-owned paths, *likely*); the self-check verifies it with `tmutil isexcluded`.
- `sync_log.message` stores the friendly German message, never `str(exc)` (which may contain URLs or response bodies).

### 3.10 Vault key and auto-unlock policy

- **The key file goes away (MUST).** `data_dir/.vaultkey` is no longer written or read; the migration deletes it.
- **Mac mode:** the vault key lives in the **login keychain** as a generic password (service `Kassensturz Tresor`, account = the macOS user). The installer asks once ("Nach einem Neustart automatisch weiter abrufen?", recommended: yes, because unattended syncing needs it). Write it through `/usr/bin/security -i`, with the command on **stdin**, never in argv (argv is visible to other processes); read it with `security find-generic-password -s … -a … -w`. The LaunchAgent runs in the user's Aqua session, where the login keychain is unlocked. After a reboot, with FileVault, nothing starts before the owner logs in (*likely*), so this adds no unattended exposure beyond the logged-in session.
- **Honest limit:** an item created by `/usr/bin/security` trusts `/usr/bin/security`, so any process of the same user can read it without a prompt. It is still better than a file: it is not in the data dir, not in Time Machine in plaintext (the keychain file is encrypted with the login password), and unreadable while the keychain is locked. It holds only the key to a read-only bank consent and the VAPID key.
- **Switching it** happens only in the Terminal: `kassensturz auto-entsperren an|aus`. The web toggle and `PATCH /api/settings {auto_unlock}` are removed. Switching off deletes the keychain item and rotates the vault key.
- **Key rotation (MUST):** on password change, on auto-unlock off, after the migration, and on `kassensturz entsperren` after a Notfall-Sperre: generate a new vault key, decrypt and re-encrypt every `connections.secrets` and `connections.state` blob and the VAPID key in one transaction, wrap the new key with the (new) password, and update the keychain item. Test: after rotation the old key cannot decrypt any blob in the DB.
- **Dev mode:** vault key in memory only, as today without the key file.

### 3.11 Push notifications

- **Content-free by default (MUST).** `push.send` gets a `kind`. In the default private mode the title is always "Kassensturz" and the body a fixed text per kind: insight → "Neuer Hinweis", weekend note → "Deine Wochenend-Übersicht ist da", consent expiry → "Bankfreigabe bald erneuern", failed logins → "Ungewöhnlich viele Fehlversuche bei der Anmeldung", security check → "Sicherheitsprüfung braucht dich", test → "So sehen Mitteilungen aus". This applies to every new push the redesign adds (Kontowecker, Monatsrückblick, Kündigungsfristen).
- **Amounts opt-in:** setting `push_details` (default off; switching on needs step-up). Even then no IBANs and no counterparty names of the partner's bookings.
- **URL:** the payload `url` must match `^/#/[A-Za-z0-9/_?=&.%-]*$`; the server rejects anything else. `sw.js` resolves it against `self.location.origin` and opens it only if the result has the same origin and a path of `/`; otherwise it opens `/#/start` (audit: today any absolute URL opens).
- **Endpoint allowlist (MUST):** `push.subscribe` accepts only `https://` endpoints whose host is `web.push.apple.com`, `fcm.googleapis.com`, `updates.push.services.mozilla.com` or ends in `.notify.windows.com`. Everything else → 400. Test: `https://attacker.example/collect` is refused (audit probe).
- **Binding:** every subscription stores the session id. Logging out the session deletes it; expiry of the session deletes it; logout everywhere, password change and Notfall-Sperre delete all.
- **Keys:** the VAPID private key moves into the vault; it is rotated at the migration (devices re-enable notifications once). Pushes are sent only while the vault is unlocked.
- **iOS:** the owner sets Mitteilungen → Kassensturz → Vorschau zeigen: „Wenn entsperrt" (§4.4). Permission is requested only from an explicit button (iOS rule, *verified*). Every push shows a notification inside `event.waitUntil()` (Safari revokes subscriptions after silent pushes, *verified*/*likely*).
- Apple cannot read the payload (RFC 8291 aes128gcm, *verified*); it sees timing.

### 3.12 What the phone stores (no offline snapshot)

**Decision: no financial data on the phone.** iOS does not document which Data Protection class WebKit uses for website data (*unsure*), so the phone cannot be relied on to protect a cache, and there is no offline way to check the password. If the Mac cannot be reached the app shows "Mac nicht erreichbar" and the time of the last successful contact, nothing else.

MUST:
- `sw.js` caches only a **static allowlist** of shell paths (`/`, `/app.js`, `/styles.css`, `/lib/*.js`, `/pages/*.js`, `/pages/*.css`, icons, manifest). It never caches `/api/` and never anything outside the allowlist; this replaces today's rule "every same-origin GET that is not `/api/`".
- All data stays under `/api/` with `Cache-Control: no-store`.
- Client storage allowlist: `localStorage` keys `ks-theme` and the stored deep-link hash (cleared after use). No IndexedDB. A test greps `kassensturz/web/**/*.js` for `localStorage.setItem`, `indexedDB` and `caches.open` and allows only the listed uses.
- **Logout wipes (MUST):** the client unsubscribes the device's push subscription (server and browser), deletes every Cache Storage entry, clears `localStorage` and `sessionStorage`, unregisters the service worker, then reloads. The server answers with `Clear-Site-Data` (§3.8) and removes the session.
- On an idle lock the client removes the current view from the DOM before showing the unlock form.
- SHOULD: on `visibilitychange` to hidden, cover the view with a neutral layer, so the iOS app-switcher snapshot shows no numbers (whether iOS takes the snapshot after the event is *unsure*, §6).
- A future offline mini-snapshot (three numbers) is allowed only if encrypted with a key from the WebAuthn PRF extension, so that Face ID is needed to read it offline. Not planned now.

### 3.13 Backups and exports

- **`GET /api/export/backup` is removed (MUST).** No plaintext DB copy is ever produced for the network, and no temp copy lands in `$TMPDIR`.
- **Encrypted backups on the Mac (MUST):** daily at the first scheduler tick after 03:00 and on `kassensturz sicherung`. Written to `~/Kassensturz-Sicherungen/kassensturz-YYYY-MM-DD.kbak` (0600, outside the excluded data dir, so Time Machine and, if the owner wants, iCloud Drive keep the ciphertext). Keep 14 daily and 12 monthly.
  - Format: a JSON header (`format`, `version`, `created`, the `vault` record exactly as in the DB = scrypt salt + password-wrapped vault key, a random 96-bit nonce, a wrapped random file key) followed by AES-256-GCM ciphertext of a consistent copy made with the SQLite backup API into an in-memory database and serialized with `Connection.serialize()` (standard library, Python 3.11+), so no plaintext copy ever touches the disk. The file key is wrapped with the vault key. All from `cryptography`; no new dependency.
  - Excluded from the copy: `sessions`, `push_subscriptions`, `pushed_keys`, `security_migration`. Connector secrets stay inside (already vault-encrypted).
  - Restore only in the Terminal: `kassensturz wiederherstellen <datei>` asks for the password that was valid when the backup was made, verifies, stops the agent, replaces the DB atomically, starts it again.
- **CSV export:** stays available from any owner device, behind step-up, with the note "Die Datei ist unverschlüsselt. Speichere sie nicht in geteilten Ordnern." (formula neutralisation stays).
- The UI row "Komplette Sicherung" becomes a text: "Sicherungen legt der Mac jeden Tag verschlüsselt an. Letzte: <Datum>."

### 3.14 Logging

- Configure Python logging once in `serve` (MUST): `data_dir/logs/kassensturz.log`, rotating at 1 MB × 3 files, mode 0600, level WARNING. The launchd `StandardOutPath` and `StandardErrorPath` point to `data_dir/logs/launchd.log`.
- A redaction filter on the root logger rewrites messages and exception texts: IBANs → `DE…1234`, anything after `/api/hooks/wallet/` → `…`, push endpoints → host only, `Bearer` tokens, cookie values, PEM blocks, and 20+-character base64url runs → `[entfernt]`. Test with a sample of each.
- Job tracebacks are no longer appended to `job.log` or returned by `/api/jobs` (audit). They go to the log file only, through the filter.
- No access log (as today). Never log request bodies.

### 3.15 Apple Pay webhook

- **Token stored as hash (MUST):** `settings.wallet_token_hash = sha256(token)`. The hook compares hashes in constant time. The full link is shown **once**, right after "Link erneuern" (step-up). `GET /api/wallet` no longer contains the path.
- The hook stays behind the network gate (owner tailnet devices only), a 20 KB body cap and a rate limit of 60 requests per hour.
- **iCloud file path off in mac mode:** `wallet.default_icloud_path()` is not used; `wallet_file` cannot be set over the network; `tick()` imports a file only from inside the data dir. Payment lines in iCloud Drive are not end-to-end encrypted without Advanced Data Protection (*verified*).
- Fake events can only create Apple Pay rows and pending bookings, which the bank data reconciles. Stated as an integrity risk.

### 3.16 Outbound connections and input limits

- **One HTTP helper with a host allowlist (MUST)**, `kassensturz/net.py`: `api.enablebanking.com` and the push hosts from §3.11. EB and push code use only this helper; any other host raises. TLS verification on, timeouts set. This does not stop a malicious dependency from opening its own sockets (T12); it does stop bugs and SSRF through stored values.
- After the removal, outbound traffic is EB plus push only (audit: today also TR, FinTS, IMAP, DKB web through Chrome, selenium-manager downloads).
- **Input caps before reading (MUST):** auth bodies 4 KB, JSON bodies 256 KB, CSV upload 20 MB (check `Content-Length` and stream with a hard cap), wallet hook 20 KB.

### 3.17 Dependencies, updates, no self-update

- The LaunchAgent starts `~/Kassensturz-Programm/.venv/bin/kassensturz serve` directly, never `uv run` (which may resolve or download at start).
- Install and update run `uv sync --locked --no-dev --python 3.12`. `--locked` fails if `uv.lock` does not match `pyproject.toml`, so nothing re-resolves silently (audit: `start.command` uses plain `uv sync`). `uv.lock` pins exact versions with sha256 hashes (audit: 1,829 hashes).
- uv itself is installed once by the installer from a pinned version (`https://astral.sh/uv/<version>/install.sh`), not on every start.
- **Updates are deliberate:** `update-mac.command` fetches, checks out a tag the owner names, shows the `uv.lock` diff summary (added or changed packages), runs `uv sync --locked`, runs the tests' security subset (`pytest tests/test_security_model.py`), restarts the agent and runs `kassensturz check`. SHOULD: signed tags.
- **No self-update on the real install (MUST):** `docker-entrypoint.py` refuses to update when `KASSENSTURZ_MODE=mac` or when the DB holds a non-demo account; mac mode ignores `KASSENSTURZ_AUTO_UPDATE`. Test.
- The self-check compares installed package versions (`importlib.metadata`) with `uv.lock` and warns on any difference.

### 3.18 Emergency lock and revocation

**Notfall-Sperre** (`POST /api/emergency` from any signed-in owner device, no step-up; or `kassensturz notfall` in the Terminal). In this order, each step independent so a failure does not stop the rest:
1. `DELETE /sessions/{id}` at Enable Banking for every EB connection; wipe session id and accounts list from the state.
2. Delete all sessions and all push subscriptions.
3. Rotate the wallet token (the Shortcut stops working until the owner pastes a new link).
4. Drop the vault key from memory and delete the keychain item.
5. Set `settings.remote_lock = {since, by}`. The gate then answers every tailnet request with 423 `{"blocked": "remote_lock"}`; the phone shows "Kassensturz ist gesperrt. Entsperren nur am Mac: Terminal → kassensturz entsperren."
6. Write a log line and show the event on the Sicherheit page later.

`kassensturz entsperren` (Terminal, asks for the password): clears `remote_lock`, unwraps and rotates the vault key, writes the keychain item again if auto-unlock is on. The EB consent must be given again (SCA in the DKB app).

**Logout everywhere** = steps 2 and (SHOULD, checkbox, default on) 3.

The owner's external kill switches (documented in §1.5): remove a device in the Tailscale admin console (immediate), delete the EB application in the EB Control Panel (invalidates the key), revoke the consent at the bank if the DKB app offers it (*unsure*), Find My.

### 3.19 Fail-closed behaviour

| Situation | Behaviour |
|---|---|
| FileVault off | Blocked mode: no data, no sync; reason shown on the phone and in `kassensturz check`. |
| Any listener for our port on a non-loopback address | Startup refuses; self-check blocks if detected later. |
| Funnel allowed for our host in `tailscale serve status --json` | Blocked mode until it is gone. Funnel requests are refused regardless. |
| Tailscale host or owner login differs from the pinned values | Blocked mode until `kassensturz setup` on the Mac. |
| Tailscale CLI not available | Self-check shows "nicht prüfbar" (warn); the gate still requires identity headers, so no request without serve gets through. |
| Mac asleep, off, logged out | Unreachable (LaunchAgent runs only in the logged-in session). |
| EB consent expired | Sync stops with "Freigabe abgelaufen"; nothing else. |
| Vault locked (auto-unlock off, after restart) | Data visible after login; syncing waits for the password. |
| Notfall-Sperre | 423 for all tailnet requests until `kassensturz entsperren`. |

### 3.20 Modes

`Config.mode` ∈ `mac` | `dev` | `test-instance`.
- `mac`: everything in this document. `load_config()` picks `mac` when `sys.platform == "darwin"` and no test-instance flag is set; the plist also sets `KASSENSTURZ_MODE=mac`. The self-check fails if the running mode is not `mac` on macOS.
- `dev`: tests and local development; loopback only; current cookie name; `/api/auth/setup` works; no keychain; no FileVault gate. `Config(...)` constructed directly in tests defaults to `dev`, so the existing 83 tests keep working.
- `test-instance` (Render demo, Docker): the only mode that may bind a non-loopback address; every bank connection off (as today); demo data. `docker-compose.yml` is marked demo-only and publishes `127.0.0.1:8484:8484`. **The guarantees in this document do not apply to it; never put real data there.**

### 3.21 Conflicts with `docs/design-spec.md` (this document wins)

- §2.8 "Multibanking (DKB, Trade Republic, PSD2, FinTS, CSV, E-Mail, Apple Pay)": FinTS, DKB web, Trade Republic live and E-Mail are gone. The connect assistant (`konten/verbinden?bank=traderepublic`) shows the TR CSV export guide (and optionally the EB connection for the TR cash account). DKB shows "Am Mac einrichten" for a new EB connection (§3.3) and the CSV guide for the Visa card.
- "Belege aus dem Postfach" / "Bankverbindungen › E-Mail-Belege": hidden in Weg 1; existing receipts stay visible on bookings.
- "Import & Export" / "Export": the full backup row becomes the text from §3.13; CSV needs step-up.
- "App lock: Face ID already fills the password…": agreed, plus the server-side 5-minute idle lock (§3.7). Passkeys stay [P2].
- Einstellungen › Sicherheit (`einstellungen/sicherheit`, `mehr.js`) hosts the self-check, sessions, Notfall-Sperre and password change (§4.7). The auto-unlock switch is replaced by a read-only status line.
- Einstellungen › Mitteilungen (`mitteilungen.js`): adds the switch "Beträge in Mitteilungen zeigen" (default off, step-up) and the hint on iOS previews.
- Every push the redesign adds uses the content-free texts in §3.11.

---

## 4. Mac setup and self-check

### 4.1 Einmalig am Mac (Checkliste für dich)

Ziel: so wenige Klicks wie möglich. Das Installationsprogramm prüft jeden Punkt und sagt dir, wenn etwas fehlt.

1. **FileVault an:** Systemeinstellungen → Datenschutz & Sicherheit → FileVault → Einschalten (ist meist schon an).
2. **Bildschirmsperre:** Systemeinstellungen → Sperrbildschirm → „Passwort erforderlich nach Beginn des Bildschirmschoners oder Ausschalten des Displays": **Sofort**. „Display bei Netzbetrieb ausschalten nach": **5 Minuten**.
3. **Keine automatische Anmeldung:** Systemeinstellungen → Benutzer:innen & Gruppen → „Automatisch anmelden als": **Aus**.
4. **Nicht einschlafen am Strom:** Systemeinstellungen → Batterie → Optionen → „Ruhezustand bei Netzbetrieb verhindern, wenn das Display aus ist": **an**. Kassensturz ist erreichbar, solange der Mac am Strom hängt und aufgeklappt ist (oder zugeklappt mit externem Monitor). Schläft er, ist Kassensturz zu. Das ist gewollt.
5. **Firewall an:** Systemeinstellungen → Netzwerk → Firewall → an.
6. **Tailscale installieren:** die Standalone-Version von tailscale.com/download (nicht zusätzlich die App-Store-Version, *likely*: beide zusammen stören sich). Mit einem Konto anmelden, das Zwei-Faktor-Schutz hat (Apple, Google oder GitHub).
7. **Kassensturz installieren:** Ordner nach `~/Kassensturz-Programm` legen (nicht in Schreibtisch, Dokumente, Downloads oder iCloud Drive, weil macOS dort Hintergrundprogramme blockiert). Dann `install-mac.command` doppelklicken (beim ersten Mal: Rechtsklick → Öffnen). Es fragt nach:
   - deinem neuen Kassensturz-Passwort (zweimal, mindestens 12 Zeichen),
   - ob Kassensturz nach einem Neustart automatisch weiter abrufen soll (empfohlen: ja),
   - und richtet den Rest selbst ein (siehe 4.5).
8. **Optional, für Vorsichtige:** LuLu (kostenlos, Open Source, objective-see.org) installieren und Kassensturz (Python) nur zu `api.enablebanking.com` und `web.push.apple.com` hinauslassen.

### 4.2 Einmalig in der Tailscale-Verwaltung (login.tailscale.com)

1. **Mac umbenennen**, *bevor* HTTPS eingeschaltet wird: Machines → Mac → Edit machine name → ein neutraler Name ohne deinen Namen und ohne „kassensturz" (z. B. `mbp-7f3a`). Der Name erscheint in öffentlichen Zertifikatslisten (*verified*). Später nicht mehr ändern: Mit dem Namen ändert sich die Adresse, und gespeichertes Passwort und Mitteilungen müssten neu eingerichtet werden.
2. **DNS:** MagicDNS **an**, HTTPS Certificates **an**.
3. **Access controls:** die Richtlinie ersetzen durch (Syntax *likely*; der Editor prüft sie beim Speichern):
   ```json
   {
     "grants": [
       { "src": ["autogroup:member"], "dst": ["autogroup:self"], "ip": ["tcp:443"] }
     ],
     "nodeAttrs": [],
     "ssh": []
   }
   ```
   Wichtig: Es gibt **keinen** Eintrag mit `"funnel"` mehr. Damit kann niemand Kassensturz öffentlich freigeben, auch nicht mit Zugriff auf deinen Mac (*likely*). Brauchst du später andere Ports zwischen deinen Geräten, ergänze sie bewusst.
4. **Settings → Device management → Device approval: an.** Mac und iPhone einmal bestätigen.
5. **Tailnet Lock (empfohlen):** Am Mac im Terminal nach Anleitung tailscale.com/kb/1226 mit dem Mac (und dem iPhone) als vertrauenswürdigen Schlüsseln einschalten. Die „Disablement Secrets" ausdrucken oder im Passwort-Manager ablegen, **nicht** auf dem Mac. Danach kann selbst Tailscale kein fremdes Gerät in dein Netz bringen. (*likely* für den kostenlosen Plan.)
6. **Key expiry** an lassen (Standard 180 Tage). Kassensturz erinnert dich 14 Tage vorher.
7. Den Mac mit **niemandem teilen** (Share). Kommt deine Freundin je ins Tailnet, bleibt die Richtlinie oben so, dass sie den Mac nicht erreicht.

### 4.3 Einmalig bei Enable Banking

1. Auf enablebanking.com ein kostenloses Konto anlegen → Control Panel → **neue Application, Umgebung PRODUCTION** (nie Sandbox).
2. Als Redirect-URL genau eintragen: `https://<dein-mac>.<dein-tailnet>.ts.net/api/eb/callback` (zeigt dir `kassensturz setup` an). Die Application bekommt einen neutralen Namen.
3. Den privaten Schlüssel (`.pem`) herunterladen.
4. **„Activate by linking accounts":** das DKB-Girokonto verknüpfen (Bestätigung in der DKB-App), ebenso das Gemeinschaftskonto, wenn es angeboten wird. Damit kann diese Application nur diese Konten lesen (*likely*).
5. Am Mac im Terminal: `kassensturz bank` → App-ID eingeben → die `.pem`-Datei ins Fenster ziehen → „Datei jetzt löschen?" mit **ja** beantworten.
6. In Kassensturz auf dem iPhone: Konten → DKB → „Bei der Bank freigeben" → in der DKB-App bestätigen.

### 4.4 Einmalig am iPhone

1. Tailscale aus dem App Store, mit **demselben** Konto anmelden. In der Tailscale-App „VPN On Demand" einschalten, falls angeboten, damit die Verbindung von selbst steht (*likely*).
2. In Safari `https://<dein-mac>.<dein-tailnet>.ts.net` öffnen → Teilen → „Zum Home-Bildschirm".
3. Kassensturz **vom Home-Bildschirm** öffnen, anmelden, beim Fragen „Passwort sichern" wählen. Ab dann füllt Face ID es aus.
4. Einstellungen → Mitteilungen in Kassensturz einschalten (Knopf). In iOS: Einstellungen → Mitteilungen → Kassensturz → Vorschauen zeigen: **„Wenn entsperrt"**.
5. iOS: Einstellungen → Face ID & Code → **Schutz für gestohlene Geräte: an**.
6. Apple-Pay-Kurzbefehl: In Kassensturz „Link erneuern" tippen und den einmal angezeigten Link in den Kurzbefehl kopieren.

### 4.5 What `install-mac.command` and `kassensturz setup` do (technical)

1. Check macOS, then `fdesetup status` (stop with instructions if FileVault is off).
2. Find the Tailscale CLI: `/Applications/Tailscale.app/Contents/MacOS/Tailscale`, else `tailscale` on `PATH`. Run `tailscale status --json`: `BackendState == "Running"`, MagicDNS on, the HTTPS certificate domain present. Stop with instructions otherwise.
3. Refuse to run from a TCC-protected or synced folder (Desktop, Documents, Downloads, iCloud Drive).
4. Install uv from a pinned version if missing; `uv sync --locked --no-dev --python 3.12`.
5. `kassensturz setup`: pin host, owner login and self IPs (§3.5); ask for the password (`getpass`, policy §3.6); create or re-wrap the vault, rotate the key; ask about auto-unlock and write the keychain item (§3.10); run the migration (§3.2) if an old DB exists; print the EB redirect URL.
6. `tmutil addexclusion ~/Kassensturz-Daten`; create `~/Kassensturz-Sicherungen` (0700).
7. `tailscale serve --bg --https=443 http://127.0.0.1:8484`, then verify with `tailscale serve status --json`: the handler for `<host>:443` path `/` proxies to `http://127.0.0.1:8484`, and `AllowFunnel` is empty or false for every key.
8. Write and load the LaunchAgent (§4.6) with `launchctl bootstrap gui/$(id -u) …`; wait for `GET http://127.0.0.1:8484/api/health`.
9. Run `kassensturz check` and print the result in plain German; print the URL for the iPhone.
10. Optional step, explained first: Tailnet Lock (`tailscale lock status`; the commands from the KB), only if the owner says yes.

`start.command` becomes a thin helper: if the agent is installed, `launchctl kickstart -k gui/$(id -u)/de.kassensturz.server` and print the URL; otherwise start `install-mac.command`. `uninstall-mac.command` (SHOULD) unloads the agent, removes the serve handler for our port, deletes the keychain item, and keeps the data unless the owner types "löschen".

### 4.6 LaunchAgent

`~/Library/LaunchAgents/de.kassensturz.server.plist`, generated by `kassensturz/setup_mac.py` (paths absolute, no shell):

| Key | Value |
|---|---|
| `Label` | `de.kassensturz.server` |
| `ProgramArguments` | `[~/Kassensturz-Programm/.venv/bin/kassensturz, serve]` (expanded) |
| `EnvironmentVariables` | `KASSENSTURZ_MODE=mac`, `KASSENSTURZ_DATA=~/Kassensturz-Daten` (expanded), `PATH=/usr/bin:/bin:/usr/sbin:/sbin` |
| `WorkingDirectory` | `~/Kassensturz-Programm` |
| `RunAtLoad` | true |
| `KeepAlive` | `{SuccessfulExit: false}`; blocked mode keeps the process alive, so no restart loop |
| `ThrottleInterval` | 30 |
| `Umask` | 63 (= 077) |
| `ProcessType` | `Standard` |
| `LimitLoadToSessionType` | `Aqua` (needs the login keychain) |
| `StandardOutPath`, `StandardErrorPath` | `~/Kassensturz-Daten/logs/launchd.log` |

Test (MUST): the generated plist contains no `--host`, no `0.0.0.0`, no `uv run`, no `docker-entrypoint`, and sets `KASSENSTURZ_MODE=mac`.

### 4.7 Self-check

Implemented in `kassensturz/selfcheck.py`; every command is run with an absolute path and a 10-second timeout, and its output is parsed defensively (format changes → `unknown`, never `ok`). It runs at start, every 10 minutes in the scheduler, and on demand. Shown in `kassensturz check` (exit code 0 ok, 1 warn, 2 blocking) and in the app at Einstellungen › Sicherheit via `GET /api/security/status` (login required): a list of `{id, status: ok|warn|fail|unknown, title, detail, fix}` with German texts. Any `fail` also creates a Hinweis and a content-free push.

| id | Check | How | Fail → |
|---|---|---|---|
| `mode` | Running mode is `mac` | `Config.mode` | block |
| `filevault` | FileVault on | `/usr/bin/fdesetup status` contains `FileVault is On.` | block |
| `bind` | Only loopback listens on our port | `/usr/sbin/lsof -nP -a -iTCP:8484 -sTCP:LISTEN` shows only `127.0.0.1` or `[::1]` | block |
| `tailscale` | Running, logged in as the pinned owner, host unchanged | `tailscale status --json` | block |
| `serve` | Handler `<host>:443` `/` → `http://127.0.0.1:8484`; warn on other handlers or ports | `tailscale serve status --json` | warn if missing (unreachable), block if pointing elsewhere |
| `funnel` | No Funnel | `AllowFunnel` in the serve status JSON is empty or all false | block |
| `peers` | No devices of other users, no shared-in users | `Peer[*].UserID` vs `Self.UserID` | warn |
| `tailnet_lock` | Tailnet Lock on | `tailscale lock status` (`--json` if available) | warn |
| `node_key` | Mac key expiry more than 14 days away | `Self.KeyExpiry` | warn |
| `connectors` | Only `enablebanking` connections; no secrets on any other type | DB | block |
| `eb_consent` | Consent valid, more than 14 days left; SHOULD: production app, redirect URL as expected (`GET /application`, *unsure*) | DB state, EB | warn |
| `vault` | No `.vaultkey` file; auto-unlock via keychain on or off (info) | filesystem, `security find-generic-password` (presence only, never prints the secret) | block if the file exists |
| `files` | Data dir 0700; DB, WAL, logs, backups 0600 | `os.stat` | warn (and repair) |
| `timemachine` | Data dir excluded | `/usr/bin/tmutil isexcluded` | warn |
| `backup` | Last encrypted backup younger than 48 h | `~/Kassensturz-Sicherungen` | warn |
| `macos` | Firewall on; automatic login off; SIP on; screen lock immediate (best effort) | `socketfilterfw --getglobalstate`, `defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser` (absent = ok), `csrutil status`, `sysadminctl -screenLock status` (*unsure* without admin) | warn / unknown |
| `packages` | Installed versions equal `uv.lock` | `importlib.metadata` vs `tomllib` | warn |
| `push` | All endpoints on the allowlist; content-free mode on (info) | DB | warn |
| `migration` | Owner to-do list from §4.8 still open (dismissable) | settings | warn |

Blocked mode: the server keeps running, refuses every data endpoint and the scheduler with 503 `{"blocked": "<id>"}` (gate conditions 1–6 still apply first), and answers `/api/auth/state` with the reason, so the phone shows a full-screen explanation and the fix ("Am Mac: Terminal → kassensturz check").

### 4.8 Umstieg von der jetzigen Installation (einmalig, für dich)

Kassensturz erledigt beim ersten Start der neuen Version den technischen Teil selbst (§3.2). Du machst danach:

1. **Wenn du FinTS oder den DKB-Web-Login je eingerichtet hattest:** im DKB-Banking dein Passwort bzw. deine PIN ändern. Alte Sicherungen (Time Machine, heruntergeladene Dateien) enthalten es sonst noch verschlüsselt, und frühere Schlüssel könnten es öffnen.
2. **Wenn du Trade Republic live verbunden hattest:** in der TR-App die PIN ändern und, falls angeboten, alle Web-Sitzungen bzw. Geräte abmelden (*unsure*, wo TR das anbietet).
3. **Wenn du E-Mail-Belege eingerichtet hattest:** das App-Passwort beim Mail-Anbieter widerrufen.
4. **Alte Sicherungsdateien löschen:** `kassensturz-backup-*.sqlite` auf dem iPhone (Dateien → Downloads/iCloud Drive) und am Mac (Downloads).
5. **iCloud Drive → Ordner „Kassensturz" → `applepay.txt` löschen**, falls vorhanden.
6. **Mitteilungen** in Kassensturz einmal neu einschalten und den **Apple-Pay-Kurzbefehl** mit dem neuen Link versehen.
7. **Enable Banking** neu einrichten wie in §4.3 (neue Redirect-URL über Tailscale, Production-App).
8. Ist deine Time-Machine-Platte nicht verschlüsselt: in den Time-Machine-Einstellungen die Platte mit „Backup verschlüsseln" neu einrichten.

`kassensturz check` zeigt die offenen Punkte so lange, bis du sie abhakst.

### 4.9 Updates (für dich)

`update-mac.command` doppelklicken und die Versionsnummer eingeben, die du aktualisieren willst. Es zeigt dir, welche Pakete sich ändern, prüft alles und startet Kassensturz neu. Nie: fremde Skripte ausführen, `KASSENSTURZ_AUTO_UPDATE` setzen oder das Docker-Image auf dem Mac nutzen.

---

## 5. Work items

Areas: **backend** = `kassensturz/**/*.py` + `tests/`; **web-shared** = `web/app.js`, `web/lib/*`, `web/sw.js`, `web/styles.css`; **web-page** = `web/pages/*`; **setup** = `start.command`, new scripts; **docs**.

Order: B-remove → B-migrate → B-gate → B-auth → B-vault, then the rest in parallel. Web items depend on the API shapes in their backend counterparts.

| Key | Pri | Area | Title | Files | Acceptance |
|---|---|---|---|---|---|
| `remove-money-connectors` | must | backend | Delete FinTS, DKB web, TR live and IMAP connectors | `kassensturz/connectors/fints_dkb.py`, `dkb_web.py`, `traderepublic.py`, `email_imap.py` → `kassensturz/engine/receipts.py`, `kassensturz/sync.py`, `kassensturz/api/app.py` (jobs answer), `pyproject.toml`, `uv.lock`, `tests/test_connectors.py`, `tests/test_security_model.py` | §3.2 guard-rail tests pass; `uv lock --check` passes; receipt parser tests still pass from the new module |
| `migrate-removed-connections` | must | backend | One-time migration and secure delete | `kassensturz/db.py`, `kassensturz/security_migration.py` (new), `kassensturz/api/app.py`, `kassensturz/__main__.py`, `tests/test_migration.py` | Fixture test from §3.2: marker bytes gone from DB and WAL, data kept, idempotent, stale temp backups deleted |
| `no-secrets-over-network` | must | backend | Remove secret input from the API; Terminal command `kassensturz bank` | `kassensturz/api/app.py`, `kassensturz/sync.py`, `kassensturz/__main__.py`, `kassensturz/cli_bank.py` (new), `tests/test_api.py`, `tests/test_cli.py` (new) | POST `/api/connections` 404/405; PATCH with `values` 400; CLI test with a temp PEM stores an encrypted connection and offers deletion |
| `eb-hardening` | must | backend | Path allowlist, URL and state checks, revoke, expiry reminder, pagination guard, rate clamp | `kassensturz/connectors/enablebanking.py`, `kassensturz/sync.py`, `kassensturz/api/app.py`, `kassensturz/engine/insights.py`, `tests/test_connectors.py`, `tests/test_api.py` | Tests from §3.4: `/payments` raises before I/O; `/auth` body keys exact; `javascript:` auth URL refused; callback never echoes `error_description`; revoke calls DELETE and wipes state; repeated continuation key stops; `sync_hours` < 6 is clamped |
| `network-gate` | must | backend | Loopback-only bind, own proxy-header resolution, identity, Host and Funnel gate, blocked and remote-lock answers | `kassensturz/config.py`, `kassensturz/__main__.py`, `kassensturz/netgate.py` (new), `kassensturz/api/app.py`, `tests/test_netgate.py` (new) | Matrix test of §3.5 with `TestClient(client=("127.0.0.1", 50000), base_url="https://mbp.tail1234.ts.net")`; `serve --host 0.0.0.0` exits 2 outside test-instance |
| `auth-sessions` | must | backend | Password policy, Terminal-only setup and reset, `__Host-` cookie, idle lock, step-up, session list, Origin check, body caps | `kassensturz/security.py`, `kassensturz/api/app.py`, `kassensturz/__main__.py`, `kassensturz/data/common-passwords.txt` (new), `tests/test_auth.py` (new), `tests/test_api.py` | Tests: 11-char and blocklisted passwords refused; `/api/auth/setup` 403 in mac mode; Set-Cookie has `__Host-ks_session; Secure; HttpOnly; SameSite=Strict; Path=/` and Max-Age 2592000; 401 `locked` after 5 idle minutes (clock injected); CSV export 403 `step_up` until confirmed; 50 MB login body refused without reading; foreign Origin 403 |
| `vault-keychain-rotation` | must | backend | Remove key file; keychain storage via stdin; key rotation; VAPID key into the vault | `kassensturz/security.py`, `kassensturz/keychain.py` (new), `kassensturz/push.py`, `kassensturz/sync.py`, `tests/test_security.py` (new) | Mocked subprocess: the key never appears in argv; after rotation the old key decrypts nothing; no `.vaultkey` written in any mode; `PATCH /api/settings {auto_unlock}` ignored |
| `revoke-everywhere` | must | backend | Logout removes the device's push subscription; logout everywhere and password change clear sessions and subscriptions; Notfall-Sperre and `kassensturz entsperren` | `kassensturz/security.py`, `kassensturz/push.py`, `kassensturz/api/app.py`, `kassensturz/__main__.py`, `tests/test_revoke.py` (new) | Reverse of the audit probe: after logout everywhere no subscription remains; after Notfall-Sperre: EB DELETE called (mocked), 423 for tailnet requests, old wallet token 404, vault locked; `entsperren` restores |
| `push-privacy` | must | backend | Content-free texts, `push_details` opt-in, URL validation, endpoint allowlist, session binding | `kassensturz/push.py`, `kassensturz/api/app.py`, `kassensturz/engine/insights.py`, `tests/test_push.py` | Payload body equals the fixed text per kind when `push_details` is off; attacker endpoint 400; absolute URL refused |
| `security-headers` | must | backend | CSP and the other headers on every response; Clear-Site-Data on logout | `kassensturz/api/app.py`, `tests/test_api.py` | Header presence test on `/`, `/api/overview`, `/api/eb/callback`; HSTS only with `X-Forwarded-Proto: https` |
| `encrypted-backups` | must | backend | Remove `/api/export/backup`; daily encrypted backups; Terminal restore | `kassensturz/backup.py` (new), `kassensturz/api/app.py`, `kassensturz/sync.py`, `kassensturz/__main__.py`, `tests/test_backup.py` (new) | `/api/export/backup` 404; backup file has no SQLite header and no plaintext marker; restore with the right password round-trips; wrong password fails; sessions and push absent after restore |
| `logging-redaction` | must | backend | Log file with redaction; no tracebacks to clients; friendly `sync_log` messages | `kassensturz/logsetup.py` (new), `kassensturz/jobs.py`, `kassensturz/sync.py`, `kassensturz/__main__.py`, `tests/test_logging.py` (new) | Redaction sample test (IBAN, wallet path, Bearer, PEM, push URL); `/api/jobs` never contains `Traceback`; log file mode 0600 |
| `self-check` | must | backend | `selfcheck.py`, `kassensturz check`, periodic run, `/api/security/status`, blocked mode | `kassensturz/selfcheck.py` (new), `kassensturz/__main__.py`, `kassensturz/api/app.py`, `kassensturz/sync.py`, `tests/test_selfcheck.py` (new) | Fixture outputs for `fdesetup`, `lsof`, `tailscale status/serve status --json`: each block case gives exit code 2 and 503 on data endpoints; garbled output → `unknown`, not `ok` |
| `outbound-allowlist` | must | backend | Single HTTP helper with host allowlist; input caps | `kassensturz/net.py` (new), `kassensturz/connectors/enablebanking.py`, `kassensturz/push.py`, `kassensturz/api/app.py`, `tests/test_net.py` (new) | Request to a non-listed host raises; CSV over 20 MB refused by `Content-Length` before reading |
| `wallet-hardening` | must | backend | Token hash only, shown once, rate limit, iCloud file off in mac mode | `kassensturz/api/app.py`, `kassensturz/connectors/wallet.py`, `kassensturz/sync.py`, `tests/test_api.py`, `tests/test_connectors.py` | DB contains no plaintext token; `GET /api/wallet` has no path; 61st hook call within an hour 429; `wallet_file` not settable |
| `modes-no-self-update` | must | backend | `Config.mode`, defaults, Docker demo-only, entrypoint refuses on real data | `kassensturz/config.py`, `docker-entrypoint.py`, `Dockerfile`, `docker-compose.yml`, `tests/test_hosted.py` | Existing 83 tests still pass in `dev`; entrypoint with `KASSENSTURZ_MODE=mac` or a non-demo account never fetches; compose publishes `127.0.0.1` only |
| `tr-csv-holdings` | should | backend | Holdings from the TR Transaktionsexport; dedupe for poor TR data | `kassensturz/connectors/csv_import.py`, `kassensturz/engine/wealth.py`, `tests/test_connectors.py` | Sample export with buys and sells yields the right ISIN quantities; re-import adds nothing |
| `login-lock-ui` | must | web-shared | Hidden username field for Face ID autofill, unlock screen on `locked`, step-up retry on `step_up`, forced password change, blocked and remote-lock screens, validated deep link | `kassensturz/web/app.js`, `kassensturz/web/lib/api.js` | Manual check on the iPhone (§6); unit check that a 403 `step_up` triggers exactly one confirm and one retry; view DOM empty while locked |
| `csp-ready-shell` | must | web-shared | Remove inline event handlers; no external resources | `kassensturz/web/app.js` | `tests/test_security_model.py` greps `web/**/*.{js,html}` for `onclick=`, `onload=`, `javascript:`, `http://`, `https://` (except allowlisted help links in text) and finds none; browser console shows no CSP violations on every route |
| `logout-wipe` | must | web-shared | Logout unsubscribes push, deletes caches and storage, unregisters the service worker | `kassensturz/web/app.js`, `kassensturz/web/lib/push.js`, `kassensturz/web/sw.js` | Manual check in Safari Web Inspector: after logout Cache Storage, localStorage and SW registration are empty |
| `sw-hardening` | must | web-shared | Static cache allowlist; same-origin notification targets; default text | `kassensturz/web/sw.js` | A pytest that runs `sw.js`'s exported `safeTarget()` in `node` (skipped if node is missing): `https://evil.example/` → `/#/start`; static grep: no caching of `/api/` |
| `privacy-cover` | should | web-shared | Cover the view when the app goes to the background | `kassensturz/web/app.js`, `kassensturz/web/styles.css` | Manual check of the iOS app switcher (§6) |
| `security-page` | must | web-page | Einstellungen › Sicherheit: self-check list, sessions with revoke, push devices, logout everywhere, Notfall-Sperre, password change, migration to-dos, auto-unlock status (read-only) | `kassensturz/web/pages/mehr.js`, `kassensturz/web/pages/mehr.css` | Renders every status from `/api/security/status`; Notfall-Sperre asks once to confirm and then shows the locked screen |
| `connections-readonly-ui` | must | web-page | Only EB status, consent, revoke, rename, auto-sync, delete (step-up); "Am Mac einrichten" text; CSV guides for Visa and TR; removed types shown as a notice | `kassensturz/web/pages/verbindungen.js` | No form on any page posts a secret field; the connect assistant offers no FinTS, DKB web, TR live or e-mail option |
| `export-ui` | must | web-page | CSV export with step-up and warning; backup row replaced by status text | `kassensturz/web/pages/mehr.js` | No link to `/api/export/backup` anywhere in `web/` (test greps) |
| `notifications-ui` | must | web-page | "Beträge in Mitteilungen zeigen" (default off, step-up); iOS preview hint | `kassensturz/web/pages/mitteilungen.js` (per design spec) or `kassensturz/web/pages/mehr.js` | Switching on triggers step-up; default off on a fresh install |
| `applepay-ui` | must | web-page | Link shown only once after "Link erneuern" (step-up); no iCloud file option | `kassensturz/web/pages/verbindungen.js` | The Apple Pay page never shows a link without a fresh regeneration |
| `installer` | must | setup | `install-mac.command` + `kassensturz setup`: checks, pinned uv, `uv sync --locked`, pinning, keychain, migration, TM exclusion, serve, LaunchAgent, final check | `install-mac.command` (new), `kassensturz/setup_mac.py` (new), `kassensturz/__main__.py`, `tests/test_setup_mac.py` (new) | Unit tests with mocked commands: refuses without FileVault, refuses from Downloads, writes a plist that passes the §4.6 test; on the real Mac the final `kassensturz check` is green |
| `start-command` | must | setup | Remove the WLAN question and plain `uv sync`; delegate to the agent or the installer | `start.command`, `start.bat` (mark dev-only) | `start.command` contains no `0.0.0.0`, no `.netzwerk`, no `--open` with a LAN URL, and uses `--locked` |
| `update-uninstall` | should | setup | `update-mac.command` (tag, lock diff, security tests, restart, check) and `uninstall-mac.command` | `update-mac.command` (new), `uninstall-mac.command` (new) | Dry run on the Mac; update refuses an unclean working tree |
| `readme-security` | must | docs | README: remove FinTS, DKB web, TR live, IMAP and WLAN sections; Weg-1 setup; link to this document; Render/Docker marked demo-only | `README.md` | No README instruction leads to storing a bank PIN, an app password or a LAN bind |
| `device-verification` | must | docs | Run the §6 checks on the real Mac and iPhone and record the results in §6 | `docs/security-model.md` | Every *unsure* item in §6 has a result and, where needed, a follow-up change |

---

## 6. To verify on the real devices

These assumptions shape the implementation but could not be tested here. The implementation must handle both outcomes where noted, and the results go into this table (work item `device-verification`).

| # | Assumption | Why it matters | If false |
|---|---|---|---|
| V1 | A request from the Mac's own browser to `https://<host>` arrives with `X-Forwarded-For` = one of the Mac's tailnet IPs, with or without identity headers (`serve.go` comment: local-machine traffic may have no identity) | Gate condition 6 | If it arrives with another address, use the Mac only via the phone, or extend the self-IP exception after checking that no peer can produce it |
| V2 | `tailscale serve status --json`, `tailscale status --json` and `tailscale lock status` work from the user session with the Standalone app and have the fields used in §4.7 | Self-check | Parse what exists; unknown → `unknown`, never `ok` |
| V3 | `tailscale serve --bg --https=443 http://127.0.0.1:8484` is accepted by the installed version | Installer | Use the syntax the installed CLI documents |
| V4 | Enable Banking accepts `https://<host>.ts.net/api/eb/callback` as a production redirect URL; `/auth` returns an `https://…enablebanking.com` URL; `GET /application` exists | §3.4 | Adjust the host check; drop the `/application` check |
| V5 | DKB returns the joint account and/or the Visa card through EB restricted mode | §3.1 | CSV import for the missing one |
| V6 | A `SameSite=Strict` `__Host-` cookie survives a cold start of the home-screen PWA on the owner's iOS version | §3.7 | Switch to `Lax` (CSRF stays closed by header and Origin checks) |
| V7 | iCloud Keychain offers Face ID autofill in the standalone PWA with the hidden username field | §3.6 | Show the password field normally; consider passkeys earlier |
| V8 | Safari honours `Clear-Site-Data: "cache", "storage"` | §3.12 | The client-side wipe already covers it |
| V9 | `security -i` reads `add-generic-password` from stdin without a GUI prompt; reading with `find-generic-password -w` from the LaunchAgent gives no prompt | §3.10 | Fall back to the `keyring` package's macOS backend (pure Python over ctypes, pinned in `uv.lock`); never pass the key in argv |
| V10 | `sysadminctl -screenLock status` works without admin rights | Self-check `macos` | Mark `unknown` and show the manual instruction |
| V11 | The iOS app-switcher snapshot is taken after `visibilitychange` | `privacy-cover` | Document as residual risk; keep push previews "Wenn entsperrt" |
| V12 | Removing the `funnel` nodeAttr makes `tailscale funnel` fail on the Mac | §4.2 | The app gate and the self-check block anyway |
| V13 | Tailnet Lock works on the free plan with the Mac signing and the iPhone as a trusted key | §4.2 | Keep device approval and 2FA; residual risk T7/T13 stays as described |
| V14 | `tmutil addexclusion` works on `~/Kassensturz-Daten` without admin rights | §3.9 | The installer asks for the admin password once for this step |
