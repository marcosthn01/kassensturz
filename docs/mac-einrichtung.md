# Kassensturz am Mac einrichten

Diese Anleitung bringt Kassensturz auf deinen Mac und dein iPhone. Du machst das einmal, danach läuft es von selbst
im Hintergrund. Rechne mit etwa einer Stunde, vieles davon ist Warten.

**Die Reihenfolge zählt:** Erst Teil 1–3 am Mac, dann das iPhone (Teil 4) – dann siehst du beim ersten Öffnen schon
deine echten Zahlen: Kassensturz begrüßt dich, du tippst „Konto verbinden“, bestätigst in der DKB-App, fertig.

**Du brauchst:**

- deinen Mac (macOS 12 oder neuer, mit Apple-Chip oder Intel) und dein iPhone,
- deinen DKB-Zugang und die DKB-App,
- ein **neues Kassensturz-Passwort**: mindestens 12 Zeichen, nirgends sonst benutzt, auch nicht in der Testversion.
  Schreib es vorerst auf Papier; am iPhone speicherst du es später im Schlüsselbund,
- nur wenn du Kassensturz schon benutzt hast: dein **bisheriges** Kassensturz-Passwort,
- nur wenn Kassensturz Belege aus deinem Yahoo-Postfach zuordnen soll: deinen Yahoo-Zugang (Schritt 18).

**So liest du die Schritte:** Tun = was du machst. ✓ = was du dann siehst. ✗ = was du tust, wenn es anders aussieht.

**Terminal:** ⌘ + Leertaste drücken, „Terminal“ tippen, Enter. Einen Befehl tippst du ein und drückst Enter.
Passwörter erscheinen beim Tippen nicht, auch keine Punkte; das ist richtig so. Steht hinter einer Frage
„Enter = ja“, reicht Enter.

---

## Teil 1: Vorbereitung (etwa 15 Minuten)

> **MacBook:** aufgeklappt und am Strom lassen; das Display darf ausgehen. Zugeklappt schläft er, dann erreichst du
> Kassensturz unterwegs nicht, und es gibt keinen Abruf und keine Sicherung.

### 1. FileVault einschalten (Mac)

- **Tun:** Systemeinstellungen → Datenschutz & Sicherheit → FileVault → „Einschalten“. Den Wiederherstellungsschlüssel
  gut aufbewahren, nicht als Datei auf dem Mac.
- ✓ Dort steht, dass FileVault aktiviert ist.
- ✗ Ohne FileVault bricht die Installation ab. Kassensturz zeigt ohne FileVault nie Daten.
- ✗ „FileVault wird beim nächsten Neustart eingeschaltet“: den Mac neu starten. „FileVault verschlüsselt gerade“: warten,
  bis es fertig ist (Systemeinstellungen → FileVault zeigt den Fortschritt).

### 2. Tailscale am Mac

- **Tun:** tailscale.com/download → macOS → die **Standalone-Version** laden (nicht die aus dem App Store; die erkennt die
  Installation und bricht ab), installieren, öffnen, anmelden. Nimm ein Konto mit Zwei-Faktor-Schutz.
- ✓ Das Tailscale-Symbol in der Menüleiste zeigt „Connected“.
- ✗ macOS fragt nach einer Erlaubnis (VPN oder Systemerweiterung): erlauben.

### 3. Tailscale-Verwaltung (Mac, Safari: login.tailscale.com)

**Tun**, in dieser Reihenfolge:

1. **Machines** → beim Mac „…“ → **Edit machine name** → einen neutralen Namen eintragen, ohne deinen Namen und ohne
   „kassensturz“, z. B. `mbp-7f3a`. Der Name wird Teil der Kassensturz-Adresse und steht in öffentlichen
   Zertifikatslisten. Später nicht mehr ändern.
2. **DNS** → MagicDNS an (meist schon) → bei **HTTPS Certificates** „Enable HTTPS“.
3. Empfohlen: **Settings → Device management → Device approval** an. Dann musst du jedes neue Gerät erst freigeben,
   auch gleich dein iPhone (Schritt 4).
4. **Access controls** → den ganzen Inhalt im Editor löschen und durch diesen ersetzen, dann **Save**:
   ```json
   {
     "grants": [
       { "src": ["autogroup:member"], "dst": ["autogroup:self"], "ip": ["tcp:443"] }
     ],
     "nodeAttrs": [],
     "ssh": []
   }
   ```
   (Dieselben Regeln stehen im [Sicherheitsmodell, Abschnitt 4.2](security-model.md).)

- ✓ Unter DNS stehen dein Tailnet-Name (z. B. `tail1234.ts.net`), MagicDNS an und HTTPS an.

### 4. Tailscale am iPhone

- **Tun:** Tailscale aus dem App Store laden, öffnen, mit **demselben** Konto anmelden, VPN erlauben. Falls die App
  „VPN On Demand“ anbietet: einschalten. Steht beim iPhone in login.tailscale.com „Needs approval“: auf die drei
  Punkte (…) → „Approve“.
