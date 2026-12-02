# Kassensturz – Sicherheitsmodell für „Weg 1"

**Status:** decided, amended after the red-team review (§7), amended again for the lead decisions in `docs/build-plan.md` §1 (no release signing, sandbox fallback, test-copy password), for the Tailnet Lock decision stored in setup (same pattern as the sandbox fallback) and for what the implementation does differently (§8) · 2026-12-02. Nothing in it has run on a real Mac yet (§6).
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
11. **The server runs in a macOS sandbox** that denies it the rest of the owner's home folder (browser cookies, SSH keys, other downloads). If the sandbox cannot work on his Mac, `kassensturz setup` asks him once whether to continue without it; that answer is stored and the self-check shows it in yellow (§3.22, build-plan §1.3).
12. **Self-check** in the app and as `kassensturz check`. Critical failures put the server into a blocked state that serves no data (§4.7).
13. **No self-update, no build step on the real installation.** Installs use `uv sync --locked --no-install-project`. Updates come only over HTTPS from `github.com/marcosthn01/kassensturz` as newer version tags; the **installed** version's guard rails check the new tree before any of its code runs, and the owner must type `ja`. Releases are **not signed** (build-plan §1.1); the residual risk is a takeover of the owner's GitHub account (§1.3, §3.17).
14. **Third-party text is marked as such.** Hinweis titles and error messages use fixed wording; IBANs are masked in the app (§3.23).
15. **The Yahoo mailbox is read only by a separate, sandboxed fetcher that can only read** (`kassensturz_mail/`, build-plan §4). The server never holds a mail credential and never imports `imaplib` or `smtplib`. The Yahoo app password is entered only in the Terminal and lives in one 0600 file in the fetcher's own 0700 folder (`~/Library/Application Support/Kassensturz-Abholer/app-passwort`), which the server's sandbox profile denies, while the fetcher's profile denies the login keychains and `/usr/bin/security`: **neither process holds both the vault key and the app password**. The fetcher opens the mailbox with `EXAMINE`, reads only allowlisted senders with `BODY.PEEK[]` and hands the server small parsed receipts through a spool folder (§3.24).

---

## 1. Was Kassensturz kann und was nicht

*Für dich, in einfachen Worten. Hier steht nur, was durch den Aufbau gilt, sobald der Plan umgesetzt ist, nicht durch Glück oder gute Absicht.*

### 1.1 Das Versprechen

