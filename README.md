# Kassensturz – dein privates Haushaltsbuch

Kassensturz liest die Umsätze deiner Konten, sortiert sie in Kategorien, findet Verträge und Abos und sagt dir jeden
Tag: **Wie viel ist bis zum nächsten Gehalt noch frei? Reicht das? Und wie lange reicht dein Geld, wenn du so
weitermachst?**

Kassensturz läuft auf deinem eigenen Mac, deine Daten liegen nur dort. Auf dem iPhone öffnest du es wie eine App vom
Home-Bildschirm, über [Tailscale](https://tailscale.com): ein privates, verschlüsseltes Netz nur zwischen deinen
Geräten. Aus dem Internet und aus deinem WLAN ist es nicht erreichbar.

**Kassensturz kann nur lesen.** Es kann kein Geld bewegen, nichts kaufen und nichts verkaufen.

- **Einrichten:** [Schritt für Schritt am Mac](docs/mac-einrichtung.md), einmalig, etwa eine Stunde.
- **Sicherheit im Detail:** [docs/security-model.md](docs/security-model.md). Abschnitt 1 ist für dich geschrieben.

## So ist die App aufgebaut

Unten am iPhone (auf breiten Bildschirmen links in der Seitenleiste) gibt es fünf Bereiche:

| Bereich | Was du dort siehst |
|---|---|
| **Übersicht** | was bis zum nächsten Gehalt noch frei ist, die Prognose und die Hinweise |
| **Buchungen** | alle Umsätze mit Suche und Filtern; tippen öffnet eine Buchung mit Kategorie, Notiz und Belegen |
| **Ausgaben** | der Gehaltsmonat nach Kategorien, im Vergleich zum Üblichen, Budgets und der Monatsrückblick |
| **Verträge** | Verträge und Abos mit nächstem Termin, Preisverlauf und Kündigungsfrist |
| **Konten** | Kontostände, Vermögen, Sparziele und die Bankverbindungen |

Das **Zahnrad** oben rechts (auf breiten Bildschirmen „Einstellungen“ in der Seitenleiste) öffnet die Einstellungen:
Bankverbindungen, Konten, Apple Pay, Import & Export (CSV-Import), Kategorien & Regeln, Berechnung (bis zum Gehalt,
Kalendermonat oder Stichtag), Mitteilungen, Angaben und „Sicherheit“ (Selbstprüfung, angemeldete Geräte,
Notfall-Sperre).

## Was Kassensturz kann

- **Noch frei bis zum Gehalt:** der Stand deiner Alltagskonten minus alles, was bis zum nächsten Gehalt noch abgeht
  (Verträge, Sparraten, vorgemerkte Zahlungen, Puffer, auf Wunsch die Rücklage für Jahresverträge), plus erwartete
  Einnahmen. Als Betrag und pro Tag. Dazu die Prognose: Wann wird es knapp, was bleibt am Ende des Gehaltsmonats,
  wie lange reicht das Geld beim jetzigen Tempo?
- **Alle Konten an einem Ort:** DKB-Girokonto, Gemeinschaftskonto, DKB-Visa, Tagesgeld, Trade Republic (Konto und
  Depot), Bargeld und andere Banken per CSV-Datei.
- **Verträge und Abos** erkennt Kassensturz selbst: Miete, Strom, Handy, Streaming, Versicherungen, Sparpläne, auch
  Gehalt und andere regelmäßige Einnahmen. Mit Rhythmus, nächstem Termin, Jahreskosten und Preisverlauf, Warnung bei
  Preiserhöhungen und ausgebliebenen Zahlungen. Kündigungsfrist eintragen, „Spätestens kündigen bis …“ sehen und ein
  Kündigungsschreiben als E-Mail-Entwurf erzeugen.
- **Kategorien:** über 50 Kategorien und ein Händler-Wörterbuch für deutsche Läden und Dienste. Korrigierst du eine
  Buchung, lernt Kassensturz das für alle Buchungen dieses Händlers. Dazu Stichwörter für eigene Sammlungen.
- **Ausgaben:** pro Gehaltsmonat, im Verlauf, Kategorien im Vergleich zum Üblichen, feste Kosten gegen flexible
  Ausgaben, gemeinsam oder privat, Monatsrückblick. **Budgets** pro Kategorie mit Hochrechnung.
- **Hinweise:** Gehalt ist da, es wird knapp, Konto im Minus, Kontowecker, doppelt abgebucht, Geld zurück, teurer
  geworden, Kündigungsfrist, Budget, Sparziel erreicht. Dazu Sicherheits-Hinweise: neue Lastschrift von einem
  unbekannten Gläubiger, Mini-Überweisung mit Text (ein typischer Betrugstrick), Bankfreigabe bald erneuern.
- **Mitteilungen aufs iPhone** mit festen, nichtssagenden Texten („Neuer Hinweis“). Beträge nur, wenn du es
  einschaltest. Fast jede Art einzeln abschaltbar; nur die Sicherheits-Hinweise kommen immer.
- **Konten und Vermögen:** Nettovermögen und Verlauf, Depotpositionen aus dem Trade-Republic-Export, Sparziele,
  Notgroschen-Check, Kapitalerträge im Vergleich zum Sparer-Pauschbetrag.
- **Apple Pay sofort sichtbar:** Ein iPhone-Kurzbefehl meldet jede Apple-Pay-Zahlung. Sie zählt sofort als
  „vorgemerkt“ und wird später mit der Buchung der Bank zusammengeführt.
- **Belege aus deinem Yahoo-Postfach** (freiwillig): Kaufbelege von Amazon, PayPal & Co. ordnet Kassensturz deinen
  Buchungen zu. Sie holt ein eigenes kleines Programm, das Belege-Programm, das nur lesen kann
  ([unten](#e-mail-belege-aus-deinem-yahoo-postfach)).
- **Verschlüsselte Sicherungen** schreibt der Mac jeden Tag selbst. Öffnen kann sie nur dein Kassensturz-Passwort.

## Was Kassensturz nie kann

Das gilt durch den Aufbau des Programms, nicht durch eine Einstellung:

- **Kein Geld bewegen.** Es gibt keine Überweisung, keine Lastschrift, keine Wertpapier-Order, keinen Sparplan, keine
  Auszahlung und keinen Überweisungs-QR-Code. Ein automatischer Test schlägt Alarm, sobald jemand so etwas einbaut.
  Ein Update, das so etwas enthält, installiert Kassensturz nicht.
- **Nie nach PIN, TAN, SMS-Code oder Bank-Passwort fragen.** Es fordert dich auch nie auf, etwas in einer Bank-App zu
  bestätigen. Die einzige Ausnahme ist die Bankfreigabe, die du selbst startest. Dann zeigt die DKB-App nur einen
  **Zugriff auf Kontoinformationen**, nie einen Betrag und nie einen Empfänger.
- **Keinen Schlüssel speichern, mit dem man Geld bewegen könnte:** keine DKB-PIN, kein Online-Banking-Passwort,
  keine Trade-Republic-PIN oder -Sitzung. Kassensturz selbst bekommt auch kein E-Mail-Passwort: Dein Yahoo-Postfach
  liest nur das eigene, abgeschottete Belege-Programm, und das kann nur lesen (siehe [E-Mail-Belege](#e-mail-belege-aus-deinem-yahoo-postfach)).
- **Keinen Bankzugang über das Netz anlegen oder ändern.** Das geht nur am Mac im Terminal (`kassensturz bank`).
- **Nicht aus dem Internet oder dem WLAN erreichbar sein.** Nur die Geräte, die du am Mac freigibst (normalerweise
  dein iPhone), kommen über Tailscale heran, und auch nur mit deinem Kassensturz-Passwort.
- **Keine Finanzdaten auf dem iPhone speichern.** Gespeichert ist nur die App selbst. Beim Abmelden löscht
  Kassensturz alles, was es auf dem Gerät hatte.
- **Keinen kompletten Export in der App anbieten** und kein Passwort in der App ändern lassen. Beides geht nur am Mac
  im Terminal (`kassensturz export`, `kassensturz passwort`). Ein Dieb mit deinem iPhone kann also weder alles
  herunterladen noch dich aussperren.
- **Sich nicht selbst aktualisieren.** Ein Update installiert Kassensturz nur, wenn du am Mac `ja` tippst.

Was trotzdem passieren kann, steht ehrlich in [Abschnitt 1.3 des Sicherheitsmodells](docs/security-model.md). Kurz:
Wer deinen entsperrten Mac in der Hand hat oder dort Schadsoftware laufen lässt, kann deine Finanzdaten lesen.
Enable Banking sieht als zugelassener Kontoinformationsdienst die abgerufenen Kontodaten. Und wer dein GitHub-Konto
übernimmt, könnte ein schädliches Update vorbereiten. Aktiv wird es erst, wenn du am Mac `ja` tippst, und die Prüfung
meldet verbotene Änderungen.

## Einrichten

Die einzige echte Installation ist **Kassensturz auf deinem Mac, das iPhone über Tailscale**. Die Anleitung mit
jedem Klick steht in **[docs/mac-einrichtung.md](docs/mac-einrichtung.md)**. Erst alles am Mac, dann das iPhone –
dann siehst du beim ersten Öffnen schon deine echten Zahlen. Kurzfassung:

1. Am Mac FileVault einschalten. Tailscale auf Mac und iPhone installieren, beide mit demselben Konto (steht das
   iPhone in der Tailscale-Verwaltung auf „Needs approval“: freigeben). In der Tailscale-Verwaltung HTTPS einschalten
   und, dringend empfohlen, Tailnet Lock. (Geht Tailnet Lock bei dir nicht, fragt dich die Einrichtung einmal, ob es
   ohne weitergehen soll; Kassensturz merkt sich das, und die Selbstprüfung zeigt es gelb an.)
2. `install-mac.command` herunterladen und im Terminal starten. Es installiert Kassensturz nach
   `~/Kassensturz-Programm` und führt dich durch die Einrichtung (Geräte, Passwort, Hintergrunddienst).
3. In einem neuen Terminal-Fenster `kassensturz check`: Am Ende soll „Alles in Ordnung.“ stehen. Eine Zeile mit
   „…“ wird gerade noch geprüft (direkt nach dem Start); dann ein paar Minuten später noch einmal.
4. DKB vorbereiten, noch am Mac: `kassensturz bank` und die Application bei Enable Banking (siehe unten, Punkte 1–3).
5. Erst jetzt das iPhone: die angezeigte Adresse in Safari öffnen, zum Home-Bildschirm hinzufügen, dort öffnen.
   Bei „Willkommen bei Kassensturz“ „Konto verbinden“ tippen und den Lesezugriff bei der DKB erlauben.

**Keine Version da?** Sagt das Installationsprogramm „Es gibt noch keine freigegebene Version“: Öffne
https://github.com/marcosthn01/kassensturz/releases/new?tag=v1.0.0&target=main&title=Kassensturz%201.0.0, melde dich bei
GitHub an und tippe „Publish release“. Dann das Installationsprogramm noch einmal starten.

Voraussetzungen: macOS 12 oder neuer, FileVault an, Tailscale (die Standalone-Version von tailscale.com), ein iPhone.
Kassensturz läuft im Hintergrund, auch nach einem Neustart, solange du am Mac angemeldet bist. Ist der Mac aus oder im
Ruhezustand, ist Kassensturz nicht erreichbar. **MacBook:** aufgeklappt und am Strom lassen; das Display darf
ausgehen. Zugeklappt schläft er, dann erreichst du Kassensturz unterwegs nicht, und es gibt keinen Abruf und keine
Sicherung.

| Ordner | Inhalt |
|---|---|
| `~/Kassensturz-Programm` | das Programm (nie von Hand ändern) |
| `~/Kassensturz-Daten` | deine Daten, nur für dich lesbar, nicht in Time Machine |
| `~/Kassensturz-Sicherungen` | die verschlüsselten Sicherungen (bewusst in Time Machine) |

**Hast du Kassensturz schon früher benutzt?** Die Einrichtung stellt deine bisherigen Daten auf die Nur-Lesen-Version
um. Sie fragt dein bisheriges Passwort, löscht alle gespeicherten Bank- und Mail-Zugangsdaten (Konten und Buchungen
bleiben), verlangt ein neues Passwort und druckt dir eine persönliche Umstiegs-Liste, zum Beispiel: im DKB-Banking
Passwort und PIN ändern. Abhaken geht nur am Mac mit `kassensturz umstieg erledigt`.

## Konten verbinden

### DKB über Enable Banking (nur lesen)

[Enable Banking](https://enablebanking.com) ist ein zugelassener Kontoinformationsdienst, für Privatleute und eigene
Konten kostenlos. Kassensturz bekommt darüber eine **Lese-Freigabe** für deine DKB-Konten. Sie gilt höchstens 180 Tage
und lässt sich nur mit deiner Bestätigung in der DKB-App erneuern. Kassensturz ruft dann von selbst ab, alle 6 Stunden
(öfter erlaubt die Bankregel nicht; seltener oder aus stellst du unter Konten → Bankverbindungen → „Abrufen“ ein).

1. Am Mac im Terminal: `kassensturz bank`. Es fragt dein Kassensturz-Passwort und erzeugt den Schlüssel selbst. Der
   geheime Teil liegt nur verschlüsselt im Tresor von Kassensturz, nie als Datei. Abgelegt wird nur das Zertifikat
   `~/Kassensturz-Daten/eb-zertifikat.pem` (der öffentliche Teil, harmlos). Dazu zeigt es dir die Redirect-URL.
2. Auf enablebanking.com im Control Panel eine neue Application anlegen: Umgebung **PRODUCTION**, das Zertifikat
   hochladen, die Redirect-URL genau übernehmen, nur Kontoinformationen. Dann „Activate by linking accounts“ und dein
   DKB-Girokonto verknüpfen.
3. Die Application-ID im Terminal eingeben. Kassensturz macht einen Test-Abruf.
4. Auf dem iPhone in Kassensturz: Konten → Bankverbindungen → DKB → „Lesezugriff bei der Bank erlauben“ und in der DKB-App
   bestätigen. Dort steht nur ein Zugriff auf Kontoinformationen. **Steht dort ein Betrag: ablehnen.**

Weitere Fälle:

- `kassensturz bank --weitere` legt eine zweite DKB-Verbindung mit demselben Schlüssel an.
- `kassensturz bank --neuer-schluessel` erzeugt ein neues Schlüsselpaar, zum Beispiel nach einer Wiederherstellung
  oder wenn der Schlüssel in falsche Hände geraten sein könnte. Die bisherigen Freigaben enden dabei.
- Nimmt Enable Banking kein hochgeladenes Zertifikat an: dort den Schlüssel im Browser erzeugen lassen, die
  `.pem`-Datei **am Mac** herunterladen (nie am iPhone), sofort in den Ordner `~/Kassensturz-Daten/import` verschieben
  und `kassensturz bank --neuer-schluessel` aufrufen. Kassensturz übernimmt den Schlüssel, überschreibt die Datei und
  löscht sie.
- „Erneuern“ bietet Kassensturz nur in den letzten 14 Tagen vor Ablauf an. Eine Aufforderung zu einem anderen
  Zeitpunkt kommt nicht von Kassensturz. „Freigabe beenden“ geht jederzeit.

**Gemeinschaftskonto:** Es erscheint, wenn die DKB es über Enable Banking liefert (beim Verknüpfen mit auswählen).
Sonst nimmst du die CSV-Datei. Jede Abbuchung davon zählt voll zu deinen Ausgaben. Überweisungen von deinem Girokonto
aufs Gemeinschaftskonto zählen nicht doppelt. Einzahlungen deiner Partnerin oder deines Partners zählen als Beitrag
(Einnahme); trag den Namen unter Einstellungen → Angaben ein. Unter Ausgaben wählst du oben bei „Alle Konten“
„Nur Gemeinschaftskonto“ oder „Nur private Konten“, um beides getrennt zu sehen.

**DKB-Visa (Kreditkarte):** liefert die Schnittstelle derzeit nicht, also per CSV-Datei. Die Visa-Debitkarte bucht
direkt aufs Girokonto, da fehlt nichts.

### CSV-Dateien (DKB-Visa, ältere Umsätze, andere Banken)

Am iPhone in Safari bei der Bank (beim Konto oder der Karte → Umsätze → Zeitraum wählen) als CSV herunterladen und in
„Dateien“ sichern, dann in Kassensturz › Einstellungen › Import & Export wählen. Am Mac geladen? Per AirDrop ans
iPhone. (Am Mac selbst öffnet sich Kassensturz nicht: Nur die freigegebenen Geräte kommen heran, normalerweise dein
iPhone.) Konto, Kontostand und doppelte Buchungen erkennt Kassensturz selbst.
Getestet mit den CSV-Dateien von DKB (auch den Formaten vor 2023), Trade Republic, ING, Sparkasse, comdirect, N26,
Volksbank, Commerzbank, Postbank, Deutsche Bank und Consorsbank. Prüfe nach dem Import die Beträge.

### Trade Republic (nur CSV)

Kassensturz fragt nie nach deiner Trade-Republic-Nummer oder -PIN. Stattdessen: In der Trade-Republic-App unter
Profil → Kontoauszüge → Transaktionsexport die CSV-Datei anfordern und in Kassensturz unter Einstellungen → Import &
Export hochladen.
Kassensturz bucht die Geldbewegungen aufs Trade-Republic-Konto und berechnet das Depot (Stückzahl, Einstandspreis,
letzter Kurs aus dem Export) aus allen importierten Käufen und Verkäufen. Dieselbe Datei noch einmal hochladen ändert
nichts. Für einen neuen Stand einfach einen neuen Export hochladen.

### Apple Pay

In Kassensturz: Einstellungen → Apple Pay → „Link erstellen“ (oder „Link erneuern“, falls schon einer besteht). Der
Link erscheint **nur dieses eine Mal**: kopieren und
in eine Kurzbefehle-Automation eintragen (Kurzbefehle → Automation → Wallet → deine Karten, „Sofort ausführen“ →
Aktion „Inhalte von URL abrufen“, Methode POST, Anfragetext JSON mit `amount` = Betrag, `merchant` = Händler,
`card` = Karte oder Ausweis). Jede kontaktlose Apple-Pay-Zahlung erscheint dann sofort als vorgemerkte Buchung.

Der Link kann nur Zahlungen eintragen, nichts lesen. Das iPhone muss den Mac dafür über Tailscale erreichen. Die
frühere Textdatei in iCloud Drive gibt es nicht mehr. Einen direkten Zugriff auf Wallet-Daten (FinanceKit) gibt Apple
für deutsche Bankkarten nicht frei.

### E-Mail-Belege aus deinem Yahoo-Postfach

Kaufbelege von Shops wie Amazon, PayPal, Apple, Lieferando, Zalando, der Bahn, Uber, Spotify oder Netflix ordnet
Kassensturz deinen Buchungen zu. Bei einer PayPal-Zahlung steht dann zum Beispiel der Händler statt „PayPal“ da.

So ist es gebaut ([docs/build-plan.md](docs/build-plan.md) §4, [Sicherheitsmodell §3.24](docs/security-model.md)):

- Ein eigenes kleines Programm, das **Belege-Programm**, schaut alle 30 Minuten in dein Yahoo-Postfach. Es läuft
  getrennt von Kassensturz in einer eigenen Sandbox: Es darf nur mit Yahoo sprechen und nur in seinen Beleg-Ordner
  schreiben. An deine Kassensturz-Daten kommt es nicht heran.
- Es **kann nur lesen.** Es öffnet das Postfach nur zum Lesen, sendet keine Mail, löscht und verschiebt nichts und
  markiert nichts als gelesen. Es liest nur Mails der Absender auf seiner Liste (`kassensturz_mail/senders.txt`) und
  nur solche, die Yahoo als echt bestätigt hat.
- Es **speichert nur das Nötigste:** Händler, Betrag, Datum, Bestellnummer, die Absender-Domain (z. B. `amazon.de`)
  und den Betreff. Nie die ganze Mail, nie deine Adresse.
- Dafür braucht es ein **App-Passwort von Yahoo** (nicht dein normales Yahoo-Passwort). Du gibst es nur am Mac im
  Terminal ein: `kassensturz yahoo einrichten`. Es liegt dann in einem eigenen, geschützten Ordner auf deinem Mac,
  den nur das Belege-Programm lesen darf, nicht im Schlüsselbund. Kassensturz selbst bekommt es nie, und in der App
  gibt es kein Feld dafür. Wie du das App-Passwort bei Yahoo bekommst, steht Schritt für Schritt in
  [docs/mac-einrichtung.md](docs/mac-einrichtung.md) (Schritt 18).
- Ehrlich: Mit dem App-Passwort selbst könnte man bei Yahoo Mails lesen und senden. Das Belege-Programm nutzt es nur
  zum Lesen. Wer deinen entsperrten Mac in der Hand hat, könnte es aus diesem Ordner holen – wie bei jedem
  Mail-Programm auf dem Mac. Widerrufen kannst du es jederzeit bei Yahoo.

In der App stehen bei einer Buchung unter „Belege aus dem Postfach“ die Absender-Domain und der Betreff, markiert als
„Betreff (Text des Absenders)“. Kündigt eine Mail eine Preisänderung an und passt der Absender zu einem deiner
Verträge, öffnet der Hinweis diesen Vertrag. Ob das Belege-Programm läuft, zeigt `kassensturz yahoo status`, die
Selbstprüfung und in der App Konten → Bankverbindungen → „E-Mail-Belege“ (nur der Stand und der Befehl, kein
Eingabefeld). Entfernen: `kassensturz yahoo entfernen`, danach das App-Passwort bei Yahoo widerrufen.

## Befehle am Mac

Im Terminal (ein neues Fenster nach der Einrichtung, damit der Befehl `kassensturz` bekannt ist). Passwörter fragt
Kassensturz immer verdeckt ab; beim Tippen erscheint nichts. `kassensturz --help` zeigt alle Befehle.

| Befehl | Wofür |
|---|---|
| `kassensturz setup` | Einrichtung, auch erneut, wenn sich etwas geändert hat (`--tcp`: Anschluss 48484 statt Datei-Verbindung) |
| `kassensturz check` | Selbstprüfung: was du tun musst, alles andere zusammengefasst (`kassensturz check --alle`: jede Prüfung einzeln) |
| `kassensturz bank` | Enable Banking einrichten (`--weitere`, `--neuer-schluessel`) |
| `kassensturz geraete` | freigegebene Geräte zeigen; `geraete hinzufuegen`, `geraete entfernen <name>` |
| `kassensturz umstieg` | Umstiegs-Liste zeigen; `umstieg erledigt` hakt Punkte ab |
| `kassensturz passwort` | Kassensturz-Passwort ändern |
| `kassensturz reset-password` | Passwort vergessen: neues Passwort, der Tresor wird gelöscht (danach `kassensturz bank --neuer-schluessel`) |
| `kassensturz auto-entsperren` | Stand zeigen; `an` oder `aus`: nach einem Neustart von selbst weiter abrufen |
| `kassensturz notfall` | Notfall-Sperre: alle Anmeldungen beenden, Tresor sperren, Bankfreigabe beenden |
| `kassensturz entsperren` | Notfall-Sperre aufheben |
| `kassensturz sicherung` | jetzt eine verschlüsselte Sicherung schreiben |
| `kassensturz wiederherstellen <datei>` | eine Sicherung (`.kbak`) zurückspielen; ersetzt die jetzigen Daten |
| `kassensturz export [datei] [--jahr 2026]` | alle Umsätze als CSV-Datei, **unverschlüsselt** |
| `kassensturz yahoo einrichten` | Belege aus deinem Yahoo-Postfach: App-Passwort eingeben (nur hier), Belege-Programm starten |
| `kassensturz yahoo status` | zeigen, wann das Belege-Programm zuletzt abgerufen hat; `yahoo jetzt` ruft sofort ab |
| `kassensturz yahoo entfernen` | Belege-Programm, sein App-Passwort und wartende Belege löschen |
| `kassensturz update` | neue Version holen, prüfen und nach deinem `ja` installieren; `update --zurueck` geht zur vorherigen |
| `kassensturz alte-kopien` | alte Kassensturz-Kopien suchen und in den Papierkorb legen |
| `kassensturz deinstallieren` | Kassensturz entfernen; Daten bleiben, außer du tippst `löschen` |

Dazu die Dateien zum Doppelklicken: `install-mac.command` (einrichten), `update-mac.command` (aktualisieren),
`uninstall-mac.command` (entfernen) und `start.command` (Hintergrunddienst neu starten, Adresse fürs iPhone zeigen).

## Updates

Einmal im Monat `update-mac.command` öffnen (oder `kassensturz update`). Es holt die neueste Version über HTTPS von
GitHub. Deine **installierte** Version prüft die neue, bevor irgendetwas davon läuft, und zeigt dir zuerst den Text
des Update-Autors aus `CHANGES.txt` – eingerahmt und nicht geprüft –, danach was die Prüfung gefunden hat. Hast du das
Update erwartet, tippst du
genau `ja`: Dann wird es installiert, Kassensturz neu gestartet und die Selbstprüfung gemacht. Die bisherige Version
bleibt aufbewahrt; zurück geht es mit `kassensturz update --zurueck`. Ältere Versionen installiert es nie. Hast du
60 Tage nicht nachgeschaut, erinnert dich `kassensturz check` mit einem Tipp.

Nie: fremde `.command`-Dateien öffnen, eine ZIP-Datei über den Programmordner entpacken oder eine alte
Kassensturz-Version starten.

## Notfall

- **iPhone verloren:** auf einem beliebigen Gerät login.tailscale.com öffnen und das iPhone entfernen. Am Mac danach
  `kassensturz notfall` und `kassensturz geraete entfernen <name>`.
- **Verdacht, dass jemand mitliest:** in der App die Notfall-Sperre (Einstellungen → Sicherheit) oder am Mac
  `kassensturz notfall`. Im Enable-Banking-Control-Panel die Application löschen.
- **Die DKB-App zeigt einen Betrag oder Empfänger,** ohne dass du etwas ausgelöst hast: ablehnen, dann Notfall-Sperre.
- **„Kassensturz“ fragt nach PIN, TAN oder Code:** nichts eingeben. Das ist nicht Kassensturz.

Die ganze Tabelle steht im [Sicherheitsmodell, Abschnitt 1.5](docs/security-model.md).

## Wie rechnet Kassensturz?

- **Noch frei** = Stand der Alltagskonten (Giro, Gemeinschaftskonto, Kreditkarte, Trade-Republic-Konto)
  − vorgemerkte Zahlungen + erwartete Einnahmen − noch fällige Verträge und Sparraten bis zum nächsten Gehalt − Puffer
  (und, wenn eingeschaltet, die Rücklage für Jahresverträge). Welche Konten mitzählen, stellst du bei den Konten ein.
  Statt „bis zum nächsten Gehalt“ geht auch „Kalendermonat“ oder „fester Stichtag“.
- **Reicht das?** Zusätzlich rechnet Kassensturz mit deinem üblichen Tempo außerhalb der Verträge (die letzten
  90 Tage). Daraus entstehen der voraussichtliche Rest am Ende des Gehaltsmonats, die Prognose-Kurve und das Datum, an
  dem das Geld ausgehen würde.
- **Verträge** sind Zahlungen an denselben Empfänger in festem Rhythmus (wöchentlich bis jährlich) mit ähnlichem
  Betrag. Einkäufe im Supermarkt zählen nie als Vertrag. Was fälschlich erkannt wurde, markierst du mit „Das ist kein
  Vertrag“.
- **Zwischen deinen Konten:** Überweisungen zwischen eigenen Konten (an der IBAN erkannt) zählen weder als Einnahme
  noch als Ausgabe. Geld, das von Alltagskonten auf Tagesgeld oder ins Depot geht, zählt als gespart.

## Datenschutz und Sicherheit

- Alles liegt auf deinem Mac in einer Datenbank, die nur dein Benutzer lesen kann. Es gibt keinen
  Kassensturz-Server und keine Cloud. **FileVault ist Pflicht**; ohne FileVault zeigt Kassensturz keine Daten.
- Kassensturz nimmt Verbindungen nur auf dem Mac selbst an. Tailscale leitet nur Anfragen deiner freigegebenen Geräte
  weiter. Ist auf dem Mac zusätzlich etwas öffentlich freigegeben (Tailscale Funnel) oder lässt sich das nicht prüfen,
  zeigt Kassensturz keine Daten.
- Der Bankschlüssel liegt verschlüsselt im Tresor, den nur dein Kassensturz-Passwort öffnet. Damit nach einem
  Neustart weiter abgerufen wird, kann der Tresor-Schlüssel im Schlüsselbund deines Macs liegen
  (`kassensturz auto-entsperren`). Die Sicherungen hängen nicht davon ab.
- Am iPhone setzt Face ID dein Passwort ein. Nach 5 Minuten ohne Tippen löscht die App die Anzeige und fragt das
  Passwort wieder (einstellbar unter Einstellungen → Sicherheit → „Automatisch sperren“; länger nur mit deinem
  Passwort). Im selben Moment sperrt auch der Mac diese Anmeldung. Heikle Schritte (Bankfreigabe, Apple-Pay-Link,
  neues Gerät für Mitteilungen) brauchen eine frische Passwort-Bestätigung.
- Volle IBANs zeigt die App nicht, nur `DE…1234`. Texte von Fremden (Verwendungszweck) stehen sichtbar als
  „Text des Absenders“ da.
- Kassensturz läuft am Mac in einer Sandbox und kommt nicht an deine übrigen Dateien heran. Klappt die Sandbox auf
  deinem Mac nicht, fragt dich die Einrichtung einmal, ob es ohne weitergehen soll; die Selbstprüfung zeigt das dann
  gelb an. Genauso bei Tailnet Lock, wenn es bei dir nicht geht.
- Auch die Befehle im Terminal schreiben ihre Meldungen nur ohne IBANs, Schlüssel und Links ins Protokoll
  (`~/Kassensturz-Daten/logs/terminal.log`) und ins Terminal-Fenster.
- Der laufende Kassensturz spricht ins Internet nur mit Enable Banking und den Mitteilungsdiensten von Apple, Google,
  Mozilla und Microsoft. Neue Versionen holen nur `install-mac.command` und `update-mac.command` von GitHub. Das
  Belege-Programm für Yahoo (falls eingerichtet) spricht nur mit `imap.mail.yahoo.com` und kann dort nur lesen.
- Der CSV-Export (`kassensturz export`) ist unverschlüsselt. Lösch die Datei, wenn du sie nicht mehr brauchst.

## Testversion und Docker (nur Beispieldaten)

Zum Ausprobieren gibt es Kopien mit einem ausgedachten Haushalt. **Für sie gilt keine der Schutzmaßnahmen oben.**
Sie starten nicht, sobald ihre Datenbank echte Konten enthält. Bankzugang, CSV-Import, Konten mit IBAN und der
Apple-Pay-Link sind dort aus.

**Render (im Internet):** bei [Render](https://render.com) angemeldet
**<https://render.com/deploy?repo=https://github.com/marcosthn01/kassensturz>** öffnen und *Deploy Blueprint* tippen.
Das Feld `KASSENSTURZ_INITIAL_PASSWORD` leer lassen: Dann steht das öffentliche Demo-Passwort `kassensturz-demo` auf
der Anmeldeseite. Willst du ein eigenes, nimm ein Wegwerf-Passwort, **nie dein echtes Kassensturz-Passwort**. Nach
etwa 15 Minuten ohne Nutzung schläft der Dienst ein und startet beim nächsten Aufruf neu, wieder mit den
Beispieldaten und der neuesten Version von GitHub.

**Docker (auf einem anderen Rechner, nicht auf dem Mac mit deinem echten Kassensturz):**

```bash
docker compose up -d
```

Danach unter <http://127.0.0.1:8585>, nur auf diesem Rechner. Das Demo-Passwort steht auf der Anmeldeseite.

## Für Entwickler

```bash
uv sync --python 3.12
export KASSENSTURZ_MODE=dev KASSENSTURZ_DATA=/tmp/kassensturz-entwicklung   # nie dein echter Datenordner
uv run kassensturz demo      # Beispieldaten laden
uv run kassensturz serve     # http://localhost:8484, nur auf diesem Rechner
uv run pytest
```

`KASSENSTURZ_MODE=dev` ist auf einem Mac Pflicht, sonst startet Kassensturz im Mac-Modus der echten Installation.
Einen eigenen `KASSENSTURZ_DATA`-Ordner brauchst du dort auch: Mit dem echten Datenordner (`~/Kassensturz-Daten`,
auch über eine Verknüpfung) verweigert der Entwicklungsmodus jeden Befehl. Beim ersten
Öffnen legst du im Browser ein Passwort fest (das geht nur im Entwicklungsmodus). `start.command` (Linux) und
`start.bat` (Windows) starten Kassensturz zum Ausprobieren, nur auf diesem Rechner (127.0.0.1:8484). Echte Bankdaten
gehören auf den eingerichteten Mac.

Aufbau:

- `kassensturz/engine`: Kategorien, Umbuchungen, Vertragserkennung, Prognose, Analyse, Budgets, Ziele, Hinweise.
- `kassensturz/connectors`: Enable Banking (nur lesen), CSV-Import, Apple Pay, die Bankliste.
- `kassensturz/api/app.py`: FastAPI. Jeder Endpunkt steht in `docs/api-contract.md`.
- `kassensturz/web`: die Web-App ohne Build-Schritt, siehe `docs/ui-guide.md` und `docs/design-spec.md`.
- `kassensturz_mail/`: das Belege-Programm für Yahoo, ein eigenes Paket in einem eigenen Prozess. `kassensturz/`
  importiert es nie; `tests/test_mail_guard.py` prüft, dass es nur lesen kann.
- Sicherheit: `security.py`, `keychain.py`, `net.py` (der einzige Weg ins Internet), `netgate.py`, `selfcheck.py`,
  `backup.py`, `emergency.py`. Mac-Einrichtung: `setup_mac.py`, `macos.py`, `update_scan.py`, `macos/`.
- `tests/test_security_model.py` sind die Leitplanken. Sie prüfen auch jede neue Version vor einem Update.

Regeln für Änderungen stehen in `docs/security-model.md`. Es hat bei allem, was Sicherheit betrifft, Vorrang vor
`docs/design-spec.md`.