- ✓ In login.tailscale.com unter Machines stehen dein Mac und dein iPhone, beide ohne „Needs approval“.
- ✗ Das iPhone fehlt: In der Tailscale-App prüfen, ob das richtige Konto angemeldet und die Verbindung an ist.
- ✗ Die Tailscale-App am iPhone wartet auf eine Freigabe: Das ist Device approval (Schritt 3.3). In
  login.tailscale.com beim iPhone auf die drei Punkte (…) → „Approve“.

### 5. Tailnet Lock einschalten (dringend empfohlen)

Tailnet Lock sorgt dafür, dass niemand ein fremdes Gerät in dein Tailscale-Netz schmuggeln kann, auch Tailscale
selbst nicht. Ohne Tailnet Lock zeigt Kassensturz keine Daten, außer du entscheidest bei der Installation, ohne
weiterzumachen (Schritt 7).

- **Tun:** login.tailscale.com → **Settings → Device management → Tailnet lock** → einschalten. Als vertrauenswürdige
  Geräte (signing nodes) deinen Mac wählen, und das iPhone, wenn es angeboten wird. Die Verwaltung zeigt dir einen
  Befehl, der mit `tailscale lock init` beginnt: kopieren, im Terminal des Macs einfügen, Enter.
- ✓ Das Terminal zeigt mehrere „disablement secrets“. **Druck sie aus** oder schreib sie ab und bewahr sie sicher
  auf, nicht als Datei auf dem Mac. In der Verwaltung ist Tailnet Lock an und kein Gerät steht auf „Locked out“.
- ✗ `command not found: tailscale`: denselben Befehl noch einmal, aber statt `tailscale` am Anfang
  `/Applications/Tailscale.app/Contents/MacOS/Tailscale` schreiben.
- ✗ Ein Gerät steht auf „Locked out“: Die Verwaltung zeigt beim Gerät einen Befehl (`tailscale lock sign …`). Den im
  Terminal des Macs ausführen.
- ✗ Tailnet Lock lässt sich nicht einschalten (zum Beispiel, weil es dein Tailscale-Tarif nicht hat): trotzdem
  weitermachen. Die Installation fragt dich dann einmal, ob es ohne gehen soll (Schritt 7).

---

## Teil 2: Kassensturz installieren (etwa 20 Minuten)

### 6. Installationsdatei laden (Mac, Safari)

- **Tun:** github.com/marcosthn01/kassensturz öffnen → die Datei `install-mac.command` anklicken → rechts oben auf den
  Download-Knopf (Pfeil nach unten).
- ✓ `install-mac.command` liegt in deinem Ordner „Downloads“.

### 7. Installation starten (Mac, Terminal)

- **Tun:** Terminal öffnen, `bash ` tippen (mit einem Leerzeichen dahinter), die Datei `install-mac.command` aus dem
  Downloads-Fenster ins Terminal ziehen, Enter. Fragt macOS, ob Terminal auf Downloads (später auch Dokumente oder
  Schreibtisch) zugreifen darf: Erlauben.
- **Keine Version da?** Sagt das Installationsprogramm „Es gibt noch keine freigegebene Version von Kassensturz“:
  Öffne https://github.com/marcosthn01/kassensturz/releases/new?tag=v1.0.0&target=main&title=Kassensturz%201.0.0,
  melde dich bei GitHub an und tippe „Publish release“. Dann das Installationsprogramm noch einmal starten.
- ✓ Es erscheint „Kassensturz einrichten“, dann „FileVault ist an.“ und „Tailscale ist installiert.“ Danach lädt es
  ein paar Minuten lang (uv, Python, Kassensturz, Programmteile) und stellt dir Fragen:

| Frage oder Meldung | Deine Antwort |
|---|---|
| „Zum Laden von Kassensturz fehlen Apples Entwicklerwerkzeuge (Git)“ | `1`, Enter. Im Fenster von Apple „Installieren“. Danach Schritt 7 wiederholen. |
| Liste „Einstellungen deines Macs“ | Nichts. Was dort mit `[ändern]` markiert ist, stellst du später um (Tabelle unten). |
| „Ein altes Kassensturz läuft noch“, „Alter Hintergrunddienst gefunden“, „Alte Kopie gefunden“ | Enter (= ja). Alte Versionen kommen in den Papierkorb. |
| macOS: „Terminal möchte auf Dateien in Dokumente / Schreibtisch / Downloads zugreifen“ | Erlauben. Das ist nur für die Suche nach alten Kopien. |
| macOS: „Terminal möchte System Events steuern“ | Erlauben – nur um alte Anmeldeobjekte zu finden. |
| „Welche Geräte dürfen Kassensturz öffnen?“ | Enter. Vorgeschlagen ist dein iPhone. Den Mac nicht dazunehmen. |
| „Dein bisheriges Kassensturz-Passwort“ (nur bei alten Daten) | das alte Passwort. Danach zeigt es deine persönliche Umstiegs-Liste (Schritt 17). |
| „Lege jetzt dein Kassensturz-Passwort fest“, dann „Neues Kassensturz-Passwort“ und „Noch einmal“ | dein neues Passwort, zweimal |
| „Dein Kassensturz-Passwort“ (bei einer Wiederholung) | dein Kassensturz-Passwort. Es wird nur einmal gefragt. |
| „Automatisch weiter abrufen? (ja/nein, Enter = ja)“ | Enter (= ja). Dann ruft Kassensturz auch nach einem Neustart des Macs weiter ab. |
| „Lokale Schnappschüsse jetzt löschen?“ (nur bei alten Daten) | Enter (= ja), dann dein **Mac-Passwort** (das zum Anmelden am Mac). |
| „Ohne Sandbox weitermachen?“ (nur wenn die Sandbox nicht klappt) | `nein` = du wartest auf eine korrigierte Version (Update) und versuchst es danach; `ja` = sofort nutzbar, gelb in der Selbstprüfung, später mit `kassensturz setup` wieder an. Siehe „Wenn etwas nicht klappt“. |
| „Ohne Tailnet Lock weitermachen?“ (nur wenn Tailnet Lock aus ist) | Am besten `nein` und Tailnet Lock einschalten (Schritt 5). Die Einrichtung läuft trotzdem zu Ende; Daten zeigt Kassensturz, sobald Tailnet Lock an ist. Geht Tailnet Lock bei dir nicht: `ja`. Kassensturz merkt sich das, und die Selbstprüfung zeigt es gelb an. Schaltest du Tailnet Lock später doch ein, löscht `kassensturz check` diese Entscheidung von selbst. |
| „Alle Tailscale-Freigaben auf diesem Mac zurücksetzen?“ (nur wenn dort schon etwas freigegeben ist) | `ja`, wenn du auf diesem Mac sonst nichts über Tailscale teilst. |

- ✓ macOS meldet „Hintergrundobjekt hinzugefügt“: das ist Kassensturz; in Anmeldeobjekte eingeschaltet lassen.
- ✓ Kurz vor Schluss steht „Kassensturz prüft sich jetzt selbst (bis zu einer Minute) …“. Am Ende steht „== Fertig ==“
  mit der Adresse fürs iPhone, etwa `https://mbp-7f3a.tail1234.ts.net`, und „Fertig. Kassensturz läuft im
  Hintergrund, auch nach einem Neustart, sobald du am Mac angemeldet bist.“ **Schreib dir die Adresse auf.** Das
  iPhone kommt erst in Teil 4 dran.
- „== Fast fertig ==“ heißt: Kassensturz ist eingerichtet, aber ein Schritt fehlt noch; der Satz darunter sagt welcher
  (zum Beispiel „… zeigt Daten, sobald Tailnet Lock an ist (Schritt 5).“).
- ✗ Siehe „Wenn etwas nicht klappt“ unten. Du kannst Schritt 7 jederzeit wiederholen; was schon erledigt ist, wird
  übersprungen. Bricht die Einrichtung ab, läuft ein schon eingerichtetes Kassensturz weiter („Kassensturz läuft
  weiter wie bisher.“).

### 8. Prüfen (Mac, Terminal)

- **Tun:** ein **neues** Terminal-Fenster öffnen (⌘ + N) und `kassensturz check` eingeben.
- ✓ Am Ende steht „Alles in Ordnung.“ oder „Kassensturz läuft; die Hinweise oben solltest du dir ansehen.“ (dann sind
  nur !-Hinweise offen). Was in Ordnung ist, steht zusammengefasst in einer Zeile („✓ 20 Prüfungen in Ordnung“);
  jede Prüfung einzeln zeigt `kassensturz check --alle`.
- So liest du die Zeilen: Zeilen mit `!` sind Hinweise; Kassensturz läuft trotzdem. `i` ist ein Tipp, kein Fehler
  (zum Beispiel: Time Machine ist nicht eingerichtet, oder du hast lange nicht nach Updates geschaut). `–` heißt:
  nicht eingerichtet oder nicht nötig (zum Beispiel noch keine Bankverbindung – die kommt in Teil 3 – oder keine
  Yahoo-Belege).
- ✗ Eine Zeile mit ✗ oder `?`: Darunter steht nach dem Pfeil (→), was du tun musst.
- Eine Zeile mit `…` („Wird noch geprüft“) ist kein Fehler: Kassensturz ist gerade erst gestartet. Ein paar Minuten
  warten und `kassensturz check` noch einmal.

---

## Teil 3: DKB vorbereiten (Mac, etwa 15 Minuten)

Diesen Teil machst du am Mac, bevor du Kassensturz am iPhone öffnest. Dann wartet beim ersten Öffnen schon alles auf
deine Freigabe.

### 9. Schlüssel erzeugen (Mac, Terminal)

- **Tun:** `kassensturz bank` eingeben, dann dein Kassensturz-Passwort.
- ✓ „Erzeuge einen neuen Schlüssel …“, dann eine kurze Anleitung mit dem Pfad zum Zertifikat
  (`…/Kassensturz-Daten/eb-zertifikat.pem`) und der Redirect-URL (beginnt mit `https://`, endet auf
  `/api/eb/callback`). Zuletzt fragt es nach der Application-ID. **Das Fenster offen lassen.**