- **Kassensturz kann kein Geld bewegen.** Im Programm gibt es keine Überweisung, keine Lastschrift, keine Wertpapier-Order, keinen Sparplan, keine Auszahlung, keinen Überweisungs-QR-Code und keinen Sprung in eine Bank-App. Ein automatischer Test schlägt Alarm, sobald jemand so etwas einbaut.
- **Kassensturz fragt dich nie nach PIN, TAN, SMS-Code oder Bank-Passwort** und fordert dich nie auf, etwas in einer Bank-App zu bestätigen – außer bei der Freigabe, die du selbst startest (siehe unten). Das Programmteil, das früher solche Fragen gestellt hat, ist gelöscht.
- **Kassensturz hat keinen Schlüssel, mit dem man Geld bewegen könnte.** Es speichert keine DKB-PIN, kein Online-Banking-Passwort, keine Trade-Republic-PIN oder -Sitzung und kein E-Mail-Passwort. Die Umstellung löscht die alten Daten und entfernt sogar das Datenbankfeld dafür, sodass auch eine alte Kassensturz-Version dort nichts mehr speichern kann.
- **Dein Yahoo-Postfach liest nur ein eigenes kleines Programm, das Belege-Programm, und das kann nur lesen.** Es läuft getrennt von Kassensturz in einer eigenen Sandbox: Es spricht nur mit Yahoo (Anschluss 993), schreibt nur in seinen Beleg-Ordner und kommt nicht an deine Kassensturz-Daten. Es öffnet das Postfach nur zum Lesen, sendet keine Mail, löscht und verschiebt nichts und markiert nichts als gelesen. Es liest nur Mails der Absender auf seiner Liste (Amazon, PayPal, Apple, …), die Yahoo als echt bestätigt hat, und gibt Kassensturz davon nur Händler, Betrag, Datum, Bestellnummer, Absender-Domain und Betreff weiter – nie die ganze Mail, nie deine Adresse. Sein App-Passwort gibst du nur am Mac im Terminal ein (`kassensturz yahoo einrichten`); es liegt in einer Datei in einem eigenen Ordner, den nur das Belege-Programm lesen darf – die Sandbox von Kassensturz verbietet Kassensturz diesen Ordner, und die Sandbox des Belege-Programms verbietet ihm den Schlüsselbund. So hat keines der beiden Programme beide Geheimnisse. Kassensturz selbst bekommt das App-Passwort nie, die App hat kein Feld dafür. Ein automatischer Test schlägt Alarm bei den bekannten Schreib- und Sendebefehlen für Mail (auch versteckt in zusammengesetzten oder verschlüsselten Texten, als Lese-Abruf, der Mails als gelesen markiert, oder als Zugriff an IMAP vorbei); eine vollständige Garantie ist ein solcher Test nicht, deshalb lässt das Belege-Programm zur Laufzeit zusätzlich nur seine drei Lese-Befehle durch.
- **Der Bankzugang ist nur eine Lese-Freigabe** für deine DKB-Konten über die offizielle PSD2-Schnittstelle (Enable Banking). Sie gilt höchstens 180 Tage. Erneuern kann man sie nur mit **deiner** Bestätigung in der DKB-App, und Kassensturz bietet das Erneuern nur in den letzten 14 Tagen an (oder wenn keine Freigabe besteht). Beenden kannst du sie jederzeit. Trade Republic liest Kassensturz nur aus CSV-Dateien.
- **Zugangsschlüssel entstehen nur am Mac, im Terminal.** Kassensturz erzeugt den Enable-Banking-Schlüssel selbst und legt ihn direkt im Tresor ab. Über das Netz lässt sich kein Bankzugang anlegen, ändern oder umleiten.
- **Aus dem Internet ist Kassensturz nicht erreichbar.** Es nimmt Verbindungen nur auf dem Mac selbst an. Über Tailscale kommen nur die Geräte heran, die du am Mac freigegeben hast (dein iPhone; den Mac selbst nur, wenn du willst). Ein neues Gerät in deinem Tailscale-Konto kommt erst heran, wenn du es am Mac freigibst.
- **Öffentliche oder zusätzliche Freigaben sperren Kassensturz.** Jede Minute prüft es, ob auf seiner Adresse nur es selbst freigegeben ist. Findet es Tailscale Funnel, eine Weiterleitung oder etwas anderes dort – oder kann es das nicht prüfen –, zeigt es keine Daten.
- **Über das Netz sieht ohne dein Kassensturz-Passwort niemand Daten.** Am iPhone setzt Face ID das Passwort ein. Nach 5 Minuten ohne Tippen (einstellbar von 1 bis 15; länger nur mit deinem Passwort) löscht die App die Anzeige und verlangt das Passwort wieder; Abfragen im Hintergrund halten sie nicht offen.
- **Passwort festlegen, ändern und zurücksetzen geht nur am Mac im Terminal.** Ein Dieb mit deinem entsperrten iPhone kann es nicht ändern.
- **Einen vollständigen Export gibt es nur am Mac im Terminal.** In der App kann niemand alle Umsätze auf einmal herunterladen.
- **Ohne FileVault zeigt Kassensturz keine Daten.**
- **Auf dem iPhone speichert Kassensturz keine Finanzdaten.** Gespeichert ist nur die App selbst. Beim Abmelden löscht Kassensturz alles, was es auf dem Gerät hatte.
- **Mitteilungen verraten nichts und lassen sich nicht fälschen.** Die App auf dem iPhone zeigt nur ihre eigenen festen Texte („Neuer Hinweis" usw.), auch wenn jemand eine Mitteilung mit anderem Text schickt. Beträge nur, wenn du es einschaltest. Ein Tipp öffnet immer nur Kassensturz.
- **Sicherungen** schreibt der Mac selbst, verschlüsselt. Öffnen kann sie nur dein Kassensturz-Passwort – nicht das Mac-Passwort, nicht der Schlüsselbund. Sie enthalten keinen Bankschlüssel.
- **Kassensturz läuft in einer Sandbox.** Es kommt nicht an deine übrigen Dateien heran (Browser-Anmeldungen, SSH-Schlüssel, Downloads). Klappt die Sandbox auf deinem Mac nicht, fragt dich `kassensturz setup` einmal, ob es ohne weitergehen soll. Sagst du nein, läuft Kassensturz nicht. Sagst du ja, merkt es sich das und die Selbstprüfung zeigt es dir gelb an. Schaltet sich die Sandbox ohne deine Zustimmung ab, zeigt Kassensturz keine Daten.
- **Volle IBANs zeigt die App nicht**, nur `DE…1234`. Hinweise und Fehlermeldungen enthalten keine Texte, die Fremde gewählt haben; Überweisungstexte stehen sichtbar als „Verwendungszweck (Text des Absenders)" da, Betreffzeilen von Mails als „Betreff (Text des Absenders)".
- **Der Apple-Pay-Link kann nur Zahlungen eintragen, nichts lesen.**
- **Notfall-Sperre:** Von jedem deiner Geräte aus beendest du mit einem Tipp alle Anmeldungen und Mitteilungen und sperrst den Tresor. Die Bankfreigabe beendet sie gleich mit, wenn der Tresor offen ist; sonst sagt sie dir das und beendet sie nach Eingabe deines Passworts. Weiter geht es danach nur am Mac im Terminal.
- **Selbstprüfung:** In den Einstellungen unter „Sicherheit" und am Mac mit `kassensturz check`.
- **Kein heimliches Update.** Kassensturz aktualisiert sich nie selbst. `update-mac.command` holt eine neuere Version über HTTPS von GitHub, die schon installierte Version prüft sie, bevor irgendetwas davon läuft, und zeigt dir, was sich ändert. Installiert wird erst, wenn du `ja` tippst. Ältere Versionen nimmt es nie an. Die bisherige Version bleibt aufbewahrt (`kassensturz update --zurueck`).

### 1.2 Was dafür wegfällt

- **DKB über FinTS** und **DKB-Web-Login**: entfernt. Beide brauchten dein Banking-Passwort, mit dem man auch überweisen kann. Ersatz: PSD2 (Enable Banking) für Giro- und Gemeinschaftskonto, CSV-Import für die Visa-Karte.
- **Trade Republic live**: entfernt, auch über PSD2. Die TR-Freigabe hätte dich alle 90 Tage deine TR-PIN auf einer weitergeleiteten Webseite eintippen lassen – genau das, was ein Betrüger will. Ersatz: der CSV-Transaktionsexport aus der TR-App (Depot und Verrechnungskonto).
- **E-Mail-Belege über den Kassensturz-Server**: entfernt. Ein App-Passwort öffnet immer das ganze Postfach, deshalb bekommt der Kassensturz-Server nie eines, und die frühere Mail-Anbindung mit Passwort in der App ist gelöscht. Ersatz: das abgeschottete Belege-Programm für dein **Yahoo-Postfach**, das nur lesen kann (oben, §3.24). Andere Postfächer (GMX, Gmail, iCloud …) liest Kassensturz nicht mehr. Bereits erkannte Belege bleiben.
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
- **Ein bösartiges Update**, das du selbst freigibst und das die Prüfungen nicht erkennen, könnte Daten ausleiten. Updates sind nicht signiert: Wer dein GitHub-Konto übernimmt, könnte ein schädliches Update vorbereiten. Aktiv wird es erst, wenn du am Mac ja tippst, und die Prüfung meldet verbotene Änderungen. Tippe `ja` deshalb nur bei einem Update, das du erwartest, und schütze dein GitHub-Konto mit Zwei-Faktor. Dasselbe gilt für die erste Installation. Fremde .command-Dateien nie öffnen.
- **Ohne Sandbox** (falls du bei der Einrichtung zugestimmt hast) könnte ein gekapertes Kassensturz auch deine übrigen Dateien lesen, etwa Browser-Anmeldungen. Bleib auf diesem Mac dann nicht dauerhaft im Browser bei Broker oder PayPal angemeldet.
- **Ohne Tailnet Lock** (falls du bei der Einrichtung zugestimmt hast): Wer Tailscale selbst oder dein Tailscale-Konto unter Kontrolle bekommt, könnte ein fremdes Gerät in dein Netz bringen (Kassensturz lässt es trotzdem nicht herein, weil du es nicht freigegeben hast) oder dein iPhone auf eine gefälschte Seite unter der Adresse deines Macs lenken, die dein Passwort abfängt. Schütze dein Tailscale-Konto deshalb mit Zwei-Faktor und schalte Tailnet Lock ein, sobald es geht.
- **Die Testversion im Internet** (Render) und Docker-Kopien sind nur für Beispieldaten. Für sie gilt nichts aus diesem Dokument. Nimm dort nie dein echtes Kassensturz-Passwort.
- **Das Yahoo-App-Passwort** (falls du die Yahoo-Belege eingerichtet hast): Wer deinen entsperrten Mac in der Hand hat oder dort Schadsoftware laufen lässt, kann es aus der Datei des Belege-Programms lesen – wie bei jedem Mail-Programm auf dem Mac. Ein gekapertes Kassensturz dagegen nicht (seine Sandbox verbietet den Ordner), und ein gekapertes Belege-Programm nicht den Tresor-Schlüssel im Schlüsselbund. Mit dem App-Passwort selbst lassen sich bei Yahoo Mails lesen und auch senden; das Belege-Programm kann nur lesen. So jemand könnte Mails zum Zurücksetzen von Passwörtern anderer Dienste lesen, deshalb bei PayPal und Co. Zwei-Faktor an. Bei Verdacht: login.yahoo.com → Kontosicherheit → App-Passwörter → „Kassensturz“ löschen.
- **Ein schwaches Kassensturz-Passwort** könnte aus einer gestohlenen Sicherung offline erraten werden. Alte Sicherungsversionen in Time Machine oder iCloud bleiben mit dem Passwort lesbar, das damals galt.
- **Exportierte CSV-Dateien** sind unverschlüsselt.
- **Mit IBAN und Namen** können Betrüger Lastschriften einreichen, ganz ohne Kassensturz (deine IBAN steht auf jeder Rechnung). Kassensturz warnt bei einem neuen Lastschrift-Gläubiger; zurückholen kannst du sie 8 Wochen lang, ohne Mandat 13 Monate.
- **Texte von Fremden** (Verwendungszweck, Händlername, Betreff einer Beleg-Mail) erscheinen in deiner Umsatzliste und bei Verträgen. Sie sind als „Verwendungszweck (Text des Absenders)" bzw. „Betreff (Text des Absenders)" markiert, können aber trotzdem Lügen enthalten.
- **Das Gemeinschaftskonto** enthält auch die Daten deiner Freundin. Zeig ihr die Regeln 1, 2 und 9.
- **Ist der Mac aus, im Ruhezustand oder abgemeldet**, ist Kassensturz nicht erreichbar. Das ist gewollt.
- Einige Annahmen über Enable Banking, iOS, macOS und Tailscale sind nur „wahrscheinlich" und werden am echten Gerät geprüft (§6). Fällt eine durch, steht dort, was stattdessen gilt.

### 1.4 Deine Regeln

1. **Bestätige in der DKB- oder TR-App nie etwas, das du nicht gerade selbst ausgelöst hast.** Bei der Kassensturz-Freigabe zeigt die DKB-App nur einen **Zugriff auf Kontoinformationen**, nie einen Betrag, einen Empfänger oder eine Überweisung. Steht dort ein Betrag: **ablehnen**, dann Notfall-Sperre. Kassensturz bietet die Freigabe nur in den letzten 14 Tagen vor Ablauf an; eine Aufforderung zu einem anderen Zeitpunkt ist falsch.
2. **Kassensturz fragt nie nach PIN, TAN, SMS-Code oder Bank-Passwort.** Fragt „Kassensturz" danach, ist es nicht Kassensturz: nichts eingeben, Notfall-Sperre.
3. **Mac:** FileVault an, Bildschirmsperre sofort, keine automatische Anmeldung, **keine weiteren Benutzer und kein Gastzugang**, Time-Machine-Backup verschlüsselt.
4. **iPhone:** „Schutz für gestohlene Geräte" an; Mitteilungsvorschau für Kassensturz auf „Wenn entsperrt".
5. **Tailscale:** nur dein eigenes Konto, mit Zwei-Faktor-Schutz und Tailnet Lock (dringend empfohlen; geht es bei dir nicht, siehe §1.3). Auf der Mac-Adresse nichts anderes freigeben (kein weiteres `tailscale serve` oder `funnel`), den Mac mit niemandem teilen.
6. **Kassensturz-Passwort:** mindestens 12 Zeichen, nirgends sonst verwendet (auch nicht in der Testversion), nur im iCloud-Schlüsselbund.
7. **DKB-Passwort im iCloud-Schlüsselbund speichern.** Bietet Safari es auf einer „DKB"-Seite nicht an, ist es nicht die DKB.
8. **Updates nur mit `update-mac.command`.** Nie eine .command-Datei öffnen, die dir jemand schickt, und nie eine alte Kassensturz-Version starten.
9. **Banken, Kassensturz und Enable Banking rufen nie an** und schicken keine Links zum Bestätigen. Das gilt auch für deine Freundin.

### 1.5 Notfall

| Was ist passiert? | Sofort | Danach |
|---|---|---|
| iPhone verloren oder gestohlen | Auf einem beliebigen Gerät `login.tailscale.com` öffnen → das iPhone entfernen. Ab da kommt es nicht mehr an den Mac. „Wo ist?" → als verloren markieren. | Am Mac: `kassensturz notfall`, dann `kassensturz geraete entfernen <name>`. Neues iPhone: in Tailscale anmelden, `kassensturz geraete hinzufuegen`. |
| Mac gestohlen | „Wo ist?" → sperren oder löschen. In Tailscale den Mac entfernen. Im Enable-Banking-Kontrollzentrum die Application löschen. Damit ist der Schlüssel wertlos. | Daten sind durch FileVault geschützt, wenn der Mac aus oder gesperrt war. |
| Verdacht auf Schadsoftware am Mac | In der App „Notfall-Sperre". Im Enable-Banking-Kontrollzentrum die Application löschen. Bei Yahoo das App-Passwort „Kassensturz“ löschen (falls eingerichtet). | Mac prüfen oder neu aufsetzen. Kassensturz-Passwort und Mac-Passwort ändern. Neue Application anlegen; für die Yahoo-Belege ein neues App-Passwort mit `kassensturz yahoo einrichten`. |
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
| T7 | **Another device of the owner's Tailscale user** (old iPad, work laptop, a NAS joined with an auth key, a node added after an IdP takeover) | The login page; a lookalike on another `*.tailX.ts.net` host where iCloud Keychain may offer the password (*likely*, V22) | **Device allowlist:** only pinned devices pass the gate, by Tailscale IP mapped to a pinned StableID (§3.5). New nodes of the owner → warn. Tailnet Lock, blocking when off unless the owner opted out once in `kassensturz setup` (§4.2, §4.7). Device approval. Passkeys bound to the exact host SHOULD (§3.6). | A phished password is useless from an unpinned node. Without passkeys, the owner can still be phished on a lookalike host. |
| T8 | **Someone on the same Wi-Fi** | WLAN mode: plain HTTP, sniffable password and cookie | No network listener; WLAN mode removed (§3.5). WireGuard. macOS firewall on. | None from Kassensturz. |
| T9 | **The internet** | Nothing unless Funnel, a TCP forward or a port forward is set | Socket or loopback only. Funnel removed in the tailnet policy, rejected per request, and any Funnel entry, TCP handler or extra handler on the host blocks the app within 60 s; an unverifiable serve state also blocks (§3.5, §4.7). | The machine name is in public CT logs (*verified*); a neutral name hides the purpose. |
| T10 | **Malicious bank text, CSV, Shortcut payload** (rendering) | XSS if rendering slipped; resource exhaustion | Escaping `html` template (audited), strict CSP (§3.8), a test that pins every raw HTML sink, size caps (§3.16), formula neutralisation, parameterised SQL. | A new escaping bug would be contained by the CSP. Low. |
| T11 | **Malicious web page on the phone or the Mac** | CSRF, DNS rebinding, reading responses | `X-Kassensturz` header plus Origin check; `SameSite=Strict` `__Host-` cookie; exact Host pinning; no CORS; `frame-ancestors 'none'` (§3.7, §3.8). | None found. |
| T12 | **Compromised dependency, malicious update, GitHub takeover, installer pipe** | Code execution as the owner: data read, exfiltration, reading the owner's other money sessions | Fewer dependencies. `uv sync --locked --no-install-project` (no build backend runs). Pinned uv tarball with hash. Newer version tags only, fetched over HTTPS from GitHub; the installed version's guard-rail scan runs against the new tree first and the owner types `ja` (§3.17). No release signing (build-plan §1.1). Sandbox limits what a compromised process can read (§3.22). Outbound allowlist in Kassensturz's own HTTP layer (§3.16). | Whoever takes over the owner's GitHub account can publish a malicious version; it activates only when the owner types `ja` at the Mac, and the scan reports forbidden changes. A malicious change that passes the scan and that the owner approves can leak data (inside the sandbox: Kassensturz's own data). The same holds for the first install. Never money without the owner's SCA. |
| T13 | **Tailscale** (coordination server, DERP, ts.net DNS, cert issuance) | Without Tailnet Lock: inject a node, or give the Mac's address a different key and intercept the phone's TLS with a valid certificate | WireGuard end-to-end; Tailnet Lock, blocking when off unless the owner accepted running without it in `kassensturz setup` (stored decision, then yellow; §4.2, §4.7). | Tailscale controls MagicDNS and the `ts.net` zone; a compromised coordination server could still point the name elsewhere and obtain a certificate. Optional CT monitoring by the owner detects new certificates. Metadata is visible to Tailscale. While the owner runs without Tailnet Lock, whoever controls Tailscale can also inject a node (the device pins still keep it out of the gate) or give the Mac's address another key, which could phish the app password on a lookalike page. |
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
| T25 | **The Yahoo receipts fetcher or its app password** (build-plan §4): a malicious change to the fetcher, a thief of the keychain item, a spoofed receipt mail | With an IMAP client in the server: the whole mailbox, password-reset mails, sending mail | Separate package and process, never imported by the server; own sandbox (outbound TCP 993 and DNS only, writes only the spool, no database or vault, no keychain, no `/usr/bin/security`); EXAMINE + `[READ-ONLY]` required, BODY.PEEK only, allowlisted senders, Yahoo's DKIM/DMARC result required, PayPal only the payer's own confirmations; app password only in the fetcher's own 0600 file, entered in the Terminal, denied to the server's sandbox (neither process holds both the vault key and the app password); one hostile mail is skipped, never ends the run; guard-rail tests and the update scan refuse the known write and send commands, also hidden in joined or escaped literals (§3.24). | Whoever controls the unlocked Mac can read the app password file, like any mail app's; the app password itself can read and send mail at Yahoo (revocable there). A fetcher changed by an update the owner approved could read the whole mailbox and send it to any host on port 993. A spoofed receipt from a compromised sender domain can only attach a wrong receipt to a booking (A4). |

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
| Kassenbelege per E-Mail | **Yahoo only, through the separate read-only fetcher (§3.24, build-plan §4).** The server's IMAP connector stays deleted. `kassensturz_mail/` (own LaunchAgent `de.kassensturz.mail` and sandbox profile `macos/kassensturz-mail.sb`; `EXAMINE` with `[READ-ONLY]`, `UID SEARCH` of allowlisted senders since the last run, `BODY.PEEK[]` only) writes small parsed receipts to `~/Kassensturz-Daten/mail-spool/`; the server imports them and runs the existing matching. The web server never holds a mail credential and never imports `imaplib`/`smtplib`; the app shows only the status (`GET /api/mail/status`). Existing receipts stay; the pure parsing helpers in `engine/receipts.py` are shared with the fetcher. | None in the server. The Yahoo app password only in the login keychain (service `kassensturz-yahoo`), entered in the Terminal (`kassensturz yahoo einrichten`), read only by the fetcher | No. The app password itself could send mail at Yahoo; the fetcher can only read (§3.24). |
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
- The redirect URL is not a setting. In mac mode it is always `https://<pinned-host>/api/eb/callback` (dev mode: `http://localhost:<port>/api/eb/callback`).
- As built (`kassensturz/cli_bank.py`): a skipped or failed test call keeps the key and the connection, and the next `kassensturz bank` resumes at the application id. The `import/` fallback is read on a first setup and by `--neuer-schluessel` (which first tries to end the old consents with the old key): no links followed, at most 64 KB, RSA ≥ 2048 bits, no passphrase; the file is overwritten and deleted after reading.
- The web UI may: show status and consent expiry, start the consent (only in the renewal window, §3.4), sync, revoke the consent, rename, toggle auto-sync, and delete (with step-up). The manual "paste the URL" completion (`POST /api/connections/{id}/authorize/complete`) is removed; only the callback with a valid `state` completes a consent.

### 3.4 Enable Banking hardening

- **Path allowlist in `EBClient.call`** (MUST). Exact method plus an anchored regex: `GET ^/aspsps$`, `POST ^/auth$`, `POST ^/sessions$`, `GET|DELETE ^/sessions/{id}$`, `GET ^/accounts/{uid}/(balances|transactions|details)$`, `GET ^/application$`, where `{id}` and `{uid}` match `[A-Za-z0-9-]{1,64}` (no `.`, `%` or `/`, so a stored uid like `x/../../payments/abc` cannot normalise into a payment path). Anything else raises before any network I/O. `net.py` checks method and path again for the EB host, so a second HTTP client cannot get around it. Tests: `call("POST", "/payments")`, `call("POST", "/payments/x/submit")` and `call("GET", "/accounts/x%2F..%2F..%2Fpayments/balances")` raise; the `/auth` body has exactly the keys `access, aspsp, state, redirect_url, psu_type`, and `access` has exactly `valid_until`.
- **Production only, no payments.** Production app in restricted mode with the accounts linked in the Control Panel (*likely*). The self-check `eb_app` calls `GET /application` (*unsure*, V17): sandbox environment, an unexpected redirect URL, or any reported payment (PIS) capability that the Control Panel can switch off → block. If EB personal apps cannot exclude PIS at all, the check is `warn` and residual risk T14 applies as written.
- **Renewal window (MUST).** `POST /api/connections/{id}/authorize` returns 409 unless the server's own EB state shows no valid session, or a consent that expires within 14 days or has expired. The UI shows the button only then. Any other "please confirm" moment is by construction not from Kassensturz (owner rule 1).
- **Consent sheet text (MUST, in `verbindungen.js`):** "Bei dieser Freigabe zeigt die DKB-App nur einen Zugriff auf Kontoinformationen – nie einen Betrag, einen Empfänger oder eine Überweisung. Steht dort ein Betrag: ablehnen und hier die Notfall-Sperre wählen." The exact wording of the DKB screen is recorded in V17.
- **Consent length:** read `maximum_consent_validity` from `/aspsps` (180 days for DKB, *likely*). A Hinweis and a generic push go out 14 days before expiry. At expiry the sync stops with "Freigabe abgelaufen". As built, the consent start asks for at most 180 days and records the bank's maximum per connection (`consent_max_days` in the plain `config`, null when the bank list does not name it), readable with the vault locked.
- **Authorization URL check:** the URL returned by `POST /auth` must be `https://` and its host must end in `.enablebanking.com` (*unsure*, V4). This stops bugs and stored-value tricks; it does not stop a compromised Kassensturz process (T6), which is why the DKB-screen rule exists.
- **`state`:** 128-bit random, single use, expires after 30 minutes, consumed only by the callback.
- **Callback page and errors:** fixed German messages chosen by `error` code. `EBError` maps EB responses to fixed German texts by HTTP status and EB error code; EB's own `message` and `error_description` go only to the redacted log, never to `last_error`, API errors or pages (§3.23).
- **Revoke ("Freigabe beenden"):** `DELETE /sessions/{session_id}`, then wipe `session_id`, `accounts`, `valid_until` and `auth_state`. Part of the Notfall-Sperre.
- **Pagination guard:** stop when a `continuation_key` repeats. Dedupe defensively when `entry_reference` and `transaction_id` are empty.
- **Rate:** never more often than every 6 hours (PSD2 RTS Art. 36(5): four unattended accesses per 24 hours). As built, `sync_hours` accepts only 6, 12 or 24 (or null = 6); an older stored value counts as 6. Besides each connection's own switch there is one global off switch (`settings.auto_sync`), which stops every unattended fetch.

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
6. `Tailscale-User-Login`, decoded if RFC 2047 Q-encoded, equals the pinned owner login. Exception only when the owner pinned the Mac and the client address is one of `self_ips`: then the header may be missing (an identity header that is present must still be the owner's). Reason and as-built details in §8 („Network gate, V1“).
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
- **Setting, changing and resetting only in the Terminal (MUST in mac mode):** `kassensturz setup`, `kassensturz passwort` and `kassensturz reset-password` read the password twice with `getpass`. `POST /api/auth/setup` and any password-change endpoint return 403 in mac mode ("Am Mac: Terminal → kassensturz passwort"). A thief with the phone cannot lock the owner out or re-key future backups. Setup warns: "Nicht dasselbe Passwort wie in der Testversion." As built, `POST /api/password` answers 403 in every mode, and `reset-password` asks for the new password before it deletes anything.
- **Test and development copies (build-plan §1.4):** a test copy (`KASSENSTURZ_TEST_INSTANCE=1`, Render or Docker) takes its first password from `KASSENSTURZ_INITIAL_PASSWORD` if set (the owner's running Render copy depends on it); otherwise it sets the public demo password `kassensturz-demo`, which `/api/auth/state` then reports as `demo_password` so the login page can show it. `POST /api/auth/setup` is 403 there too. A dev copy takes `KASSENSTURZ_INITIAL_PASSWORD` as given or lets the browser set a password. Neither applies the policy above: they hold only demo data (§3.20). Mac mode ignores and unsets `KASSENSTURZ_INITIAL_PASSWORD`. The owner rule stays: never the real password on a test copy (§1.4 rule 6).
- **Face ID:** iCloud Keychain password autofill; hidden `username` field with the fixed value `kassensturz` and `autocomplete="username"`, password with `autocomplete="current-password"`.
- **Passkeys (WebAuthn): SHOULD, next after the MUSTs** (was [P2]). RP ID = the exact pinned host, so a lookalike on another `*.tailX.ts.net` host cannot use it, unlike password autofill, which may match the whole tailnet domain (V22). Use `py_webauthn`, pinned in `uv.lock`.
- **Throttle:** per pinned device (the `X-Forwarded-For` address must belong to one, so it cannot be rotated) and a global cap of 60 failures per 15 minutes. Check `Content-Length` before reading and cap the stream at 4 KB. SHOULD: after 10 failures within 15 minutes, a generic push "Ungewöhnlich viele Fehlversuche bei der Anmeldung".
- `/api/auth/state` returns only `setup`, `logged_in`, `locked`, `blocked` (reason code or null), `test_instance` and `demo_password` (null except on a test copy with the public demo password). Onboarding flags live in `GET /api/onboarding`, behind the login.

### 3.7 Sessions, idle lock, step-up, cookies

- **Cookie:** in mac mode `__Host-ks_session` with `Secure; HttpOnly; Path=/; SameSite=Strict`, no `Domain`, `Max-Age=2592000` (30 days). If Strict fails in the home-screen PWA (V6), switch to `Lax`; header and Origin checks keep CSRF closed. Dev and test-instance keep `ks_session`.
- **Server-side session record:** as built `{id, created, seen, last_auth, step_up_at, label, device, push}` (`id` = the public id the session list shows, `push` = the push device this session added), plus `locked` once the session was locked on purpose (below). Session tokens stay stored as SHA-256 hashes.
- **Idle lock (MUST), server side:** if `now - seen > 5 min`, every data endpoint returns 401 `{"locked": true}`. **`seen` is updated only by requests carrying `X-Kassensturz-Activity: 1`**, which the client sets only on user-initiated requests, never on `/api/jobs*`, `/api/auth/state` or any polling or auto-refresh. An open tab or a 1-second job poll can therefore not keep a session alive. `POST /api/auth/unlock` checks the password, sets `seen`, `last_auth` and `step_up_at` and clears `locked`. Minutes configurable (1–15, setting `idle_lock_minutes`; built); lengthening needs step-up.
- **Idle lock (MUST), client side:** the client tracks the last real input (pointer, touch, keyboard). After 5 minutes (or the configured `idle_lock_minutes`), and on `visibilitychange` to visible or `pageshow` when more than that has passed, it wipes the view DOM and all in-memory data **before** removing the privacy cover, then shows the unlock form. A PWA resumed from the app switcher hours later shows nothing readable.
- **Reading counts as activity, as built:** while the owner reads or scrolls without causing requests, the client sends one `GET /api/onboarding` with the activity header, triggered only by real input (`pointerdown`, `keydown`, `touchstart`, `wheel`, never a timer) and at most once a minute, so the server's idle lock follows the same input as the client's.
- **Locking on purpose, as built:** `POST /api/auth/lock` (CSRF header, no body, no step-up, always `{ok: true}`) locks the caller's own session at once by setting `locked` on its record (any value other than 0/false/absent counts as locked, fail closed). It also cancels a step-up confirmed before it. Only the password (`POST /api/auth/unlock`) clears it; the activity header and a longer `idle_lock_minutes` do not. Other sessions, the cookie and push devices stay. When the client's own idle timer wipes the screen, `app.js` first fires this request (`lockSession()` in `lib/api.js`: passive, no activity header, never awaited, its answer ignored), so the server session locks at the same moment; the server locks on its own timer either way.
- **Device session maximum:** 30 days, then a full login.
- **Step-up (MUST):** `now - step_up_at ≤ 120 s`, otherwise 403 `{"step_up": true}`; the client asks for the password (Face ID), calls `POST /api/auth/confirm`, retries once: EB authorize, delete and rename; creating or regenerating the Apple Pay link; switching on amounts in push texts; adding or confirming a push device; lengthening the idle lock; bulk deletes (as built: deleting an account with its bookings); deleting a connection together with its data.
- **Not available over the network at all:** password change, full CSV export, backups, adding devices, lifting the Notfall-Sperre (Terminal only).
- **No step-up for protective actions:** locking the own session (`POST /api/auth/lock`), logout, logout everywhere, revoking a session or push device, EB revoke, Notfall-Sperre.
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

- `style-src 'unsafe-inline'` stays because the UI uses `style` attributes. Scripts stay strict: there is no inline event handler anywhere in `web/` (the old `onclick` handlers are gone; `tests/test_web_shell.py` fails on a new one).
- `img-src data:` stays for charts; the prompt UI that could show a `data:` TAN image is deleted (§3.2).
- A test pins the allowlist of `raw(`, `innerHTML` and `insertAdjacentHTML` call sites in `web/**`; a new unescaped sink fails CI. As built, every pin must match its line exactly (a stale pin fails too), and no file under `web/pages/` and none of the secure shell (`app.js`, `lib/api.js`, `lib/jobs.js`, `lib/push.js`, `sw.js`) may have a pinned sink at all (only a constant `raw('…')` literal passes); the pins sit in the foundation helpers `lib/dom.js` and `lib/charts.js`.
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
- **The service worker shows only its own texts (MUST).** `sw.js` holds the table: title always "Kassensturz"; insight → "Neuer Hinweis", weekend note → "Deine Wochenend-Übersicht ist da", consent expiry → "Bankfreigabe bald erneuern", failed logins → "Ungewöhnlich viele Fehlversuche bei der Anmeldung", security check → "Sicherheitsprüfung braucht dich", new push device → "Neues Gerät für Mitteilungen angemeldet", new creditor → "Neue Lastschrift von einem unbekannten Gläubiger", start failure → "Kassensturz konnte nicht starten", test → "So sehen Mitteilungen aus"; as built every other kind of the redesign has its own fixed text in the same table (`TEXTS` in `sw.js`, e.g. salary → "Dein Gehalt ist da"; api-contract §4). An unknown or missing kind shows "Neuer Hinweis". `title` and `body` in a payload are ignored. With an amount it formats the number itself ("Neuer Hinweis: 49,99 €"). Someone who holds an old VAPID key and an old subscription can therefore not put his own words on the lock screen. This applies to every push the redesign adds.
- **Amounts opt-in:** `push_details` default off; switching on needs step-up.
- **URL:** the payload `url` must match `^/#/[A-Za-z0-9/_?=&.%-]*$` on the server; `sw.js` resolves it against `self.location.origin` through an exported `safeTarget()` and opens it only if same-origin with path `/`, else `/#/start`.
- **Endpoint allowlist (MUST):** only `https://` endpoints on `web.push.apple.com`, `fcm.googleapis.com`, `updates.push.services.mozilla.com` or `*.notify.windows.com`.
- **Binding and new devices:** every subscription stores its session id and is deleted with it; logout everywhere and Notfall-Sperre delete all. Adding a subscription needs step-up and sends "Neues Gerät für Mitteilungen angemeldet" to the existing ones. A new subscription receives no amounts until it is confirmed (step-up). As built, the device list with „Bestätigen“ lives in Einstellungen › Mitteilungen; the Sicherheit page shows the number of unconfirmed devices and links there.
- **Stale subscriptions (MUST, client):** on every app start the client compares `subscription.options.applicationServerKey` with the public key from `GET /api/push` and asks `POST /api/push/check {endpoint}` whether the server knows it; if either fails it calls `subscription.unsubscribe()`. `enablePush()` always unsubscribes before subscribing. After the migration the old subscription (still valid at Apple for the old VAPID key) is removed the first time the owner opens the new app (to-do item in §4.8).
- **Keys:** VAPID private key in the vault; rotated at the migration. Pushes only while the vault is unlocked.
- **iOS:** preview "Wenn entsperrt" (§4.4). Permission only from a button. Every push shows a notification inside `event.waitUntil()`.

### 3.12 What the phone stores (no offline snapshot)

**Decision: no financial data on the phone.** If the Mac cannot be reached the app shows "Mac nicht erreichbar" and the time of the last contact, nothing else.

MUST:
- `sw.js` caches only a **static allowlist** of shell paths and never `/api/`.
- All data under `/api/` with `Cache-Control: no-store`.
- Client storage allowlist: `localStorage` key `ks-theme` only; a deep link stays in the address (`#/…`) and is never stored. No IndexedDB, no cookies from script. As built, `sessionStorage` holds only two harmless values, never financial data: the welcome sheet's „seen“ flag (`ks-intro-seen`) and the per-page visit counts for the adaptive subtitles (`ks-visits`, `{page key: count}`); logout clears both, and the browser drops them with the tab. A test greps `web/**/*.js` for `localStorage.setItem`, `indexedDB` and `caches.open`.
- **Foreign service workers:** on every start `app.js` calls `navigator.serviceWorker.getRegistrations()` and unregisters any registration whose `scriptURL` is not exactly `<origin>/sw.js` or whose scope is not `/`.
- **Logout wipes:** unsubscribe push (server and browser), delete Cache Storage, clear `localStorage` and `sessionStorage`, unregister the service worker, reload. The server sends `Clear-Site-Data`.
- **Idle lock:** client-side wipe as in §3.7.
- SHOULD: on `visibilitychange` to hidden, a neutral cover (V11). Built, also on `pagehide`.

### 3.13 Backups and exports

- **`GET /api/export/backup` and `GET /api/export/transactions.csv` are removed (MUST).** No full data export exists over the network. The app shows "Export am Mac: Terminal → kassensturz export".
- **`kassensturz export [datei] [--jahr 2026]`** (Terminal; without a file name it writes `kassensturz-export-<date>.csv` into the current folder): CSV with formula neutralisation, file mode 0600, IBANs in full, a warning that the file is unencrypted; it never writes through a link.
- **Encrypted backups on the Mac (MUST):** daily at the first scheduler tick after 03:00 and on `kassensturz sicherung`. `~/Kassensturz-Sicherungen/kassensturz-YYYY-MM-DD.kbak` (0600; the folder is in Time Machine on purpose). Keep 14 daily and 12 monthly.
  - **Key:** at setup Kassensturz generates a **backup X25519 key pair**. The public key is stored in clear (`settings.backup.public_key`), so the unattended daily backup needs no secret. The private key is stored only wrapped by scrypt(app password). **Neither the vault key nor the keychain is involved**: a backup is exactly as strong as the app password, not the weaker of the app password and the Mac login password.
  - **Format:** a JSON header (`format`, `version`, `created`, `key_id`, an ephemeral X25519 public key, scrypt parameters and salt, the password-wrapped backup private key, a 96-bit nonce), followed by AES-256-GCM ciphertext under a key derived with HKDF-SHA256 from the X25519 shared secret. The plaintext is a consistent in-memory copy (SQLite backup API into `:memory:`, `Connection.serialize()`), so no plaintext touches the disk. Only `cryptography`.
  - **Excluded:** `sessions`, `push_subscriptions`, `pushed_keys`, `security_migration`, the vault record, every `connections.vault_blob` (EB private key and session) and the VAPID key. After a restore the owner runs `kassensturz bank --neuer-schluessel` and gives a new consent.
  - **Password change (`kassensturz passwort`):** generate a new backup key pair, decrypt every retained `.kbak` with the old private key and re-encrypt it to the new one (atomic replace), then write a fresh backup. On `reset-password` the old password is unknown: old files stay under it, and `kassensturz check` lists them as "mit altem Passwort". Copies already in Time Machine or iCloud keep the old password (residual risk).
  - **Restore only in the Terminal:** `kassensturz wiederherstellen <datei>` asks for the password valid when the backup was made, verifies, stops the agent, replaces the DB atomically, starts it. As built it first writes an encrypted backup of the current state, needs a typed `ja`, keeps the current password, device pins and lock state, and ends every session.
  - As built, the plaintext also lacks `auth`, `auto_unlock`, `remote_lock`, `emergency`, `emergency_log`, the wallet token (hash) and `tailnet` (the pins); see `EXCLUDED_SETTINGS` in `kassensturz/backup.py`. The daily backup also runs while the server is in blocked mode (it holds no secret and needs none), except while the migration is pending (§8).
- The UI row "Komplette Sicherung" becomes: "Sicherungen legt der Mac jeden Tag verschlüsselt an. Letzte: <Datum>."

### 3.14 Logging

- `data_dir/logs/kassensturz.log`, rotating 1 MB × 3, mode 0600, level WARNING. launchd `StandardOutPath` and `StandardErrorPath` → `data_dir/logs/launchd.log`.
- **The redaction filter is attached to every handler** (the file handler and a stderr handler), not to the root logger: a filter on the root logger is skipped for records from child loggers such as `kassensturz.sync` (*verified* in a probe). uvicorn runs with `log_config=None` so its loggers propagate into these handlers. `sys.excepthook` and `threading.excepthook` log through `logging`; `logging.captureWarnings(True)`.
- Redaction: IBANs → `DE…1234`, anything after `/api/hooks/wallet/` → `…`, push endpoints → host only, EB account uids and continuation keys in URLs, `Bearer` tokens, cookie values, PEM blocks, 20+-character base64url runs → `[entfernt]`.
- Job tracebacks go only to the log. No access log. Never log request bodies.
- **Terminal commands** (every command except `kassensturz serve`, and the installer's `python -m kassensturz.cli_setup`) log through the same redacting handlers to `data_dir/logs/terminal.log` (rotating, 0600; only when the data folder already exists as the owner's own folder, never through a link) and to the Terminal window (§8 „Logging“).
- Test: records from `logging.getLogger("kassensturz.sync")` and `"uvicorn.error"` containing an IBAN appear redacted in both `kassensturz.log` and the stderr stream.

### 3.15 Apple Pay webhook

- **Token stored as hash (MUST):** `settings.wallet_token_hash = sha256(token)`, constant-time comparison. The full link is shown **once**, after „Link erstellen“ (no link yet) or „Link erneuern“ (step-up either way). `GET /api/wallet` has no path.
- Behind the network gate (pinned devices only), 20 KB body cap, 60 requests per hour.
- **iCloud file path off in mac mode;** `wallet_file` cannot be set over the network; `tick()` imports only from inside the data dir.
- Fake events can only create Apple Pay rows and pending bookings (integrity, A4).

### 3.16 Outbound connections and input limits

- **One HTTP helper with a host allowlist (MUST)**, `kassensturz/net.py`: `api.enablebanking.com` (with the method-and-path check of §3.4) and the push hosts from §3.11. TLS verification on, timeouts set. It does not bind a malicious dependency; the sandbox's outbound rule (TCP 443 only, §3.22) is the outer layer.
- **Input caps before reading (MUST):** auth 4 KB, JSON 256 KB, CSV upload 20 MB, wallet hook 20 KB.
- The Yahoo fetcher is not part of this: it is its own process and talks only to `imap.mail.yahoo.com:993` (its sandbox allows outbound TCP 993 and DNS only, §3.24). The server reads its spool files with a 16 KB cap each.

### 3.17 Dependencies, install, updates, no self-update

- **The program folder is a git checkout** made by the installer at the newest version tag `vX.Y.Z` of `https://github.com/marcosthn01/kassensturz` (`~/Kassensturz-Programm`). Never unzip over it; `update-mac.command` refuses a folder that is neither a git checkout nor a recorded archive install. Without Apple's developer tools the installer offers a **verified archive** instead: the tag list comes from GitHub's API, the tarball from `codeload.github.com`, the commit id embedded in the archive must equal the tag's commit, unpacking refuses absolute paths, `..`, special files and links out of the tree, and a hash list of every installed file (`~/.config/kassensturz/programm-dateien.json`) later stands in for `git status`. An archive install needs a public repository.
- **uv** comes from a pinned release tarball (uv 0.11.32) whose sha256 is written into `install-mac.command`; Python 3.12 comes from uv (`UV_PYTHON_PREFERENCE=only-managed`). Nothing is piped from the internet into `sh`. All script bodies are wrapped in functions and started by the last line, so a half-downloaded file does nothing.
- **No build step:** `uv sync --locked --no-dev --no-install-project --python 3.12`. `--locked` fails if `uv.lock` does not match; `--no-install-project` means no build backend (hatchling, which `uv.lock` does not pin) is ever fetched or run. The server starts as `.venv/bin/python -E -s -m kassensturz serve` with the program folder as working directory. The Terminal command `kassensturz` is a generated wrapper in `~/.local/bin` (setup adds that folder to `PATH` in `~/.zprofile`). As built it runs the same interpreter with `-I -c` and puts only the program folder on the import path, so the owner's current folder is never imported and relative paths (`kassensturz export datei.csv`) still work.
- **No release signing (build-plan §1.1).** The owner has no signing key and must not have to manage one; the earlier "signed tags only" rule and `allowed_signers` are dropped. What protects instead (MUST):
  - Only newer tags: `kassensturz update` (started by `update-mac.command`) refuses a target that is not newer than the installed tag, a program folder that was changed (`git status --porcelain`, or the archive hash list), a folder that is neither a git checkout nor a recorded archive install, and a tag it already knows that was moved on GitHub (the fetch refspec has no `+`, so git refuses to clobber it).
  - Fetching: tags only (`git fetch --no-tags <url> refs/tags/*:refs/tags/*`) over HTTPS; the new version is cloned from the local repository into `~/.Kassensturz-Programm-neu` and must sit exactly on the tag's commit.
  - **The installed version checks the new one before any new code runs:** the installed `kassensturz/update_scan.py` scans the staged tree as text (nothing from it is imported or executed): forbidden imports, tokens and packages, prompt UI in the web app, bytecode, native libraries, `.pth`/`sitecustomize`, a bundled `.venv`, `uv.toml`, submodules, links out of the tree, special files, invisible Bidi characters, non-UTF-8 or unparsable Python, foreign package sources, missing hashes in `uv.lock`, a direct `websockets` dependency (all refused); changed setup scripts or sandbox profile, `[build-system]` or `[tool.uv]` changes, new or changed packages, new outbound hosts and new network or code-execution imports (shown for the owner's decision). It then runs the **installed** copy of `tests/test_security_model.py` against the new tree through its `violations(root)` function with a stand-in for pytest (the real installation has no dev dependencies).
  - It prints the German summary and the residual-risk sentence and requires the owner to type exactly `ja`. Only then: stop the agent, swap folders (the old version is kept in `~/.Kassensturz-Programm-vorher`), `uv sync`, restart, `kassensturz check`. If the packages fail to install it restores the old version; if the start or the check fails it offers to go back. `kassensturz update --zurueck` swaps back at any time; if the installed version no longer starts, `update-mac.command` lets the kept version do the rollback with its own, earlier checked code.
  - **Residual risk (owner wording):** „Wer dein GitHub-Konto übernimmt, könnte ein schädliches Update vorbereiten. Aktiv wird es erst, wenn du am Mac ja tippst, und die Prüfung meldet verbotene Änderungen." The scan cannot recognise every harmful change; the sandbox (§3.22) and the outbound allowlist (§3.16) limit what an approved bad version can do. The **first install** has no installed version to check it: the installer runs the downloaded tree's own scanner (`update_scan.py --nur-verboten`, isolated with `python -I`), so at install time the owner trusts GitHub as it is.
- **No self-update (MUST):** `docker-entrypoint.py` refuses to update when `KASSENSTURZ_MODE=mac` or the DB holds a non-demo account; mac mode ignores `KASSENSTURZ_AUTO_UPDATE`.
- **Old copies (MUST, installer):** it searches `~` (depth ≤ 4, excluding `~/Kassensturz-Programm`, `~/Library` and the Trash) for folders with a `pyproject.toml` named `kassensturz`, and for old LaunchAgents, login items and Docker containers named kassensturz, lists them, and moves them to the Trash after confirmation. `kassensturz check` (Terminal) repeats the search and warns. As built this runs inside `kassensturz setup` (which first stops its own agent and offers to stop old servers on 8484, 8585 and 48484), and also as `kassensturz alte-kopien`. A git checkout without the setup code (an old manual clone at `~/Kassensturz-Programm`) counts as an old copy.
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

As built (`kassensturz/emergency.py`) the lock takes effect first: `remote_lock` is set and every session ends before the bank step starts, which then uses a copy of the vault key taken beforehand, in its own thread only. The response reports `bank`, `sessions`, `push`, `wallet`, `vault`, `keychain` and `remote_lock` separately. `GET /api/emergency` shows the last lock and its history.

`kassensturz entsperren` (Terminal, asks for the password): clears `remote_lock`, rotates the vault key, writes the keychain item again if auto-unlock is on. It first offers to finish an open bank step. The EB consent must be given again.

**Logout everywhere** = steps 2 and 3 (checkbox, default on).

External kill switches (documented in §1.5): Tailscale admin console, EB Control Panel, consent revocation at the bank if offered (*unsure*), Find My.

### 3.19 Fail-closed behaviour

| Situation | Behaviour |
|---|---|
| FileVault off | Blocked mode: no data, no sync. |
| Sandbox not active (canary readable) | Blocked mode, unless the owner accepted running without it in `kassensturz setup` (build-plan §1.3): then the agent starts without `sandbox-exec` and the check is `warn`. |
| Migration not yet run | Blocked mode `migration` until `kassensturz setup`. |
| A listener on our port that is not our PID, or a non-loopback listener | Startup refuses (exit 2); self-check blocks if detected later. |
| Serve state: Funnel, any TCP handler, any other handler on our host, or unreadable | Blocked mode until it is gone. |
| Last successful serve check older than 2 minutes | Gate answers 503 `serve_unverified`. |
| Tailscale host, owner login or a pinned device's IP changed | Blocked mode until `kassensturz setup` / `kassensturz geraete`. |
| Tailnet Lock off or unreadable | Blocked mode, unless the owner accepted running without it in `kassensturz setup` (stored in `setup.json`): then warn (yellow). Once Tailnet Lock is on, the next `kassensturz setup` or `kassensturz check` ends that decision, so it blocks again if it goes off. A Mac that Tailnet Lock locked out stays blocked. |
| Tailscale CLI not available | Serve state unverifiable → blocked. |
| Mac asleep, off, logged out | Unreachable. |
| EB consent expired | Sync stops; renewal offered. |
| Vault locked | Data visible after login; syncing and EB revoke wait for the password. |
| Notfall-Sperre | 423 until `kassensturz entsperren`. |

### 3.20 Modes

`Config.mode` ∈ `mac` | `dev` | `test-instance`.
- `mac`: everything in this document. `load_config()` picks `mac` when `sys.platform == "darwin"` and no test-instance flag is set; the plist also sets `KASSENSTURZ_MODE=mac`.
- `dev`: tests and development; loopback only; `/api/auth/setup` works; no keychain; no FileVault gate. `Config(...)` constructed in tests defaults to `dev`.
- `test-instance` (Render demo, Docker): the only mode that may bind a non-loopback address. **It refuses to start (exit 2)** when the DB holds any non-demo account or connection, when `sys.platform == "darwin"` and the data dir is `~/Kassensturz-Daten`, or when the port is the mac port. It disables CSV import, manual accounts with an IBAN and the wallet link and hook, so real data cannot land there by mistake. Because one public copy serves many visitors (its password is on the login page), no visitor can affect another: the Notfall-Sperre (`POST /api/emergency`, `/api/emergency/bank`) and „Überall abmelden" (`POST /api/logout-everywhere`) answer 403 with a plain German explanation (a Render copy could not run `kassensturz entsperren` anyway), and the session list shows and ends only the caller's own session (another id answers 404). Its self-check shows the `backup` row as a neutral note („Sicherungen gibt es nur in deiner Mac-Installation."), and `mode` stays a warning. It loads the demo household. **Password (build-plan §1.4, replaces the earlier "no initial password" rule):** it keeps honouring `KASSENSTURZ_INITIAL_PASSWORD`, because the owner's running Render copy depends on it; `render.yaml` keeps the variable but marks it optional, and the README tells the owner to leave it empty or use a throw-away password, never the real one. Without it the copy sets the public demo password `kassensturz-demo` and shows it on the login page (§3.6). Only a test copy updates itself from GitHub at start (`docker-entrypoint.py`, never in mac mode and never on real or unreadable data). `docker-compose.yml` is demo-only, publishes `127.0.0.1:8585:8484` and sets `KASSENSTURZ_AUTO_UPDATE=0`. **The guarantees in this document do not apply to it.**
- As built: `KASSENSTURZ_MODE` wins when set; otherwise `KASSENSTURZ_TEST_INSTANCE=1` picks `test-instance`, and macOS picks `mac`. A developer on a Mac therefore sets `KASSENSTURZ_MODE=dev` (and a separate `KASSENSTURZ_DATA`). The default port is 48484 in mac mode and 8484 elsewhere; `demo` refuses in mac mode and on a database with real accounts.

### 3.21 Conflicts with `docs/design-spec.md` (this document wins)

- §2.8 "Multibanking (DKB, Trade Republic, PSD2, FinTS, CSV, E-Mail, Apple Pay)": FinTS, DKB web, Trade Republic live (including TR via PSD2) and E-Mail are gone. The connect assistant for Trade Republic shows only the CSV export guide. DKB shows "Am Mac einrichten" for a new EB connection and the CSV guide for the Visa card.
- §5.12.2 connect assistant, step 3 "Freigeben": the rows "Waiting (`prompt.kind === "wait"`)", "Code / TAN" ("Code eingeben", `autocomplete="one-time-code"`, `POST /api/jobs/{id}/answer`) and "Choice" are removed; only "Running, no prompt" and the result remain. §4.29 `lib/jobs.js`: `watchJob` keeps polling for progress, but no prompt is rendered and its polling never refreshes the idle timer (§3.7).
- §7.1 migration 4: `owner_address` is not added; the cancellation letter keeps the placeholder „[Straße Hausnummer] / [PLZ Ort]".
- Full IBANs are not shown in the app (masked `DE…1234`).
- Hinweis titles use fixed wording without third-party names (§3.23).
- "Belege aus dem Postfach": only through the Yahoo fetcher (§3.24). The connect assistant's „E-Mail-Belege" step with address and app-password fields (§5.12.2) and „Bankverbindungen › E-Mail-Belege" become a status sheet from `GET /api/mail/status` with the Terminal command `kassensturz yahoo einrichten`; there is no form for a mail credential anywhere in the app. Existing receipts stay.
- "Import & Export": no CSV export and no backup download in the app; text from §3.13.
- "App lock": plus the server-side idle lock and the client-side wipe (§3.7). Passkeys move up to SHOULD.
- Einstellungen › Sicherheit hosts the self-check, sessions, pinned devices (read-only), Notfall-Sperre with per-step results, and the migration to-dos. Password change is the text "Am Mac ändern: Terminal → kassensturz passwort". The auto-unlock switch is a read-only status line.
- Einstellungen › Mitteilungen: "Beträge in Mitteilungen zeigen" (default off, step-up), the iOS preview hint and the list of push devices with „Bestätigen" (step-up, §3.11).
- Every push the redesign adds is a `kind` from §3.11.

### 3.22 Process sandbox (MUST, if V18 holds)

The LaunchAgent starts the server as `/usr/bin/sandbox-exec -f ~/Kassensturz-Programm/macos/kassensturz.sb <python> -E -s -m kassensturz serve`. The profile denies everything by default and allows only:
- reading the program folder, the uv-managed Python runtime, system libraries and frameworks, `~/.config/kassensturz`;
- reading and writing `~/Kassensturz-Daten` and `~/Kassensturz-Sicherungen`;
- executing only `/usr/bin/security`, `/usr/bin/fdesetup`, `/usr/sbin/lsof`, `/usr/bin/tmutil`, the Tailscale CLI path, `/usr/libexec/ApplicationFirewall/socketfilterfw`, `/usr/bin/csrutil`, `/usr/bin/defaults`, `/usr/sbin/sysadminctl`, `/usr/bin/dscl`;
- the Mach services those need (securityd, tailscaled IPC; exact list from V18);
- network: listening on our socket or loopback port; outbound TCP to remote port 443 only.

A compromised dependency inside Kassensturz then cannot read browser cookie stores (a logged-in broker or PayPal session), SSH keys, GitHub tokens or old downloads, and cannot talk to anything but HTTPS. The self-check `sandbox` tries to read a canary file the installer created at `~/.kassensturz-canary` (outside the allowed paths) and must get a permission error; otherwise blocked mode. `sandbox-exec` is deprecated but present (*unsure*, V18). It protects against a compromised Kassensturz process, not against malware already on the Mac (the plist and profile are user-writable, T6). Checks that need the whole home folder (old copies) run only in `kassensturz check` in the Terminal.

**Fallback (build-plan §1.3, replaces "stop before real data" in V18).** Before it writes the LaunchAgent, `kassensturz setup` starts Python under the profile exactly as the agent would and requires: canary and `~/.ssh` denied, the data folder writable, the imports working, and `fdesetup`, `tailscale` and `security` runnable. If that fails or `sandbox-exec` is missing, setup prints the reason and what the sandbox protects, and asks once „Ohne Sandbox weitermachen?" (default no; no stops the setup). A yes is stored with its date and reason in `~/.config/kassensturz/setup.json` (`sandbox.owner_accepted_without`), a folder the sandboxed server can read but not change; later runs of setup do not ask again. The agent then starts the interpreter directly, and the `sandbox` check reports `warn` (yellow) with the decision instead of `fail`. A plist that drops `sandbox-exec` without that stored decision stays `fail`. Residual risk without the sandbox: T24 applies in full; owner rule: no permanently logged-in broker or PayPal web sessions on this Mac (§1.3).

**As built (`macos/kassensturz.sb`, S1):** every path is a `-D` parameter from the LaunchAgent (`PROGRAM`, `DATA`, `BACKUPS`, `CONFIG`, `KEYCHAINS`, `SOCKET`, `PYTHON`, `PYTHON_PREFIX`, `VENV_PYTHON`, `TAILSCALE`, `TAILSCALE_ROOT`); a missing parameter makes the profile invalid, so the server does not start, and setup refuses any parameter that would cover the whole home folder. Differences from the list above: `/bin/ps` may also run (process list for the `local_users` check); outbound connections to localhost are allowed (Tailscale's local API); `~/Library/Keychains` is readable and writable (for `/usr/bin/security`, including deleting the vault item in the Notfall-Sperre); `TMPDIR` points to `~/Kassensturz-Daten/tmp` so uploads work inside the sandbox.

### 3.23 Data minimisation and third-party text (MUST)

- **Explicit field allowlists** for every API serializer; no `SELECT a.*` or `t.*` straight into a response; raw bank JSON is never returned.
- **IBANs masked** in every API response (`DE…1234`) for the owner, the joint account and counterparties. Full IBANs only in the Terminal (`kassensturz export`). Inputs may accept a full IBAN; reading it back is masked. As built this includes the categorisation rules: `GET /api/rules` masks an IBAN rule and any IBAN typed into a text rule; rules are deleted by id, so the full value never has to come back. The same holds **inside free text** (final review): every IBAN in a purpose (`sender_text`), counterparty, merchant name (also one the owner typed), note, receipt subject, contract booking, Hinweis `subject` and CSV import warning is masked before it leaves the server (`mask_ibans_in_text`); a test walks the endpoints with such a booking.
- **No `owner_address`** or other address data.
- **Hinweis titles use fixed wording.** A counterparty, merchant or contract name appears only in a separate field `subject` (max. 40 characters), which the UI renders as data ("Betrifft: …"), never inside a sentence that reads like a system message. Example: title "Größere Ausgabe", subject "REWE".
- **Third-party text is labelled wherever it is shown** (as built, final review): the bank's purpose (`sender_text`) under „Verwendungszweck (Text des Absenders)" in the booking sheet (`web/lib/shared.js`); a mail subject under „Betreff (Text des Absenders)" both in the booking sheet's receipts (`emails[].subject_text`, `web/lib/shared.js`) and on the contract's price card (`price_notice.subject_text`, `web/pages/vertraege.js`); a Hinweis `subject` only as „Betrifft: …" next to its fixed title, never inside a sentence. Each is escaped data, one line where the server cut it to one, never a link or a button.
- **EB and other provider errors** are mapped to fixed German texts (§3.4).
- **New creditor:** a booking with a SEPA creditor id never seen before creates a Hinweis "Neue Lastschrift von einem unbekannten Gläubiger" with the refund instructions from §1.5, and a content-free push.
- **Mini transfers:** an incoming payment under 1 € from an unknown counterparty with a purpose text creates a Hinweis "Mini-Überweisung mit Text – ein typischer Betrugstrick. Ruf keine Nummer daraus an."

### 3.24 Yahoo receipts fetcher (MUST, build-plan §4)

The owner requires his Yahoo mailbox to stay connected. Receipts come back only through a separate, privilege-separated helper, so that every guarantee above still holds for the server: the server holds no mail credential, never imports `imaplib`/`smtplib` and never imports the fetcher.

**Process.** `kassensturz_mail/` is a top-level package of its own. Its LaunchAgent `~/Library/LaunchAgents/de.kassensturz.mail.plist` (template `macos/de.kassensturz.mail.plist`, written by `kassensturz yahoo einrichten` through `kassensturz/setup_mac.py`) starts it at login and every 30 minutes (`StartInterval` 1800, `ProcessType` Background, `Umask` 077, Aqua session) as `/usr/bin/sandbox-exec -D … -f <program>/macos/kassensturz-mail.sb <program>/.venv/bin/python -I -B -c <start> <program> abholen`. A run lasts at most 60 seconds (plus a hard alarm at 75), then the process ends. It has no listening socket. Its output is one line with a result code (`~/Kassensturz-Daten/logs/yahoo.log`).

**Sandbox (`macos/kassensturz-mail.sb`).** Deny by default. Read: the program folder (with its `.venv`), the Python runtime, system libraries and certificates, and its own secret folder `MAIL_SECRET` (`~/Library/Application Support/Kassensturz-Abholer`, the app password). Read and write: only the spool folder `~/Kassensturz-Daten/mail-spool/`. Execute: Python only. Network: outbound TCP to port 993 and name resolution; no `network-bind`, no `network-inbound`, no other port (sending mail would need 465 or 587). **Explicitly denied** (rules after the allows; the last matching rule wins): the server's data folder `DATA` except the spool (whose allow comes after the deny), the login keychains (`KEYCHAIN_FOLDER` = `~/Library/Keychains`, and `/Library/Keychains`), executing `/usr/bin/security`, and the keychain service (`com.apple.SecurityServer`, `com.apple.securityd.xpc`), so not even the Security framework can hand it a keychain item such as the „Kassensturz Tresor" key. Not readable either: the vault, the backups, `~/.config/kassensturz`, the canary, the rest of the home folder. Parameters: `PROGRAM`, `SPOOL`, `DATA`, `MAIL_SECRET`, `KEYCHAIN_FOLDER`, `PYTHON`, `PYTHON_PREFIX`, `VENV_PYTHON`; none may cover the home folder. The server's own profile (`macos/kassensturz.sb`) denies the secret folder by its name after its read/write allows (`(deny file-read* file-write* (regex #"/Library/Application Support/Kassensturz-Abholer(/|$)"))`; no new parameter, so an update can never leave the installed server agent without one), and `kassensturz setup` refuses parameters under which the secret folder would lie inside a folder the server may read. **Neither process holds both secrets.** Fallback (like §3.22): if `sandbox-exec` is missing or the fetcher does not start inside the profile, `kassensturz yahoo einrichten` explains it and asks once „Das Belege-Programm ohne Sandbox einrichten?" (default no; not asked when the owner already runs the server without the sandbox). The decision is stored in `~/.config/kassensturz/yahoo.json`; the self-check row `mail` is then yellow. To verify: V23.

**Credential.** A Yahoo **app password** (16 letters; created and revoked at login.yahoo.com → Kontosicherheit). Entered only in the Terminal (`getpass`) by `kassensturz yahoo einrichten` (`kassensturz/cli_yahoo.py`):
1. it runs the fetcher's own login test as a separate process inside the fetcher's sandbox (`… kassensturz_mail pruefen`, address and password as JSON on **stdin**): LOGIN, EXAMINE INBOX (must answer `[READ-ONLY]`), LOGOUT, nothing else. Nothing is stored unless this succeeds;
2. it stores the password in **one file**, `~/Library/Application Support/Kassensturz-Abholer/app-passwort`: the folder 0700 (made if missing; a link, a non-folder or a folder of another user is refused), the file written atomically as a new 0600 file (`O_CREAT|O_EXCL|O_NOFOLLOW`, fsync) and renamed over the old one; a link in place of the file is refused, never followed. The folder lies outside every folder the server's sandbox may read. The command never reads the password back; **only the fetcher reads it** (`kassensturz_mail/secret.py`: the folder from the agent's `KASSENSTURZ_MAIL_SECRET_DIR`, opened with `O_NOFOLLOW|O_DIRECTORY`, the file relative to it with `O_NOFOLLOW`; both must belong to the user and be closed to group and others, the file ≤ 256 bytes; otherwise the run stops with `secret`). An app password of an older installation in the login keychain (service `kassensturz-yahoo`) is deleted, never read; an installation from before this change is asked once to enter the app password again (`kassensturz setup` and the self-check say so);
3. it writes `~/.config/kassensturz/yahoo.json` (0600: format, masked address `m…@yahoo.de`, date, sandbox decision), creates the spool folder (0700), writes and loads the LaunchAgent (the address is in its `EnvironmentVariables`), and waits up to 90 s for the first run.

`kassensturz yahoo entfernen` unloads the agent, deletes the plist, the secret file with its folder, every keychain item of the service left from older installations, the spool folder and `yahoo.json`, keeps the receipts already imported, and tells the owner to delete the app password at Yahoo. `kassensturz yahoo status` shows the state (agent loaded, item present, last run); `kassensturz yahoo jetzt` starts one run (`launchctl kickstart`). `kassensturz setup` rewrites and reloads an installed fetcher agent (new paths after a Python change), an update or rollback reloads it; `kassensturz deinstallieren` and `uninstall-mac.command` remove it. The web app has **no form** for any of this: it shows only the status and the Terminal command.

**Read-only by construction (`kassensturz_mail/imap.py`).**
- TLS with certificate and host name verification (`ssl.create_default_context` with certifi's bundle, the same as the server's, `CERT_REQUIRED`, `check_hostname`, TLS ≥ 1.2), only to `imap.mail.yahoo.com:993`. imaplib's own default context would not verify; the fetcher always passes its own.
- The mailbox is opened with `EXAMINE INBOX`, and Yahoo must confirm `[READ-ONLY]`; otherwise the run stops (`not_read_only`) before any search.
- `UID SEARCH SINCE <date> FROM "<domain>"`, one search per domain of the allowlist `kassensturz_mail/senders.txt` (Amazon, PayPal, Apple, Lieferando, Zalando, DB, Uber, Spotify, Netflix, Otto, eBay, …); SINCE is the day of the last complete run minus one (first run: 60 days); only UIDs above the last one read are fetched (per UIDVALIDITY).
- `UID FETCH <set> (UID RFC822.SIZE)` and `UID FETCH <uid> (UID BODY.PEEK[]<0.2097152>)`: never marks a mail as read.
- Every command leaves through one method with an explicit allowlist (EXAMINE; UID SEARCH; UID FETCH with exactly these two item lists).
- Guard rails (`tests/test_mail_guard.py`; the update scan also runs the **installed** copy of it, and both share `update_scan.mail_structure_findings`): in `kassensturz_mail/` no `smtplib` (not even the word), no IMAP write word (STORE, APPEND, COPY, MOVE, EXPUNGE, DELETE, SELECT) in the source **nor in any literal as the parser joins it** (`"STO" "RE"`), no `\x`/`\u`/`\U`/`\N{…}` escape in any literal (and no octal escape outside raw strings), no FETCH item list that marks mail as read (any `BODY[` not written `BODY.PEEK[`, any `RFC822` other than `RFC822.SIZE`), no attribute named `send`, `sendall`, `write`, `sock`, `sslobj`, `_new_tag`, `readline` or `file` (explicit exceptions: inside imap.py's allowlisted `_send`, and the spool's own `os.write`), no `.select(`, no `uid('store'`, no call of a write-named method, UID only with the literals SEARCH or FETCH, raw commands only EXAMINE, no other network library, no `exec`/`eval`. A static scan finds the known write and send commands; it is no proof, so the runtime allowlist of `_send` stays the wall that counts; from Kassensturz only the pure text helpers `kassensturz.engine.receipts` and `kassensturz.engine.text` (a test proves the fetcher process never loads the database, `cryptography` or the web stack); `imaplib` imported nowhere outside `kassensturz_mail/`; `kassensturz/` never imports `kassensturz_mail`, and a test proves that the server, its Terminal commands and the setup never load `imaplib` or the fetcher. `kassensturz/update_scan.py` refuses the same in a new version and shows every change in `kassensturz_mail/` (including the sender list) for the owner's decision.

**Only receipts, only what is needed (`kassensturz_mail/parse.py`, pure).**
- The parsed sender address must be on the list (the domain or a sub-domain of it); IMAP `FROM` matches any part of the header, so this is checked again.
- Spoofing: a mail counts only when the topmost `Authentication-Results` header, which Yahoo's own server adds on arrival (authserv-id ending in `yahoo.com`), reports DKIM or DMARC `pass` aligned with the sender's domain (V24). Skipped mails are counted (`unverified`) and the status says so.
- A receipt needs a receipt word in its subject (Rechnung, Bestellung, Zahlung, Quittung, receipt, order, trip, …) and an amount; price-change announcements are kept without amounts; cancellations, marketing and everything else are skipped.
- The spool record has exactly: `format`, `version`, `id` (32 hex of a SHA-256 of the Message-ID), `date`, `sender_domain`, `merchant` (the name from the sender list, never the display name), `merchant_hint` (the PayPal payee, ≤ 60 characters), `kind`, `amounts` (≤ 6, the total first), `total_cents`, `order_number` (`[A-Za-z0-9/-]{4,40}`), `subject` (one line, ≤ 120 characters, invisible and direction-changing characters removed) and `fetched_at`. Never the address, the display name or the body. **Raw mails are never written anywhere.**

**Spool, status and caps (`kassensturz_mail/spool.py`).** One file per receipt, `beleg-<id>.json`, mode 0600, written atomically (a private `O_EXCL|O_NOFOLLOW` temporary file, fsync, rename) in a 0700 folder that must be the user's own real folder (`spool_unsafe` otherwise). `status.json`: last run, last success, a fixed result code (`ok`, `partial`, `not_configured`, `keychain` (older versions), `secret`, `login_failed`, `tls`, `network`, `timeout`, `not_read_only`, `server`, `senders`, `spool_full`, `spool_unsafe`, `internal`, `stuck`) and counts; never mail text or the address. `state.json`: UIDVALIDITY, last UID, SINCE, and `stuck_uid` while one mail hit the time limit. Caps: at most 200 mails per run, 2 MB per mail (larger ones are never fetched), 60 s per run, 500 receipts waiting for the server (then the fetcher pauses with `spool_full`). **One mail can never stop the receipts:** a mail nested deeper than 50 multipart parts is skipped before parsing, any exception while parsing one mail (`RecursionError`, `UnicodeError`, `ValueError`, …) skips only that mail and `last_uid` passes it, HTML is cut to 200 KB and its script/style/head blocks are removed in one linear pass, amounts are searched in the first 30,000 characters only with patterns that cannot backtrack quadratically; when the hard time limit stops a run inside the same mail twice in a row, that mail is skipped and the run reports `stuck` (yellow in the self-check).

**Server side (`kassensturz/mail_import.py`).** In the scheduler (`SyncService.tick`), never in blocked mode and never on a test copy: every `beleg-*.json` is opened without following links, at most 16 KB, and checked against the exact schema above; valid records become `emails` rows (`message_id` = `yahoo:<id>`, `sender_name` = the merchant from the list, `sender_addr` = `@<domain>`, `snippet` = the order number) and the file is deleted; invalid files, links and oversized files are refused and removed (a link itself, never its target). A spool folder that is a link or someone else's is not read. The same order (domain, order number, amounts, kind) is kept once. After an import the existing receipt matching runs (`engine.pipeline.refresh`).

**Status in the app and the self-check.** `GET /api/mail/status` (api-contract §3.20): configured, masked address (masked once more on the way out: `null` unless it comes out as „x…@domain"), state, last run, count, the number imported, a fixed German error text, the Terminal command; nothing else. Self-check row `mail` (effect warn): yellow on an error code (`stuck` included), when the last run is more than 2 hours old, or when the fetcher runs without its sandbox — `yahoo.json` counts as sandboxed only with an explicit `"sandbox": true`, and the Terminal run (`kassensturz check`) reads the **installed** agent: its `ProgramArguments` must start with `/usr/bin/sandbox-exec` and `-f <program>/macos/kassensturz-mail.sb` with every parameter the profile needs, unless `yahoo.json` records a dated decline; a missing app password file is yellow too. Not set up is a neutral note („freiwillig"); outside the Mac installation it does not apply.

**PayPal and member messages (`kassensturz/engine/receipts.py`, pure).** From `paypal.*` only the payer's own confirmations are receipts (subjects like „Sie haben eine Zahlung … gesendet", „Zahlungsbeleg", „Receipt for your payment", „Ihre Zahlung an …"); money requests, invoices and „sent you" mails („Zahlungsaufforderung", „Rechnung von", „hat Ihnen … gesendet", „money request", „invoice from", „Geld angefordert") are skipped, so a stranger's request with a call-back number never sits next to a booking. Messages between members or between guests and hosts of a listed platform (`members.ebay.*`, `marketplace.amazon.*`, `mchat.booking.com`, `automated@airbnb.*`, or a subject like „Nachricht von …") are skipped too.

**Residual risk (owner wording in §1.3).** Whoever controls the unlocked Mac (or malware running as the owner, T6) can read the app password file, like any mail app's password on the Mac. A compromised server cannot (its profile denies the folder), and a compromised fetcher cannot read the vault key (its profile denies the keychains, `/usr/bin/security` and the keychain service). The app password itself can read **and send** mail at Yahoo; the fetcher can only read. With it, someone could read password-reset mails of other services, so the owner keeps two-factor authentication on at PayPal and similar services, and revokes the app password at Yahoo (login.yahoo.com → Kontosicherheit → App-Passwörter) on any suspicion. A fetcher changed by an update the owner approved could read the whole mailbox and send it to any host on port 993 (the sandbox cannot pin a host name); the update scan shows every change of `kassensturz_mail/`. A spoofed receipt from a sender domain whose DKIM key was stolen can only attach a wrong receipt to a booking of the same amount (integrity, A4). Yahoo sees nothing new; it is the owner's own mailbox.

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
9. **Kassensturz installieren:** Im Terminal `bash ` tippen, `install-mac.command` hineinziehen, Enter. (Ein Doppelklick klappt bei einer heruntergeladenen Datei oft nicht.) Es holt die neueste freigegebene Version selbst von GitHub nach `~/Kassensturz-Programm`, prüft sie, bevor etwas davon läuft, findet alte Kassensturz-Ordner und legt sie nach deiner Bestätigung in den Papierkorb. Es fragt nach:
   - welche Tailscale-Geräte Kassensturz benutzen dürfen (normalerweise nur dein iPhone),
   - deinem bisherigen Kassensturz-Passwort (falls es schon Daten gibt) und zeigt dir danach deine persönliche Umstiegs-Liste (§4.8),
   - deinem **neuen** Kassensturz-Passwort (zweimal, mindestens 12 Zeichen, anders als das alte),
   - ob Kassensturz nach einem Neustart automatisch weiter abrufen soll (empfohlen: ja),
   - ob es die lokalen Time-Machine-Schnappschüsse löschen soll (empfohlen: ja; braucht einmal dein Mac-Passwort),
   - nur wenn die Sandbox auf deinem Mac nicht klappt: ob es ohne weitergehen soll (§1.3),
   - nur wenn Tailnet Lock aus ist: ob es ohne weitergehen soll (§4.2).

   Jeder Klick mit dem erwarteten Ergebnis steht in `docs/mac-einrichtung.md`.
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
5. **Tailnet Lock: dringend empfohlen.** Am besten vor der Installation (Schritt 5 in `docs/mac-einrichtung.md`); sonst erklärt es dir die Einrichtung (Anleitung tailscale.com/kb/1226). Die „Disablement Secrets" ausdrucken oder im Passwort-Manager ablegen, **nicht** auf dem Mac. Ohne Tailnet Lock zeigt Kassensturz keine Daten, es sei denn, du entscheidest bei der Einrichtung, ohne weiterzumachen („Ohne Tailnet Lock weitermachen?"). Diese Entscheidung merkt sich Kassensturz, und die Selbstprüfung zeigt sie gelb an. Schaltest du Tailnet Lock später ein, löscht die nächste Selbstprüfung am Mac (`kassensturz check`) die Entscheidung von selbst; geht es danach wieder aus, zeigt Kassensturz keine Daten.
6. **Key expiry** an lassen. Kassensturz erinnert dich 14 Tage vorher.
7. Den Mac mit **niemandem teilen** und auf seiner Adresse **nichts anderes** mit `tailscale serve` oder `funnel` freigeben.
8. **Optional:** einen kostenlosen Zertifikats-Wächter (z. B. crt.sh-Benachrichtigung oder Cert Spotter) für den Namen deines Macs einrichten. Meldet er ein neues Zertifikat, das du nicht erwartest: Notfall-Sperre.

### 4.3 Einmalig bei Enable Banking

1. Am Mac im Terminal: `kassensturz bank`. Es erzeugt den Schlüssel selbst und legt die Datei `eb-zertifikat.pem` (nur der öffentliche Teil, harmlos) in `~/Kassensturz-Daten`. Es zeigt dir auch die Redirect-URL.
2. Auf enablebanking.com ein kostenloses Konto anlegen → Control Panel → **neue Application, Umgebung PRODUCTION** (nie Sandbox), neutraler Name. Das Zertifikat hochladen. Redirect-URL genau eintragen: `https://<dein-mac>.<dein-tailnet>.ts.net/api/eb/callback`.
3. Prüfen, dass die Application **nur Kontoinformationen** (AIS) kann, keine Zahlungen (PIS). Falls es einen Schalter dafür gibt: Zahlungen aus.
4. **„Activate by linking accounts":** das DKB-Girokonto verknüpfen, ebenso das Gemeinschaftskonto, wenn es angeboten wird. Schau dir dabei genau an, was die DKB-App anzeigt: Zugriff auf Kontoinformationen, **kein Betrag** – so sieht es bei Kassensturz immer aus.
5. Zurück im Terminal: die App-ID eingeben. `kassensturz bank` macht einen Test-Abruf. (Später weitermachen geht auch: `kassensturz bank` fragt dann nur noch nach der App-ID.)
6. In Kassensturz auf dem iPhone: Konten → Bankverbindungen → DKB → „Bei der Bank freigeben" → in der DKB-App bestätigen (nur Kontoinformationen, kein Betrag).

Nimmt Enable Banking kein hochgeladenes Zertifikat an (V16): den Schlüssel dort im Browser erzeugen lassen, die `.pem`-Datei **am Mac** herunterladen, sofort nach `~/Kassensturz-Daten/import/` verschieben und `kassensturz bank --neuer-schluessel` aufrufen. Kassensturz übernimmt den Schlüssel, überschreibt die Datei und löscht sie.

### 4.4 Einmalig am iPhone

1. Tailscale aus dem App Store, mit **demselben** Konto anmelden. „VPN On Demand" einschalten, falls angeboten.
2. Am Mac: `kassensturz geraete hinzufuegen` und das iPhone auswählen (falls das Installationsprogramm es noch nicht kannte).
3. In Safari `https://<dein-mac>.<dein-tailnet>.ts.net` öffnen → Teilen → „Zum Home-Bildschirm".
4. Kassensturz **vom Home-Bildschirm** öffnen, anmelden, „Passwort sichern" wählen. Ab dann füllt Face ID es aus.
5. Mitteilungen in Kassensturz einschalten (Zahnrad → Mitteilungen → „Mitteilungen auf diesem Gerät"). In iOS: Einstellungen → Mitteilungen → Kassensturz → Vorschauen zeigen: **„Wenn entsperrt"**.
6. Einstellungen → Face ID & Code → **Schutz für gestohlene Geräte: an**.
7. Apple-Pay-Kurzbefehl: Zahnrad → Apple Pay → „Link erstellen" (oder „Link erneuern", falls schon einer besteht) tippen und den einmal angezeigten Link in den Kurzbefehl kopieren.
8. Dein **DKB-Passwort** im iCloud-Schlüsselbund speichern, falls noch nicht geschehen (Regel 7).

### 4.5 What `install-mac.command` and `kassensturz setup` do (technical)

As built (S1, amended for build-plan §1.1 and §1.3). `install-mac.command`:

1. Script body in functions, started by the last line. Refuse a non-Mac, root and macOS older than 12. `fdesetup status` must contain `FileVault is On.`; the Tailscale app or CLI must exist.
2. Download the pinned uv release tarball over HTTPS only (`curl --proto =https --proto-redir =https`), verify the sha256 written in the script, install it to `~/.local/bin`; install Python 3.12 through uv.
3. With Apple's developer tools: `git clone` into a staging folder (hooks, fsmonitor, `ext::` and submodules off), check out the newest `vX.Y.Z` tag (or `KASSENSTURZ_VERSION`). Without them: offer to install the tools, or the verified archive (§3.17). Stop with "Es gibt noch keine freigegebene Version" if no tag exists.
4. Scan the staged tree with its own `update_scan.py --nur-verboten` under `python -I` from an empty folder (§3.17, first-install residual risk); move it to `~/Kassensturz-Programm`.
5. `uv sync --locked --no-dev --no-install-project --python 3.12`, then `python -E -s -m kassensturz.cli_setup setup` with the source, tag, commit (and archive sha256).

`kassensturz setup` (`kassensturz/setup_mac.py`, idempotent; run it again whenever something changed):

1. Preflight: macOS, not root, no stray `KASSENSTURZ_DATA`, FileVault exactly "On", data and backup folders not inside iCloud Drive, `~/Library/CloudStorage`, Dropbox, Google Drive or OneDrive.
2. `tailscale status --json`: running, MagicDNS, HTTPS certificate domain; warn if the Mac's name gives away the owner or the purpose; mention other people's or shared nodes.
3. Print the owner's Mac-settings checklist (§4.1, `[ok]` / `[ändern]` / `[?]`).
4. Old copies (§3.17): stop our own agent, offer to stop old servers on 8484, 8585 and 48484, old LaunchAgents, Docker containers; list login items; search the home folder and move finds to the Trash after confirmation.
5. Create `~/Kassensturz-Daten` with `run`, `import`, `logs`, `tmp`, `~/Kassensturz-Sicherungen` and `~/.config/kassensturz` (all 0700) and the canary `~/.kassensturz-canary`.
6. Pin host, owner login, self IPs and the chosen devices (§3.5; default: the owner's iPhones; choosing the Mac shows the browser-extension warning and asks again).
7. `security_migration.run_interactive` (§3.2): old password if a database exists, the switch, the to-do list, the new password twice (policy §3.6, different from the old one, warning about the test copy). If that module is missing, setup stops (fail closed). Then `backup.setup_interactive` (backup key pair, first backup, with the password just typed) and `keychain.setup_interactive` (auto-unlock question, keychain item, §3.10).
8. Write the `kassensturz` wrapper and the `PATH` block in `~/.zprofile` (§3.17).
9. `tmutil addexclusion ~/Kassensturz-Daten` and verify it; with an old database offer `sudo tmutil deletelocalsnapshots /` once (V21) and explain that pre-migration Time Machine backups should be deleted, or all old credentials changed first; report whether the Time Machine destination is encrypted.
10. Sandbox test and decision (§3.22, fallback per build-plan §1.3).
11. `tailscale serve`: socket first (`--bg --https=443 unix:<socket>`), else `http://127.0.0.1:48484` (`kassensturz setup --tcp` forces it); anything else published on the Mac must be reset first, only after the owner's yes; verified with `tailscale serve status --json` exactly as the serve check in §3.5.
12. Tailnet Lock: `tailscale lock status`. If it is off or cannot be read, explain in plain German what it protects, print the steps and the Mac's key, and ask once „Ohne Tailnet Lock weitermachen?" (default no). A yes is stored with its date and reason in `~/.config/kassensturz/setup.json` (`tailnet_lock.owner_accepted_without`) and not asked again; the `tailnet_lock` check is then `warn`. A no keeps the block. Either way setup continues. If Tailnet Lock is on, a stored yes ends. A Mac that is locked out (lock on, Mac not signed) gets the signing steps and stays blocked (§8 „Tailnet Lock, V13“).
13. Write the LaunchAgent (§4.6) with `plistlib`, `launchctl bootstrap gui/$(id -u) …`, wait up to 45 s for `/api/health`. In socket mode probe `https://<host>/api/health` through Tailscale; a 502 or 504 switches to the TCP fallback by itself (V15).
14. Wait (at most about a minute) for the server's first self-check report, then run `kassensturz check`, print the notes and the URL for the iPhone.

Updates and removal: §3.17 and `kassensturz deinstallieren` (agent, our serve handler only, keychain item, the Yahoo fetcher with its agent, app password and spool (§3.24), wrapper, `~/.zprofile` block and canary go; the program goes to the Trash; data and backups only after typing „löschen" for each).

`start.command` becomes a thin helper: if the agent is installed, `launchctl kickstart -k gui/$(id -u)/de.kassensturz.server` and print the URL; otherwise start `install-mac.command`. `uninstall-mac.command` unloads the agent, removes our serve handler, deletes the keychain item and keeps the data unless the owner types "löschen".

### 4.6 LaunchAgent

`~/Library/LaunchAgents/de.kassensturz.server.plist`, generated by `kassensturz/setup_mac.py` (paths absolute, no shell):

| Key | Value |
|---|---|
| `Label` | `de.kassensturz.server` |
| `ProgramArguments` | `[/usr/bin/sandbox-exec, -D, PROGRAM=…, … (the eleven path parameters of §3.22), -f, <program>/macos/kassensturz.sb, <program>/.venv/bin/python, -E, -s, -m, kassensturz, serve]`; only if the owner accepted running without the sandbox: everything before `<program>/.venv/bin/python` is dropped |
| `EnvironmentVariables` | `KASSENSTURZ_MODE=mac`, `KASSENSTURZ_DATA=~/Kassensturz-Daten` (expanded), `KASSENSTURZ_TRANSPORT=socket\|tcp`, `KASSENSTURZ_SOCKET=<socket>` (socket mode) or `KASSENSTURZ_PORT=48484` (tcp mode), `KASSENSTURZ_TAILSCALE=<CLI path>`, `PATH=/usr/bin:/bin:/usr/sbin:/sbin`, `TMPDIR=~/Kassensturz-Daten/tmp` |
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

`kassensturz/selfcheck.py`; every command with an absolute path and a 10-second timeout; output parsed defensively (format changes → `unknown`, never `ok`). Runs at start, every 10 minutes (the `serve` and `devices` checks every 60 s), and on demand. Shown in `kassensturz check` (exit 0 ok, 1 warn, 2 blocking) and at Einstellungen › Sicherheit via `GET /api/security/status`: `{id, status: ok|warn|fail|unknown, title, detail, fix, command, details, effect, neutral}` in German (`neutral`: an optional part that is not set up, shown as „–“ instead of ✓). Every text is for a non-expert (build-plan §1.2, final review): `detail` says what it means and `fix` what to do, both without commands, file or package names; `command` is the one Terminal command to copy, always starting with „kassensturz“ (or null); technical detail (package versions, file names, tool output) goes to `details`, which the app shows only behind „Details“ and the Terminal on its own line. A guard test runs every check in every recorded state and refuses such words in `detail` and `fix`. The same answer carries a read-only list of the pinned devices (`devices: [{name, os, this_mac, last_seen}]`, plus `devices_note` with the reason when the list is empty; outside the Mac installation always empty). There is no endpoint that changes it; devices change only with `kassensturz geraete` (§3.5). Effects: **block** = blocked mode (503 with the id); **red** = fail shown on the start page and a weekly content-free push, not blocking; **warn**.

| id | Check | How | Effect |
|---|---|---|---|
| `mode` | Running mode is `mac` | `Config.mode` | block |
| `sandbox` | Canary outside the profile is unreadable | open `~/.kassensturz-canary` → must fail with EPERM; the Terminal also reads the plist | block; warn when the owner accepted running without it (§3.22) |
| `filevault` | FileVault on | `/usr/bin/fdesetup status` | block |
| `bind` | Socket mode: our socket, directory 0700, no TCP listener of ours. Fallback: the only listener on 48484 is our PID, on loopback | `os.stat`, `/usr/sbin/lsof -nP -a -iTCP:48484 -sTCP:LISTEN` | block |
| `tailscale` | Running, pinned owner, host unchanged | `tailscale status --json` | block |
| `devices` | Pinned StableIDs still hold their IPs; no pinned IP on another node | `tailscale status --json` | block; new unpinned node of the owner → warn |
| `serve` | Exactly one web handler `<host>:443` `/` → our target; nothing else on our host; no TCP handler; nothing else targets us; no Funnel | `tailscale serve status --json`, every 60 s | block (also when unreadable) |
| `peers` | No devices of other users, no shared-in users | `Peer[*].UserID` | warn |
| `tailnet_lock` | Tailnet Lock on | `tailscale lock status` | block; warn when the owner accepted running without it in `kassensturz setup` (§4.5 step 12); a locked-out Mac stays block |
| `node_key` | Mac key expiry more than 14 days away | `Self.KeyExpiry` | warn |
| `local_users` | No other user accounts (UniqueID ≥ 501), guest off, no Docker or VM software running | `dscl . -list /Users UniqueID`, `defaults read /Library/Preferences/com.apple.loginwindow GuestEnabled`, process list | warn |
| `connectors` | Only `enablebanking`; no `secrets` column | DB | block |
| `eb_consent` | Consent valid, more than 14 days left | DB | warn |
| `eb_app` | Production, expected redirect URL, no payment capability | `GET /application` (V17), at most every 6 hours | block; `unknown` does not block |
| `vault` | No `.vaultkey`; auto-unlock status (info) | filesystem, keychain presence | block if the file exists |
| `files` | Permissions | `os.stat` | warn (and repair) |
| `timemachine` | Data dir excluded; TM destination encrypted | `tmutil isexcluded`, V21 | warn |
| `backup` | Last backup younger than 48 h; no retained backup under an old key | `~/Kassensturz-Sicherungen` | warn; on the test copy `ok` with a neutral note („Sicherungen gibt es nur in deiner Mac-Installation.“) |
| `macos` | Firewall on; automatic login off; SIP on; screen lock immediate | as before (V10) | warn / unknown |
| `packages` | Installed versions equal `uv.lock` | `importlib.metadata` vs `tomllib` | warn |
| `push` | Endpoints on the allowlist; unconfirmed devices (info) | DB | warn |
| `mail` | Yahoo receipts fetcher (§3.24): last run, result, sandbox | its `status.json`, `~/.config/kassensturz/yahoo.json` (sandboxed only with an explicit `"sandbox": true`); the Terminal also reads its installed LaunchAgent (`/usr/bin/sandbox-exec -f <program>/macos/kassensturz-mail.sb` with every parameter, unless a dated decline is recorded) and checks that the app password file exists | warn on an error code (`stuck` included), no run for 2 hours, without its sandbox, an outdated agent or a missing app password; not set up: `ok` with a neutral note (`neutral: true`, „–“) |
| `emergency` | Last Notfall-Sperre finished step 1 | settings | red |
| `migration` | Owner to-do list (§4.8) done | settings; only `kassensturz umstieg erledigt` clears it | red |
| `old_copies` | No other Kassensturz folder or LaunchAgent (Terminal only, outside the sandbox) | file search | warn |

Blocked mode: the server keeps running, refuses every data endpoint and the scheduler with 503 `{"blocked": "<id>"}` (gate conditions 1–6 apply first), and answers `/api/auth/state` with the reason; the phone shows a full-screen explanation and the fix.

As built (B4): an `unknown` result blocks like a fail, except for `eb_app`. Reasons are reported in the order `migration`, `remote_lock` (423), the self-check ids, `serve_unverified`, `password_change`. In blocked mode syncs and pushes stop, but the encrypted daily backup still runs (it needs no secret), except while the migration is pending. A block sends a content-free `security_check` push at most once a day per reason; `red` results at most weekly. Outside mac mode nothing blocks and `mode` is `warn`. `kassensturz check` adds the Terminal-only checks (old copies, the LaunchAgent's sandbox, Docker or VM processes) and reads the server's last report from `~/Kassensturz-Daten/run/selfcheck.json` (0600). Right after a start the server may not have reported yet: such a check shows „…" („Wird noch geprüft") and counts as a warning (exit 1), never as ok; the server itself still blocks on its own result. `kassensturz setup` therefore waits up to about 60 s for the first report before its closing `kassensturz check`. Because the Terminal runs outside the sandbox, `kassensturz check` also ends a stored „ohne Tailnet Lock" once Tailnet Lock reports on, and says so in one German line; the server never writes `setup.json`.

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

Die Liste zeigen: `kassensturz umstieg`. Abhaken geht nur am Mac: `kassensturz umstieg erledigt`. Bis dahin ist `kassensturz check` rot, die App zeigt ein Banner und du bekommst einmal pro Woche eine Erinnerung.

### 4.9 Updates (für dich)

`update-mac.command` im Ordner `~/Kassensturz-Programm` öffnen (oder im Terminal `kassensturz update`). Es holt die neueste Version über HTTPS von GitHub, lässt die **installierte** Version die neue prüfen und zeigt dir, was sich ändert. Erst wenn du genau `ja` tippst, installiert es, startet Kassensturz neu und macht die Selbstprüfung. Ältere Versionen und nachträglich veränderte Versionen lehnt es ab, ebenso einen Programmordner, an dem jemand etwas geändert hat. Die bisherige Version bleibt aufbewahrt: Zurück geht es mit `kassensturz update --zurueck`, und startet die neue Version nicht, bietet `update-mac.command` das selbst an.

Wer dein GitHub-Konto übernimmt, könnte ein schädliches Update vorbereiten. Aktiv wird es erst, wenn du am Mac ja tippst, und die Prüfung meldet verbotene Änderungen. Tippe `ja` also nur bei einem Update, das du erwartest.

Nie: fremde Skripte oder .command-Dateien ausführen, eine ZIP-Datei über den Programmordner entpacken, `KASSENSTURZ_AUTO_UPDATE` setzen oder das Docker-Image auf dem Mac nutzen.

*For engineers:* a release is a `vX.Y.Z` tag on `github.com/marcosthn01/kassensturz`, not signed (build-plan §1.1). Never move or delete a published tag: installations that know it refuse the update. A release that needs a newer uv than the installed one fails `uv sync` and is rolled back; the owner then needs the new `install-mac.command`.

---

## 5. Work items

Areas: **backend** = `kassensturz/**/*.py` + `tests/`; **web-shared** = `web/app.js`, `web/lib/*`, `web/sw.js`, `web/styles.css`; **web-page** = `web/pages/*`; **setup** = scripts, sandbox profile, installer; **docs**.

Order: remove-money-connectors → migrate-removed-connections → network-gate → auth-sessions → vault-keychain-rotation → sandbox-profile, then the rest in parallel. Web items depend on the API shapes of their backend counterparts. Nothing goes live with real data before `device-verification` has resolved V13, V15, V16, V17 and V18 (for V13 and V18, the owner's recorded decision in `kassensturz setup` to run without Tailnet Lock or without the sandbox counts as resolved, build-plan §1.3). Status on 2026-12-02: the backend, setup, web and docs items are built and tested on Linux, with recorded macOS outputs and a headless Chromium for the web app (§8); `device-verification` (§6) is open.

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
| `modes-no-self-update` | must | backend | Modes; test-instance refusals; demo port 8585; Render initial password optional, demo password otherwise (build-plan §1.4) | `kassensturz/config.py`, `docker-entrypoint.py`, `Dockerfile`, `docker-compose.yml`, `render.yaml`, `tests/test_hosted.py` | Test-instance with a real account or on darwin's default dir exits 2; compose `127.0.0.1:8585:8484` |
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
| `notifications-ui` | must | web-page | Amount switch (step-up), iOS preview hint, device confirmation | `kassensturz/web/pages/mitteilungen.js` | Default off |
| `applepay-ui` | must | web-page | Link once after „Link erstellen" / „Link erneuern" | `kassensturz/web/pages/verbindungen.js` | Reload never shows a link |
| `third-party-text-ui` | must | web-page | „Verwendungszweck (Text des Absenders)" and „Betreff (Text des Absenders)" labels, Hinweis `subject` as data („Betrifft: …"), masked IBANs | `kassensturz/web/lib/shared.js` (booking sheet: purpose and receipts), `kassensturz/web/pages/vertraege.js` (contract price card), `kassensturz/web/pages/hinweise.js`, `kassensturz/web/pages/start.js` | Labels present; subject never in a title (`tests/test_web_shell.py`) |
| `installer` | must | setup | §4.5 end to end | `install-mac.command`, `kassensturz/setup_mac.py`, `kassensturz/__main__.py`, `tests/test_setup_mac.py` | Mocked tests; on the real Mac `kassensturz check` green |
| `sandbox-profile` | must | setup | `kassensturz.sb`, plist start, canary | `macos/kassensturz.sb`, `kassensturz/setup_mac.py`, `kassensturz/selfcheck.py`, `tests/test_setup_mac.py` | V18 on the Mac; canary unreadable inside |
| `start-command` | must | setup | No WLAN mode | `start.command`, `start.bat` | No `0.0.0.0`, `.netzwerk`, `.dkb-web` |
| `update-uninstall` | must | setup | Newer tags over HTTPS (no signing, build-plan §1.1), installed-copy scan, `ja`, rollback copy, uninstall | `update-mac.command`, `uninstall-mac.command`, `kassensturz/update_scan.py`, `tests/test_update_scan.py` | Refuses older, moved and dirty; a new tree with `import fints` is refused before any code from it runs; `update --zurueck` restores the kept version |
| `yahoo-fetcher` | must | backend, setup, docs | Separate read-only Yahoo receipts fetcher (build-plan §4) | `kassensturz_mail/`, `macos/kassensturz-mail.sb`, `macos/de.kassensturz.mail.plist`, `kassensturz/cli_yahoo.py`, `kassensturz/mail_import.py`, `kassensturz/setup_mac.py`, `kassensturz/update_scan.py`, `kassensturz/sync.py`, `kassensturz/api/app.py`, `kassensturz/selfcheck.py`, `tests/test_mail_guard.py` | §3.24 guard rails pass (no write command, no `smtplib`, `imaplib` only in `kassensturz_mail/`, the server never imports it); fake-IMAP tests: EXAMINE only, BODY.PEEK only, allowlist and SINCE in every search, caps, 0600 spool files, fixed status codes (built 2026-12-01; V23, V24 open) |
| `readme-security` | must | docs | README for Weg 1 plus the owner's step-by-step guide; Render/Docker demo-only, never the real password there | `README.md`, `docs/mac-einrichtung.md` | No instruction stores a bank PIN, a mail password, a LAN bind or a real password on Render (done 2026-12-01, updated for the redesign 2026-12-02) |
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
| V13 | Tailnet Lock works on the free plan with the Mac (and, if possible, the iPhone) as trusted keys | §4.2, `tailnet_lock` block | Decided like the sandbox fallback: the owner answers „Ohne Tailnet Lock weitermachen?" once in `kassensturz setup`; with his yes `tailnet_lock` is warn and the T7/T13 residuals apply as without Tailnet Lock (§4.5 step 12) |
| V14 | `tmutil addexclusion` without admin | §3.9 | Ask for the admin password once |
| V15 | `tailscale serve` (Standalone, its tailscaled/system extension) can proxy HTTPS to a Unix socket in a 0700 folder in the owner's home | §3.5 transport | TCP fallback on 48484 with the PID check; T19 residual stays |
| V16 | The EB Control Panel accepts an uploaded certificate for a locally generated key | §3.3 | `.pem` download on the Mac into `~/Kassensturz-Daten/import/` only |
| V17 | The restricted personal EB application cannot initiate payments (or PIS can be switched off), and the DKB app's AIS consent screen shows no amount or payee; record its exact wording | §3.4, rule 1 | `eb_app` warn; residual risk T14 as written; rule 1 wording adjusted to the real screen |
| V18 | `sandbox-exec` with the profile runs Python, uvicorn on the socket, the named CLIs (incl. Tailscale IPC and securityd), and denies the canary, `~/.ssh` and browser profiles | §3.22 | Decided by build-plan §1.3: `kassensturz setup` explains it and asks the owner once; with his yes Kassensturz runs without the sandbox, T24 applies as a residual risk with the owner rule "no logged-in broker or PayPal web sessions on this Mac", and the self-check shows it in yellow. A dedicated macOS user for the server stays a possible later design. |
| V19 | A Safari "Zum Dock hinzufügen" web app runs without extensions and with its own cookies | Mac access, if enabled | Keep the Mac off the device list |
| V20 | Where the TR app lets the owner sign out other devices and web sessions | §4.8 to-do | Tell the owner to ask TR support |
| V21 | `tmutil deletelocalsnapshots /` works; the TM destination's encryption is detectable (`tmutil destinationinfo`, `diskutil`) | §4.5, `timemachine` | Manual instruction; check shows `unknown` |
| V22 | iCloud Keychain offers the saved password on other hosts of the same `*.tailX.ts.net` | T7, passkey priority | If not, passkeys can stay SHOULD at lower priority |
| V23 | `sandbox-exec` with `macos/kassensturz-mail.sb` runs the fetcher: Python, TLS to `imap.mail.yahoo.com:993`, DNS, and reading `~/Library/Application Support/Kassensturz-Abholer/app-passwort`; the database, `~/.ssh` and the canary are denied, and **`security find-generic-password -s "Kassensturz Tresor" -w` fails inside the fetcher profile** (no exec of `/usr/bin/security`, no keychain files, no securityd). Inside the **server** profile, **reading the secret file fails** (`cat ~/Library/Application\ Support/Kassensturz-Abholer/app-passwort` → „Operation not permitted") | §3.24 sandbox | If Python's TLS needs a denied service (e.g. trustd), allow exactly that service, never the keychain; otherwise the owner's stored „ohne Sandbox" decision |
| V24 | Yahoo's IMAP accepts LOGIN with an app password; `EXAMINE` answers `[READ-ONLY]`; `UID SEARCH … FROM "<domain>"` matches the sender address; every delivered mail carries Yahoo's own `Authentication-Results` (authserv-id `….yahoo.com`) on top with DKIM and DMARC results | §3.24 read-only and spoofing checks | Adjust the checks. Without that header every mail is skipped as unverified (the status says so); without `[READ-ONLY]` nothing is read (`not_read_only`) |

**Status 2026-12-02:** every row is still open; nothing has run on a real Mac or iPhone. What the code already prepares:
- V1: decided without waiting for the result (§3.5 condition 6, §8 „Network gate, V1“). The pin `tailnet.self_identity_optional` is gone and ignored.
- V13: decided by the owner's stored answer in `kassensturz setup` (§4.5 step 12, §8 „Tailnet Lock, V13“); `kassensturz check` ends a stored „ohne Tailnet Lock" once Tailnet Lock is on. The pin `tailnet.tailnet_lock_optional` is ignored. The removal is tested only against recorded `tailscale lock status` output.
- V2, V10, V21: every macOS and Tailscale output goes through `kassensturz/macos.py`; unknown or garbled output becomes `unknown` with a German explanation, never `ok`. All parsers are tested only with recorded outputs.
- V3, V15: setup tries the socket first and switches to `127.0.0.1:48484` by itself when Tailscale answers 502 or 504 through the socket; a socket path longer than macOS's 104 bytes is refused with the advice `kassensturz setup --tcp`.
- V6: one constant (`MAC_SAMESITE` in `kassensturz/api/app.py`) switches the cookie to `Lax`.
- V9: `kassensturz/keychain.py` writes with `security -i` (key on stdin) and reads with `find-generic-password -w`; tested with recorded outputs only.
- V16: the `import/` fallback in `kassensturz bank` is built (§3.3).
- V17: `eb_app` expects `environment`, `redirect_urls` and `services` in `GET /application`; a missing `services` gives `unknown`, which does not block.
- V18: the fallback of build-plan §1.3 is built (§3.22).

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
| R7 | Malicious update: no trust anchor, tests from the new tree, build backend runs | Git checkout, newer tags only, moved tags refused, installed-copy scan before any new code, the owner's typed `ja`, `--no-install-project`, hashed uv tarball (§3.17). Release signing was dropped by build-plan §1.1; the trust anchor is the owner's GitHub account plus his `ja` (residual risk in §1.3). |
| R8 | Code inside Kassensturz reading the owner's browser sessions and SSH keys | Process sandbox (§3.22) |
| R9 | Tailscale control plane MITM without Tailnet Lock | Tailnet Lock blocking when off, unless the owner opts out once in `kassensturz setup` (stored, yellow, residual T13); CT watch as owner option (§4.2) |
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
| R22 | Password reuse with the public Render copy | Public demo password by default; `KASSENSTURZ_INITIAL_PASSWORD` stays optional on Render (build-plan §1.4) with the README telling the owner to leave it empty or use a throw-away password; setup warning; the test copy refuses real data (§3.20) |
| R23 | Test-instance flag reopening a LAN bind on real data | Test-instance refuses real data and the Mac's data dir (§3.20) |
| R24 | Redaction filter on the root logger misses child loggers, uvicorn, stderr | Filter on every handler; uvicorn and excepthooks routed (§3.14) |
| R25 | Stale screen and polling defeat the idle lock | Client-side input timer; `seen` only on user activity (§3.7) |
| R26 | Browser extensions on the Mac read the UI | Mac access off by default (§3.5) |
| R27 | Persistence through a newly added push device | Step-up and notice for new devices (§3.11) |

Not adopted, with reason: a Chrome extension policy profile (Mac access is off by default instead); a per-TCP-peer throttle bucket (device pinning makes the client address meaningful); CT monitoring inside Kassensturz (it would be a new outbound host; the owner can use an external watcher).

---

## 8. As built: where the implementation differs from this plan (2026-12-02)

The lanes of `docs/build-plan.md` §2 built §5 on Linux; every macOS and Tailscale call is tested against recorded outputs only (§6). Where they had to deviate, or where the build plan overrode this document, the sections above are amended in place; this table lists every difference in one place. `docs/api-contract.md` documents the resulting API.

| Area | As built | Consequence |
|---|---|---|
| Lead decisions | No release signing (§3.17), sandbox fallback with the owner's stored yes (§3.22) and the same pattern for Tailnet Lock (row „Tailnet Lock, V13“), test copies keep `KASSENSTURZ_INITIAL_PASSWORD` or show the demo password `kassensturz-demo` (§3.6, §3.20) | Residual risks in §1.3 |
| Yahoo app password (final review, lead decision 2) | Not in the login keychain any more: one 0600 file in the fetcher's own 0700 folder `~/Library/Application Support/Kassensturz-Abholer`, written atomically without following links by `kassensturz yahoo einrichten`, read only by the fetcher (`O_NOFOLLOW`, owner and mode checked). The server's profile denies that folder by name (no new parameter); the fetcher's profile has no `KEYCHAINS`, no `/usr/bin/security` and no keychain service, and denies the server's `DATA` except the spool (§3.24, V23). An older keychain item is deleted, never read; the owner enters the app password once more. | Neither process holds both the vault key and the app password |
| Test copy (final review, lead decision 3) | Notfall-Sperre and „Überall abmelden" refused with 403, the session list only the caller's own (§3.20) | One visitor cannot lock out or log out the others |
| Fetcher robustness and guard rails (final review) | One hostile mail is skipped (nesting cap, contained parsing, linear HTML cleanup, capped amount search, `stuck` after the time limit twice on one mail); PayPal only the payer's confirmations, member messages skipped; the static guard rails also check joined literals, escapes, FETCH items that mark mail as read and raw socket attributes, shared by the update scan and the tests (§3.24, §1.1 reworded to what a static scan can promise) | — |
| IBANs in free text (final review, §3.23) | Masked inside the purpose (`sender_text`), the counterparty, the merchant, the note, the owner's merchant name, receipt subjects, contract bookings, Hinweis subjects and CSV import warnings | No full IBAN in any API response |
| Database | Migration 4 adds `connections.vault_blob` (encrypted `{secrets, state}`) and `connections.consent_until` (plain text, so the expiry Hinweis works with a locked vault) and drops both `secrets` and `state`. The redesign's columns (design-spec §7.1 "migration 4") are migration 5. A database that still holds old credentials stays at version 3 until `kassensturz setup`. `PRAGMA secure_delete=ON` on every connection. | Old code cannot write either column |
| Jobs | No prompt, no `waiting`, no answer endpoint. `job.error` is always a fixed German sentence; tracebacks go only to the redacted log. `error_kind` is looked up from that fixed text (`ERROR_KINDS` in `kassensturz/api/app.py`). An Enable Banking 401 during a sync means the consent ended (`consent`), not `credentials`. | New fixed error texts must be added to `ERROR_KINDS` |
| Enable Banking | `kassensturz bank` resumes an unfinished setup at the application id; `--neuer-schluessel` first tries to end the old consents (§3.3). Revoke is its own endpoint; a renewal ends the previous session; a running sync merges only its own state keys, so it cannot undo a revoke or a new consent made meanwhile. | — |
| API edges | Unknown `/api` paths and methods answer a JSON 404. Body caps are also 4 KB on `/api/emergency*`; over a cap the answer is 413. `POST /api/password` is 403 in every mode; `POST /api/auth/setup` is 403 in mac mode and on a test copy. Server errors answer a fixed German 500 text. | — |
| Auth | `/api/auth/state` also carries `demo_password` (§3.6). A new login ends the browser's previous session and counts as step-up for 120 s. Refused (throttled) logins count towards the `failed_logins` push. `POST /api/auth/lock` locks the caller's own session at once (§3.7): a `locked` flag on the session record, read fail-closed, cleared only by the password; it also cancels an earlier step-up; the client fires it when its own idle timer wipes the screen. The idle lock is configurable (1–15 minutes, longer needs step-up). | Client wipe and server lock happen together instead of waiting for the server's timer |
| Push | Every device is bound to the session that added it and disappears with it, so after the 30-day full login the owner switches Mitteilungen on again. The VAPID key moves into the vault on the first unlock; nothing is pushed while the vault is locked. The start-failure push needs the keychain key and goes out at most hourly. | One extra tap every 30 days |
| Notfall-Sperre | The lock takes effect before the bank step (§3.18). | No window in which a session survives the lock |
| Network gate | A bare local connection gets only `GET /api/health`. `X-Forwarded-For` must hold exactly one address of a pinned device; underscore variants of forwarding or Tailscale headers are refused; the pins are read per request, so `kassensturz geraete entfernen` acts at once. A socket path of 104 bytes or more is refused with the advice `kassensturz setup --tcp`; a socket that answers means a second server and is refused; a stale one is replaced. | — |
| Network gate, V1 (condition 6) | Decided without waiting for V1, and without a switch: a request whose `X-Forwarded-For` is one of the Mac's own `self_ips` may lack `Tailscale-User-Login` **only when the owner pinned the Mac** (`netgate.own_mac_address`); an identity header that is present must still be the owner's, and every other device still needs it. Reason: `tailscale serve` derives the identity from the source address, and the Mac's own address can only come from software on this Mac, for which Tailscale could name nobody but the Mac's owner, so the header adds nothing there (local software is covered by T19 and the password either way). Condition 4 (pinned devices only) is unchanged; the optional pin `tailnet.self_identity_optional` is gone and ignored. | The Mac's own browser works once the owner pins the Mac, whatever V1 shows; the Mac stays unpinned by default (R26) |
| Tailnet Lock, V13 | Like the sandbox fallback (build-plan §1.3): if `tailscale lock status` says off, or cannot be read, `kassensturz setup` explains what Tailnet Lock protects in plain German, shows the steps and asks once „Ohne Tailnet Lock weitermachen?" (default no). A yes is stored with its date and reason in `~/.config/kassensturz/setup.json` (`tailnet_lock.owner_accepted_without`; the sandboxed server can read but not change it) and not asked again; the `tailnet_lock` check is then `warn` (yellow) instead of blocking. A no keeps the block, and the `fix` names `kassensturz setup` as the way out. Once Tailnet Lock is on, the next `kassensturz setup` or `kassensturz check` (Terminal, outside the sandbox) ends a stored yes and says so in one German line, so switching it off later blocks again; if `setup.json` cannot be written, `check` says so and names `kassensturz setup`. The server never writes `setup.json`. A Mac that is locked out (lock on, Mac not signed) stays `fail` with the signing steps. The optional pin `tailnet.tailnet_lock_optional` in the database is ignored. The owner docs call Tailnet Lock „dringend empfohlen", not „Pflicht". | §2 T7/T13, §3.19, §4.2 step 5, §4.5 step 12 and §4.7 are amended to match; while the owner's yes holds, residual risk T13 applies in full (§1.3) |
| Setup end | After starting the agent, `kassensturz setup` waits (at most about a minute) for the server's first self-check report before it runs `kassensturz check`. A check the server has not reported yet shows „…" („Wird noch geprüft") in the Terminal and counts as a warning (exit 1), not as a failure, so the installer ends with „Fertig". The server itself still blocks on its own result. | — |
| Backups | Run in blocked mode too (not during the migration); exclude more settings than §3.13 listed; a restore first backs up the current state and keeps the current password, pins and lock state (§3.13). | A blocked Mac still has a fresh backup |
| Apple Pay | `GET /api/wallet` holds no link and changes nothing; the link is shown once in the answer of `POST /api/wallet/token` (step-up). An old plain token is hashed at start, so an existing Shortcut keeps working until „Link erneuern". Only `<data>/applepay.txt` is read as a file, never through a link. | — |
| Data minimisation | Linked receipts in the booking detail carry only `sender_domain` (the domain of the sender's address; never the address, whose local part can hold a customer number or a name, and not the free display name) and `subject_text` (the subject as third-party text: one line, at most 120 characters, invisible and direction-changing characters removed, shown only under „Betreff (Text des Absenders)"); the same holds for the contract's `price_notice.subject_text`, shown only on the contract price card under the same label. The Hinweis „Preisänderung angekündigt" names the matched contract, else the sender's display name or its domain, never the address. `data_dir` is sent home-relative; `wallet_file` is gone. `GET /api/rules` masks IBANs too: an IBAN rule shows as `DE…5678`, an IBAN typed into a text rule is masked inside the text, and rules are deleted by id (§3.23). | — |
| Automatic fetching | One global switch `settings.auto_sync` (default on) stops every unattended fetch, in addition to each connection's own switch; a connection's `auto_hours` is the rhythm in use, or null when the global switch is off. `sync_hours` accepts only 6, 12 or 24 (or null = 6); an older stored value reads as 6 (§3.4). Each connection reports `consent_max_days`, the bank's maximum from Enable Banking's bank list recorded at the last consent start, capped at 180, null when unknown (§3.4). | Never more than four unattended fetches a day. Bankverbindungen › „Abrufen" offers „Aus" and 6, 12 or 24 hours, and the consent sheet names the bank's maximum (180 when unknown) |
| Web shell | Built as planned (F2, then I1): the job prompt renderer is deleted (no strict xfail any more); the client idle timer counts only real (trusted) input, and the wipe runs before the privacy cover goes; the activity header goes out only after real input and never on polling paths; the idle wipe first fires `POST /api/auth/lock` (§3.7); reading or scrolling sends `GET /api/onboarding` with the activity header at most once a minute (§3.7); `sw.js` shows only its fixed texts per kind and opens only same-origin `/#/…` targets; foreign service workers are unregistered and stale push subscriptions removed on every start; logout, logout everywhere, ending the own session and the Notfall-Sperre wipe DOM, memory, Cache Storage, local and session storage, the push subscription and the service worker; a neutral cover on `visibilitychange` and `pagehide`. Each page's cleanup runs exactly once, after its view has left the screen (`tests/web/browser_shared.cjs`). If the Mac cannot be reached, the screen says „Mac nicht erreichbar" with the last contact time from memory. | V7, V8 and V11 still need the iPhone (§6) |
| Install, update, wrapper | As in §3.17 and §4.5: verified archive without git, rollback copy, `-I -c` wrapper. | — |
| Sandbox profile | `/bin/ps`, outbound localhost, `~/Library/Keychains` read and write, `TMPDIR` in the data folder (§3.22). | Slightly wider than §3.22's list |
| Logging | `kassensturz serve` installs the redacting handlers itself (`logs/kassensturz.log` and stderr). Every other Terminal command, and the installer's `python -m kassensturz.cli_setup`, goes through the same redacting handlers from the real program entry (`entry()`; `main()` changes no global state, so tests can call it): the plain redacted message in the owner's Terminal and `logs/terminal.log` (rotating, 0600; only when the data folder already exists as the owner's own folder, never through a link), with `sys.excepthook`, `threading.excepthook` and warnings routed through it. The `kassensturz` wrapper calls `entry` (falling back to `main` for a kept older version). | — |
| Self-check | §4.7 amended (unknown blocks except `eb_app`, backup during blocks, Terminal-only checks, report file, the „…" pending state in the Terminal). Check items also carry `effect` and `neutral` (an optional part not set up, e.g. the Yahoo receipts: status ok, shown as „–", also in the report file). `GET /api/security/status` adds a read-only `devices` list of the pinned devices (`name`, `os`, `this_mac`, `last_seen` from a live session of that device) and `devices_note`; outside the Mac it is empty with a German reason. Nothing in the API changes the list. | The Sicherheit page lists the pinned devices read-only (or the server's note) and shows „–" for neutral checks; there is no way to add a device over the network |
| Modes | On macOS the default mode is `mac`; development there needs `KASSENSTURZ_MODE=dev`. On macOS dev mode refuses the real data folder like a test copy does (`config.dev_refusal`): every command, `serve` included, exits 2 with a German explanation when `KASSENSTURZ_DATA` is `~/Kassensturz-Daten`, a link to it, or a folder whose database file links into it. | A developer on the Mac sets his own `KASSENSTURZ_DATA` |
| Yahoo receipts (build-plan §4) | Built as §3.24: `kassensturz_mail/` (own process, sandbox profile and LaunchAgent), `kassensturz yahoo einrichten`, `… entfernen`, `… status` and `… jetzt` (`kassensturz/cli_yahoo.py`), the spool import in the scheduler and `GET /api/mail/status` (`kassensturz/mail_import.py`), the self-check row `mail`, removal in `kassensturz deinstallieren` and `uninstall-mac.command`, the mail rules in `kassensturz/update_scan.py`, guard rails in `tests/test_mail_guard.py`. Beyond build-plan §4: the fetcher requires Yahoo's DKIM/DMARC result for the sender's domain (spoofed receipts, V24); the login test runs before anything is stored; the sandbox fallback question mirrors §3.22; the parsing reuses the server's pure helpers (`engine/receipts.py`, `engine/text.py`) instead of a copy, and a test proves the fetcher loads nothing else from Kassensturz; the order number is stored in `emails.snippet` and the same order is kept once. | The web lane shows the status sheet (§3.21); V23 and V24 open |
| Terminal | Every parser is German (headings, `-h`/`--hilfe`, errors), including `python -m kassensturz.cli_setup` and the stand-alone `update_scan.py` (which keeps its own copy, as it imports nothing from the package). `kassensturz bank` opens the vault only through `Security.unlock`; `Security.reset()` is tested on a migrated database. | — |

**Not built yet, or open before real data:**
- Passkeys (SHOULD, §3.6).
- Release items for the lead: `.gitignore` re-includes `kassensturz/data/` (`!kassensturz/data/` after the `data/` rule), so `common-passwords.txt` is committed; without it every new password would be refused (fail closed), so check it once with `git check-ignore` before the first tag. There must be at least one `vX.Y.Z` tag before the owner runs the installer, and each tag should raise `kassensturz.__version__` and the version in `pyproject.toml` (`GET /api/settings` reports it). If the repository is private, git asks the owner for a GitHub token (`docs/mac-einrichtung.md` explains it) and the archive install cannot work.
- Every row of §6.
