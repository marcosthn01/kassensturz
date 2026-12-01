# Kassensturz – dein privates Haushaltsbuch

Kassensturz holt sich die Umsätze deiner Konten, sortiert sie in Kategorien, findet Verträge und Abos
und sagt dir jeden Tag: **Wie viel Geld ist noch frei bis zum nächsten Gehalt? Reicht das? Und wie lange
reicht dein Geld, wenn du so weitermachst?**

Es läuft auf deinem eigenen Rechner. Deine Bankdaten liegen nur dort, verschlüsselt mit deinem Passwort.
Bedienen kannst du es im Browser am Rechner oder als App auf dem Handy-Home-Bildschirm.

## Was es kann

- **Alle Konten an einem Ort:** DKB-Girokonto, **DKB-Gemeinschaftskonto (Partnerkonto)**, DKB-Visa, Tagesgeld,
  Trade Republic (Verrechnungskonto und Depot), Bargeld und beliebige andere Banken per CSV.
- **Frei verfügbar:** Kontostand minus alle noch fälligen Verträge und Sparraten plus erwartete Einnahmen bis
  zum nächsten Gehalt, als Betrag pro Tag. Dazu die Kontostand-Prognose als Kurve: Wann wird es knapp, was bleibt
  am Monatsende übrig, wie lange reicht das Geld beim jetzigen Tempo?
- **Verträge & Abos automatisch erkannt:** Miete, Strom, Handy, Streaming, Versicherungen, Sparpläne, auch
  Gehalt und regelmäßige Einnahmen. Mit Rhythmus, nächstem Termin, Jahreskosten und Preisverlauf, Warnung bei
  Preiserhöhungen und ausgebliebenen Zahlungen. Kündigungsfristen eintragen und ein **Kündigungsschreiben** erzeugen.
- **Kategorien:** über 50 Kategorien und ein Händler-Wörterbuch für deutsche Läden und Dienste (REWE, dm, Lieferando,
  DB, PayPal-Händler …). Korrigierst du eine Buchung, lernt Kassensturz das für alle Buchungen dieses Händlers.
- **Analyse:** Einnahmen, Ausgaben, Gespartes und Sparquote pro Monat, 12-Monats-Verlauf, Kategorien und Händler im
  Vergleich zum Durchschnitt, Fixkosten gegen variable Ausgaben, Auswertung nur fürs Gemeinschaftskonto oder nur privat.
- **Budgets** pro Kategorie, auf Wunsch mit Übertrag in den nächsten Monat, und eine Hochrechnung, wo du am Ende landest.
- **Hinweise:** Gehalt ist da, Preiserhöhung, doppelte Abbuchung, ungewöhnlich hohe Ausgabe, Erstattung erhalten,
  Budget fast aufgebraucht, Konto im Minus, Kündigungsfrist läuft ab, Preisänderung per Mail angekündigt.
- **Mitteilungen aufs Handy:** wichtige Hinweise als Push-Mitteilung, freitags dazu, was fürs Wochenende noch frei ist.
- **Vermögen:** Nettovermögen und Verlauf, Depotpositionen mit Gewinn/Verlust, Notgroschen-Check.
- **Apple Pay sofort sichtbar:** Ein iOS-Kurzbefehl meldet jede Apple-Pay-Zahlung, sie zählt sofort als „vorgemerkt“
  und wird später automatisch mit der Bankbuchung zusammengeführt.
- **E-Mail-Belege:** Rechnungen, Bestellungen und PayPal-Zahlungen aus deinem Postfach hängen an der passenden Buchung.
  Bei PayPal-Abbuchungen steht dann der echte Händler statt nur „PayPal“.
- **Export** aller Buchungen als CSV für Excel und eine komplette Sicherung.

## Schnellstart

1. **Herunterladen:** <https://github.com/marcosthn01/kassensturz/archive/refs/heads/main.zip>
   (eingeloggt bei GitHub), entpacken.