- ✗ „Bitte zuerst die Einrichtung abschließen“: Schritt 7 wiederholen.

### 10. Application bei Enable Banking anlegen (Mac, Safari)

**Tun:**

1. enablebanking.com → kostenloses Konto anlegen → **Control Panel** (Kontrollzentrum) → **Applications** → neue
   Application.
2. Umgebung **PRODUCTION** (nie Sandbox), ein neutraler Name wie „Haushaltsbuch“.
3. Beim Schlüssel das Hochladen eines Zertifikats wählen und `eb-zertifikat.pem` hochladen. Im Dateifenster
   ⌘ + ⇧ + G drücken, `~/Kassensturz-Daten` eingeben, Enter.
4. Als Redirect-URL genau die Adresse aus dem Terminal einfügen.
5. Fragt das Formular nach weiteren Angaben, trag ein: Beschreibung „Privates Haushaltsbuch“, E-Mail deine Adresse,
   Datenschutz-/AGB-Link (falls Pflicht) die Adresse deines GitHub-Projekts.
6. Speichern. Die Application darf nur Kontoinformationen lesen (account information), keine Zahlungen (payments).
   Gibt es einen Schalter für Zahlungen: aus.
7. **„Activate by linking accounts“** → Deutschland → DKB → bei der DKB anmelden → in der DKB-App bestätigen. Dort
   steht nur ein Zugriff auf Kontoinformationen, **nie ein Betrag**. Das Girokonto wählen, und das
   Gemeinschaftskonto, wenn es angeboten wird.

- ✓ Die Application ist aktiv und deine Konten sind verknüpft.
- ✗ Es lässt sich kein Zertifikat hochladen, nur ein Schlüssel „im Browser erzeugen“: Dann so: im Browser erzeugen
  lassen, die `.pem`-Datei am Mac herunterladen (nie am iPhone) und **sofort** in den Ordner `~/Kassensturz-Daten/import`
  verschieben (Finder → ⌘ + ⇧ + G). Im Terminal `kassensturz bank --neuer-schluessel` eingeben und zweimal `ja`
  antworten. Kassensturz übernimmt den Schlüssel, überschreibt die Datei und löscht sie. Weiter mit Schritt 11.
- ✗ Die DKB-App zeigt einen Betrag oder einen Empfänger: **ablehnen**. Das ist keine Kontofreigabe.

### 11. Application-ID eingeben (Mac, Terminal)

- **Tun:** Die Application-ID aus dem Control Panel kopieren (Buchstaben, Ziffern und Bindestriche), im Terminal
  einfügen, Enter.
- ✓ „Der Test-Abruf hat geklappt. Enable Banking ist eingerichtet.“
- ✗ Eine Fehlermeldung: Application-ID und Zertifikat prüfen, dann `kassensturz bank` erneut. Es fragt nur noch nach
  der Application-ID. Das gilt auch, wenn das Terminal-Fenster inzwischen zu ist.

---

## Teil 4: iPhone (etwa 10 Minuten)

### 12. Kassensturz auf den Home-Bildschirm

- **Tun:** In Safari die Adresse aus Schritt 7 öffnen → Teilen → „Zum Home-Bildschirm“ → Hinzufügen. Kassensturz ab jetzt
  **immer vom Home-Bildschirm** öffnen. Mit dem neuen Passwort anmelden; fragt das iPhone „Passwort sichern?“: Sichern.
- ✓ Du siehst „Willkommen bei Kassensturz“ – tippe „Konto verbinden“ (oder „Später“). Ab jetzt setzt Face ID dein
  Passwort ein.
- ✗ Die Seite lädt nicht: Ist Tailscale am iPhone an? Ist der Mac wach und angemeldet (MacBook: Deckel offen und am
  Strom)? Am Mac `kassensturz check`. Ist dort alles grün und die Seite lädt trotzdem nicht: am Mac
  `kassensturz setup --tcp`.
- ✗ „Dieses Gerät ist für Kassensturz nicht freigegeben.“: Du hast die Adresse auf einem anderen Gerät geöffnet als dem
  iPhone aus Schritt 7. Nimm das iPhone; ein weiteres Gerät erlaubst du am Mac mit `kassensturz geraete hinzufuegen`.
- ✗ Ein Bildschirm erklärt, warum Kassensturz gesperrt ist: Dort steht, was zu tun ist.

### 13. Freigabe für Kassensturz (iPhone)

- **Tun:** Nach „Konto verbinden“ → DKB → „DKB ist eingerichtet“ (oder jederzeit: Konten → Bankverbindungen → DKB) →
  „Lesezugriff bei der Bank erlauben“ → „Weiter zur DKB“ → Passwort bestätigen, falls Kassensturz fragt → „Zur DKB“ →
  bei der DKB anmelden → in der DKB-App bestätigen → danach Kassensturz wieder vom Home-Bildschirm öffnen.
- ✓ Nach ein paar Minuten erscheinen deine DKB-Konten und Umsätze. Die DKB liefert beim ersten Mal meist nur 90 Tage;
  ältere Umsätze holst du per CSV (Schritt 15). Ab jetzt ruft Kassensturz alle 6 Stunden selbst ab.
- ✗ Die DKB-App zeigt einen Betrag oder einen Empfänger: **ablehnen**, dann in Kassensturz die Notfall-Sperre
  (Zahnrad → Sicherheit → „Notfall-Sperre auslösen“).

### 14. Mitteilungen und iPhone-Schutz

**Tun:**

1. In Kassensturz: Zahnrad (oben rechts) → Mitteilungen → „Mitteilungen auf diesem Gerät“ an → Mitteilungen
   erlauben → Passwort bestätigen, falls Kassensturz danach fragt.
2. iPhone-Einstellungen → Mitteilungen → Kassensturz → Vorschauen zeigen: **„Wenn entsperrt“**.
3. iPhone-Einstellungen → Face ID & Code → **Schutz für gestohlene Geräte**: an.

- ✓ „Probe-Mitteilung senden“ bringt eine Mitteilung „So sehen Mitteilungen aus“.

---

## Teil 5: Wenn du magst

### 15. Kreditkarte, ältere Umsätze und Trade Republic (CSV)

Das geht am einfachsten direkt am iPhone. Am Mac öffnet sich Kassensturz nicht (dort steht „Dieses Gerät ist für
Kassensturz nicht freigegeben.“ – das ist richtig so).

**Tun:**

1. DKB: am iPhone in Safari banking.dkb.de öffnen → Konto oder Karte → Umsätze → Zeitraum wählen → als CSV
   herunterladen und in „Dateien“ sichern.
2. Trade Republic: in der App unter Profil den Transaktionsexport als CSV anfordern und in „Dateien“ sichern.
3. In Kassensturz: Zahnrad → Import & Export → CSV-Datei wählen.

- Am Mac geladen? Per AirDrop ans iPhone (in „Dateien“ sichern), dann weiter mit Punkt 3.
- ✓ Kassensturz meldet, wie viele Buchungen neu sind. Doppelte überspringt es; bei Trade Republic rechnet es das Depot
  selbst aus. Für einen neuen Stand einfach einen neuen Export hochladen.

### 16. Apple Pay

**Tun:**

1. In Kassensturz: Zahnrad → Apple Pay → „Link erstellen“ (oder „Link erneuern“, falls schon einer besteht) → Passwort
   bestätigen → „Link kopieren“. **Er erscheint nur dieses eine Mal.**
2. App Kurzbefehle → Automation → „+“ → **Wallet** (bei älteren iOS-Versionen „Transaktion“) → deine Karten wählen →
   „Sofort ausführen“.
3. Aktion **„Inhalte von URL abrufen“**: URL = dein Link, Methode **POST**, Anfragetext **JSON** mit drei Textfeldern.
   Die Namen genau so abtippen: `amount`, `merchant`, `card`. Als Wert jeweils über „Kurzbefehleingabe“: Betrag,
   Händler und Karte oder Ausweis. (Die fett gedruckten Wörter findest du genau so in der App Kurzbefehle.)

- ✓ Deine nächste kontaktlose Zahlung erscheint sofort als „vorgemerkt“.
- ✗ Nichts kommt an: Ist Tailscale am iPhone an (am besten „VPN On Demand“)? Ist der Mac wach – beim MacBook: Deckel
  offen und am Strom?

### 17. Umstiegs-Liste abhaken (nur wenn du Kassensturz schon benutzt hast)

- **Tun:** `kassensturz umstieg` zeigt die Liste, zum Beispiel: im DKB-Banking Passwort und PIN ändern, alte
  Sicherungsdateien löschen. Erledige die Punkte, dann `kassensturz umstieg erledigt`; es fragt jeden Punkt einzeln
  (ja/nein).
- ✓ „Alle Punkte erledigt.“ Bis dahin ist die Selbstprüfung rot, die App zeigt einen Hinweis und erinnert dich einmal
  pro Woche.

### 18. Belege aus deinem Yahoo-Postfach (etwa 10 Minuten)

Kassensturz ordnet dann Kaufbelege von Amazon, PayPal, Apple & Co. deinen Buchungen zu. Ein eigenes kleines
Programm, das **Belege-Programm**, schaut dafür alle 30 Minuten in dein Postfach. Es **kann nur lesen**: Es sendet
nichts, löscht und verschiebt nichts und markiert nichts als gelesen. Es braucht ein **App-Passwort** von Yahoo. Das
ist ein zweites Passwort nur dafür, nicht dein normales Yahoo-Passwort, und du kannst es jederzeit wieder löschen.

**Tun – das App-Passwort bei Yahoo holen (Mac, Safari):**