2. **Starten:**
   - **Mac:** Programm „Terminal“ öffnen, `bash ` tippen (mit Leerzeichen), die Datei `start.command`
     ins Terminal-Fenster ziehen, Enter. (Ein Doppelklick wird von macOS bei Dateien aus dem Internet blockiert.)
     Wer Git nutzt: `git clone https://github.com/marcosthn01/kassensturz.git`, später `git pull` für Updates.
   - **Windows:** Doppelklick auf `start.bat`.

   Beim ersten Mal richtet sich alles selbst ein (Python und Pakete über [uv](https://docs.astral.sh/uv/)), das dauert
   etwa eine Minute. Danach öffnet sich der Browser.
3. **Passwort festlegen.** Damit werden auch deine Bank-Zugangsdaten verschlüsselt. Gut merken.
4. Erst mal umschauen? **„Beispieldaten ansehen“** zeigt einen ausgedachten Haushalt mit Gemeinschaftskonto und Trade
   Republic. Mit „Beispieldaten entfernen“ ist alles wieder weg.

Deine Daten liegen in `~/Kassensturz-Daten` (Windows: `C:\Users\<Name>\Kassensturz-Daten`). Eine neue Version einfach
wieder herunterladen und starten, die Daten bleiben erhalten.

## Konten verbinden

Alles unter **Mehr → Verbindungen → + Verbindung**.

### DKB (empfohlen: offizielle PSD2-Schnittstelle)

Über den Dienst [Enable Banking](https://enablebanking.com), für Privatleute und eigene Konten kostenlos.
Einmal in der DKB-App freigeben, dann holt Kassensturz Kontostand und Umsätze **180 Tage lang automatisch**
(etwa alle 6 Stunden).

1. Auf enablebanking.com ein kostenloses Konto anlegen.
2. Im Kontrollzentrum unter *Applications* eine neue Application anlegen: Environment **Production**, Schlüssel
   „Generate in the browser“, als Redirect-URL genau `http://localhost:8484/api/eb/callback` eintragen.
   Die heruntergeladene `.pem`-Datei aufheben.
3. In Kassensturz „DKB über PSD2“ wählen, Application-ID und den Inhalt der `.pem`-Datei einfügen, speichern.
4. „Bei der Bank freigeben“ → DKB-Login → in der DKB-App bestätigen. Fertig.

**Gemeinschaftskonto:** Euer Partnerkonto erscheint automatisch, wenn es in deinem DKB-Zugang sichtbar ist. Jede
Abbuchung davon zählt voll zu deinen Ausgaben, also Miete, Strom und gemeinsame Einkäufe. Überweisungen von deinem
Girokonto aufs Gemeinschaftskonto sind Umbuchungen und zählen nicht doppelt. Einzahlungen deiner Partnerin werden als
„Beitrag Partner/in“ (Einnahme) gezählt. Trag ihren Namen unter **Mehr → Einstellungen** ein, dann klappt die
Erkennung auch bei abweichender Schreibweise. Unter **Analyse** kannst du „Gemeinsam“ und „Privat“ getrennt ansehen.

Die DKB-Visa-Kreditkarte liefert die PSD2-Schnittstelle derzeit nicht. Die Karte bekommst du über CSV oder den DKB-Web-Login.
Die Visa-Debitkarte bucht direkt aufs Girokonto, da fehlt nichts.

### DKB – weitere Wege

- **CSV-Import (immer möglich):** Im DKB-Banking beim Konto bzw. der Karte → Umsätze → Zeitraum wählen → als CSV
  herunterladen. In Kassensturz unter **Mehr → Import & Export** hochladen. Konto, Kontostand und doppelte Buchungen
  erkennt Kassensturz selbst. Neue und alte DKB-Formate (vor 2023) werden verstanden.
- **FinTS/HBCI:** braucht eine kostenlose Produkt-ID, die du bei der Deutschen Kreditwirtschaft beantragst
  ([fints.org → Produktregistrierung](https://www.fints.org/de/hersteller/produktregistrierung), ca. 2–3 Wochen).
  Die DKB verlangt bei jedem Abruf eine Freigabe in der App.
- **DKB-Web-Login (liest auch die Kreditkarte):** nutzt die Bibliothek [dkb-robo](https://github.com/grindsa/dkb-robo).
  Bei jedem Abruf öffnet sich kurz Chrome für die DKB-Sicherheitsabfrage, dann gibst du in der App frei.
  Einschalten: im Datenordner eine leere Datei `.dkb-web` anlegen (Mac: `touch ~/Kassensturz-Daten/.dkb-web`) und neu
  starten. Google Chrome muss installiert sein.

### Trade Republic

Handynummer und PIN eintragen. Beim Abruf schickt Trade Republic eine Bestätigung in die App, die du einmal
antippst. Kassensturz liest Kartenzahlungen, Überweisungen, Zinsen, Sparpläne, Käufe und Verkäufe sowie das Depot mit
aktuellen Kursen. Die Anmeldung hält eine Weile, danach fragt Kassensturz erneut.
Trade Republic hat dafür keine offizielle Schnittstelle. Kassensturz nutzt die der Web-App, wie das Open-Source-Projekt
[pytr](https://github.com/pytr-org/pytr). Ändert Trade Republic etwas, kann der Abruf ausfallen. Dann geht der
**Transaktionsexport (CSV)** aus der App (Profil → Kontoauszüge) immer über den Import.

### E-Mail-Belege

Für Yahoo, Gmail, GMX, WEB.DE, iCloud, Outlook und andere per IMAP. Nötig ist ein **App-Passwort**:

- Yahoo: login.yahoo.com → Kontosicherheit → „App-Passwort erstellen“
- Gmail: myaccount.google.com/apppasswords (2-Faktor-Anmeldung muss an sein)

Kassensturz liest nur Mails, die nach Beleg aussehen (Bestellung, Rechnung, Zahlung, Preisänderung), und speichert
davon Absender, Betreff, Datum, Beträge und einen kurzen Auszug. Die Mails bleiben ungelesen und unverändert.

### Apple Pay

Unter **Mehr → Apple Pay** steht dein persönlicher Link und eine Schritt-für-Schritt-Anleitung für die Kurzbefehle-App:
Automation „Wallet/Transaktion“ → „Sofort ausführen“ → „Inhalte von URL abrufen“ (POST, JSON mit Betrag, Händler, Karte).
Jede kontaktlose Apple-Pay-Zahlung erscheint dann sofort als vorgemerkte Buchung.
Das Handy muss den Rechner dafür erreichen: im selben WLAN (Starter-Frage mit „j“ beantworten) oder unterwegs per
[Tailscale](https://tailscale.com) (kostenlos). Ohne Verbindung gibt es eine Offline-Variante über eine Textdatei in iCloud Drive.
Ein direkter Zugriff auf Wallet-Daten (FinanceKit) ist für deutsche Bankkarten von Apple nicht freigegeben. Der Kurzbefehl
ist deshalb der Weg.

## Auf dem Handy

Starte Kassensturz mit „im WLAN erreichbar“. Der Starter zeigt die Adresse an, etwa `http://192.168.178.20:8484`.
Öffne sie in Safari → Teilen → „Zum Home-Bildschirm“. Dann sieht Kassensturz aus wie eine App.
Im WLAN ist die Verbindung unverschlüsselt. Nutze das nur im eigenen Heimnetz.

**Besser und auch unterwegs: [Tailscale](https://tailscale.com)** (kostenlos). Installiere es auf Rechner und Handy und
melde dich auf beiden mit demselben Konto an. Starte Kassensturz normal (ohne WLAN-Freigabe) und gib dann einmal im
Terminal ein:

```bash
tailscale serve --bg 8484
```

Kassensturz ist danach verschlüsselt unter `https://<rechnername>.<dein-tailnet>.ts.net` erreichbar, aber nur für
deine eigenen Geräte. Diese Adresse nimmst du auch für den Apple-Pay-Kurzbefehl.
Der Rechner muss dafür laufen. Wer das dauerhaft will, startet Kassensturz auf einem NAS oder Raspberry Pi (siehe Docker).

**Mitteilungen:** Auf der Startseite unter Hinweise → „Mitteilungen“ einschalten. Auf dem iPhone geht das nur, wenn
Kassensturz über https läuft (Tailscale, siehe oben) und vom Home-Bildschirm geöffnet wird. Am Rechner klappt es in Chrome,
Edge und Firefox direkt.

## Wie rechnet Kassensturz?

- **Frei verfügbar** = Stand der Alltagskonten (Giro, Gemeinschaftskonto, Kreditkarte, Trade-Republic-Konto)
  − vorgemerkte Zahlungen + erwartete Einnahmen − noch fällige Verträge und Sparraten bis zum nächsten Gehalt − Puffer.
  Welche Konten mitzählen, stellst du unter Mehr → Konten ein. Statt „bis zum nächsten Gehalt“ geht auch „bis Monatsende“
  oder „ab einem festen Tag“.
- **Reicht das?** Zusätzlich rechnet Kassensturz mit deinem üblichen Tempo außerhalb der Verträge (Durchschnitt der
  letzten 90 Tage). Daraus entstehen der voraussichtliche Rest am Periodenende, die Prognose-Kurve und das Datum, an dem
  das Geld ausgehen würde.
- **Verträge** sind Zahlungen an denselben Empfänger in einem festen Rhythmus (wöchentlich bis jährlich) mit
  ähnlichem Betrag. Einkäufe im Supermarkt zählen nie als Vertrag. Was fälschlich erkannt wurde, markierst du mit
  „Kein Vertrag“.
- **Umbuchungen** zwischen eigenen Konten (über die IBAN erkannt) zählen weder als Einnahme noch als Ausgabe. Geld, das von
  Alltagskonten auf Tagesgeld oder ins Depot geht, zählt als **gespart**.

## Datenschutz und Sicherheit

- Alles liegt lokal in einer SQLite-Datei. Es gibt keinen Kassensturz-Server und keine Cloud.
- Bank-Zugangsdaten sind mit einem Schlüssel verschlüsselt, den nur dein Passwort entsperrt (scrypt + Fernet).
- Standardmäßig ist Kassensturz nur auf deinem Rechner erreichbar. Fürs Handy gibst du es bewusst frei (WLAN oder Tailscale).
  Ein Login mit Passwort ist immer nötig. Nach fünf Fehlversuchen wird das Login verzögert. Eine Anmeldung gilt höchstens
  90 Tage. Wer das Passwort ändert, meldet alle anderen Geräte ab.
- Ändert jemand Server, Benutzer oder Nummer einer Verbindung, muss er das Bank-Passwort neu eingeben. So lassen sich
  gespeicherte Zugangsdaten nicht an einen fremden Server umleiten.
- Andere Webseiten im selben Browser können Kassensturz nichts befehlen: Jede Änderung braucht eine Kennung, die nur die
  App selbst mitschickt, und Kassensturz antwortet nur unter seinen eigenen Adressen.
- Die Datenbank im Datenordner kann nur dein Benutzerkonto lesen. Beim CSV-Export werden Zellen, die Excel als Formel
  ausführen würde, entschärft.
- „Automatisch entsperren“ (Einstellungen, mit Passwort zu bestätigen) erlaubt Abrufe nach einem Neustart ohne Passwort.
  Der Schlüssel liegt dann in einer geschützten Datei im Datenordner. Das ist bequem, aber weniger sicher. Standard ist aus.
- Beim PSD2-Weg sieht Enable Banking als lizenzierter Kontoinformationsdienst die abgerufenen Daten.

## Testversion im Internet (Render)

Zum Ausprobieren ohne Installation, zum Beispiel vom Handy aus: bei [Render](https://render.com) angemeldet
**<https://render.com/deploy?repo=https://github.com/marcosthn01/kassensturz>** öffnen, bei
`KASSENSTURZ_INITIAL_PASSWORD` ein Passwort eintragen und *Deploy Blueprint* tippen. Nach ein paar Minuten steht
die Adresse (`https://kassensturz-test….onrender.com`) beim Dienst *kassensturz-test*. Die Kopie

- startet mit dem Beispiel-Haushalt, Anmeldung mit dem Passwort von eben,
- Bank-, Trade-Republic- und E-Mail-Verbindungen sind dort aus (`KASSENSTURZ_TEST_INSTANCE=1`),
- nach etwa 15 Minuten ohne Nutzung schläft der Dienst ein, beim nächsten Aufruf startet er neu
  (dauert rund eine Minute) und alles ist wieder auf dem Stand der Beispieldaten,
- bei jedem Start holt er sich die neueste Version von GitHub: Neues ist ohne erneutes Deployen da.

Deine echten Konten gehören nur auf deinen eigenen Rechner.

## Docker (NAS, Raspberry Pi)

```bash
docker compose up -d
```

Daten landen in `./daten`, erreichbar unter `http://<gerät>:8484`. Der DKB-Web-Login (Chrome) ist im Container nicht
enthalten.

## Für Entwickler

```bash
uv sync --python 3.12
uv run kassensturz demo      # Beispieldaten in den Datenordner laden
uv run kassensturz serve     # http://localhost:8484
uv run pytest
```

Aufbau: `kassensturz/engine` (Kategorien, Umbuchungen, Vertragserkennung, Prognose, Analyse, Budgets, Hinweise),
`kassensturz/connectors` (Enable Banking, FinTS, dkb-robo, Trade Republic, IMAP, Apple Pay, CSV),
`kassensturz/api/app.py` (FastAPI), `kassensturz/web` (Web-App ohne Build-Schritt, siehe `docs/ui-guide.md`).
Passwort vergessen: `uv run kassensturz reset-password` (gespeicherte Bank-Zugänge müssen danach neu eingegeben werden).

Die Trade-Republic-Anbindung folgt dem Open-Source-Projekt pytr (MIT-Lizenz, © 2020 nborrmann).