1. `login.yahoo.com` öffnen und mit deinem Yahoo-Konto anmelden.
2. Oben rechts auf deinen Namen oder dein Bild → **Kontoinformationen**.
3. Links **Kontosicherheit** wählen. Fragt Yahoo noch einmal nach deinem Passwort oder einem Code: eingeben.
4. Weiter unten **„App-Passwort generieren“** wählen (bei manchen Konten heißt es „App-Passwörter verwalten“ und
   steht unter „Weitere Möglichkeiten zum Anmelden“).
5. Als Namen `Kassensturz` eintippen → **Passwort generieren**.
6. Yahoo zeigt 16 Buchstaben. **Kopieren** (⌘ + C) und das Fenster offen lassen. Yahoo zeigt sie nur dieses eine Mal.

- ✗ Yahoo bietet kein App-Passwort an: zuerst unter Kontosicherheit die **Bestätigung in zwei Schritten** einschalten,
  dann weiter mit Punkt 4.

**Tun – im Terminal (Mac):**

7. `kassensturz yahoo einrichten` eintippen, Enter.
8. Bei „Deine Yahoo-Adresse“: deine Adresse, z. B. `max.muster@yahoo.de`, Enter.
9. Bei „App-Passwort von Yahoo“: einfügen (⌘ + V), Enter. Es erscheint beim Einfügen nicht; das ist richtig so.

- ✓ „Die Anmeldung klappt, und Yahoo hat das Postfach nur zum Lesen geöffnet.“ Danach „Das App-Passwort liegt jetzt
  im geschützten Ordner des Belege-Programms.“ und nach höchstens einer Minute der erste Abruf, z. B. „Letzter
  Abruf: … · 3 neue Belege.“
- Wo das App-Passwort liegt: in einer Datei, die nur das Belege-Programm lesen darf
  (`~/Library/Application Support/Kassensturz-Abholer/app-passwort`), **nicht** im Schlüsselbund. Kassensturz selbst
  kommt an diesen Ordner nicht heran, und das Belege-Programm nicht an den Schlüsselbund – so hält keines der beiden
  Programme beide Geheimnisse. Hattest du die E-Mail-Belege schon mit einer älteren Version eingerichtet, sagt dir
  `kassensturz setup` (oder `kassensturz check`), dass du das App-Passwort einmal neu eingeben sollst: einfach
  `kassensturz yahoo einrichten` (ab Punkt 7); das alte im Schlüsselbund wird dabei gelöscht.
- ✓ Danach das Yahoo-Fenster schließen. Das App-Passwort musst du dir nicht merken und nirgends aufschreiben.
- ✗ „Yahoo hat die Anmeldung abgelehnt“: Adresse vertippt oder beim Kopieren etwas vergessen. Bei Yahoo ein neues
  App-Passwort generieren (das alte dort löschen) und `kassensturz yahoo einrichten` noch einmal (ab Punkt 7).
- ✗ „Das Belege-Programm ohne Sandbox einrichten?“: Die Sandbox lässt das Belege-Programm nur mit Yahoo sprechen und
  nur in seinen Beleg-Ordner schreiben. Sie hat auf deinem Mac nicht geklappt. Mit `nein` passiert nichts; mit `ja`
  läuft es ohne sie (es kann trotzdem nur lesen), die Selbstprüfung zeigt das gelb an.

**Wichtig:** Das App-Passwort gibst du **nur hier im Terminal** ein. Kassensturz in der App fragt nie danach; es gibt
dort kein Feld dafür. Fragt dich eine Seite oder eine Mail nach diesem Passwort, ist das Betrug.

**Später:** `kassensturz yahoo status` zeigt, wann das Belege-Programm zuletzt abgerufen hat; `kassensturz yahoo jetzt` ruft
sofort ab. **Entfernen:** `kassensturz yahoo entfernen` (löscht den Hintergrunddienst, die Datei mit dem App-Passwort
samt Ordner und ein altes App-Passwort im Schlüsselbund, falls noch eins da ist), dann bei Yahoo unter
Kontosicherheit → App-Passwörter den Eintrag „Kassensturz“ löschen.

---

## Wenn etwas nicht klappt

Fast immer hilft zuerst `kassensturz check`: Bei jedem ✗ oder `?` steht nach dem Pfeil (→), was zu tun ist, und
darunter nach „Befehl:“ der Befehl dafür, wenn es einen gibt („Details:“ nennt Technisches für Nachfragen; jede
Prüfung einzeln zeigt `kassensturz check --alle`). Danach kannst du Schritt 7 einfach wiederholen.

| Was du siehst | Was du tust |
|---|---|
| Ein Doppelklick auf eine `.command`-Datei öffnet ein Textprogramm oder meldet fehlende Rechte | Im Terminal `bash ` tippen, die Datei hineinziehen, Enter. |
| `zsh: command not found: kassensturz` | Ein neues Terminal-Fenster öffnen. Klappt es dann immer noch nicht: `~/.local/bin/kassensturz` statt `kassensturz`. |
| „FileVault ist aus“ | Schritt 1, danach Schritt 7 wiederholen. |
| `bash: …: Operation not permitted` | Systemeinstellungen → Datenschutz & Sicherheit → Dateien und Ordner → Terminal → Downloads an. Danach Schritt 7 wiederholen. |
| „Tailscale fehlt“ oder ein Hinweis zu MagicDNS oder HTTPS | Schritte 2 und 3, danach Schritt 7 wiederholen. |
| „Tailscale läuft nicht“ | Die App Tailscale öffnen (Programme → Tailscale), die Systemerweiterung erlauben, falls macOS fragt, und anmelden. Danach Schritt 7 wiederholen. |
| „Du hast die App-Store-Version von Tailscale“ | Die App-Store-Version löschen, die von tailscale.com/download installieren, anmelden, Schritt 7 wiederholen. |
| Das iPhone steht in login.tailscale.com auf „Needs approval“ | Beim iPhone auf die drei Punkte (…) → „Approve“ (Schritt 4). |
| „Es gibt noch keine freigegebene Version von Kassensturz“ | Auf GitHub ist noch keine Version freigegeben. Öffne https://github.com/marcosthn01/kassensturz/releases/new?tag=v1.0.0&target=main&title=Kassensturz%201.0.0, melde dich bei GitHub an und tippe „Publish release“. Dann das Installationsprogramm noch einmal starten (Schritt 7). |
| „Ein Programmteil ließ sich auf diesem Mac nicht installieren“ | Schritt 7 noch einmal. Klappt es wieder nicht: Die Einzelheiten stehen in `~/.config/kassensturz/installation.log`; schick sie dem, der dir bei Kassensturz hilft (darin stehen keine Passwörter). |
| Git fragt nach „Username“ und „Password“ für github.com | Das Projekt ist auf GitHub privat. Benutzername: dein GitHub-Name. Passwort: **nicht** dein GitHub-Passwort, sondern ein Zugangs-Token: github.com → Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token → nur das Repository `kassensturz`, Berechtigung Contents: Read-only. Den Token einfügen (er bleibt unsichtbar), Enter. |
| „Ohne Sandbox weitermachen?“ | Die Sandbox ist eine Schutzhülle: Kassensturz kommt dann nicht an deine übrigen Dateien (Browser-Anmeldungen, SSH-Schlüssel). Sie hat auf deinem Mac nicht geklappt; den Grund nennt die Zeile darüber. `nein` = du wartest auf eine korrigierte Version (Update) und versuchst es danach; ein schon laufendes Kassensturz läuft so lange weiter wie bisher. `ja` = sofort nutzbar, gelb in der Selbstprüfung, später mit `kassensturz setup` wieder an (sobald die Sandbox klappt); bleib bis dahin auf diesem Mac nicht dauerhaft im Browser bei Broker oder PayPal angemeldet. |
| ✗ oder `!` bei Tailnet Lock in `kassensturz check` | Tailnet Lock einschalten (Schritt 5); danach wird es von selbst grün. Hattest du „ohne Tailnet Lock“ gewählt, löscht `kassensturz check` diese Entscheidung, sobald Tailnet Lock an ist, und sagt dir das. Geht Tailnet Lock bei dir nicht: `kassensturz setup` und bei „Ohne Tailnet Lock weitermachen?“ `ja`. |
| `?` bei Enable-Banking-Application: „Enable Banking war gerade nicht erreichbar“ | Hat dein Mac Internet? Später noch einmal `kassensturz check`. |
| „Kassensturz antwortet noch nicht“ | Ein paar Minuten warten, dann `kassensturz check`. Hilft das nicht: Schritt 7 wiederholen. Was schiefging, steht in `~/Kassensturz-Daten/logs/launchd.log` (ohne Passwörter und IBANs). |
| Das iPhone erreicht Kassensturz unterwegs nicht | Deckel offen? Ein zugeklapptes MacBook schläft; lass es aufgeklappt und am Strom. Tailscale am iPhone an? Der Mac muss wach und angemeldet sein (Tabelle unten: Ruhezustand). |
| Die Seite lädt am iPhone nicht, obwohl `kassensturz check` grün ist | Am Mac `kassensturz setup --tcp`. |
| „Dieses Gerät ist für Kassensturz nicht freigegeben.“ (zum Beispiel am Mac in Safari) | Kassensturz auf dem iPhone öffnen. Ein weiteres eigenes Gerät erlaubst du am Mac: `kassensturz geraete hinzufuegen`. |
| Kassensturz läuft nach einem Neustart des Macs nicht | Am Mac anmelden (Kassensturz startet erst mit deiner Anmeldung). Systemeinstellungen → Allgemein → Anmeldeobjekte → bei „Im Hintergrund erlauben“ Kassensturz bzw. „python“ einschalten. Dann `kassensturz check`. |
| „Im Programmordner wurde etwas verändert“ (beim Update) | Schritt 7 wiederholen und bei „Programm neu laden (deine Daten bleiben)?“ Enter (= ja). Danach das Update noch einmal. |
| Die Selbstprüfung meldet „Neues Gerät in deinem Tailscale“ | Ist es deins und soll es Kassensturz öffnen: `kassensturz geraete hinzufuegen`. Sonst in login.tailscale.com entfernen. |
| „Belege aus dem Yahoo-Postfach“ ist gelb | `kassensturz yahoo status` zeigt den Grund. Hat Yahoo das App-Passwort abgelehnt (z. B. weil du es dort gelöscht hast) oder fehlt es nach einem Update: neues App-Passwort generieren und `kassensturz yahoo einrichten` (Schritt 18). „Seit über 2 Stunden kein Abruf“ heißt meist: Der Mac hat geschlafen (Deckel zu?) oder du warst abgemeldet. |

**Was die Einrichtung mit `[ändern]` markiert:**

| Einstellung | Wo am Mac |
|---|---|
| Firewall an | Systemeinstellungen → Netzwerk → Firewall |
| Passwort **sofort** nach Bildschirmschoner oder Display aus | Systemeinstellungen → Sperrbildschirm |
| Automatische Anmeldung aus, Gastbenutzer aus, keine weiteren Benutzer | Systemeinstellungen → Benutzer:innen & Gruppen |
| Kein Ruhezustand am Strom, wenn das Display aus ist | Systemeinstellungen → Batterie → Optionen (am Desktop-Mac: Energie). Beim MacBook zusätzlich: aufgeklappt lassen – zugeklappt schläft er trotzdem. |
| Time-Machine-Backup verschlüsselt | Time-Machine-Einstellungen: Platte entfernen und mit „Backup verschlüsseln“ neu hinzufügen |

---

## Später

- **MacBook:** aufgeklappt und am Strom lassen; das Display darf ausgehen. Zugeklappt schläft er, dann erreichst du
  Kassensturz unterwegs nicht, und es gibt keinen Abruf und keine Sicherung.
- **Von selbst:** Kassensturz ruft alle 6 Stunden ab und schreibt jeden Tag nach 3 Uhr eine verschlüsselte Sicherung
  nach `~/Kassensturz-Sicherungen`, solange der Mac läuft. Seltener oder gar nicht von selbst abrufen: Konten →
  Bankverbindungen → „Abrufen“.
- **Alle 180 Tage:** die Bankfreigabe erneuern. Kassensturz erinnert dich 14 Tage vorher; dann Konten →
  Bankverbindungen → DKB → „Lesezugriff erneuern“. **Nur dann.** Eine Aufforderung zu einem anderen Zeitpunkt kommt nicht von
  Kassensturz.
- **Tailscale** meldet sich am Mac nach einiger Zeit ab (Key expiry). Kassensturz warnt 14 Tage vorher; dann in der
  Tailscale-App am Mac neu anmelden.
- **Updates, einmal im Monat:** Finder → ⌘ + ⇧ + G → `~/Kassensturz-Programm` → `update-mac.command` öffnen (oder im
  Terminal `kassensturz update`). Es zeigt dir zuerst den Text des Update-Autors aus `CHANGES.txt` – eingerahmt unter
  „Text des Update-Autors zu vX.Y.Z (nicht geprüft):“, jede Zeile hinter „│“; das ist fremder Text, kein Ergebnis –,
  danach was die Prüfung gefunden hat und als letzte Zeilen ihr Urteil und die Frage. Installiert wird nur, wenn du
  `ja` tippst. Zurück geht es mit `kassensturz update --zurueck`. Hast du 60 Tage nicht nachgeschaut, erinnert
  dich `kassensturz check` mit einem Tipp (`i`).
- **Notfall** (iPhone weg, DKB-App zeigt einen Betrag, „Kassensturz“ fragt nach PIN oder TAN): Tabelle im
  [Sicherheitsmodell, Abschnitt 1.5](security-model.md). Am Mac: `kassensturz notfall`.
- **Neues iPhone:** dort Tailscale mit demselben Konto anmelden. Steht beim iPhone in login.tailscale.com „Needs
  approval“: auf die drei Punkte (…) → „Approve“. Dann am Mac `kassensturz geraete hinzufuegen`, danach die
  Schritte 12 und 14.
- **Passwort vergessen:** am Mac `kassensturz reset-password`. Danach `kassensturz auto-entsperren an`,
  `kassensturz bank --neuer-schluessel` und die Schritte 10, 11 und 13 mit einer neuen Application.
- **Yahoo-Belege:** Das Belege-Programm schaut alle 30 Minuten nach, solange der Mac wach ist und du angemeldet bist. Ein
  neues App-Passwort (z. B. nach dem Löschen bei Yahoo): `kassensturz yahoo einrichten`.
- **Entfernen:** `uninstall-mac.command` im Programmordner. Deine Daten bleiben, außer du tippst `löschen`. Das
  Belege-Programm für Yahoo und die Datei mit seinem App-Passwort gehen mit; das App-Passwort löschst du dann noch bei
  Yahoo. Zum Schluss fragt es „Auch das Hilfsprogramm uv und seinen Zwischenspeicher entfernen?“ – Enter (= ja), wenn du
  uv sonst nicht benutzt.
