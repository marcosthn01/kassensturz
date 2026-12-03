# Kassensturz redesign – design specification

**Status:** final, ready for implementation · 2026-12-01
**Concept:** „Klartext – eine Geldfrage pro Bildschirm" (winner), plus the grafts both judges named from „Klarsicht" (Apple Native) and „Instrument".
**Audience:** the engineers who build it, several in parallel. This document is English. Every string a user can see is written in German (informal „du") and is final copy: use it verbatim.

Keywords: **MUST** = required for acceptance. **SHOULD** = expected unless a measured reason says otherwise. **[P2]** = later phase, do not build now.

Precedence: this spec > `docs/ui-guide.md` (rewritten by the foundation package to match this spec) > the concept texts.

References (all read-only):

| What | Where |
|---|---|
| Token file verified in Chromium in all 6 light/dark × `data-theme` combinations (superseded by §3.1, which merges it with Dynamic Type and legacy aliases) | `/tmp/claude-0/-home-user/f09df138-4bd8-52d4-90f8-ce3880972b2f/scratchpad/design/tokens-apple-native.css` |
| 390 px mock of the old Klarsicht Übersicht. Use it as a look reference for hero, glass tab bar and inset groups only. Its section order and its person glyph are **not** the spec. | `…/scratchpad/design/mock-start.html`, `mock-start-light.png`, `mock-start-dark-full.png` |
| Current app at 390 px, light and dark | `…/scratchpad/tools/baseline/*.png` |
| Demo server (password `kassensturz-test`) | `…/scratchpad/tools/serve-demo.sh <port> [repo-dir]` |
| Screenshots + console errors | `NODE_PATH=$(npm root -g) node …/scratchpad/tools/shots.js <port> <outdir> mobile\|desktop\|both light\|dark\|both <route…>` |
| Chart rules | dataviz skill (form heuristic, palette, marks, interaction). Palette re-validated for this spec, §3.4. |

Hard constraints (repeated so nobody has to look them up): German UI with „du"; mobile first (iPhone PWA on the home screen); desktop must keep working; free resources only; **no SF Symbols** (own inline SVGs in Lucide style, ISC notice in the repo); **no runtime CDN or external request** of any kind; system font stack only; vanilla ES modules, no framework, no build step; dataviz rules for every chart; text contrast ≥ 4.5:1, meaningful graphics ≥ 3:1; visible focus; reduced motion respected.

---

## 1. Principles and the „at a glance" contract

### 1.1 Principles

1. **One screen, one money question, answered above the fold.** Every root tab opens with exactly one hero number and one permanent plain-German line that explains it. Everything else is ordered by importance below.
2. **Calm, Apple-grade surfaces.** Page `#F2F2F7` (true black in dark mode), flat white cards with no border and no shadow, the system font (SF Pro on Apple devices). Glass (blur) only on chrome that floats: tab bar, collapsed nav bar, title-row buttons, popovers, toasts. Content is always opaque.
3. **One meaning per colour.**
   - The tint (blue) only means „you can tap this". Non-tappable things are never blue: meters are graphite (W07: fill
     `--data-ink` on `--data-track`, warn/over keep their colours), step numbers grey, the test-copy pill grey, every
     settings icon tile grey. Chart lines stay blue as data marks; the Hilfe says „In Diagrammen zeigt Blau nur Werte."
   - Status colours (green, amber, red) only mean state, and always come with a glyph and a word.
   - The 8 category colours only mean identity, and only appear in the category avatar.
   - Data marks follow §4.13: a single magnitude series is blue (`--chart-line`), an emphasised mark is graphite, context is light grey.
   - Expenses are in normal ink. Income is green with „+". Red text is reserved for a balance below zero and an overspent budget.
4. **At most one filled button per screen or sheet.** It sits in the lower half of the screen or in the sheet footer. All other actions are tinted secondary buttons, plain text buttons or 44 px round buttons in the title row.
5. **Progressive disclosure with a fixed depth.** Overview lists show 3–5 rows, then „Alle". Depth is always tab → detail page → sheet, never deeper. Edits happen in sheets, so nobody loses their place.
6. **Same period, same numbers.** Übersicht, Ausgaben, Budgets and Rückblick all use the same period: the Gehaltsmonat (e.g. 27. Nov. – 23. Dez.) when a salary is detected, else the calendar month or the user's Stichtag. Nobody ever sees two different „ausgegeben" figures for „this month".
7. **No jargon.** One word per concept (§1.4). Technical words (PSD2, FinTS, VAPID, Mandatsreferenz) hide behind „Andere Methode" or „Details".
8. **Explain in place.** A permanent explain line under every hero, footers under groups, an adaptive subtitle under every large title (§4.4). No coach marks, no carousels, no tip cards that disappear before they are read.
9. **Thumb first.** Every target is at least 44 × 44 pt. The tab bar floats at the bottom. Primary actions sit low. Sheets have fixed detents and a visible close control.
10. **Accessible and private by construction.** Measured contrast (§3.4), visible focus, reduced motion, reduced transparency and increased contrast swap tokens, Dynamic Type on iOS, a table view for every chart. The web app loads nothing from anyone else's server.

### 1.2 The Übersicht contract (MUST, enforced in code)

**Section order is fixed:**

1. Attention rows (only when a connection needs a login or failed)
2. Hero „Noch frei bis zum Gehalt"
3. Prognose card
4. „Nächste 7 Tage"
5. „Hinweise"
6. „Einrichten" (only while setup is incomplete)
7. „Budgets" (only when budgets exist)
8. „Konten"
9. Trust line

**Caps come from the backend, not from page code** (`GET /api/overview`, §7.3):

| Block | Cap |
|---|---|
| „Nächste 7 Tage" | next 7 days, ≤ 5 rows; „Alle" opens the Prognose detail |
| „Hinweise" | ≤ 2 rows; „Alle N" opens `#/start/hinweise` |
| „Budgets" | only budgets that are „wird knapp" or „überschritten", ≤ 2 rows; otherwise one summary row |
| „Konten" | exactly 2 rows: Alltagskonten (expands inline) and the most relevant Sparziel (if any) |

**Above the fold.** At 390 × 844 the content area runs from y = 59 to the top of the tab bar at y = 756. In the steady state (real accounts, setup done, nothing broken), this MUST be visible without scrolling:

- the large title and subtitle,
- the complete hero (label, number, status, explain line, „Wie rechnet Kassensturz das?"),
- the whole Prognose card,
- the „Nächste 7 Tage" header and at least 2 full rows.

With the demo pill shown, at least 1 full row of „Nächste 7 Tage" MUST be visible.

**Length.** The whole page in demo state MUST be ≤ 1,950 px tall at 390 px. Today it is about 6,500 px.

**Five-second test (acceptance gate for the whole redesign).**

1. Show the Übersicht with demo data for 5 seconds to someone who has never seen the app.
2. Ask three questions:
   - „Wie viel kannst du noch ausgeben?"
   - „Reicht es bis zum Gehalt?"
   - „Wo würdest du ein Abo kündigen?"
3. The redesign passes when 4 of 5 people answer all three correctly.

### 1.3 Visual grammar: three rules a newcomer can learn

These are stated once in Einstellungen › „So funktioniert Kassensturz" and applied everywhere:

1. **„Blau heißt: Hier kannst du tippen."** Tint only on buttons, links, active tab, switches, focus.
2. **„Ein Symbol mit einem Wort zeigt einen Zustand."** ✓ „Reicht bis zum Gehalt", ! „wird knapp", ! „Es fehlen 320 €". Never colour alone.
3. **„Ein Pfeil › heißt: Dahinter gibt es mehr."** A chevron means the row opens a page. A row without a chevron opens a sheet on top.

Also (as §1.1.3): an amount with „−" in normal ink is money out, a green amount with „+" is money in, a grey amount is
not counted (for example money between your own accounts). Red text appears only for a balance below zero and an
overspent budget; „mehr/weniger als üblich" is never red (warning or `--ink-2`, §5.6). The Hilfe footer says exactly this.

### 1.4 Vocabulary (one word per concept)

| Concept | Say in the UI | Never say |
|---|---|---|
| Money free until salary | „Noch frei" (hero label „Noch frei bis zum Gehalt am 23. Dez.") | Frei verfügbar, freies Einkommen |
| Income minus expenses of a period | „Bilanz" (tile, Verlauf column, Rückblick „Bilanz im November", explain „Rein minus raus.") (W04) | Übrig, Überschuss |
| What is left of a budget | „übrig" – only here („noch 122 € übrig") | |
| The period | „Gehaltsmonat" (salary mode), „Monat" (calendar mode); „Zeitraum" only on the settings page | Periode |
| Everyday accounts (`include_liquid`) | „Alltagskonten" | liquide Konten |
| Tagesgeld and other savings | „Rücklagen" | |
| Sum of outgoing contracts | „Feste Kosten" | Fixkosten |
| Spending outside contracts | „Flexible Ausgaben" | variable Ausgaben |
| Category (both levels) | „Kategorie"; „Unterkategorie" only inside the picker | Bereich |
| Transfer between own accounts | „Zwischen deinen Konten"; the short form „Eigene Konten" in a booking row's meta (SW-12) | Umbuchung (only in one settings footer explaining it) |
| Insights | „Hinweise" | Insights, Alarme |
| Average | „üblich" in sentences; „Ø" only in table headers and the chart reference line | Durchschnitt |
| Savings rate | „35 % gespart" | Sparquote |
| Joint account | „Gemeinschaftskonto"; badge „Gemeinsam" | Partnerkonto |
| Pending booking | „vorgemerkt" | ausstehend, pending |
| Excluded booking | „nicht mitgezählt" | ausgeschlossen |
| Connections | „Bankverbindungen" (list title), „Verbindung" (one) | Connector, Konnektor |
| Ignored contract | „Das ist kein Vertrag" | ignoriert |
| Capital income allowance | „steuerfrei (Sparer-Pauschbetrag)" | Freistellungsauftrag |
| Notice period | „Kündigungsfrist", „Spätestens kündigen bis" | |
| Reserve for non-monthly contracts | „Rücklage für Jahresverträge" | Sinking Fund |
| Balance alarm | „Kontowecker" | |
| Puffer | „Puffer" plus the footer „Betrag, unter den deine Alltagskonten nie fallen sollen. Er wird von ‚Noch frei' abgezogen." | |

### 1.5 Numbers, dates, text

- **Euros.**
  - Whole euros in sentences, stat tiles, section headers and axis ticks: „1.991 €".
  - Cents in list rows, the hero and sheets: „6.374,14 €".
  - Formatting:
    - Minus is U+2212 „−". Only income carries „+".
    - A non-breaking space goes before „€" and before „%".
    - ≥ 10.000 on axes becomes „28 Tsd. €".
- **Dates.** Use `Intl.DateTimeFormat("de-DE", {day: "numeric", month: "short"})`, which gives „23. Dez.", „4. März", „1. Juni".
  - Add the year only when it is not the current year: „23. Dez. 2025".
  - Within ±7 days, write the date relatively: „heute", „morgen", „übermorgen", „in 3 Tagen", „gestern", „vor 3 Tagen".
  - Weekdays: „Mi." in text, „MI" in date tiles.
  - Periods: „27. Nov. – 23. Dez." (en dash with spaces).
  - Times: „9:12".
- **Sentences.**
  - Short, concrete, friendly. No exclamation marks.
  - Never an English word in the UI. The only exceptions are product names (DKB, Trade Republic, Apple Pay).
  - Questions to the user end with „?", for example „Ist das dein Gehalt?".
- **Hyphenation.** Set `lang="de"` on `<html>` and `hyphens: auto` on large titles and hero labels. Long German compounds must never overflow at 390 px.

---

## 2. Navigation and information architecture

### 2.1 Tab bar: five tabs, one question each

| # | Label | Icon inactive / active (own SVG) | Route | Question the tab answers |
|---|---|---|---|---|
| 1 | **Übersicht** | `house` / `house.fill` | `#/start` | „Wie viel kann ich bis zum Gehalt noch ausgeben?" |
| 2 | **Buchungen** | `list` / `list.fill` | `#/buchungen` | „Was ist auf meinen Konten passiert?" |
| 3 | **Ausgaben** | `chart` / `chart.fill` | `#/ausgaben` | „Wofür geht mein Geld drauf – und halte ich meine Budgets ein?" |
| 4 | **Verträge** | `doc` / `doc.fill` | `#/vertraege` | „Was wird regelmäßig abgebucht – und wie komme ich raus?" |
| 5 | **Konten** | `wallet` / `wallet.fill` | `#/konten` | „Was habe ich wo – und ist alles verbunden?" |

- The „Mehr" tab is gone.
- „Analyse" is renamed „Ausgaben".
- Budgets live inside Ausgaben.
- Vermögen is the hero of Konten.
- Connecting real accounts starts on the Konten tab, where a newcomer looks for it.

### 2.2 Title-row buttons

- **Gear** (`gear`, aria-label „Einstellungen") sits at the top right of **every root tab**, always in the same place. It opens `#/einstellungen` (§2.6).
  - When a connection needs a login, the gear shows an 8 px dot in `--critical`. Its aria-label becomes „Einstellungen – 1 Bankverbindung braucht eine Anmeldung".
  - The dot is never the only signal: Übersicht and Konten also show an attention row (§4.22).
- **Plus** sits left of the gear, only where something can be added:
  - Buchungen: „Buchung von Hand eintragen" (sheet; W19: says that the bank's bookings come by themselves)
  - Verträge: „Vertrag hinzufügen" (sheet)
  - (Konten has no plus: the page already shows the row „Konto verbinden", W19.)
- At most two buttons per title row.
- At ≥ 1000 px the gear is hidden (the sidebar has „Einstellungen"). The plus stays.

### 2.3 Routes

The router (`app.js`) maps a hash path to a page module. **Patterns are matched in this order; the first match wins.** `:id` matches digits only, `:month` matches `YYYY-MM`.

| Route pattern | Module (`pages/…`) | CSS file loaded | Tab highlighted | Back button |
|---|---|---|---|---|
| `start` | `start.js` | `start.css` | Übersicht | – |
| `start/prognose` | `prognose.js` | `start.css` | Übersicht | „‹ Übersicht" |
| `start/hinweise` | `hinweise.js` | `start.css` | Übersicht | „‹ Übersicht" |
| `buchungen` (query: `q, account, category, tag, kind, start, end, merchant, contract, tx`) | `buchungen.js` | `buchungen.css` | Buchungen | – |
| `ausgaben` (query: `p` = period offset ≤ 0, or `month=YYYY-MM`; `accounts`) | `analyse.js` | `analyse.css` | Ausgaben | – |
| `ausgaben/kategorie/:id` (query: `p`, `accounts`) | `analyse.js` | `analyse.css` | Ausgaben | „‹ Ausgaben" |
| `ausgaben/budgets` (query: `edit=<category_id>`, `new=1`) | `budgets.js` | `budgets.css` | Ausgaben | „‹ Ausgaben" |
| `ausgaben/rueckblick/:month` | `rueckblick.js` | `analyse.css` | Ausgaben | „‹ Ausgaben" |
| `vertraege` (query: `seg=out\|in\|ended`, `sort=kategorie\|datum\|preis`, `filter=abos`) | `vertraege.js` | `vertraege.css` | Verträge | – |
| `vertraege/:id` (fragment-like query `focus=preis` scrolls to the price card) | `vertraege.js` | `vertraege.css` | Verträge | „‹ Verträge" |
| `konten` | `vermoegen.js` | `vermoegen.css` | Konten | – |
| `konten/verbindungen` (query: `login=<connection_id>`, `edit=<id>`) | `verbindungen.js` | `verbindungen.css` | Konten | „‹ Konten" |
| `konten/verbinden` (query: `bank=dkb\|traderepublic\|…`) | `verbindungen.js` | `verbindungen.css` | Konten | „‹ Konten" |
| `konten/ziel/neu` | `ziele.js` | `vermoegen.css` | Konten | „‹ Konten" |
| `konten/ziel/:id` | `ziele.js` | `vermoegen.css` | Konten | „‹ Konten" |
| `konten/:id` | `konto.js` | `vermoegen.css` | Konten | „‹ Konten" |
| `einstellungen` | `mehr.js` | `mehr.css` | (modal, §2.6) | „Fertig" |
| `einstellungen/konten` · `/kategorien` (query `tab=regeln`) · `/import` · `/berechnung` · `/angaben` · `/sicherheit` · `/hilfe` | `mehr.js` | `mehr.css` | (modal) | „‹ Einstellungen" |
| `einstellungen/mitteilungen` | `mitteilungen.js` | `mehr.css` | (modal) | „‹ Einstellungen" |
| `einstellungen/applepay` | `verbindungen.js` | `verbindungen.css` | (modal) | „‹ Einstellungen" |

- A module selects its stylesheet with `export const css = "start"` (a string = the name of the CSS file in `pages/`). `export const css = true` keeps meaning „`pages/<module>.css`". Each CSS file is loaded once.
- `konten/ziel/neu` is handled by `ziele.js`: it calls `render` imported from `./vermoegen.js` (same package) to draw the Konten page, then opens `openGoalSheet(null)` on top. This is the deep link that the Übersicht uses.
- `konten/verbinden` renders the Bankverbindungen list and opens the connect assistant (§5.12) on top. Closing the assistant replaces the route with `#/konten/verbindungen`.

### 2.4 Redirects (old links keep working)

Redirects use `history.replaceState` (no extra history entry) and keep the query string unless a column says otherwise.

| Old | New |
|---|---|
| `#/` and `#` | `#/start` |
| `#/analyse` | `#/ausgaben` (`month=YYYY-MM` is kept and means „the period whose label month is YYYY-MM", §7.2) |
| `#/analyse/kategorie/:id` | `#/ausgaben/kategorie/:id` |
| `#/budgets` | `#/ausgaben/budgets` |
| `#/vermoegen` | `#/konten` |
| `#/mehr` | `#/einstellungen` |
| `#/mehr/konten` · `/kategorien` · `/import` | `#/einstellungen/konten` · `/kategorien` · `/import` |
| `#/mehr/einstellungen` | `#/einstellungen/berechnung` |
| `#/mehr/verbindungen` | `#/konten/verbindungen` |
| `#/mehr/applepay` | `#/einstellungen/applepay` |
| `#/prognose` | `#/start/prognose` |
| `#/hinweise` | `#/start/hinweise` |
| `#/rueckblick/:month` | `#/ausgaben/rueckblick/:month` |

Unknown routes show the empty state „Seite nicht gefunden" with the button „Zur Übersicht".
A detail page whose object is gone („Konto/Sparziel/Vertrag/Kategorie nicht gefunden", FR4-11) shows only the back
bar (the title stays for screen readers, `.not-found`) and the centred empty state, at the same height on all four.

### 2.5 Navigation behaviour (iOS-like)

**Per-tab stacks.**
- `app.js` remembers the last full path (with query) of each tab in `sessionStorage["ks-tabs"]`. Every storage access is wrapped in try/catch.
- Tapping a tab that is **not** active goes to that tab's remembered path, or to its root if there is none.
- Tapping the **active** tab:
  - on a detail page: go to the root of the tab;
  - on the root: `window.scrollTo({top: 0, behavior})`, with `behavior` = `"smooth"`, or `"auto"` under reduced motion.
- Each root route restores its scroll position when you come back via its tab. Positions are stored in memory per path.

**Back button.**
- The label is the parent's title from §2.3.
- Action: if the previous history entry is the parent path (tracked in `history.state.from`), call `history.back()`. Otherwise call `app.navigate(parent, {replace: true})`.

**Subpages keep their parent tab highlighted.**

**Page transitions [P1].** Use `document.startViewTransition` when it exists and motion is not reduced:

| Transition | Old page | New page |
|---|---|---|
| Push (deeper route) | fades out | `opacity 0→1` + `translateX(24px→0)`, 280 ms, `--ease-spring` |
| Pop (shallower route) | `translateX(0→24px)` + fade out | fades in |
| Tab switch | 180 ms crossfade | 180 ms crossfade |

- Direction comes from comparing the route depth (number of path parts).
- Without the API: instant swap.
- Under reduced motion: a 120 ms opacity crossfade done by CSS.

**Keyboard.**
- While `visualViewport.height < 0.75 × innerHeight`, `app.js` sets `document.documentElement.dataset.keyboard = "open"`. The tab bar then slides out (§4.2), so it never covers a field.

**Refresh without flicker.**
- `app.refresh()` (keep scroll) renders the new page into a detached element. It swaps that element in only when `render()` resolves.
- After 150 ms the old view gets `.is-stale` (`opacity: .5`).
- A first navigation to a page shows that page's skeleton only if loading takes longer than 300 ms.

**Deep links.**
- A hash that arrives while logged out (for example from a push) MUST survive the login screen. `app.js` stores it before `authScreen()` and navigates to it after login.
- `#/buchungen?tx=ID` opens the booking sheet after the list has rendered.

### 2.6 Einstellungen presentation

**Below 1000 px, Einstellungen is a modal page:**
- While the route starts with `einstellungen`, `app.js` sets `document.documentElement.dataset.presentation = "modal"`.
- The tab bar slides out (§4.2).
- Coming from a non-settings route, the view enters with `translateY(100%) → 0` over `--dur-sheet` / `--ease-spring`. Under reduced motion it crossfades in 120 ms.
- The root page has the large title „Einstellungen" and a trailing plain button **„Fertig"** (17/600, `--tint`) instead of the gear.
- „Fertig" calls `app.closeModal()`. It navigates to the path the user was on before entering settings (default `#/start`) and animates out with `translateY(0 → 100%)` over `--dur-dismiss` / `--ease-in`.
- Sub-pages push from the right inside the modal, with back „‹ Einstellungen".

**Rows that point outside the modal leave it.** For example, „Bankverbindungen" → `#/konten/verbindungen`. This is normal navigation, and the tab bar comes back.

**At ≥ 1000 px Einstellungen is a normal page.** The main column renders it, the sidebar row „Einstellungen" is active, and there is no „Fertig".

### 2.7 Desktop and tablet

**At ≥ 1000 px, a sidebar replaces the tab bar (iPadOS style):**
- 260 px wide, background `--bg`, a 0.5 px `--separator` on the right edge.
- Brand row: logo 28 px plus „Kassensturz" (17/700).
- The five tab rows: 44 px high, 20 px icon plus 17/400 label, radius 10. The active row gets a `--tint-soft` background, `--tint` text and the filled icon.
- A flexible spacer, then the row „Einstellungen".
- At the bottom: only the trust line, left-aligned with the link texts (24 px): „Beispieldaten · nichts wird abgerufen" with sample data, else „Aktualisieren" (D21). „Darstellung" lives in Einstellungen.

**Main area.**
- Padding: 24 px top, 32 px sides, 48 px bottom.
- Content is at most 1080 px wide.
- Large titles look the same as on the phone.

**Two-column layouts at ≥ 1000 px:**

| Page | Grid | Left column | Right column |
|---|---|---|---|
| Übersicht | `7fr 5fr`, gap 24 | hero, Prognose, Nächste 7 Tage, and Konten when that lets both columns end closer to the same height (measured after the chart is drawn, W16) | Hinweise, Einrichten, Budgets, Konten otherwise, trust line |
| Ausgaben (≥ 1200 px) | `1fr 380px` | hero, tiles, Nach Kategorien | Budgets, Verlauf (12 periods), Feste Kosten, Einnahmen, Händler |
| Konten (≥ 1200 px) | `1fr 380px` | hero, chart, Wallet | Sparziele, Rücklagen, Verbindungen |

- Buchungen and the Verträge list are a single column, at most 760 px.
- Detail pages and Einstellungen are at most 680 px.

**Between 700 and 999 px.**
- The tab bar stays, centred, at most 520 px wide.
- Content is at most 680 px wide.

**Sheets at ≥ 700 px** become centred dialogs (§4.18).

**Hover (only under `(hover: hover)`):**
- Rows get a `--surface-2` background.
- Buttons get a 6 % darker fill.

### 2.8 Where every Finanzguru feature lives

Nothing is dropped and nothing is maintained twice.

| Feature | Surface (0 taps) | One tap away | In Einstellungen |
|---|---|---|---|
| Noch frei bis zum Gehalt | Übersicht hero | „Wie rechnet Kassensturz das?" sheet (table) | Berechnung: Zeitraum, Puffer, Rücklage |
| Kontostand-Prognose | Übersicht › Prognose card (scrubbable) | `#/start/prognose`: full chart, events, „So rechnet Kassensturz" | – |
| Anstehende Buchungen | Übersicht › „Nächste 7 Tage" (≤ 5) | Prognose › „Bis zum Gehalt fällig" (all); Vertrag › „Demnächst" | – |
| Kontoübersicht / Gesamtsaldo | Übersicht › „Alltagskonten" row (expands inline) | Konten tab (Wallet strips, Vermögen hero) | Konten (what counts, hide, manual accounts) |
| Multibanking (DKB, Trade Republic, PSD2, FinTS, CSV, E-Mail, Apple Pay) | Konten (+); attention rows when broken; Einrichten step 1; demo pill | `#/konten/verbinden` assistant; `#/konten/verbindungen` | „Bankverbindungen" row (→ Konten), Apple Pay, Import & Export |
| Hinweise / Alarme | Übersicht › „Hinweise" (≤ 2) | `#/start/hinweise` (all, dismissable) | Mitteilungen (3 groups, per type) |
| Kontowecker (new) | arrives as Hinweis + push | Konto › „Kontowecker" | Mitteilungen › Kontowecker |
| Monatsrückblick | Hinweis „Dein November im Rückblick" + push | `#/ausgaben/rueckblick/:month`; Ausgaben row in the first week | Mitteilungen › Monatsrückblick |
| Analysen | Ausgaben tab: hero, tiles, ranked categories | Kategorie detail: 6 periods, Unterkategorien, Händler, Buchungen | – |
| Budgets | Übersicht (only at risk); Ausgaben › Budgets block | `#/ausgaben/budgets` (all + one-tap suggestions) | – |
| Sparziele (new) | Übersicht › Konten (≤ 1 row) | Konten › Sparziele → `#/konten/ziel/:id`, sheet to create/edit | – |
| Rücklage für Jahresverträge (new) | Verträge › row under the hero | Rücklage sheet with the list and the switch | Berechnung › „Rücklage von „Noch frei“ abziehen" |
| Notgroschen | Konten › Rücklagen | – | Berechnung › Notgroschen-Ziel |
| Verträge erkennen | Verträge tab | Vertrag detail | – |
| Kündigungsfristen | Verträge › „Jetzt wichtig"; Hinweis + push | Vertrag › Kündigung (preset chips) | – |
| Kündigungsservice | – | Vertrag › „Kündigungsschreiben" sheet: E-Mail, Teilen, Kopieren | Angaben (dein Name, deine Adresse) |
| Preiserhöhung + Sonderkündigungsrecht | Verträge row tag „teurer"; Hinweis | Vertrag › price card with letter button | – |
| Buchungsliste, Suche, Filter, manuelle Buchung | Buchungen tab | Filter sheet; „+" sheet | – |
| Kategorisierung + „Für alle übernehmen?" | – | Booking sheet › Kategorie (inline question) | Kategorien & Regeln |
| Stichwörter als Sammlung | – | Booking sheet › tag chips → Buchungen filtered with sum | – |
| Belege aus dem Postfach | – | Booking sheet › „Belege" | Bankverbindungen › E-Mail-Belege |
| Volle Historie | – | Assistant last step „Ältere Umsätze importieren"; Konto › same row | Import & Export |
| Export (now with year) | – | – | Import & Export |
| Depot & Vermögen | Konten hero + 12-month line | Depot strip → Konto detail with positions | – |
| Kapitalerträge vs. Sparer-Pauschbetrag (new) | Konten › Rücklagen › one meter row | – | Berechnung › Sparer-Pauschbetrag |
| Gemeinschaftskonto | shared glyph on rows; badge „Gemeinsam" on strips | Ausgaben › „Alle Konten ⌄" › „Nur Gemeinschaftskonto" | Angaben › Partner/in; Konto switch |
| Zwischen deinen Konten (transfers) | Buchungen meta „Eigene Konten" (⇄) | Booking sheet › switch | explained in Konten footer |
| Onboarding / Erklärungen | Welcome sheet (once), demo pill, Einrichten checklist, adaptive subtitles, explain lines | „Wie rechnet …?" sheets, group footers | „So funktioniert Kassensturz" (replay) |

**Deliberately not built:**
- Wechselservice and any affiliate offer. At most the plain sentence „Lohnt sich ein Vergleich?" on Strom/DSL/Handy contracts, without a link.
- Versicherungsvermittlung, Split, KI-Chat, Sparbooster/Cashback, Überweisungen, a fake-shop database, a home-screen widget (impossible for a PWA), photo receipts, crypto outside Trade Republic.
- App lock: Face ID already fills the password through iCloud Keychain. Passkeys come after the real accounts are connected [P2].

---

## 3. Design tokens

### 3.1 The token block

This block **replaces everything in `kassensturz/web/styles.css` from line 1 up to and including the closing brace of the old `:root[data-theme="dark"] { … }` block** (old lines 1–124). The component CSS that follows it is rewritten by the foundation package (§4).

Light is the default. Dark is a chosen set of values, not an automatic inversion. It is declared twice, once for the OS setting and once for the in-app toggle. Every pair named in a comment was measured (WCAG 2, dataviz validator `contrast()`).

**Verified in Chromium at 390 px (2026-12-01).** The block below resolves correctly in all six combinations of OS light/dark × `data-theme` none/light/dark:
- OS dark + `data-theme="light"` gives the light values; OS light + `data-theme="dark"` gives the dark values.
- `html` computes to 17 px, `--t-hero` to 56 px / 700, `--t-large` to 34 px / 41 px.
- The `color-mix()` avatar background and glyph resolve in both modes.

```css
/* =====================================================================
   Kassensturz design tokens – "Klartext" (final).
   Light first; dark for the OS setting and for data-theme="dark".
   Comments: WCAG 2 contrast against the surface named.
   ===================================================================== */

/* Dynamic Type: 1rem = the iOS body size (17 px by default).
   Text tokens are rem, chrome (bars, targets, radii) is px. */
html { font-size: 106.25%; }
@supports (font: -apple-system-body) and (-webkit-touch-callout: none) {
  html { font: -apple-system-body; }   /* iOS only; on macOS this would shrink the base to 13 px */
}

:root {
  color-scheme: light;

  /* ---------- surfaces ---------- */
  --bg: #f2f2f7;                              /* page = iOS grouped background */
  --surface: #ffffff;                         /* cards, inset groups */
  --surface-2: #f2f2f7;                       /* tiles and wells inside a card */
  --surface-3: #e5e5ea;                       /* pressed tiles */
  --surface-sheet: #f2f2f7;                   /* sheet background */
  --surface-sheet-row: #ffffff;               /* groups inside a sheet */
  --surface-menu: rgba(250, 250, 252, 0.92);  /* popovers, chart tooltip (with --mat-blur) */
  --seg-thumb: #ffffff;
  --fill: rgba(118, 118, 128, 0.12);          /* search field, chips, segmented track (= #e3e3e9 on --bg) */
  --fill-2: rgba(118, 118, 128, 0.2);         /* switch off, grabber, close circle */
  --fill-pressed: rgba(0, 0, 0, 0.06);        /* row / button pressed */
  --separator: rgba(60, 60, 67, 0.29);        /* 0.5 px hairlines (= #c6c6c8 on white) */
  --separator-solid: #e5e5ea;                 /* 1 px rules in tables */
  --separator-strong: #c6c6c8;
  --scrim: rgba(0, 0, 0, 0.24);

  /* ---------- ink (text) ---------- */
  --ink: #1d1d1f;              /* 16.8 surface · 15.1 bg */
  --ink-2: #636366;            /* 6.0 surface · 5.4 bg · 4.7 on --fill */
  --ink-3: #6e6e73;            /* tertiary text: 5.1 surface · 4.5 bg · NOT on --fill */
  --glyph: #8e8e93;            /* chevrons, search glass, placeholder glyphs: 3.3 – never text */
  --ink-inverse: #ffffff;

  /* ---------- tint: the one colour that means "tap here" ---------- */
  --tint: #0066cc;             /* text buttons, links, active glyphs: 5.6 surface · 5.0 bg · 4.7 on --tint-soft */
  --tint-fill: #0071e3;        /* filled buttons, switch on: white label 4.7 */
  --tint-fill-pressed: #0062c4;
  --tint-soft: #e0eefc;        /* secondary buttons, selected sidebar row, tag chips */
  --tint-tab: #0055b3;         /* active tab label on glass: >= 4.4 even over black content */
  --tab-inactive: #545458;     /* inactive tab label on glass: >= 4.7 worst case */
  --focus: #0071e3;
  --danger-fill: #d70015;      /* filled destructive button (confirm sheets only): white 5.4 */

  /* ---------- money ---------- */
  --money-in: #1e7b34;         /* income with "+": 5.3 surface · 4.8 bg */
  --money-alert: #d70015;      /* balance below 0, overspent: 5.4 surface · 4.8 bg */

  /* ---------- status (fills; ALWAYS with glyph + word) ---------- */
  --good: #0aac23;
  --warning: #fbb315;
  --serious: #f18a59;
  --critical: #dc3c3d;
  --good-text: #1e7b34;        /* 4.7 on --good-soft */
  --warning-text: #a05a00;     /* 5.3 surface · 4.7 on --warning-soft */
  --critical-text: #d70015;    /* 4.6 on --critical-soft */
  --good-soft: #e2f5e5;
  --warning-soft: #fef1d5;
  --critical-soft: #fbe8e8;
  --glyph-on-status: #ffffff;  /* glyph on --good 3.0 · on --critical 4.4 (glyphs only) */
  --glyph-on-warning: #0b0b0b; /* glyph on --warning 10.8 */

  /* ---------- categories: dataviz reference palette, fixed order (validator PASS on #fff) ---------- */
  --series-1: #257de0;
  --series-2: #f47230;
  --series-3: #00b894;
  --series-4: #f2a600;
  --series-5: #ee7fac;
  --series-6: #008a17;
  --series-7: #6a4ce2;
  --series-8: #ec4647;
  --series-other: #aeaeb2;
  --cat-wohnen: var(--series-1);
  --cat-lebensmittel: var(--series-2);
  --cat-essen: var(--series-3);
  --cat-mobilitaet: var(--series-4);
  --cat-shopping: var(--series-5);
  --cat-freizeit: var(--series-6);
  --cat-reisen: var(--series-7);
  --cat-versicherungen: var(--series-8);
  --cat-other: #8e8e93;        /* gesundheit, finanzen, bildung, familie, geschenke, bargeld, sonstiges, einnahmen, umbuchungen, ohne */
  --avatar-bg-mix: 16%;        /* avatar background = category mixed into its surface */
  --avatar-fg-mix: 55%;        /* avatar glyph = category mixed into --ink: 4.45–7.6 on its background */

  /* ---------- accounts: Wallet strips (white text >= 8.6, secondary >= 5.6) ---------- */
  --acct-giro: #17407a;
  --acct-shared: #24356f;
  --acct-savings: #7a3a12;
  --acct-depot: #0b4f45;
  --acct-card: #2c2c2e;
  --acct-cash: #48484d;
  --acct-ink: #ffffff;
  --acct-ink-2: #d1d1d6;
  --acct-sheen: linear-gradient(135deg, rgba(255, 255, 255, 0.16) 0%, rgba(255, 255, 255, 0) 55%);
  --acct-ring: inset 0 0 0 0.5px rgba(255, 255, 255, 0.08);

  /* ---------- data marks (§4.13) ---------- */
  --chart-surface: var(--surface);
  --chart-grid: #e5e5ea;       /* 1 px solid gridlines */
  --chart-axis: #c7c7cc;       /* baseline, zero line, Puffer line */
  --chart-label: var(--ink-2); /* tick and marker labels */
  --chart-line: var(--series-1);  /* single magnitude series: balance lines; 4.1 on #fff */
  --chart-area-opacity: 0.1;
  --data-ink: #3a3a3c;         /* emphasised mark, ranked bars, neutral meter: 11.3 on #fff */
  --data-muted: #c7c7cc;       /* context marks: 1.7 – legal only with labels + tooltip + table */
  --data-track: #e5e5ea;       /* track of neutral meters */
  --meter-fill: var(--data-ink);  /* "im Plan": graphite, not the tap colour (W07) */
  --meter-track: var(--data-track);  /* fill on it ≥ 3:1 */
  --meter-warn-track: #fef1d5;
  --meter-over-track: #fbe8e8;
  --meter-tick: var(--ink);

  /* ---------- materials: ONLY on floating chrome ---------- */
  --mat-blur: blur(20px) saturate(180%);
  --mat-bar: rgba(242, 242, 247, 0.82);      /* collapsed nav bar */
  --mat-glass: rgba(250, 250, 252, 0.86);    /* tab bar, title-row buttons, toasts */
  --mat-glass-lens: rgba(0, 0, 0, 0.06);     /* pill under the active tab */
  --mat-edge: inset 0 0.5px 0 rgba(255, 255, 255, 0.9), inset 0 0 0 0.5px rgba(0, 0, 0, 0.06);

  /* ---------- shadows ---------- */
  --shadow-card: none;                        /* grouped cards are flat */
  --card-ring: 0 0 0 0 transparent;           /* a 1 px ring under prefers-contrast: more */
  --shadow-raised: 0 1px 2px rgba(0, 0, 0, 0.06), 0 3px 8px rgba(0, 0, 0, 0.06);
  --shadow-float: 0 1px 3px rgba(0, 0, 0, 0.08), 0 10px 30px rgba(0, 0, 0, 0.12);
  --shadow-sheet: 0 -10px 40px rgba(0, 0, 0, 0.16);
  --shadow-wallet: 0 -1px 0 rgba(255, 255, 255, 0.12) inset, 0 6px 16px rgba(0, 0, 0, 0.18);

  /* ---------- typography (system stack = SF Pro on Apple; nothing downloaded) ---------- */
  --font: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Consolas, monospace;
  --fs-hero: min(3.294rem, 14.5vw);              /* 56 px at a 17 px base, capped by width */
  --fs-hero-md: min(2.824rem, 12.5vw);           /* 48 px */
  --fs-tab: min(0.647rem, 13px);                 /* 11 px; tab labels never outgrow the bar */
  --t-hero: 700 var(--fs-hero)/1.07 var(--font);
  --t-hero-md: 700 var(--fs-hero-md)/1.08 var(--font);
  --t-large: 700 2rem/1.206 var(--font);         /* 34/41 large title */
  --t-title1: 700 1.647rem/1.214 var(--font);    /* 28/34 */
  --t-title2: 700 1.294rem/1.273 var(--font);    /* 22/28 */
  --t-title3: 600 1.176rem/1.25 var(--font);     /* 20/25 */
  --t-headline: 600 1rem/1.294 var(--font);      /* 17/22 */
  --t-body: 400 1rem/1.294 var(--font);          /* 17/22 */
  --t-callout: 400 0.941rem/1.3125 var(--font);  /* 16/21 */
  --t-subhead: 400 0.882rem/1.333 var(--font);   /* 15/20 */
  --t-footnote: 400 0.765rem/1.385 var(--font);  /* 13/18 */
  --t-caption: 400 0.706rem/1.333 var(--font);   /* 12/16 */
  --t-caption2: 500 0.647rem/1.182 var(--font);  /* 11/13 */
  --ls-hero: 0; --ls-large: 0; --ls-title1: 0; --ls-title2: 0; --ls-title3: 0; --ls-headline: 0;
  --ls-body: 0; --ls-callout: 0; --ls-subhead: 0; --ls-footnote: 0; --ls-caption: 0; --ls-caption2: 0;
  --num-tabular: tabular-nums;                   /* rows, tables, axis ticks ONLY */

  /* ---------- spacing: 4 pt grid ---------- */
  --sp-1: 4px;  --sp-2: 8px;  --sp-3: 12px; --sp-4: 16px; --sp-5: 20px;
  --sp-6: 24px; --sp-7: 32px; --sp-8: 44px; --sp-9: 56px;
  --gutter: 16px;              /* page side margin at 390 px */
  --card-pad: 16px;
  --section-gap: 28px;         /* between sections */
  --section-head-gap: 8px;     /* section title → card */
  --row-min: 52px;             /* settings row */
  --row-data: 60px;            /* booking / contract / upcoming row */
  --row-inset: 64px;           /* separator start = 16 + 36 avatar + 12 */
  --row-inset-sm: 57px;        /* 16 + 29 icon tile + 12 */
  --row-inset-date: 68px;      /* 16 + 40 date tile + 12 */
  --tap: 44px;                 /* minimum hit target */

  /* ---------- radii (nested = outer − inset) ---------- */
  --r-xs: 6px;
  --r-sm: 10px;                /* search field, 36 px avatar, date tile */
  --r-icon: 7px;               /* 29 px settings icon tile */
  --r-md: 14px;                /* tiles inside cards, popovers, 56 px avatar */
  --r-wallet: 16px;
  --r-lg: 20px;                /* cards and inset groups */
  --r-dialog: 24px;
  --r-sheet: 28px;             /* large sheet, top corners */
  --r-sheet-float: 32px;       /* medium sheet, all corners */
  --r-pill: 999px;

  /* ---------- layout and safe areas ---------- */
  --safe-top: env(safe-area-inset-top, 0px);
  --safe-bottom: env(safe-area-inset-bottom, 0px);
  --safe-left: env(safe-area-inset-left, 0px);
  --safe-right: env(safe-area-inset-right, 0px);
  --navbar-h: 44px;
  --tabbar-h: 62px;
  --tabbar-inset-x: 16px;
  --tabbar-max: 520px;
  --tabbar-bottom: max(12px, calc(var(--safe-bottom) - 8px));   /* 26 px on Face-ID iPhones */
  --content-bottom: calc(var(--tabbar-h) + var(--tabbar-bottom) + 24px);
  --content-max: 680px;
  --content-max-wide: 1080px;
  --sidebar-w: 260px;
  --sheet-max: 640px;
  --dialog-w: 540px;
  --dialog-w-wide: 760px;

  /* ---------- motion ---------- */
  --ease-standard: cubic-bezier(0.25, 0.1, 0.25, 1);
  --ease-spring: cubic-bezier(0.32, 0.72, 0, 1);    /* sheets, push, lens */
  --ease-in: cubic-bezier(0.4, 0, 1, 1);            /* dismiss */
  --ease-bounce: linear(0, 0.22 7%, 0.6 16%, 0.92 27%, 1.03 37%, 1.04 45%, 1.01 60%, 1); /* toast, switch knob */
  --dur-press: 100ms;
  --dur-fast: 200ms;
  --dur-base: 350ms;
  --dur-sheet: 500ms;
  --dur-dismiss: 250ms;
  --press-scale: 0.97;

  /* ---------- layers ---------- */
  --z-navbar: 20;
  --z-tabbar: 30;
  --z-popover: 40;
  --z-sheet: 50;
  --z-toast: 60;

  /* ---------- legacy aliases: keep pages working during migration (§3.5) ---------- */
  --page: var(--bg);
  --accent: var(--tint-fill);
  --accent-ink: #ffffff;
  --accent-soft: var(--tint-soft);
  --accent-text: var(--tint);
  --line: var(--separator-solid);
  --line-strong: var(--separator-strong);
  --positive: var(--money-in);
  --negative: var(--money-alert);
  --info-soft: var(--tint-soft);
  --shadow: none;
  --shadow-lg: var(--shadow-float);
  --radius: var(--r-lg);
  --radius-sm: var(--r-sm);
  --gap: 16px;
  --nav-h: var(--tabbar-h);
  --line-series: var(--chart-line);
  --chart-dim: var(--data-muted);
}

/* ---------------- dark (OS setting) ---------------- */
@media (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    color-scheme: dark;
    --bg: #000000;
    --surface: #1c1c1e;
    --surface-2: #2c2c2e;
    --surface-3: #3a3a3c;
    --surface-sheet: #1c1c1e;
    --surface-sheet-row: #2c2c2e;
    --surface-menu: rgba(37, 37, 39, 0.92);
    --seg-thumb: #636366;
    --fill: rgba(118, 118, 128, 0.24);
    --fill-2: rgba(118, 118, 128, 0.32);
    --fill-pressed: rgba(255, 255, 255, 0.08);
    --separator: rgba(84, 84, 88, 0.65);
    --separator-solid: #38383a;
    --separator-strong: #48484a;
    --scrim: rgba(0, 0, 0, 0.48);
    --ink: #f5f5f7;            /* 15.6 #1c1c1e · 19.3 #000 */
    --ink-2: #aeaeb2;          /* 7.7 #1c1c1e · 6.3 #2c2c2e · 9.5 #000 */
    --ink-3: #98989d;          /* 5.9 #1c1c1e · 4.9 #2c2c2e · 7.3 #000 */
    --glyph: #8e8e93;          /* 5.2 – glyphs only */
    --ink-inverse: #000000;
    --tint: #2997ff;           /* 5.6 #1c1c1e · 4.6 #2c2c2e · 7.0 #000 · 5.1 on --tint-soft */
    --tint-fill: #0071e3;
    --tint-fill-pressed: #0062c4;
    --tint-soft: #12263d;
    --tint-tab: #2997ff;
    --tab-inactive: #aeaeb2;
    --focus: #2997ff;
    --money-in: #30d158;       /* 8.4 #1c1c1e · 6.9 #2c2c2e */
    --money-alert: #ff6961;    /* 6.0 #1c1c1e · 4.9 #2c2c2e */
    --good-text: #30d158;      /* 6.3 on --good-soft */
    --warning-text: #ffb340;   /* 6.5 on --warning-soft */
    --critical-text: #ff6961;  /* 5.0 on --critical-soft */
    --good-soft: #18391f;
    --warning-soft: #44371c;
    --critical-soft: #422224;
    --series-1: #338ced;       /* dark palette: validator PASS on #1c1c1e, all >= 3:1 */
    --series-2: #e76624;
    --series-3: #00a888;
    --series-4: #d28e05;
    --series-5: #e24d8b;
    --series-6: #0aac23;
    --series-7: #9887ef;
    --series-8: #eb6263;
    --series-other: #636366;
    --avatar-bg-mix: 22%;
    --avatar-fg-mix: 65%;      /* 5.3–6.0 on #1c1c1e · 4.5–4.9 on #2c2c2e */
    --acct-card: #3a3a3c;
    --acct-ring: inset 0 0 0 0.5px rgba(255, 255, 255, 0.14);
    --chart-grid: #38383a;
    --chart-axis: #48484a;
    --data-ink: #e5e5ea;       /* 13.6 on #1c1c1e */
    --data-muted: #48484a;     /* 1.9 – same rule as light */
    --data-track: #3a3a3c;
    --meter-track: var(--data-track);  /* graphite fill on it 9.0 (W07; as built the dark blocks inherit it) */
    --meter-warn-track: #44371c;
    --meter-over-track: #422224;
    --mat-bar: rgba(18, 18, 20, 0.8);
    --mat-glass: rgba(28, 28, 30, 0.88);
    --mat-glass-lens: rgba(255, 255, 255, 0.1);
    --mat-edge: inset 0 0.5px 0 rgba(255, 255, 255, 0.16), inset 0 0 0 0.5px rgba(255, 255, 255, 0.08);
    --shadow-raised: 0 1px 2px rgba(0, 0, 0, 0.5);
    --shadow-float: 0 10px 30px rgba(0, 0, 0, 0.6);
    --shadow-sheet: none;
    --shadow-wallet: 0 6px 16px rgba(0, 0, 0, 0.5);
  }
}

/* ---------------- dark (in-app toggle "Darstellung: Dunkel") – same values ---------------- */
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg: #000000;
  --surface: #1c1c1e;
  --surface-2: #2c2c2e;
  --surface-3: #3a3a3c;
  --surface-sheet: #1c1c1e;
  --surface-sheet-row: #2c2c2e;
  --surface-menu: rgba(37, 37, 39, 0.92);
  --seg-thumb: #636366;
  --fill: rgba(118, 118, 128, 0.24);
  --fill-2: rgba(118, 118, 128, 0.32);
  --fill-pressed: rgba(255, 255, 255, 0.08);
  --separator: rgba(84, 84, 88, 0.65);
  --separator-solid: #38383a;
  --separator-strong: #48484a;
  --scrim: rgba(0, 0, 0, 0.48);
  --ink: #f5f5f7;
  --ink-2: #aeaeb2;
  --ink-3: #98989d;
  --glyph: #8e8e93;
  --ink-inverse: #000000;
  --tint: #2997ff;
  --tint-fill: #0071e3;
  --tint-fill-pressed: #0062c4;
  --tint-soft: #12263d;
  --tint-tab: #2997ff;
  --tab-inactive: #aeaeb2;
  --focus: #2997ff;
  --money-in: #30d158;
  --money-alert: #ff6961;
  --good-text: #30d158;
  --warning-text: #ffb340;
  --critical-text: #ff6961;
  --good-soft: #18391f;
  --warning-soft: #44371c;
  --critical-soft: #422224;
  --series-1: #338ced;
  --series-2: #e76624;
  --series-3: #00a888;
  --series-4: #d28e05;
  --series-5: #e24d8b;
  --series-6: #0aac23;
  --series-7: #9887ef;
  --series-8: #eb6263;
  --series-other: #636366;
  --avatar-bg-mix: 22%;
  --avatar-fg-mix: 65%;
  --acct-card: #3a3a3c;
  --acct-ring: inset 0 0 0 0.5px rgba(255, 255, 255, 0.14);
  --chart-grid: #38383a;
  --chart-axis: #48484a;
  --data-ink: #e5e5ea;
  --data-muted: #48484a;
  --data-track: #3a3a3c;
  --meter-track: var(--data-track);
  --meter-warn-track: #44371c;
  --meter-over-track: #422224;
  --mat-bar: rgba(18, 18, 20, 0.8);
  --mat-glass: rgba(28, 28, 30, 0.88);
  --mat-glass-lens: rgba(255, 255, 255, 0.1);
  --mat-edge: inset 0 0.5px 0 rgba(255, 255, 255, 0.16), inset 0 0 0 0.5px rgba(255, 255, 255, 0.08);
  --shadow-raised: 0 1px 2px rgba(0, 0, 0, 0.5);
  --shadow-float: 0 10px 30px rgba(0, 0, 0, 0.6);
  --shadow-sheet: none;
  --shadow-wallet: 0 6px 16px rgba(0, 0, 0, 0.5);
}

/* ---------------- SF Pro tracking: only where SF Pro is actually the font ---------------- */
@supports (font: -apple-system-body) {
  :root {
    --ls-hero: -0.005em; --ls-large: 0.003em; --ls-title1: 0.007em; --ls-title2: 0.01em;
    --ls-title3: 0.011em; --ls-headline: -0.022em; --ls-body: -0.022em; --ls-callout: -0.02em;
    --ls-subhead: -0.018em; --ls-footnote: -0.013em; --ls-caption: -0.01em; --ls-caption2: 0.005em;
  }
}

/* ---------------- wider screens ---------------- */
@media (min-width: 430px)  { :root { --gutter: 20px; } }
@media (min-width: 768px)  { :root { --gutter: 24px; } }
@media (min-width: 1000px) { :root { --gutter: 32px; --card-pad: 20px; } }

/* ---------------- increased contrast (iOS "Kontrast erhöhen"); light and dark kept apart ---------------- */
@media (prefers-contrast: more) and (prefers-color-scheme: light) {
  :root:where(:not([data-theme="dark"])) {
    --ink-2: #48484a; --ink-3: #48484a; --separator: #8e8e93; --tint: #0055b3; --data-muted: #8e8e93;
    --mat-glass: #f9f9fb; --mat-bar: #f2f2f7; --card-ring: 0 0 0 1px var(--separator-strong);
  }
}
@media (prefers-contrast: more) and (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) {
    --ink-2: #d1d1d6; --ink-3: #d1d1d6; --separator: #636366; --data-muted: #8e8e93;
    --mat-glass: #1c1c1e; --mat-bar: #000000; --card-ring: 0 0 0 1px var(--separator-strong);
  }
}
@media (prefers-contrast: more) {
  :root[data-theme="light"] {
    --ink-2: #48484a; --ink-3: #48484a; --separator: #8e8e93; --tint: #0055b3; --data-muted: #8e8e93;
    --mat-glass: #f9f9fb; --mat-bar: #f2f2f7; --card-ring: 0 0 0 1px var(--separator-strong);
  }
  :root[data-theme="dark"] {
    --ink-2: #d1d1d6; --ink-3: #d1d1d6; --separator: #636366; --data-muted: #8e8e93;
    --mat-glass: #1c1c1e; --mat-bar: #000000; --card-ring: 0 0 0 1px var(--separator-strong);
  }
}

/* ---------------- no translucency where it is unsupported or unwanted ---------------- */
@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  @media (prefers-color-scheme: light) { :root:where(:not([data-theme="dark"])) { --mat-glass: #f9f9fb; --mat-bar: #f2f2f7; --surface-menu: #ffffff; } }
  @media (prefers-color-scheme: dark)  { :root:where(:not([data-theme="light"])) { --mat-glass: #1c1c1e; --mat-bar: #000000; --surface-menu: #2c2c2e; } }
  :root[data-theme="light"] { --mat-glass: #f9f9fb; --mat-bar: #f2f2f7; --surface-menu: #ffffff; }
  :root[data-theme="dark"]  { --mat-glass: #1c1c1e; --mat-bar: #000000; --surface-menu: #2c2c2e; }
}
@media (prefers-reduced-transparency: reduce) {
  :root { --mat-blur: none; }
  :root[data-theme="light"] { --mat-glass: #f9f9fb; --mat-bar: #f2f2f7; --surface-menu: #ffffff; }
  :root[data-theme="dark"]  { --mat-glass: #1c1c1e; --mat-bar: #000000; --surface-menu: #2c2c2e; }
}
@media (prefers-reduced-transparency: reduce) and (prefers-color-scheme: light) {
  :root:where(:not([data-theme="dark"])) { --mat-glass: #f9f9fb; --mat-bar: #f2f2f7; --surface-menu: #ffffff; }
}
@media (prefers-reduced-transparency: reduce) and (prefers-color-scheme: dark) {
  :root:where(:not([data-theme="light"])) { --mat-glass: #1c1c1e; --mat-bar: #000000; --surface-menu: #2c2c2e; }
}

/* ---------------- reduced motion: crossfades only, no travel, no scale ---------------- */
@media (prefers-reduced-motion: reduce) {
  :root {
    --dur-press: 0.01ms;
    --dur-fast: 0.01ms;
    --dur-base: 120ms;
    --dur-sheet: 120ms;
    --dur-dismiss: 100ms;
    --press-scale: 1;
    --ease-spring: linear;
    --ease-bounce: linear;
  }
}
```

The `<head>` and the manifest must match these tokens:
- `index.html`:
  - `<meta name="theme-color" content="#f2f2f7" media="(prefers-color-scheme: light)">`
  - the same with `#000000` for dark
  - `<meta name="color-scheme" content="light dark">`
  - `apple-mobile-web-app-status-bar-style` stays `default`. „black-translucent" would make the status bar text white, so it is unreadable in light mode.
- `manifest.webmanifest`: `background_color` and `theme_color` are `#f2f2f7`.
- When the in-app toggle sets `data-theme`, `app.js` updates the theme-color meta to match.

### 3.2 Type scale

At a 17 px base, iOS Dynamic Type „L". Every text node sets both `font: var(--t-…)` and `letter-spacing: var(--ls-…)`. Utility classes `.t-hero`, `.t-large`, `.t-title1`, `.t-title2`, `.t-title3`, `.t-headline`, `.t-body`, `.t-callout`, `.t-subhead`, `.t-footnote`, `.t-caption` and `.t-caption2` do exactly that.

| Token | px / line | Weight | Used for |
|---|---|---|---|
| `--t-hero` | 56 / 60 | 700 | the one hero number of Übersicht. Proportional figures. Cents at 0.5 em in `--ink-2`. |
| `--t-hero-md` | 48 / 52 | 700 | the hero on Ausgaben, Verträge, Konten, Budgets, Kategorie, Vertrag, Sparziel, Prognose |
| `--t-large` | 34 / 41 | 700 | large titles of root tabs and first-level lists |
| `--t-title1` | 28 / 34 | 700 | inline titles of detail pages, onboarding title, amount fields |
| `--t-title2` | 22 / 28 | 700 | stat-tile values, booking-sheet merchant name, Rückblick answer sentence |
| `--t-title3` | 20 / 25 | 600 (700 for section titles) | section titles („Nächste 7 Tage"), empty-state titles |
| `--t-headline` | 17 / 22 | 600 | row titles, sheet titles, buttons |
| `--t-body` | 17 / 22 | 400 | body text, settings rows, inputs (≥ 16 px stops iOS zoom), amounts (weight 500) |
| `--t-callout` | 16 / 21 | 400 | rare; long explanations in sheets |
| `--t-subhead` | 15 / 20 | 400 | meta lines, explain lines, hero label (600), chips, segmented |
| `--t-footnote` | 13 / 18 | 400 | group footers, tags (600), trust line, stat-tile labels (600) |
| `--t-caption` | 12 / 16 | 400 | chart ticks and marker labels |
| `--t-caption2` | 11 / 13 | 500 | tab labels (via `--fs-tab`), date-tile weekday (600, uppercase) |

Rules:
- `tabular-nums` only where numbers stack: list amounts, tables, axis ticks, countdowns. Never on the hero or stat-tile values (dataviz rule).
- Nothing in page CSS may set a `font-size` in px for text. Use the tokens. Chrome sizes (icons, bars, hit areas) stay in px.
- At accessibility text sizes, rows grow in height, tiles wrap, and nothing has a fixed text height. The hero, tab labels and large titles are capped through `min()`, so they never overflow at 390 px.

### 3.3 Spacing, radii, materials, motion, safe areas

- **Spacing.**
  - Page side margin `--gutter` (16 px at 390, 20 px from 430, 24 px from 768, 32 px from 1000).
  - Card padding 16 px.
  - Section gap 28 px. Section title to card: 8 px.
  - Rows: padding 10 × 16, gap 12.
  - Hero top margin 20 px.
- **Radii.** Cards and groups 20. Tiles inside cards 14. Avatars 10 (36 px) and 14 (56 px). Settings icon tiles 7. Search and date tile 10. Wallet strip 16. Buttons, chips, segmented and tab bar are pills.
- **Materials.**
  - At most 4 blurred surfaces on screen at once: tab bar, compact nav bar, popover or toast, title-row buttons.
  - Never blur a list row or a card.
  - When blur is unavailable or reduced, the fallbacks in §3.1 make them solid.
- **Motion.**

  | Action | Duration | Easing / effect |
  |---|---|---|
  | Press | `--dur-press` | `scale(.97)`, or `--fill-pressed` on rows |
  | Fades, hairlines, compact title | `--dur-fast` | – |
  | Tab lens, segmented thumb, disclosure | `--dur-base` | `--ease-spring` |
  | Sheet enter | `--dur-sheet` | `--ease-spring` |
  | Sheet dismiss | `--dur-dismiss` | `--ease-in` |
  | Toast | 400 ms | `--ease-bounce` |
  | View transition | 280 ms | – |

  Under reduced motion the token values become crossfades of ≤ 120 ms with no travel and no scale. Nothing bounces.
- **Safe areas.**
  - `.page` gets `padding-top: var(--safe-top)` and side padding `max(var(--gutter), var(--safe-left/right))`.
  - The tab bar sits at `--tabbar-bottom`.
  - Sheet footers add `var(--safe-bottom)`.
  - Use `100dvh` instead of `100vh` everywhere.

### 3.4 Measured contrast and palette validation

**Categorical palette.** Validated with `validate_palette.js` against the new surfaces:

| Mode | Surface | Result | Worst adjacent CVD ΔE | Normal-vision floor | Contrast |
|---|---|---|---|---|---|
| Light | `#ffffff` | ALL CHECKS PASS | 11.8 (protan) | 20.5 | WARN: slots 2, 3, 4, 5 below 3:1 (2.88 / 2.54 / 2.05 / 2.54) |
| Dark | `#1c1c1e` | ALL CHECKS PASS | 10.1 (deutan) | 21.1 | all 8 ≥ 3:1 |

The light-mode contrast WARN **obligates** printed names and amounts beside every coloured mark, plus a table view. That holds by construction: category colour only appears in avatars next to printed names.

**Other measured pairs:**

| Pair | Light | Dark |
|---|---|---|
| `--ink-2` on surface / bg / `--fill` | 6.0 / 5.4 / 4.7 | 7.7 / 9.5 (bg) / 6.3 (`#2c2c2e`) |
| `--ink-3` on surface / bg | 5.1 / 4.5 | 5.9 / 7.3 |
| `--tint` on surface / bg / `--tint-soft` | 5.6 / 5.0 / 4.7 | 5.6 / 7.0 / 5.1 |
| `--tint` on `--fill` | **4.36, fails**: never put tint text on `--fill`; secondary buttons use `--tint-soft` | – |
| white on `--tint-fill` | 4.7 | 4.7 |
| `--money-in` on surface / bg | 5.3 / 4.8 | 8.4 / – |
| `--warning-text` on `--warning-soft` | 4.7 | 6.5 |
| `--critical-text` on `--critical-soft` | 4.6 | 5.0 |
| Avatar glyph on avatar background (16 % / 55 % mix) | 4.45–7.6 | 5.3–6.0 (4.5–4.9 inside sheets) |
| `--data-ink` on surface | 11.3 | 13.6 |
| `--meter-fill` on `--meter-track` (graphite on `--data-track`) | 9.0 | 9.0 |
| Wallet text (`--acct-ink` / `--acct-ink-2`) on the darkest/lightest strip | ≥ 8.6 / ≥ 5.6 | same |
| `--warning` glyph on a Wallet strip | 5.6 (giro) | same |

### 3.5 Legacy aliases

The alias block keeps every existing `var(--line)` (33 uses), `var(--gap)` (18), `var(--accent)` (17), `--accent-text`, `--accent-soft`, `--radius`, `--radius-sm`, `--positive`, `--info-soft`, `--shadow`, `--font` and `--line-series` resolving while pages are migrated.

- The foundation package also maps the old component classes (`.badge.*`, `.callout.*`, `.kpi`, `.btn.ghost`, `.linklike`, `.section-title`, `.page-head`) onto the new look (§4.30). Untouched pages therefore look new-ish, not broken.
- Every page package MUST stop using the aliases in the files it owns.
- The final integration step removes the alias block once `grep -R "var(--\(page\|accent\|line\|gap\|radius\|positive\|negative\|info-soft\|shadow\)\b" kassensturz/web` finds nothing.

---

## 4. Components

All sizes are CSS px at 390 px width. All colours are tokens from §3.1. Class names are **canonical**: page CSS may only add page-specific layout around them, never restyle them.

Each component has a JS helper in a shared file (owner: foundation). Pages SHOULD use the helper instead of writing the markup by hand. §4.29 lists every helper signature.

### 4.0 Conventions for every component

- **Hit area.** Every interactive element is at least 44 × 44.
  - When the visual is smaller (34 px chip, 36 px round button, 30 px close circle), the element gets `position: relative`, and `::after { content: ""; position: absolute; inset: -5px; }` (or the needed inset) extends the target.
- **Focus.**
  - `:focus-visible { outline: 3px solid var(--focus); outline-offset: 2px; }`. The radius follows the element.
  - Rows inside groups use `outline-offset: -3px`.
  - `:focus:not(:focus-visible) { outline: none; }`.
  - Fields you type into (text inputs, textareas, the amounts, the search field) draw their ring only under
    `@media (hover: hover) and (pointer: fine)`; on touch the caret alone shows where you type (FR4-16). Buttons,
    switches, pickers, rows, links and segmented controls keep their ring everywhere.
- **Press.**
  - Rows: background `--fill-pressed`, transition `--dur-press`.
  - Buttons, tiles, Wallet strips: `transform: scale(var(--press-scale))`.
  - No hover styles under `(hover: none)`.
- **Text.**
  - Every text element uses a type token (§3.2).
  - Text colours are only `--ink`, `--ink-2`, `--ink-3`, `--tint`, `--money-in`, `--money-alert`, the `--*-text` status colours, `--ink-inverse` and `--acct-ink*`. Text never takes a series colour.
- **Amounts.** In rows and tables: `font-variant-numeric: tabular-nums; white-space: nowrap`. Hero and tile values are proportional.
- **Icons.**
  - `icon(name)` returns an inline SVG: 24-unit viewBox, `fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"`, stroke width 1.8 (2 at ≤ 17 px), `aria-hidden="true"`.
  - Rendered sizes: 13, 16, 17, 20, 24, 28.
  - Filled variants (`*.fill`) are used only for the active tab and for status dots.
  - Icon-only buttons are limited to the universal glyphs (+, ✕, ‹, gear, ⓘ), and each always has an `aria-label`.
- **Live regions.** Toasts use `role="status"`. Chart scrubbing announces through a hidden `aria-live="polite"` node, and only when driven by keyboard.

### 4.1 App shell

`app.js` renders this markup:

```html
<div class="shell">
  <nav class="sidebar" aria-label="Hauptnavigation">…</nav>            <!-- ≥ 1000 px only -->
  <main class="main"><div class="page" id="view"></div></main>
  <nav class="tabbar" aria-label="Bereiche">
    <span class="tab-lens" aria-hidden="true"></span>
    <a href="#/start" data-nav="start">[icon]<span>Übersicht</span></a> … (5)
  </nav>
</div>
```

- `body`:
  - `margin: 0; background: var(--bg); color: var(--ink); font: var(--t-body); letter-spacing: var(--ls-body);`
  - `min-height: 100dvh; -webkit-font-smoothing: antialiased; -webkit-tap-highlight-color: transparent; overflow-x: hidden;`
- `.main`: `padding: 0 max(var(--gutter), var(--safe-right)) var(--content-bottom) max(var(--gutter), var(--safe-left));`
  - At ≥ 1000 px: `margin-left: var(--sidebar-w); padding: 24px 32px 48px;`
- `.page`: `max-width: var(--content-max); margin: 0 auto; padding-top: var(--safe-top);`
  - Pages with a two-column desktop layout add `.page.wide`: `max-width: var(--content-max-wide)` at ≥ 1000 px.
  - Detail pages add `.page.detail`: `padding-top: calc(var(--safe-top) + var(--navbar-h))`, because their nav bar is always visible.
- **No horizontal page scroll, ever.** The only things allowed to scroll sideways are `.chips` rows and tables inside `.table-scroll`.

### 4.2 Tab bar (floating glass capsule)

```css
.tabbar {
  position: fixed; z-index: var(--z-tabbar);
  left: var(--tabbar-inset-x); right: var(--tabbar-inset-x); bottom: var(--tabbar-bottom);
  max-width: var(--tabbar-max); margin: 0 auto; height: var(--tabbar-h); padding: 4px;
  display: grid; grid-template-columns: repeat(5, 1fr);
  border-radius: var(--r-pill);
  background: var(--mat-glass); -webkit-backdrop-filter: var(--mat-blur); backdrop-filter: var(--mat-blur);
  box-shadow: var(--mat-edge), var(--shadow-float);
  transition: transform var(--dur-base) var(--ease-spring), opacity var(--dur-fast);
}
.tabbar a {
  position: relative; z-index: 1; min-height: 54px;
  display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 2px;
  border-radius: var(--r-pill); color: var(--tab-inactive); text-decoration: none;
  font: 500 var(--fs-tab)/1.18 var(--font); letter-spacing: var(--ls-caption2);
}
.tabbar a svg { width: 24px; height: 24px; }
.tabbar a[aria-current="page"] { color: var(--tint-tab); }
.tab-lens {
  position: absolute; top: 4px; bottom: 4px; left: 4px; width: calc((100% - 8px) / 5);
  border-radius: var(--r-pill); background: var(--mat-glass-lens);
  transform: translateX(calc(var(--i, 0) * 100%));
  transition: transform var(--dur-base) var(--ease-spring);
}
:root[data-keyboard="open"] .tabbar,
:root[data-presentation="modal"] .tabbar { transform: translateY(calc(100% + 40px)); opacity: 0; pointer-events: none; }
@media (min-width: 1000px) { .tabbar { display: none; } }
```

- The active tab gets `aria-current="page"`, its filled icon, and `--i` set on `.tabbar` (0–4), so the lens slides under it.
- Each item's hit area is about 70 × 54 px. „Buchungen" at 11 px is about 56 px wide, so it fits.
- Unread critical hints add no number badge to the tab bar. The gear dot (§2.2) is the only badge in the app.

### 4.3 Sidebar (≥ 1000 px)

- `.sidebar`: `position: fixed; inset: 0 auto 0 0; width: var(--sidebar-w); padding: 20px 12px; background: var(--bg); box-shadow: inset -0.5px 0 0 var(--separator); display: flex; flex-direction: column; gap: 2px;`
- `.side-brand`: 44 px row, logo 28, text 17/700.
- `.side-link`:
  - 44 px, `padding: 0 12px; border-radius: var(--r-sm); gap: 12px;` icon 20, `font: var(--t-body);` colour `--ink`.
  - Active: `background: var(--tint-soft); color: var(--tint);` with the filled icon.
  - Hover: `background: var(--fill)`.
- `.side-foot` (`margin-top: auto`) holds only the trust line (§4.25), left-aligned at 24 px like the link texts (D21;
  the menu row „Darstellung" is in Einstellungen only). With sample data it reads „Beispieldaten · nichts wird abgerufen";
  „Beispieldaten" stands only here on the desktop, not again at the end of the Übersicht.

### 4.4 Title bar, compact nav bar, back button, adaptive subtitle

All of this is produced by `pageHeader(opts)` (§4.29), which returns the following markup at the top of every page:

```html
<header class="navbar" data-navbar>                  <!-- fixed, compact bar -->
  <div class="navbar-lead">[.back-btn]</div>
  <div class="navbar-title">Übersicht</div>
  <div class="navbar-trail">[.nav-plain …] or [.done-btn]</div>
</header>
<div class="titlebar">
  <h1 class="large-title">Übersicht</h1>             <!-- detail pages: <h1 class="inline-title"> -->
  <div class="title-actions">[.nav-btn …]</div>
</div>
<p class="subtitle">So viel Geld ist bis zum nächsten Gehalt noch frei.</p>
<a class="demo-pill" …>…</a>                          <!-- only while demo data is shown, §4.23 -->
<div class="title-sentinel" aria-hidden="true"></div>
```

**`.navbar`.**
- Base: `position: fixed; top: 0; left: 0; right: 0; z-index: var(--z-navbar); height: calc(var(--safe-top) + var(--navbar-h)); padding: var(--safe-top) max(var(--gutter), var(--safe-right)) 0 max(var(--gutter), var(--safe-left)); display: grid; grid-template-columns: 1fr auto 1fr; align-items: center;`
- Starts transparent.
- **Root pages:** `opacity: 0; pointer-events: none` until stuck.
- **Detail pages:** always visible.
- `.navbar.is-stuck`:
  - `opacity: 1; pointer-events: auto; background: var(--mat-bar); -webkit-backdrop-filter: var(--mat-blur); backdrop-filter: var(--mat-blur); box-shadow: inset 0 -0.5px 0 var(--separator);`
  - transition `--dur-fast`.
- How „stuck" is detected: an IntersectionObserver on `.title-sentinel` with `rootMargin: calc(-1 * (safe-top + 44px)) 0 0 0` toggles `.is-stuck`. `app.js` wires it up after every render.
- **≥ 1000 px:** `.navbar { position: sticky; }` inside `.main`, and root pages hide it entirely.

**`.navbar-title`.**
- `font: var(--t-headline); letter-spacing: var(--ls-headline); max-width: 56vw;` ellipsis.
- `opacity: 0; transform: translateY(4px)`; within `.is-stuck` it becomes `opacity: 1; transform: none` (`--dur-fast`).

**`.titlebar`.**
- `display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 52px; padding-top: 8px;`
- The gear sits on the **same row** as the large title. There is never an empty 44 px row above the title.

**`.large-title`.** `font: var(--t-large); letter-spacing: var(--ls-large); margin: 0; hyphens: auto; overflow-wrap: anywhere;`

**`.inline-title`.** `font: var(--t-title1); letter-spacing: var(--ls-title1); margin: 8px 0 0;`

**`.title-actions`.** `display: flex; gap: 8px;`

**`.nav-btn`** (round title-row button).
- `width: 36px; height: 36px; border-radius: 50%; border: 0; display: grid; place-items: center; position: relative; background: var(--mat-glass); box-shadow: var(--mat-edge), var(--shadow-raised); color: var(--ink);`
- svg 20 px; `::after { inset: -4px }` (44 px target).
- Alert dot: `.nav-btn .dot { position: absolute; top: 1px; right: 1px; width: 8px; height: 8px; border-radius: 50%; background: var(--critical); box-shadow: 0 0 0 2px var(--bg); }`

**`.nav-plain`** (the same actions inside the compact bar). 44 × 44, glyph 22 px in `--tint`, no background.

**`.back-btn`.**
- `display: inline-flex; align-items: center; gap: 4px; min-height: 44px; margin-left: -6px; padding-right: 8px; color: var(--tint); font: var(--t-body); letter-spacing: var(--ls-body); max-width: 40vw;`
- Chevron 12 × 20 px, stroke 2.6. Label = parent title. aria-label „Zurück zu <Eltern>".

**`.done-btn`** („Fertig" in the Einstellungen modal). `font: var(--t-headline); color: var(--tint);` 44 px tall.

**`.subtitle`.**
- `font: var(--t-subhead); letter-spacing: var(--ls-subhead); color: var(--ink-2); margin: 2px 0 0;`
- At most 2 lines (`-webkit-line-clamp: 2`).

**Adaptive subtitle** (Klarsicht graft; replaces tip cards).
- `pageHeader` takes `subtitle: {key, explain, context}`.
- `localStorage["ks-visits"]` holds `{key: count}`. The count goes up at most once per session per key (guarded by `sessionStorage["ks-seen-<key>"]`).
- While `count ≤ 3` the subtitle shows `explain`; after that it shows `context`. If `context` is empty, or if any storage access throws, it shows `explain`.
- No server state.
- The texts are in §6.6.

### 4.5 Hero

```html
<section class="hero" aria-labelledby="hero-label">                <!-- .hero.md for 48 px -->
  <p class="hero-label" id="hero-label">Noch frei bis zum Gehalt am 23. Dez.</p>
  <p class="hero-value" aria-label="6.374,14 Euro">6.374<span class="cents">,14 €</span></p>
  <p class="hero-status"><span class="status-dot good">[check]</span>
     <span class="status-word">Reicht bis zum Gehalt</span><span class="status-extra"> · etwa 277 € pro Tag</span></p>
  <p class="hero-explain" data-hero-explain>Miete, Abos und Sparraten bis dahin sind schon abgezogen.</p>
  <button class="hero-link" data-action="explain">[info 16] Wie rechnet Kassensturz das?</button>
</section>
```

**Placement.** The hero sits **on the page background, not inside a card** (Klarsicht graft). `.hero { margin-top: 20px; }`

**`.hero-label`.**
- `font: var(--t-subhead); font-weight: 600; letter-spacing: var(--ls-subhead); color: var(--ink-2); margin: 0; hyphens: auto;`
- A whole sentence, never a bare noun.

**`.hero-value`.**
- `font: var(--t-hero); letter-spacing: var(--ls-hero); margin: 4px 0 8px; white-space: nowrap; font-variant-numeric: normal;`
- `.hero.md .hero-value { font: var(--t-hero-md); }`
- `.hero-value .cents { font-size: 0.5em; font-weight: 600; letter-spacing: 0; color: var(--ink-2); }` The cents are quieter (Instrument graft).
- The whole euros and the cents share one baseline.
- **Negative values:** U+2212, the whole value in `--money-alert`, and the status line carries the word.
- Measured at 390 px: „6.374,14 €" is about 215 px wide. Six-digit amounts fit, and `--fs-hero` caps by width.

**`.hero-status`.** `display: flex; align-items: center; gap: 8px; margin: 0; font: var(--t-subhead); letter-spacing: var(--ls-subhead);`
- `.status-word { font-weight: 600; color: var(--ink); }`
- `.status-extra { color: var(--ink-2); }`

**`.status-dot`.**
- `width: 20px; height: 20px; border-radius: 50%; flex: none; display: grid; place-items: center; color: var(--glyph-on-status);`
- svg 13 px, stroke 3.
- Tones:
  - `.good { background: var(--good) }` with a check glyph.
  - `.warning { background: var(--warning); color: var(--glyph-on-warning) }` with an exclamation glyph.
  - `.critical { background: var(--critical) }` with an exclamation glyph.

**`.hero-explain`.**
- `font: var(--t-subhead); letter-spacing: var(--ls-subhead); color: var(--ink-2); margin: 2px 0 0; min-height: 1.333em;`
- Clamped to 2 lines.
- **Permanent.** It is never hidden. Scrubbing a chart may temporarily replace its text (§4.13).

**`.hero-link`.**
- `display: inline-flex; align-items: center; gap: 6px; min-height: 44px; margin-top: 2px; padding: 0; border: 0; background: none; color: var(--tint); font: var(--t-subhead); letter-spacing: var(--ls-subhead);`
- 16 px info glyph.
- A text link that a layperson will tap. A lone (i) is not enough.

**`.hero-delta`** (instead of the status line on comparison screens such as Ausgaben, Kategorie, Konten).
- `display: flex; align-items: center; gap: 6px; font: var(--t-subhead); font-weight: 600; margin: 0;`
- A 16 px `arrow-up` or `arrow-down` glyph plus words: „12 % weniger als üblich".
- Colour comes from direction × whether that direction is good:
  - good: `--good-text`
  - bad: `--critical-text`
  - neutral (within ±5 %, or a decline that is no alarm, such as net worth): `--ink-2`
- Option `delta: {dir: "up"|"down"|"flat", good: true|false|null, text}`.

**Rules.**
- Exactly one hero per view.
- Every hero has a label, a value and an explain line.
- The status line, the delta line and the link are optional per screen (§5).

### 4.6 Sections

```html
<section class="section">
  <div class="section-head"><h2>Nächste 7 Tage</h2><a class="section-link" href="#/start/prognose">Alle</a></div>
  …one .group or .card…
  <p class="section-foot">Footer text explaining a term.</p>
</section>
```

- `.section { margin-top: var(--section-gap); }`
- `.section-head`:
  - `display: flex; align-items: baseline; justify-content: space-between; gap: 12px; margin: 0 0 var(--section-head-gap);`
    (D15: the title starts exactly where the card below starts, 16 px from the screen edge on the phone)
  - `h2 { margin: 0; font: var(--t-title3); font-weight: 700; letter-spacing: var(--ls-title3); }`
- `.section-link`: `font: var(--t-body); color: var(--tint); min-height: 44px; display: inline-flex; align-items: center; margin: -12px 0;`
- `.section-count`: `font: var(--t-subhead); color: var(--ink-2);` for example „1 von 3".
- `.section-foot`: `font: var(--t-footnote); letter-spacing: var(--ls-footnote); color: var(--ink-2); margin: 6px 16px 0;`
- **List group header** inside a page (day groups in Buchungen, category groups in Verträge):
  - `.group-head { display: flex; justify-content: space-between; gap: 12px; margin: 20px 16px 6px; font: var(--t-subhead); font-weight: 600; letter-spacing: var(--ls-subhead); color: var(--ink-2); }`
  - The right part is `tabular-nums`.
  - Sentence case. **No uppercase section labels anywhere** (they read dated).

### 4.7 Groups, cards and rows

**Containers.**
- `.group` (inset grouped list): `background: var(--surface); border-radius: var(--r-lg); overflow: hidden; box-shadow: var(--card-ring);`
  - Inside a sheet: `background: var(--surface-sheet-row)`.
- `.card` (padded surface): the same background, radius and ring, plus `padding: var(--card-pad)`.
- `.card.tight` is an alias of `.group`.
- `.list` stays as a semantic wrapper (`ul`/`div`) with no styling of its own.

**Data row `.item`.** Booking, contract, upcoming payment, category, account.
```css
.item { position: relative; display: flex; align-items: center; gap: 12px; width: 100%;
        min-height: var(--row-data); padding: 10px 16px; border: 0; background: none; text-align: left;
        color: inherit; font: inherit; text-decoration: none; transition: background var(--dur-press); }
.item + .item::before, li + li > .item::before {
        content: ""; position: absolute; top: 0; right: 0; left: var(--row-inset);
        border-top: 0.5px solid var(--separator); }
.item.no-lead + .item::before, .item.no-lead + .item.no-lead::before { left: 16px; }
.item.date-lead + .item::before { left: var(--row-inset-date); }
.item .body  { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 1px; }
.item .title { font: var(--t-headline); letter-spacing: var(--ls-headline); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.item .meta  { font: var(--t-subhead); letter-spacing: var(--ls-subhead); color: var(--ink-2);
               display: flex; align-items: center; gap: 4px; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.item .meta svg { width: 13px; height: 13px; flex: none; }
.item .end   { flex: none; display: flex; flex-direction: column; align-items: flex-end; gap: 1px; text-align: right; }
.item .amount { font: var(--t-body); font-weight: 500; letter-spacing: var(--ls-body); font-variant-numeric: tabular-nums; white-space: nowrap; }
.item .amount.pos { color: var(--money-in); }
.item .amount.alert { color: var(--money-alert); }
.item .amount.muted { color: var(--ink-2); }        /* transfers, not counted */
.item .end .meta { font: var(--t-footnote); }
.item > .chev { width: 9px; height: 15px; flex: none; color: var(--glyph); }   /* stroke 2.2 */
a.item:active, button.item:active { background: var(--fill-pressed); }
@media (hover: hover) { a.item:hover, button.item:hover { background: var(--surface-2); } }
```
- **Chevron only** on rows that open a page. Rows that open a sheet have none.
- **Exception inside sheets:** a form row that opens a choice list (Kategorie, Konto, Rhythmus, Zeitraum) shows its value in `--ink-2` followed by a chevron. This is the iOS form pattern.
- The first row of a group has no separator.

**Settings row `.item.setting`.**
- `min-height: var(--row-min)`. Separator inset `--row-inset-sm`.
- Leading `.icon-tile`: 29 × 29, `border-radius: var(--r-icon)`, `background: var(--glyph)` (neutral grey), white 17 px glyph.
  - Only the „Bankverbindungen" tile uses `--tint-fill`. No other tile is coloured.
- `.title` uses `font: var(--t-body)` (400).
- Trailing `.value`: `font: var(--t-body); color: var(--ink-2);` then the chevron.

**Switch row `.item.switch-row`.** A `<label>` that wraps the text and the switch (§4.19), so the whole row toggles it.

**Destructive row `.item.danger`.** `.title { color: var(--critical-text); font-weight: 400; }` Centred when it stands alone („Abmelden").

**Disclosure row `.item[aria-expanded]`.**
- The chevron points down and rotates 180° when open (`--dur-base`).
- The content follows in `.disclosure-body`, using `display: grid; grid-template-rows: 0fr → 1fr` with transition `--dur-base`.
- Under reduced motion there is no transition.

**Status in rows.**
- A `.tag` (§4.10) may replace the end meta.
- „vorgemerkt" is never a coloured pill in lists. It is a 13 px clock glyph plus the word in the meta line.
- The shared account shows a 14 px two-person glyph after the title, with `aria-label="Gemeinschaftskonto"`.

### 4.8 Avatar

**Category avatar `.avatar`.** Tinted, calm in long lists (Klartext). Never a solid saturated squircle.
```css
.avatar { --c: var(--cat-other); width: 36px; height: 36px; flex: none; border-radius: var(--r-sm);
          display: grid; place-items: center;
          background: color-mix(in srgb, var(--c) var(--avatar-bg-mix), var(--surface));
          color: color-mix(in srgb, var(--c) var(--avatar-fg-mix), var(--ink)); }
.avatar svg { width: 20px; height: 20px; stroke-width: 1.9; }
.avatar.lg { width: 56px; height: 56px; border-radius: var(--r-md); }   .avatar.lg svg { width: 30px; height: 30px; }
.avatar.sm { width: 29px; height: 29px; border-radius: var(--r-icon); } .avatar.sm svg { width: 17px; height: 17px; }
.sheet .avatar { background: color-mix(in srgb, var(--c) var(--avatar-bg-mix), var(--surface-sheet-row)); }
@supports not (background: color-mix(in srgb, red 50%, blue)) { .avatar { background: var(--fill); color: var(--ink-2); } }
```
- `avatar(groupKey, iconName, {size})` sets `style="--c: var(--cat-<group>)"` for the 8 slotted groups (wohnen, lebensmittel, essen, mobilitaet, shopping, freizeit, reisen, versicherungen), and `--cat-other` for everything else.
- The `data-group` attribute stays for compatibility.

**Account monogram** (connections, assistant): the same 36 / 56 px squircle with `--c: var(--tint-fill)` and 2–3 letters („DKB", „TR") in `font: var(--t-footnote); font-weight: 700`. No bank logos.

### 4.9 Date tile

- `.date-tile`: 40 × 44, `border-radius: var(--r-sm); background: var(--surface-2); display: grid; place-content: center; text-align: center; line-height: 1;`
- `.wd`: `font: var(--t-caption2); font-weight: 600; text-transform: uppercase; color: var(--ink-2);`
- `.d`: `font: 700 1rem/1.1 var(--font); font-variant-numeric: tabular-nums; margin-top: 2px;`
- It replaces the avatar in „Nächste 7 Tage" and „Bis zum Gehalt fällig" rows. The row gets `.item.date-lead`.

### 4.10 Tags, badges and status labels

`.tag` (state or fact):
- `display: inline-flex; align-items: center; gap: 4px; height: 22px; padding: 0 8px; border-radius: var(--r-pill); font: var(--t-footnote); font-weight: 600; letter-spacing: var(--ls-footnote); white-space: nowrap;`
- svg 13 px.

| Class | Background / text | Glyph | Words used |
|---|---|---|---|
| `.tag.good` | `--good-soft` / `--good-text` | check-circle | „im Plan", „aktuell", „erreicht", „eingehalten", „bestätigt" |
| `.tag.warning` | `--warning-soft` / `--warning-text` | triangle | „wird knapp", „teurer", „Frist läuft ab", „Anmeldung nötig", „hinkt hinterher" |
| `.tag.critical` | `--critical-soft` / `--critical-text` | exclamation-circle | „überschritten", „Fehler", „im Minus", „reicht nicht" |
| `.tag.neutral` | `--fill` / `--ink-2` | context glyph (clock, repeat …) | „vorgemerkt", „gekündigt", „nicht abgebucht", „Beispiel", „Vertrag", „archiviert" |
| `.tag.shared` | `--fill` / `--ink-2` (a fact, not a link: blue means „tippen", SW-13) | two persons | „Gemeinsam" |

- Never colour without the glyph and the word.
- Status words in a tag are lowercase („erreicht", „hinkt hinterher"); a noun keeps its capital („Gehalt", „Fehler",
  „Freigabe nötig"). At the start of a line (a hero status) the same word is in sentence case („Erreicht", D17).
- Legacy `.badge` maps to `.tag.neutral`.
- Legacy `.badge.good`, `.badge.warn`, `.badge.alert`, `.badge.info` and `.badge.accent` map to `.tag.good`, `.tag.warning`, `.tag.critical`, `.tag.neutral` and `.tag.shared`.

### 4.11 Buttons

```css
.btn { position: relative; display: inline-flex; align-items: center; justify-content: center; gap: 8px;
       min-height: 44px; padding: 0 20px; border: 0; border-radius: var(--r-pill); cursor: pointer;
       font: var(--t-headline); letter-spacing: var(--ls-headline); text-decoration: none; white-space: nowrap;
       background: var(--tint-soft); color: var(--tint);                    /* default = secondary (tinted) */
       transition: transform var(--dur-press), background var(--dur-press); }
.btn:active { transform: scale(var(--press-scale)); }
.btn.primary { background: var(--tint-fill); color: #fff; min-height: 50px; padding: 0 24px; }
.btn.primary:active { background: var(--tint-fill-pressed); }
.btn.block { width: 100%; min-height: 50px; }
.btn.plain, .btn.ghost, .linklike { background: none; color: var(--tint); font: var(--t-body); padding: 0 8px; }
.btn.plain.strong { font-weight: 600; }
.btn.small { min-height: 34px; padding: 0 14px; font: var(--t-subhead); font-weight: 600; }
.btn.small::after { content: ""; position: absolute; inset: -5px 0; }
.btn.danger { background: none; color: var(--critical-text); font: var(--t-body); }
.btn.danger.filled { background: var(--danger-fill); color: #fff; font: var(--t-headline); }   /* confirm sheets only */
.btn.icon { width: 36px; min-height: 36px; padding: 0; border-radius: 50%; background: var(--fill); color: var(--ink); }
.btn.icon::after { content: ""; position: absolute; inset: -4px; }
.btn:disabled, .btn[aria-disabled="true"] { opacity: 0.4; pointer-events: none; }
.btn svg { width: 20px; height: 20px; }
.btn.small svg { width: 16px; height: 16px; }
```

- **One `.btn.primary` per screen or sheet**, and it sits in the lower half or in `.sheet-foot`.
- Secondary buttons use `--tint-soft`, never `--fill`: tint on fill is 4.36:1 and fails.
- **Loading** (`busy()`): the label stays, a 16 px `.spinner` replaces the leading glyph, the width is locked (`min-width` = current width), and `aria-busy="true"` is set.
- **Sheet footer:**
  - `.sheet-foot { position: sticky; bottom: 0; display: flex; flex-direction: column; gap: 4px; padding: 12px 16px calc(12px + var(--safe-bottom)); background: var(--surface-sheet); }`
  - It holds the primary block button and at most one plain button below it.

### 4.12 Chips, segmented control, menu button, popover

**Chips.**
- `.chips`: `display: flex; gap: 8px; overflow-x: auto; scroll-snap-type: x proximity; scrollbar-width: none; margin: 0 calc(-1 * var(--gutter)); padding: 0 var(--gutter); mask-image: linear-gradient(to right, #000 calc(100% - 24px), transparent);`
- `.chip`:
  - `position: relative; flex: none; display: inline-flex; align-items: center; gap: 6px; min-height: 34px; margin: 5px 0; padding: 0 14px; border: 0; border-radius: var(--r-pill); background: var(--fill); color: var(--ink); font: var(--t-subhead); font-weight: 500; scroll-snap-align: start;`
  - `::after { inset: -5px 0 }` (44 px target).
- Active (`aria-pressed="true"` or `.active`): `background: var(--ink); color: var(--ink-inverse);`
- Menu chip: trailing 12 px chevron-down. When a value is set, it shows the value („DKB Girokonto") and a trailing ✕ inside its own 44 px button that clears the filter.
- Tag chips (Stichwörter): `.chip.tagchip { background: var(--tint-soft); color: var(--tint); min-height: 30px; }` with a leading 14 px tag glyph.
- Preset chips (single choice): a container with `role="radiogroup"`; each `.chip[role="radio"][aria-checked="true"]` gets the active style plus a 14 px check before the label. In a sheet or detail group, preset chips wrap (`flex-wrap: wrap`) instead of scrolling.

**Segmented control.**
- `.segmented`: `position: relative; display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; height: auto; min-height: 36px; padding: 2px; margin: 4px 0; border-radius: var(--r-pill); background: var(--fill);` – the track grows with Dynamic Type (PH-12); the thumb follows (top/bottom 2 px).
- The extra margin makes the touch area 44 px: `.segmented button::after { inset: -6px 0 }` on a button that never clips (`overflow: visible`, PH-01).
- `.segmented button`: `position: relative; z-index: 1; min-height: 32px; padding: 4px 12px; border: 0; background: none; border-radius: var(--r-pill); font: var(--t-subhead); font-weight: 500; color: var(--ink); white-space: nowrap; overflow: visible;`
  - The label sits in `<span class="seg-label">` (`display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0`), so only the text ends in „…", never the hit area.
  - `[aria-selected="true"] { font-weight: 600; }`
- `.seg-thumb`: `position: absolute; top: 2px; bottom: 2px; left: 2px; width: calc((100% - 4px) / var(--n)); border-radius: var(--r-pill); background: var(--seg-thumb); box-shadow: var(--shadow-raised); transform: translateX(calc(var(--i) * 100%)); transition: transform 300ms var(--ease-spring);`
- At most 3 segments. Counts go inside the label („Ausgaben 14"). At most one segmented control per screen.
- `role="tablist"` with `role="tab"` buttons, or `role="radiogroup"`. ←/→ move the selection.

**Menu button.**
- `.menu-btn`: `position: relative; display: inline-flex; align-items: center; gap: 6px; min-height: 36px; padding: 0 14px; border: 0; border-radius: var(--r-pill); background: var(--fill); color: var(--ink); font: var(--t-subhead); font-weight: 600;`
- Trailing chevron-down 12 px. `::after { inset: -4px 0 }`.

**Popover.**
- `.popover`: `position: fixed; z-index: var(--z-popover); min-width: 220px; max-width: min(320px, calc(100vw - 32px)); max-height: 60dvh; overflow: auto; padding: 4px 0; border-radius: var(--r-md); background: var(--surface-menu); -webkit-backdrop-filter: var(--mat-blur); backdrop-filter: var(--mat-blur); box-shadow: var(--shadow-float);`
- It anchors below the trigger, and flips above it when there is no space.
- Rows: 44 px, `font: var(--t-body)`, padding `0 16px 0 40px`. The selected row has a 16 px check (`--tint`, stroke 2.4) at the left. 0.5 px separators. Destructive rows use `--critical-text`.
- Opens with `opacity 0 → 1; transform: scale(.9) → 1`, origin at the anchor, `--dur-fast`.
- Closes on outside tap, Esc or selection. Focus moves to the first row; arrow keys move between rows.

### 4.13 Charts (dataviz rules)

**Colour jobs, in order of precedence:**

| Job | Marks | Token |
|---|---|---|
| Single magnitude series | balance lines (Prognose, Vermögen) | `--chart-line` (blue) line + 10 % area |
| Emphasis (one mark among context) | Verlauf columns, category 6-period columns | selected `--data-ink` (graphite), others `--data-muted` |
| One series of named rows | ranked category bars, Unterkategorien | `--data-ink` for every bar, never per-category colours. Identity comes from the tinted avatar and the printed name. |
| One ratio against a limit | meters | `--meter-fill` graphite (`--data-ink`) on `--meter-track` (`--data-track`), never the tint (W07); warning / critical by state |
| State | – | status tokens only, with a glyph and a word |

- The tint (`--tint`, `--tint-fill`) is never used for a data mark.
- **No donuts, rings, gauges or dual axes. No thin or tall segmented bars in this release** (the helper stays for compatibility).

**Every chart:**
- Sits in a `<figure class="chart-card">` inside a `.card`.
  - `figcaption` holds the title (`--t-headline`) and a subtitle (`--t-footnote`, `--ink-2`).
- `.chart` is a `<div>` whose height includes the axis band. The SVG has `role="img"` and an `aria-label` that states the answer, for example „Tiefster Stand 4.820 € am 22. Dezember".
- `.chart-tip`:
  - `position: absolute; pointer-events: none; padding: 8px 12px; border-radius: 12px; background: var(--surface-menu); -webkit-backdrop-filter: var(--mat-blur); backdrop-filter: var(--mat-blur); box-shadow: var(--shadow-float);`
  - The value comes first (`--t-subhead`, weight 700, tabular), then the label (`--t-footnote`, `--ink-2`).
  - Series keys are 12 × 2 px lines.
- **Table view.**
  - `<details class="table-toggle"><summary>[table 16] Als Tabelle</summary><div class="table-scroll"><table class="data">…</table></div></details>`
  - `summary`: `.btn.plain`-styled, 44 px, `font: var(--t-subhead); font-weight: 500;`
  - `table.data`:
    - `width: 100%; border-collapse: collapse; font: var(--t-subhead);`
    - `th { font: var(--t-footnote); font-weight: 600; color: var(--ink-2); text-align: left; }`
    - `td, th { padding: 10px 8px; border-bottom: 1px solid var(--separator-solid); }`
    - `.r { text-align: right; font-variant-numeric: tabular-nums; }`
- **Refetch:** the old chart stays at `opacity: .5` (`.is-stale`) until the new data arrives. No skeleton, no layout jump.
- No draw-in animation.

**Line chart.** `lineChart(el, opts)`.

| Option | Value |
|---|---|
| `points` | `[{x: "2026-12-10", y: cents, events: [{name, amount}]}]` |
| `height` | 96 compact (Übersicht), 140 (Vermögen), 200 (Prognose) |
| `axis` | `"right"` or `"none"` |
| `markers` | `[{index, label}]`, at most 3 |
| `threshold` | `{value, label}` |
| `format` | value formatter |
| `onScrub(point \| null, index)` | called while scrubbing; `null` on release |
| `onTap()` | called on a tap without movement |
| `ariaLabel` | the answer sentence |

- **Marks.**
  - 2 px `--chart-line`, round joins and caps.
  - Area: same colour at `--chart-area-opacity`, down to the plot bottom.
  - The part below the threshold is **not** recoloured. The marker label and the hero tag say it in words.
- **Y axis.**
  - At most one, on the **right** (Stocks style), in a 44 px band.
  - 3–4 nice ticks in `--t-caption`, `--chart-label`, tabular, whole euros; „28 Tsd. €" from 10.000.
  - Gridlines: 1 px solid `--chart-grid`.
  - The domain is nice-rounded around min and max, and includes the threshold and 0 when the data comes within 10 % of them.
  - The zero line is `--chart-axis`.
- **X axis.** Three labels (start, middle, end) in `--t-caption`, `--ink-2`, for example „heute", „23. Dez.", „1. Feb.".
- **Threshold** (Puffer, or 0 €): 1 px **solid** `--chart-axis`, never dashed. Its label sits at the right end, just above the line, in `--t-caption` 600, `--ink-2`, with a 3 px `--chart-surface` halo (`paint-order: stroke`): „Puffer 300 €".
- **Markers.**
  - 8 px dots in `--chart-line` with a 2 px `--chart-surface` ring.
  - Only at the salary day („Gehalt"), the lowest point („Tiefster Stand") and the end (detail charts only).
  - Labels in `--t-caption` 600, `--ink-2`, with a halo, placed on the side the line is not heading to. Never in the series colour.
- **Compact mode** (Übersicht card, `axis: "none"`, height 96):
  - No ticks and no labels inside the SVG.
  - The two marker captions are HTML below the chart, in `--t-footnote` `--ink-2`, left and right aligned: „Gehalt 23. Dez." and „Tiefster Stand 4.820 € · 22. Dez.".
- **Interaction.**
  - Pointer move, or touch press-and-drag, shows a 1 px `--glyph` crosshair that snaps to the nearest day, plus an 8 px dot.
  - On detail charts, a tooltip shows the value, the date, and up to 3 events of that day („congstar −15,00 €", „+2 weitere").
  - Touch: the hit layer has `touch-action: pan-y`, so vertical scrolling still works. Scrubbing starts after a 120 ms hold or more than 8 px horizontal movement.
  - Compact chart: no tooltip. `onScrub` rewrites the hero explain line to „Mi., 10. Dez.: 5.120 € auf den Alltagskonten", and the text reverts on release.
  - A tap without movement (< 250 ms, < 8 px) calls `onTap`.
  - Keyboard: the chart is focusable (`tabindex="0"`). ←/→ move one day, Home/End jump to the ends, Esc hides. The live region reads the value.

**Column chart (single series, emphasis form).** `columnChart(el, opts)`.

| Option | Value |
|---|---|
| `data` | `[{label: "Nov.", title: "Gehaltsmonat November · 27. Okt. – 26. Nov.", value, rows: [{name, value}], running}]` |
| `selected` | index of the selected column |
| `onSelect(i)` | called when a column is chosen |
| `average` | `{value, label}` |
| `height` | 160 |

- **Layout.**
  - 6 slots at < 1000 px, 12 at ≥ 1000 px (the page passes the matching data).
  - Right y-axis band of 40 px with 2 ticks (0 and a nice max) in `--t-caption`.
  - At 358 px wide each slot is about 53 px, so every tap target is ≥ 44 px.
- **Columns.**
  - 20 px wide (24 px at most), centred in the slot.
  - 4 px rounded top, square base, standing on a 1 px `--chart-axis` baseline.
  - The selected column is `--data-ink`, the others `--data-muted`.
  - The selected column carries a direct label above it: whole euros in `--t-caption` 600, `--ink`.
- **Average line.** 1 px solid `--ink-2` across the plot. Its label sits right-aligned above the line: „Ø 2.240 €" in `--t-caption` 600, `--ink-2`, with a halo.
- **X labels.** Short month of the period's label month („Juli", „Aug.", „Sept.") in `--t-caption`, `--ink-2`. The selected one is 600 and `--ink`.
- **Interaction.**
  - Each slot is a focusable `<rect>` hit area spanning the full slot × the full height.
  - Hover or focus shows a tooltip with the title and rows „Rein", „Raus", „Übrig", plus „läuft noch" for the running period.
  - Click, tap, Enter or Space calls `onSelect(i)`.

**Ranked bars.** Not SVG: a bar inside a row.
- `.rank-bar { display: block; height: 6px; margin-top: 6px; border-radius: 0 3px 3px 0; background: var(--data-ink); width: calc(var(--r) * 100%); min-width: 2px; }`
- `--r` = value / largest value in the list.
- The bar sits inside `.item .body`, below the title/amount line.
- Every bar in the list has one hue. There is no Ø tick: the comparison is written in the meta line.

**Not used anywhere:** sparklines, stacked bars, pies.

### 4.14 Meter and meter pair

`meter(ratio, state, tick, {valuetext})` returns:

```html
<div class="meter warn" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="74"
     aria-valuetext="484 von 650 Euro, noch 166 Euro übrig"><span style="width:74%"></span><i class="tick" style="left:19%"></i></div>
```
```css
.meter { position: relative; height: 8px; border-radius: 4px; background: var(--meter-track); }
.meter > span { position: absolute; inset: 0 auto 0 0; border-radius: 4px; background: var(--meter-fill); }
.meter.warn { background: var(--meter-warn-track); }  .meter.warn > span { background: var(--warning); }
.meter.over { background: var(--meter-over-track); }  .meter.over > span { background: var(--critical); width: 100% !important; }
.meter.neutral { background: var(--data-track); }     .meter.neutral > span { background: var(--data-ink); }
.meter .tick { position: absolute; top: -3px; width: 2px; height: 14px; margin-left: -1px; border-radius: 1px; background: var(--meter-tick); }
.meter.dense { height: 6px; } .meter.dense .tick { top: -4px; }
```

- **Text is always next to the meter.** Left: the remainder in `--t-subhead` 600 („noch 166 € übrig"). Right: a `.tag` when the state is not ok. Meta line: „484 von 650 € · 7,21 € pro Tag".
- The **tick** means „where you should be today". It is explained once per screen in the hero explain line or a footer: „Der Strich zeigt, wo du heute stehen dürftest."
- **Meter pair** for the Budgets hero, „Geld vs. Zeit" (Instrument graft), from `meterPair({money, moneyState, time, moneyText, timeText})`:
  - Two rows on one 0–100 % scale.
  - Row layout: label (`--t-footnote` 600, `--ink-2`, width 2.6rem: „Geld" / „Zeit"), an 8 px bar, and a right value (`--t-footnote` 600, tabular: „13 %" / „Tag 5 von 27").
  - The Geld bar uses its state colour. The Zeit bar is `--data-ink` on `--data-track`.
  - It is read through the hero explain line: „Ist ‚Geld' kürzer als ‚Zeit', gibst du langsamer aus, als die Zeit vergeht."

### 4.15 Stat tiles

- `.tiles`: `display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: 8px;`
- `.tiles.three` uses `minmax(6.4rem, 1fr)`: three fit at 390 px and wrap at large text sizes.
- `.tile`:
  - `padding: 14px 16px; border-radius: var(--r-lg); background: var(--surface);` On the page.
  - Inside a `.card`: `background: var(--surface-2); border-radius: var(--r-md);`
- `.tile .label`: `font: var(--t-footnote); font-weight: 600; color: var(--ink-2);` Sentence case, no colon.
- `.tile .value`: `font: var(--t-title2); letter-spacing: var(--ls-title2); white-space: nowrap;` Proportional figures, whole euros.
- `.tile .delta`: `font: var(--t-footnote); font-weight: 500;` A 12 px arrow plus words.
  - Colour: `--good-text` or `--critical-text` from direction × whether that direction is good; otherwise `--ink-2`.
  - It always names the baseline: „12 % weniger als üblich", „wie üblich".
- Tiles are not pressable.
- Legacy `.kpis` / `.kpi` / `.kpi .label|.value|.hint` map to `.tiles` / `.tile` / `.label|.value|.delta`.

### 4.16 Toast

- `.toast-host`: `position: fixed; z-index: var(--z-toast); left: 50%; transform: translateX(-50%); bottom: calc(var(--tabbar-bottom) + var(--tabbar-h) + 12px); width: min(92vw, 440px); display: flex; flex-direction: column; align-items: center; gap: 8px; pointer-events: none;`
  - With the tab bar hidden (modal, keyboard) or at ≥ 1000 px: `bottom: calc(var(--safe-bottom) + 16px)`.
- `.toast`:
  - `pointer-events: auto; display: flex; align-items: center; gap: 10px; min-height: 48px; padding: 0 20px; border-radius: var(--r-pill); background: var(--mat-glass); -webkit-backdrop-filter: var(--mat-blur); backdrop-filter: var(--mat-blur); box-shadow: var(--shadow-float); font: var(--t-subhead); font-weight: 600; color: var(--ink);`
  - Leading 18 px glyph (check by default).
  - Optional action: `.btn.plain.strong` „Rückgängig" in `--tint`.
- Enters with a 12 px rise and fade over 400 ms `--ease-bounce`; fade only under reduced motion.
- Visible for 3 s, or 5 s with an action. Errors stay for 6 s and use the exclamation-circle glyph in `--critical`; the text stays `--ink`.
- **Never a red surface.** At most 2 toasts at once.
- `role="status"` on the host.

### 4.17 Empty state, skeleton, loading

**Empty state.**
- `.empty`: `display: flex; flex-direction: column; align-items: center; text-align: center; gap: 8px; padding: 40px 24px;`
- Icon: a 64 px circle in `--fill` with a 28 px glyph in `--ink-2`.
- `h3`: `font: var(--t-title3); font-weight: 700;`
- `p`: `font: var(--t-subhead); color: var(--ink-2); max-width: 32ch;`
- **Exactly one** action button: secondary, or primary when the screen has no other primary.
- The text always says **what will appear here, when, and how to get it**. The final texts are in §5.

**Skeleton.**
- Only on a first load without data that takes longer than 300 ms. The shapes follow the final layout:
  - hero: a 15 px line at 55 %, a 56 px bar at 60 %, two 15 px lines;
  - rows: a 36 px squircle plus lines at 60 % and 40 %.
- `.skeleton { background: var(--fill); border-radius: 6px; }`
- Opacity pulses 1 → .55 → 1 over 1.4 s, only under `prefers-reduced-motion: no-preference`. No shimmer gradient.
- For VoiceOver the skeleton box is `role="status"` with a visually hidden „Wird geladen" (round 2, W11); never an
  `aria-label` on the `<div>` itself.

**Spinner.** `.spinner` 20 px (16 in buttons), border 2.5 px `--separator-strong`, top border `--tint`, 0.8 s linear rotation. Under reduced motion it rotates at 1.6 s.

### 4.18 Sheets, action sheets, confirm

**Structure.**
```html
<div class="overlay">
  <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="sheet-title-N" data-detent="medium">
    <button class="sheet-grabber" aria-label="Größe ändern"></button>
    <div class="sheet-head">
      <div class="sheet-lead">[.btn.plain "Abbrechen"]</div>
      <h2 class="sheet-title" id="sheet-title-N">Titel</h2>
      <div class="sheet-trail">[.btn.plain.strong "Fertig"] or [.sheet-close]</div>
    </div>
    <div class="sheet-body">…</div>
    <div class="sheet-foot">…</div>      <!-- optional -->
  </div>
</div>
```

**Overlay and sheet.**
- `.overlay`: `position: fixed; inset: 0; z-index: var(--z-sheet); background: var(--scrim);` fades in over `--dur-fast`.
- `.sheet`: `position: fixed; display: flex; flex-direction: column; background: var(--surface-sheet); box-shadow: var(--shadow-sheet); max-width: var(--sheet-max); margin: 0 auto;`

**Detents.**

| Detent | Geometry |
|---|---|
| Medium | floats with an 8 px inset: `left: 8px; right: 8px; bottom: calc(8px + var(--safe-bottom)); border-radius: var(--r-sheet-float); max-height: min(62dvh, 560px);` |
| Large | `left: 0; right: 0; bottom: 0; top: calc(var(--safe-top) + 8px); border-radius: var(--r-sheet) var(--r-sheet) 0 0;` |

- `detent: "auto"` (the default) measures after mounting: medium if the content fits, otherwise large.

**Parts.**
- `.sheet-grabber`: `width: 36px; height: 5px; border-radius: 3px; background: var(--fill-2); margin: 6px auto 0; border: 0;` Hit area 44 × 24 via `::after`. A tap toggles medium ↔ large.
- `.sheet-head`: `display: grid; grid-template-columns: minmax(max-content, 1fr) minmax(0, max-content) minmax(max-content, 1fr); align-items: center; gap: 8px; min-height: 56px; padding: 0 16px;` Lead and trail keep their width.
  - `.sheet-title`: `font: var(--t-headline); letter-spacing: var(--ls-headline); margin: 0; min-width: 0; text-align: center; text-wrap: balance; overflow-wrap: break-word;` Never „…" (W08): a title that does not fit between lead and trail wraps to a second, balanced line, breaking between words.
- `.sheet-close`: 30 px circle, `background: var(--fill-2); color: var(--ink-2);` with a 12 px ✕ (stroke 2.4). 44 px target. aria-label „Schließen".
- Header rule:
  - A sheet with unsaved edits shows „Abbrechen" (leading) and „Sichern" or „Fertig" (trailing, strong).
  - A read-only sheet shows only the close circle.
- `.sheet-body`: `flex: 1; overflow: auto; overscroll-behavior: contain; padding: 0 16px 16px;`
  - Groups inside use `--surface-sheet-row`.

**Motion.**
- Enter: `transform: translateY(100%) → 0` over `--dur-sheet` `--ease-spring`.
- Exit: `→ translateY(100%)` over `--dur-dismiss` `--ease-in`.
- Under reduced motion: a 120 ms crossfade.
- **[P1] drag:** pointer down on the grabber or head.
  - The sheet follows the finger downward; upward it rubber-bands at 0.3×.
  - On release it closes if `dy > 25 %` of its height or the velocity is > 0.5 px/ms.
  - On a medium sheet, dragging up more than 60 px switches to large.
  - Otherwise it springs back.
- **[P2]:** continuous dragging between detents, and dragging from the content when it is scrolled to the top.

**Behaviour.**
- Focus is trapped and returns to the opener on close.
- Esc closes. A tap on the overlay closes, except when there are unsaved edits; then it asks first through an action sheet: „Änderungen verwerfen?" [Verwerfen] [Weiter bearbeiten].
- `html` gets `overflow: hidden` while any sheet is open.
- Sheets may stack. The second sheet sits on top, and the first stays.

**At ≥ 700 px** a sheet is a centred dialog:
- `top: 50%; left: 50%; transform: translate(-50%, -50%); width: min(var(--dialog-w), calc(100vw - 48px)); max-height: 85dvh; border-radius: var(--r-dialog);` (wide: `--dialog-w-wide`).
- No grabber.
- Enters with `scale(.96) → 1` and fade, `--dur-base`.

**Action sheet.** `actionSheet({title, message, actions: [{label, value, danger, bold}], cancel: "Abbrechen"})` returns a Promise for the value.
- Phone: anchored to the bottom with 8 px margins.
  - A group (radius 14, `--surface-menu` with blur) holds the title (`--t-footnote` 600 `--ink-2`, centred), the message (`--t-footnote` `--ink-2`), and 56 px rows in `--t-body` `--tint`, centred; danger rows are `--critical-text`.
  - Below, with an 8 px gap, a separate group holds „Abbrechen" (`--t-headline`).
- Desktop: a centred 320 px alert.
- `confirmDialog(title, text, {confirm, danger})` stays as a wrapper around it.

### 4.19 Forms

**Grouped form (preferred in sheets).**
- `.form-group` = `.group` with `.form-row` items: `min-height: 52px; padding: 0 16px; display: flex; align-items: center; gap: 12px;` with a 0.5 px separator inset by 16 px.
- `label`: `font: var(--t-body); color: var(--ink); min-width: 7.5rem;`
- Controls are transparent, borderless, `font: var(--t-body)`, and right-aligned for short values.
- Footers under the group explain the fields.

**Stacked field** (legacy `.field`, kept):
- The label is `--t-footnote` 600 `--ink-2` with a 6 px gap.
- `.input`:
  - `min-height: 50px; padding: 0 14px; border: 0; border-radius: var(--r-md); background: var(--surface); box-shadow: inset 0 0 0 0.5px var(--separator); font: var(--t-body); color: var(--ink);`
  - In a sheet: `background: var(--surface-sheet-row)`.
  - `textarea.input` has `min-height: 96px; padding: 12px 14px;`
  - `select.input` uses `appearance: none` with a 12 px chevron-down background in `--glyph`.

**Amount field.** `amountInput(name, cents)` renders `.amount-input`:
- `font: var(--t-title1); text-align: center; inputmode="decimal"; autocomplete="off"`, placeholder „0,00 €".
- It parses with `parseEuro`.

**Switch.** `<input type="checkbox" role="switch" class="switch">`
```css
.switch { appearance: none; position: relative; flex: none; width: 51px; height: 31px; margin: 0; border-radius: 16px; background: var(--fill-2); transition: background var(--dur-fast); }
.switch::before { content: ""; position: absolute; top: 2px; left: 2px; width: 27px; height: 27px; border-radius: 50%; background: #fff; box-shadow: var(--shadow-raised); transition: transform 250ms var(--ease-bounce); }
.switch:checked { background: var(--tint-fill); }  .switch:checked::before { transform: translateX(20px); }
```
- It always sits in a `.switch-row` with a text label.

**Search field.**
- `.search-field`: `position: relative; display: flex; align-items: center; height: 36px; border-radius: var(--r-sm); background: var(--fill);`
- A 17 px magnifier in `--glyph` at 8 px from the left. The input: `flex: 1; height: 100%; padding: 0 32px 0 32px; border: 0; background: none; font: var(--t-body);`
- Placeholder in `--ink-2`.
- With a value, a clear button (circle-x 17 px in `--glyph`, 44 px target) appears at the right.
- On focus (phone only), a plain „Abbrechen" slides in from the right over `--dur-fast`.
- Attributes: `type="search" enterkeyhint="search" autocomplete="off"`.

**Validation.**
- A message below the field in `--t-footnote` `--critical-text` with a leading 13 px exclamation glyph.
- Never only a red border.
- The field gets `aria-invalid="true"` and `aria-describedby`.

### 4.20 Wallet strips (Konten only)

The one signature „Apple moment". Use it **only** on the Konten tab and as the header card on the account detail.

```html
<div class="wallet" role="list" aria-label="Alltagskonten">
  <a class="wallet-strip" role="listitem" href="#/konten/12" style="--acct: var(--acct-giro); z-index: 1">
    <span class="ws-top">[bank 20] <span class="ws-name">DKB Girokonto</span><span class="ws-balance">2.894,17 €</span></span>
    <span class="ws-sub">Girokonto · vor 2 Std.</span>
  </a> …
</div>
```

- `.wallet-strip`:
  - `position: relative; display: flex; flex-direction: column; justify-content: center; gap: 2px; min-height: 72px; padding: 14px 16px; border-radius: var(--r-wallet); background: var(--acct-sheen), var(--acct); color: var(--acct-ink); box-shadow: var(--shadow-wallet), var(--acct-ring); text-decoration: none;`
  - `transition: transform var(--dur-press)`; `:active { transform: scale(.98) }`.
- `.wallet-strip + .wallet-strip { margin-top: -8px; }` The z-index rises along the list. That gives the stacked look without covering any text.
- `.ws-top`: `display: flex; align-items: center; gap: 8px; font: var(--t-headline);`
  - `.ws-name` has ellipsis.
  - `.ws-balance { margin-left: auto; font-variant-numeric: tabular-nums; }`
- `.ws-sub`: `font: var(--t-footnote); color: var(--acct-ink-2); display: flex; align-items: center; gap: 4px;`
  - The connection problem reads „[triangle 13 in `--warning`] Anmeldung nötig".
- **Account type → colour:**

  | Account type | Colour |
  |---|---|
  | `giro` | `--acct-giro` (`--acct-shared` when `shared`) |
  | `credit` | `--acct-card` |
  | `savings` | `--acct-savings` |
  | `depot` | `--acct-depot` |
  | `cash`, `other` | `--acct-cash` |

- Credit card debt stays white text („−1.059,97 €") with the sub line „Kreditkarte · offen". It is never red on the dark strip.
- At most 6 strips per group. More becomes a row „Alle 9 Konten ›" → `#/einstellungen/konten`.

### 4.21 Hint row (Hinweise)

- `.hint` is a `.item`.
- Leading `.hint-tile`: 32 × 32, radius 8.
  - Background: the soft status colour by severity (`alert` → critical, `warn` → warning, `good` → good, `info` → `--fill`).
  - An 18 px glyph in the status text colour (`--ink-2` for info).
- Body:
  - Title in `--t-headline`, 1 line.
  - Text in `--t-subhead` `--ink-2`, clamped to 2 lines **on the Übersicht only**; the Hinweise page shows the whole
    body (the answer comes first, so 2 lines suffice on the Übersicht; W05).
- The trailing ✕ is a `.btn.icon`-sized plain button with a 16 px glyph in `--glyph`, a 44 px target and aria-label „Hinweis ausblenden".
- The row itself is an `<a href="{insight.url}">` (§7.6). No chevron, because it opens the target page and the hint is not hierarchy.

### 4.22 Attention row (broken connection)

- `attentionRows(attention)` (shared.js) returns a `.group` with `margin-top: 16px`. One row per connection with status `needs_login` or `error`:
  - Lead: `.icon-tile` 29 px on `--warning-soft` with a triangle glyph in `--warning-text`.
  - Title in `--t-subhead` 600 `--ink`:
    - `needs_login`: „Trade Republic: Anmeldung nötig"
    - `error`: „DKB: Abruf fehlgeschlagen"
  - Meta in `--t-footnote` `--ink-2`: „Umsätze seit 3 Tagen nicht aktualisiert." (or the friendly error).
  - End: `.btn.small` „Anmelden" (`needs_login`) or „Ansehen" (`error`) → `#/konten/verbindungen?login=<id>`.
- Used at the top of Übersicht and Konten (below the subtitle, above the hero).

### 4.23 Demo pill

- `.demo-pill`:
  - `display: inline-flex; align-items: center; gap: 8px; min-height: 36px; margin-top: 12px; padding: 0 14px; border-radius: var(--r-pill); background: var(--tint-soft); color: var(--tint); font: var(--t-subhead); font-weight: 600; position: relative;`
  - 16 px sparkle glyph. `::after { inset: -4px 0 }`.
- Text: „Beispieldaten · Eigene Konten verbinden ›" → `#/konten/verbinden`.
- `pageHeader` adds it on every root tab while `app.state.demo` is true (from `GET /api/auth/state`, §7.3).
- It disappears as soon as the first real account exists. It replaces the old big blue banner.

### 4.24 Setup checklist

- Rendered by the start package from foundation classes:
  - a `.section` with the head „Einrichten" and `.section-count` „1 von 3",
  - then a `.group.checklist`.
- Each row is a 64 px `.item`. Lead `.check-circle`:
  - 24 px. Open: `border: 1.5px solid var(--glyph)`. Done: `background: var(--good)` with a white 14 px check.
- Title `--t-headline`, meta `--t-subhead` `--ink-2`.
- The **current** step ends with `.btn.small` (secondary) and no chevron. Other open steps get a chevron. Done steps have the title in `--ink-2` and the meta „Erledigt".
- When the last step completes, the section collapses over `--dur-base` and the toast „Alles eingerichtet" appears.
- A plain „Ausblenden" under the group sets `setup_dismissed`.

### 4.25 Trust line

- `.trust-line`: `display: flex; flex-wrap: wrap; justify-content: center; align-items: center; gap: 4px 8px; margin: 24px 0 8px; font: var(--t-footnote); color: var(--ink-2); text-align: center;`
- Texts:
  - Real data: „Stand: heute, 9:12 · alle Konten aktuell" plus `.btn.plain` small „Aktualisieren" (44 px).
  - Demo: „Beispieldaten".
  - While syncing: a spinner plus „Wird aktualisiert …".
- It is omitted while an attention row is shown.
- „Aktualisieren" calls `POST /api/sync-all` and follows the jobs with `followJob` (toast progress, sheet only when a bank asks something).
- [P2] pull to refresh.

### 4.26 Rows with a 34 px amount (sheet hero)

- Booking and contract sheets show their amount with `--t-title1` at 34/700 (`.sheet-amount`), centred, under a 56 px avatar and the merchant in `--t-title2`. This is the one „hero" inside a sheet.
- Income uses `--money-in` with „+".

### 4.27 Icons that MUST exist in `dom.js`

All are own inline SVG paths in Lucide style. The ISC notice for any Lucide-derived path goes in `kassensturz/web/lib/LICENSE-lucide.txt` and in the header comment of `dom.js`.

- Navigation: `house`, `house.fill`, `list`, `list.fill`, `chart`, `chart.fill`, `doc`, `doc.fill`, `wallet`, `wallet.fill`, `gear`, `plus`, `chevron-right`, `chevron-left`, `chevron-down`, `close` (✕), `close-circle`, `info`, `search`, `share` (square with arrow up), `filter`, `sort`, `table`, `more` (•••)
- Status: `check`, `check-circle`, `check-circle.fill`, `exclamation`, `triangle`, `triangle.fill`, `exclamation-circle`, `clock`, `arrow-up`, `arrow-down`, `arrow-up-right`, `arrows-left-right` (⇄)
- Things: `bank`, `card`, `piggy`, `trend` (depot), `banknote`, `shared` (two persons), `lock`, `bell`, `calendar`, `target`, `flag`, `plane`, `gift`, `heart`, `car`, `tag`, `receipt`, `mail`, `phone`, `sparkle`, `refresh`, `trash`, `edit`, `copy`, `external`, `eye`, `eye-off`, `upload`, `download`, `logout`, `moon`, `sun`, `link`, `pause`
- Category glyphs: everything that exists today (`home`, `cart`, `utensils`, `car`, `bag`, `ticket`, `plane`, `heart`, `shield`, `landmark`, `graduation`, `users`, `gift`, `banknote`, `dots`, `income`, `repeat`), restyled to stroke 1.8.
- Aliases keep old names working: `start` → `house`, `contract` → `doc`, `more` → `more`, `settings` → `gear`, `right` → `chevron-right`, `left` → `chevron-left`, `down` → `chevron-down`, `alert` → `triangle`, `up` → `arrow-up`, `arrowdown` → `arrow-down`, `wealth` → `trend`, `budget` → `target`.
- **One glyph per concept** (D09, `GLYPH` in `dom.js`): Apple Pay → `card` (Einstellungen, the connect assistant,
  Weitere Wege, the booking sheet's tag), Bankverbindungen → `link` (Einstellungen, Konten), Rückblick → `calendar`
  (the Ausgaben row, the Hinweis tile, the empty state), a price increase → `arrow-up-right` (tags, „Jetzt wichtig",
  the price card, the Hinweis tile). `arrow-up` stays the hero delta's „mehr als".
- **Filled tab variants** use `fill="currentColor"` shapes:
  - `house.fill`: the solid house of the mock.
  - `list.fill`: filled dots with 2.2 strokes.
  - `chart.fill`: solid rounded columns.
  - `doc.fill`: a solid page with cut-out lines.
  - `wallet.fill`: a solid wallet.

### 4.28 App icon

- `icon.svg`: a 1024-unit square with no rounding (iOS masks it).
  - Background: a linear gradient top → bottom from `#1a8cff` to `#0062c4`.
  - The existing „K + dot" mark in white: stroke 9 % of the size, round caps, centred, with a safe zone of 20 % on every side.
- `icon-180.png`, `icon-192.png` and `icon-512.png` are rendered from the SVG (for example with Playwright or Chromium screenshots). 512 is maskable.
- In-app `LOGO` uses the same mark on `--tint-fill`.

### 4.29 Shared JS helpers (owner: foundation)

Signatures are the contract between packages. Keep the old exports working (marked „compat").

**`lib/dom.js`**
- `html`, `raw`, `esc`, `mount`, `on`, `$`, `$$`, `formData`: unchanged.
- `icon(name, {size, filled} = {})` → raw SVG. Unknown names fall back to `dots`.
- `avatar(groupKey, iconName, {size = 36} | small)`: compat. A boolean third argument means `sm`.
- `pageHeader({title, subtitle, actions = [], settings = true, back, inline = false, modal = false})`
  - `actions: [{icon, label, href | action}]`
  - `back: {label, href}`
  - The gear is added automatically on root tabs when `settings`.
  - The demo pill is added automatically on root tabs while `app.state.demo` is true.
- `hero({label, cents, whole, size: "lg"|"md", status: {tone, text, extra}, delta: {dir, good, text}, explain, link: {label, action|href}, valueLabel})`
  - `whole` = a preformatted whole-euro string for screens without cents.
- `section({title, link: {label, href}, count, body, foot, id})`
- `group(rows, {footer, tag = "div"})`
- `row({lead, title, meta, amount, amountTone: "pos"|"alert"|"muted", end, endMeta, href, action, data = {}, chevron, kind: "data"|"setting"|"plain"|"danger", value})`
  - `lead` = `avatar(…)` | `dateTile(…)` | `iconTile(name, {tint})` | `null`.
- `dateTile(iso)`, `iconTile(name, {tint = false})`, `tag(tone, text, iconName)`
- `segmented({name, options: [{value, label}], value})`
  - Emits a bubbling `change` CustomEvent with `detail.value` on the container `[data-seg=name]`.
- `chips(items: [{label, value, active, menu, removable}], {name, radio, label})`
  - With `label` the row is named: `role="radiogroup"` with `radio`, else `role="group"` (active filters).
- `menu(anchorEl, items: [{value, label, checked, danger, separatorBefore}])` → Promise<value | undefined>
- `switchRow({name, label, help, checked})`, `amountInput(name, cents, {label})`, `searchField({name, placeholder, value})`
- `sheet(title, content, {detent = "auto", lead, trail, foot, onClose, wide, dismissible = true})` → `{element, body, close(value), done, setTitle(text), setDetent(d)}`
  - `lead` / `trail` = `{label, action, strong}`; with no trail there is a close circle.
  - compat: `{wide, onClose}`.
- `actionSheet({title, message, actions, cancel})` → Promise
- `confirmDialog(title, text, {confirm, danger})` → Promise<boolean> (compat)
- `toast(message, {error, action: {label, onClick}, timeout})`, `showError(error)`, `busy(button, fn)`, `copyText(text)`
- `emptyState({icon, title, text, action})`: compat. The positional form `(icon, title, text, actionHtml)` is still accepted.
- `skeleton(kind = "list" | "hero" | "start" | number)`
- `LOGO`

**`lib/charts.js`**
- `lineChart(el, opts)` and `columnChart(el, opts)` per §4.13.
  - `columnChart` still accepts the old multi-series `series` option (compat).
- `meter(ratio, state, tick, {valuetext, dense})`, `meterPair(opts)`, `rankBar(ratio)` → html
- `tableView(headers, rows, numericCols)`: same signature, new markup.
- `legend(items)`, `segmentedBar(parts)`: compat only, unused in this release.
- `GROUP_COLORS`, `OTHER_COLOR`, `seriesColor(i)`: compat. New: `groupColor(key)` → `"var(--cat-…)"`.

**`lib/format.js`**
- Existing exports stay.
- New:
  - `dateShortDE(iso)` → „23. Dez." (year added when not the current year)
  - `relDay(iso)` → „heute" … „in 3 Tagen", else `dateShortDE`
  - `weekdayShort(iso)` → „Mi."
  - `periodLabel(start, end)` → „27. Nov. – 23. Dez."
  - `eurWhole(cents)` → „1.991 €"
  - `eurAxis(cents)` → „28 Tsd. €"
  - `pctWords(ratio, {more: "mehr", less: "weniger"})` → „12 % weniger"
  - `timeHM(isoUtc)` → „9:12"
  - `agoShort(isoUtc)` → „vor 2 Std.", „vor 3 Tagen", „gerade eben"

**`lib/shared.js`**
- `categories()`, `accounts()`, `invalidateCaches()`, `txListByDay(items)`, `accountOptions(...)`: unchanged API.
- `txRow(tx, opts)`: new row design (§5.5).
- `openTransaction(id, {onChange})`: the new booking sheet (§5.5.2).
- `pickCategory({title, current, kind})`: same API, new sheet design.
- New:
  - `pickAccount({title, current, filter})` → Promise<id>
  - `attentionRows(attention)` → html (§4.22)
  - `accountMenu(anchorEl, current)` → Promise<value>, offering „Alle Konten", „Nur Gemeinschaftskonto", „Nur private Konten" and each visible account

**`lib/jobs.js`**
- `followJob(job, {title})`: unchanged API, restyled.
- New `watchJob(jobId, {onUpdate, signal})` → Promise<finalJob>.
  - It polls `GET /api/jobs/{id}` every 1 s while the page is visible.
  - It stops polling while `document.visibilityState === "hidden"`, and polls **immediately** on `visibilitychange` to visible (app-switch to the bank app and back).
  - It resolves when `finished_at` is set.
  - The connect assistant uses it to draw its own steps.

**`lib/push.js`**: unchanged API.

**`lib/onboarding.js`** (new)
- `showWelcome({replay = false})` → Promise<"connect" | "demo" | "later">
- `showHomeScreenHelp()` → Promise
- `isIOSSafariNotInstalled()` → boolean

**`app` object** (exported from `app.js`, passed to `render`)
- `navigate(hash, {replace})`, `refresh()`, `setQuery(obj)`: unchanged.
- New:
  - `back()`
  - `closeModal()`
  - `state`: `{demo, test_instance, has_data, intro_seen}`, refreshed on every `refresh()`.

**`render(view, route, app)`**
- `route` gains `tab` (`"start"|"buchungen"|"ausgaben"|"vertraege"|"konten"|"einstellungen"`), `params` (`{id, month}`) and `parent` (`{label, href}` or `null`).

### 4.29a Mac command block (lead decision 6)

Some steps exist only on the Mac (password, devices, bank access, backups, export, lifting the Notfall-Sperre); the
app can never run them. Every place shows them the same way, from `lib/shared.js`:

- `commandBlock(cmd, {lead, help, cls})`: one plain sentence above (default „Das machst du einmal am Mac. Aus
  Sicherheitsgründen geht das nur dort."; `lead: ""` when the sentence stands right above), then one row with the
  command in monospace on `--fill` and „Kopieren" (`.btn.small`, aria-label „Befehl {cmd} kopieren") in the same row,
  then the plain button „So geht das am Mac". Only plain `kassensturz …` words (`macCommand()`); anything else renders
  nothing. Words never break inside („--jahr"). At large text (`html.large-text`, 1rem ≥ 28 px) the chip wraps: the
  command on its own full-width line (a long one still scrolls sideways), „Kopieren" under it, so the button never
  covers the command (W13b).
- „So geht das am Mac" (`macHelpSheet(cmd)`, `macHelpButton(cmd)`): one shared sheet with the three Terminal steps of
  docs/mac-einrichtung.md: „⌘ + Leertaste drücken, „Terminal“ tippen, Enter.", step 2, „Fertig, wenn Kassensturz es
  meldet." Opened from a command block (the button carries its command, OWN-11), the sheet first shows that command
  large (monospace 1.25rem on `--fill`, selectable as a whole, „Kopieren" beside it), and step 2 reads „Tippe ein:
  {cmd} – oder füge ihn mit ⌘ + V ein, wenn du ihn am iPhone kopiert hast (klappt mit Handoff). Dann Enter."
  Without a command step 2 stays „Den Befehl einfügen (⌘ + V), Enter."
- A command never stands inside a sentence, a footer or a row meta. Used on: the shell's blocked screens, Sicherheit
  (checks, Notfall-Sperre, „Am Mac einstellen"), Import & Export, Bankverbindungen (setup, E-Mail-Belege, the DKB
  assistant) and the job error „Der Bankzugang muss am Mac neu eingerichtet werden.".

### 4.30 Legacy class mapping (foundation keeps these working)

| Old class | Becomes |
|---|---|
| `.page-head` (h1 + `.sub` + `.actions`) | styled like `.titlebar` + `.subtitle` |
| `.card`, `.card.tight`, `.card-head` | `.card`, `.group`; `.card-head` styled like `.section-head` inside a card |
| `.section-title` | `.group-head` style (sentence case; the uppercase transform is dropped) |
| `.badge.*` | `.tag.*` (§4.10) |
| `.callout.good/.warn/.alert/.info` | an inline notice card: soft status background, radius 14, padding 12 × 14, 20 px glyph in the status text colour, title `--t-subhead` 600 `--ink`, text `--t-subhead` `--ink-2` |
| `.kpis` / `.kpi` | `.tiles` / `.tile` |
| `.btn` (default) | secondary tinted button (§4.11) |
| `.btn.ghost`, `.linklike` | `.btn.plain` |
| `.segmented button.active` | `[aria-selected=true]` look |
| `.list-day` | `.group-head` |
| `.empty` with svg + h3 + p | the new empty state |
| `.meter`, `.meter.warn`, `.meter.over` | the new meter |
| `.table-toggle summary` | „Als Tabelle" plain button |
| `.an-back`, `.mehr-back`, `.vb-back`, `.vt-back` | `.back-btn` |

---

## 5. Screens at 390 px

**Reference viewport.** iPhone 14/15, 390 × 844.
- Status bar / Dynamic Island: safe-top 59 px.
- The floating tab bar's top edge is at y ≈ 756.
- „Above the fold" means y < 756.

**Every screen description lists:**
- the route and owner,
- the question the screen answers,
- the layout top to bottom,
- content and copy,
- states: loading, empty, error,
- the first-time explanation,
- desktop changes.

Data sources are named. New fields are defined in §7.

### 5.1 Login and password setup (owner: foundation, `app.js`)

**Question.** „Wie komme ich rein?"

**Layout.** Vertically centred, `min-height: 100dvh`, max width 400 px, gutter padding.

1. App icon, 80 px, radius 18.
2. „Kassensturz" in `--t-title1`, centred.
3. Subline in `--t-body` `--ink-2`, centred:
   - login: „Melde dich an, um deine Finanzen zu sehen."
   - setup: „Willkommen! Lege ein Passwort fest."
4. *(Test instance only)* a warning notice card (`.callout.warn` style): title „Testversion", text „Mit Beispieldaten zum Ausprobieren. Bankverbindungen sind hier aus. Nach 15 Minuten ohne Nutzung wird alles zurückgesetzt."
5. `.form-group`, 1 row: label „Passwort", `type="password"`, `autocomplete="current-password"`, and an eye toggle (44 px, aria-label „Passwort anzeigen" / „Passwort verbergen").
   - A visually hidden `<input autocomplete="username" value="kassensturz">` before it lets iCloud Keychain store the password and fill it with Face ID. This is the free app lock.
6. Error (only after a failed attempt): exclamation glyph + „Das Passwort stimmt nicht." in `--t-subhead` `--critical-text`.
7. `.btn.primary.block` „Anmelden".
8. Lock glyph + footnote: „Deine Bank-Zugangsdaten sind mit diesem Passwort verschlüsselt. Du bleibst 90 Tage angemeldet."

**Setup variant.**
- Two rows: „Passwort" and „Wiederholen", both `new-password`.
- Below them, a live hint in `--t-footnote`: „Mindestens 8 Zeichen". It turns into „✓ Mindestens 8 Zeichen" in `--good-text` once the rule is met.
- Footer: „Damit werden auch deine Bank-Zugänge verschlüsselt. Ohne das Passwort musst du sie neu einrichten."
- Primary button: „Weiter".
- Mismatch error: „Die Passwörter stimmen nicht überein."

**Server unreachable.** Empty state „Server nicht erreichbar", text „Läuft Kassensturz noch? Prüfe auch die Verbindung zu deinem Server.", button [Erneut versuchen].

**Unlock sheet** (vault locked). Medium sheet „Passwort nötig":
- text „Zum Entschlüsseln deiner Bank-Zugänge brauche ich einmal dein Passwort.",
- one form row,
- primary foot „Entsperren".

**Keyboard.** The focused field scrolls into view. Everything stays reachable with the keyboard open.

**After login.** Go to the stored deep link, or to `#/start`. Then show the welcome sheet if it is due (§6.1).

### 5.2 Übersicht `#/start` (owner: start)

**Question.** „Wie viel kann ich bis zum Gehalt noch ausgeben?"

**Data.** One call, `GET /api/overview` (§7.3).

```
y  59 ┌──────────────────────────────────────┐
      │ Übersicht                       (⚙)  │ large title 34/41 + gear 36
  110 │ Gehaltsmonat 27. Nov. – 23. Dez. ·   │ subtitle 15 ink-2 (explain on first 3 visits)
      │ Tag 5 von 27                          │
      │ (✦ Beispieldaten · Eigene Konten …›) │ demo pill 36 (only demo)
      │ [attention rows]                      │ only when a connection is broken
  198 │ Noch frei bis zum Gehalt am 24. Dez. │ 15/600 ink-2
      │ 6.374,14 €                           │ 56/700, ",14 €" 28/600 ink-2
      │ (✓) Reicht bis zum Gehalt · etwa 277 € pro Tag
      │ Miete, Abos und Sparraten bis dahin  │ explain, permanent
      │ sind schon abgezogen.                │
      │ ⓘ Wie rechnet Kassensturz das?       │ 44 px tint link
  392 │┌ Prognose · Alltagskonten, 60 Tage › ┐│ card, header = link
      ││ ╲___    ┌──╮       ___╱            ││ 96 px line, no axis
      ││     ●───┘  ╰──●───╯                ││ markers Gehalt, Tiefster Stand
      ││ Gehalt 24. Dez.  Tiefster Stand 4.820 € · 22. Dez.
      │└──────────────────────────────────────┘│
  588 │ Nächste 7 Tage                  Alle │ Title3 + tint link
      │┌ [MI 2] congstar            −15,00 € ┐│ 60 px rows, date tile
      ││        morgen · Mobilfunk           ││
      ││ [FR 4] iShares MSCI World −250,00 € ││
  756 ╞══ floating glass tab bar ════════════╡
      │ … ≤ 5 rows                            │
      │ Hinweise                       Alle 7 │ ≤ 2 hint rows
      │ Einrichten                   1 von 3  │ only while incomplete
      │ Budgets                          Alle │ at-risk rows or 1 summary row
      │ Konten                           Alle │ Alltagskonten (expands) + 1 Sparziel
      │   Stand: heute, 9:12 · alle Konten aktuell · Aktualisieren
      └──────────────────────────────────────┘
```

**1. Header.**
- `pageHeader({title: "Übersicht", subtitle: {key: "start", …}})` (texts in §6.6).
- Context by period mode:
  - salary: „Gehaltsmonat 27. Nov. – 23. Dez. · Tag 5 von 27"
  - calendar: „Dezember · Tag 1 von 31"
  - Stichtag: „Zeitraum 15. Nov. – 14. Dez. · Tag 17 von 30"

**2. Attention rows.** `attentionRows(overview.attention)`, only if any.

**3. Hero** (`hero({size: "lg"})`).
- Label (from `forecast.period.mode`):
  - salary: „Noch frei bis zum Gehalt am {dateShortDE(forecast.period.salary_date)}"
  - calendar: „Noch frei bis Monatsende"
  - Stichtag: „Noch frei bis zum {dateShortDE(period.end)}"
- Value: `forecast.free` (cents).
- Status by `forecast.status`:

  | Status | Tone | Text | Extra |
  |---|---|---|---|
  | `ok` | good | „Reicht bis zum Gehalt" (calendar: „Reicht bis Monatsende"; Stichtag: „Reicht bis zum 14. Dez.") | „ · du kannst etwa {eurWhole(per_day)} pro Tag ausgeben" |
  | `tight` | warning | „Wenig Spielraum" | the same per-day extra |
  | `short` | critical | „Es fehlen {eurWhole(shortfall)}" | none |

  When `days_left === 1`, the extra reads „ · du kannst heute noch {eurWhole(per_day)} ausgeben".
- **Salary late** (`forecast.salary_late = {expected}`, not null; W01): label „Noch frei – dein Gehalt ist noch nicht da",
  status warning „Gehalt noch nicht da" (with the per-day extra; `short` stays critical), explain „Erwartet war es am
  {dateShortDE(expected)}. Kassensturz rechnet bis dahin mit der nächsten Woche." No „bis zum Gehalt am …" anywhere on the
  Übersicht or the Prognose, the chart has no salary marker or caption. With `salary_late` null nothing changes.
- Explain (permanent): „Miete, Abos und Sparraten sind abgezogen." When an included Alltagskonto is shared
  (`liquid.accounts[].shared`), a second sentence on its own line „Das Gemeinschaftskonto ({eurWhole(balance)}) zählt
  mit." (two: „Die 2 Gemeinschaftskonten (…) zählen mit.", W16, D17); excluding it stays the
  „Zählt zu Alltagskonten" switch of the account.
- Link: „Wie rechnet Kassensturz das?" opens the „So rechnet Kassensturz" sheet (§5.3).

**4. Prognose card.**
- A `.card` with a header row link to `#/start/prognose`: „Prognose" (`--t-headline`) + „ · Alltagskonten, 60 Tage" (`--t-subhead` `--ink-2`) + chevron. The link is 44 px tall.
- `lineChart` compact over `forecast.curve[0..60]`, height 84 (120 at ≥ 1000 px), `axis: "none"`: the line without an area
  fill, so a drop after the salary never reads as a cliff (W15).
- Markers, one caption in time order, each part on one line, wrapping between the parts:
  - the first salary event in the window → „Gehalt am {date}"
  - `period_lowest` → „Tiefster Stand {eurWhole(balance)} am {date}" (the one amount of the card)
- `onScrub` rewrites the hero explain line (§4.13). `onTap` navigates to the Prognose.
- aria-label (on the chart group; the svg is hidden): „Prognose: tiefster Stand {…} am {…}, Gehalt am {…}." – no
  „Antippen …" hint, the card link opens the Prognose.
- The card is hidden when there is no liquid account balance.

**5. „Nächste 7 Tage".** (Not „Nächste 7 Tage": `upcoming_week` lists the next 7 days from today, W47.)
- Section with the link „Alle" → `#/start/prognose`.
- One `.item.date-lead` row per `overview.upcoming_week` item (≤ 5):
  - title = name; the amount on the title's line
  - meta = „{relDay} · {category}" (salary rows: „{relDay} · Gehalt") across the full width under title and amount,
    two lines rather than „…" (W17); the day only as „heute" … „in 7 Tagen", never the date again (the tile shows it)
  - amount signed; income uses `.pos`
  - chevron → `#/vertraege/{contract_id}`
- With no items: one `.no-lead` row in `--ink-2`, „In den nächsten 7 Tagen wird nichts Festes abgebucht."

**6. „Hinweise".**
- Only if `overview.hints_count > 0`.
- Link „Alle {hints_count}" → `#/start/hinweise`, shown when `hints_count > 2`.
- Rows: `hintRow(insight)` (§5.4), at most 2.
- ✕ calls `POST /api/insights/{id}/dismiss`, removes the row (height collapse, `--dur-base`), and shows the toast „Ausgeblendet" with „Rückgängig" (`POST /api/insights/{id}/restore`).

**7. „Einrichten"** (§4.24).
- Shown when `!setup.dismissed`, not on the test instance, and at least one step is open.
- The three steps:
  1. „Konto verbinden"
     - meta „DKB, Trade Republic & Co. – Kassensturz kann nur lesen."
     - button `.btn.small` „Verbinden" → `#/konten/verbinden`
     - done when `setup.has_real_account`
  2. „Gehalt bestätigen"
     - meta with candidate: „Ist {name} mit {eurWhole(amount)} am {day}. dein Gehalt?"
     - meta without: „Noch kein Gehalt erkannt."
     - opens the Gehalt sheet
     - done when `setup.salary_confirmed`
  3. „Mitteilungen einschalten"
     - meta „Gehalt da, Preiserhöhung, Fristen – direkt aufs Handy."
     - done when `pushStatus() === "on"` on this device
     - `needs-install`: meta „Erst Kassensturz zum Home-Bildschirm hinzufügen.", and the action opens `showHomeScreenHelp()`
     - `unsupported` / `denied`: meta „Auf diesem Gerät nicht möglich", counted as done
- Count: „{done} von 3".
- Plain button under the group: „Ausblenden" (`PATCH settings {setup_dismissed: true}`).

**Gehalt sheet** (medium; title „Dein Gehalt"; close circle):
- With a candidate:
  - an `.item` showing the income avatar, the name and the meta „{eur} · jeden Monat am {day}."
  - question „Ist das dein Gehalt?" (`--t-headline`)
  - foot: primary „Ja, das ist mein Gehalt" → `PATCH /api/contracts/{id} {is_salary: true}`; then plain „Anderes wählen", which shows the list of incoming contracts as rows (tap = same PATCH on that one).
- Always present: plain „Ich bekomme kein festes Gehalt" → `PATCH settings {period_mode: "calendar", salary_confirmed: true}`.
- Footer: „Kassensturz rechnet ‚Noch frei' bis zum nächsten Gehalt. Ohne festes Gehalt rechnet es bis zum Monatsende."

**8. „Budgets".**
- Only if `overview.budgets_count > 0`. Link „Alle" → `#/ausgaben/budgets`.
- At-risk rows (`budgets_at_risk`, ≤ 2):
  - avatar, title = category, end = tag („wird knapp" warning / „überschritten" critical)
  - body: dense meter with today tick, plus meta „noch {eur(left)} übrig · {spent} von {available} €"
  - → `#/ausgaben/budgets`
- No budget at risk: one `.no-lead` row „Alle {n} Budgets" („Dein Budget" for one) with meta „zusammen noch {eurWhole(budgets_left)} übrig" and end tag good „im Plan" → `#/ausgaben/budgets`.
- Budgets at risk and more budgets than rows: no extra row; the section link reads „Alle {n}" (lead decision: the Übersicht stays within 1,950 px and shows only the budgets that need a look).

**9. „Konten".** Link „Alle" → `#/konten`.
- Row 1 is a disclosure:
  - icon tile `bank`, title „Alltagskonten", end amount `liquid.total`, chevron-down.
  - Expanded: one row per `liquid.accounts` item (name, shared glyph, meta „Girokonto · vor 2 Std.", amount), then „Alle Konten" with a chevron → `#/konten`.
- Row 2:
  - `goal_top` present: avatar (goal icon) + title + body meter (dense, graphite, tick when there is a deadline) + meta „1.240 von 2.000 € · 109 € pro Monat bis {Monat}" (W21: never „noch … im Monat") → `#/konten/ziel/{id}`.
  - no goals: row „Sparziel anlegen" (icon tile `target`, title in `--tint`), meta „Urlaub, Umzug, neues Rad – Kassensturz rechnet, wie viel du pro Monat brauchst." → `#/konten/ziel/neu`.

**10. Trust line** (§4.25), from `overview.last_sync_at`.

**States.**
- **Loading:** `skeleton("start")`.
- **No accounts at all** (`has_data === false`): hero, Prognose and the lower sections are replaced by:
  1. a 64 px icon circle (`wallet`),
  2. „Noch keine Konten" in `--t-title2`,
  3. text in `--t-subhead` `--ink-2`: „Verbinde dein erstes Konto. Dann zeigt dir Kassensturz hier, wie viel bis zum Gehalt noch frei ist.",
  4. `.btn.primary.block` „Konto verbinden" → `#/konten/verbinden`,
  5. `.btn.plain` „Erst mit Beispieldaten ansehen" → `POST /api/demo/load`, then refresh.

  On the test instance only the demo button shows.
- **Error:** the shared error card (`errorCard()` in lib/dom.js, FR4-10) „Die Übersicht konnte nicht geladen werden." +
  `.btn` „Erneut versuchen". Every page uses the same card: a white card, the red `exclamation-circle` and the title
  (one sentence), the reason (the server's German text, else „Bitte versuch es gleich noch einmal.") and
  „Erneut versuchen" (`data-retry`).
- **Stale data** (last sync > 48 h ago, real data): the trust line reads „Stand: vor 3 Tagen · Aktualisieren". No other alarm.

**First-time explanation.**
- The subtitle explain line (§6.6).
- The hero explain line (permanent).
- „Wie rechnet Kassensturz das?"

**Desktop.** Two columns (§2.7). The Prognose card's chart grows to 120 px.

### 5.3 „So rechnet Kassensturz" sheet and Prognose page (owner: start)

**„So rechnet Kassensturz" sheet.** Medium, read-only, close circle, title „So rechnet Kassensturz" (W47: the app never speaks as „ich").
- Lead text (`--t-subhead` `--ink-2`): „‚Noch frei' ist, was auf deinen Alltagskonten übrig bleibt, wenn bis zum Gehalt alle erwarteten Zahlungen gebucht sind."
- A `.group` of `.form-row` lines. Label on the left, amount on the right in tabular figures. The first column is the label, so this group doubles as the table view of the hero.

  | Row | Value | Shown when |
  |---|---|---|
  | „Kontostand Alltagskonten" | `balance` | always |
  | „Vorgemerkte Zahlungen" | `pending` | always |
  | „Erwartete Einnahmen bis {salary date}" | `+income_in` | always |
  | „Noch fällige Verträge und Sparraten" | `−fixed_out` | always |
  | „Puffer" | `−buffer` | `buffer > 0` |
  | „Rücklage für Jahresverträge (angespart)" (without `reserve_held` from an older server: „Rücklage für Jahresverträge") | `−reserve` (what has built up, ST-05) | `reserve > 0` |
  | „Noch frei" | `free` | always; `--t-headline`, with a 1 px `--separator-strong` rule above |
  | „Übliche Ausgaben bis zum Gehalt (etwa {eurWhole(pace)} pro Tag)", with a second footnote line „Ohne einmalige große Ausgaben ({eurWhole(pace_excluded.amount)})" when that amount > 0 (ST-10) | `−usual_rest` | `usual_rest` given (W16) |
  | „Voraussichtlich übrig am {period.end}" | `free − usual_rest` | `usual_rest` given; `--t-headline` like „Noch frei" |

- Sentence under the group (`pace > 0`): „Bis zum Gehalt rechnet Kassensturz mit Ausgaben so wie bisher: etwa {eurWhole(pace)} pro Tag.
  Dann bleiben am {period.end} etwa {eurWhole(free − usual_rest)}." (W16; „Bis Monatsende …" in calendar mode)
- **Prognose page (round 3).** The hero status shows only the status words („Reicht bis zum Gehalt"), never „du kannst
  etwa … pro Tag ausgeben": the hero is what is likely left, not „Noch frei" (SW-10). The section „Bis zum Gehalt
  fällig" counts its rows („7 Zahlungen", D22). The chart's „Tiefster Stand" is the lowest point of the drawn line once
  the range goes beyond the period (else `period_lowest`), and the first day below 0 € gets the marker „Unter 0 €" (QA-07).
- Footer: „Puffer und Rücklage stellst du unter Einstellungen › Berechnung ein. Welche Konten mitzählen, unter Einstellungen › Konten."
- Foot: plain „Prognose ansehen" → `#/start/prognose`. The sheet opens with detent `auto`, so the foot sits right under
  the content (no empty band).

**Prognose page** `#/start/prognose`.
- **Question:** „Wie entwickelt sich mein Kontostand bis zum Gehalt und danach?"
- **Header:** back „‹ Übersicht", large title „Prognose". Subtitle: explain „So entwickeln sich deine Alltagskonten, wenn du so weitermachst wie bisher.", context „Alltagskonten · {n} Konten".
- **Hero md** (W16: hero and table end in the same number):
  - label „Voraussichtlich übrig bis zum Gehalt" („Voraussichtlich übrig am {end}" / „… am Monatsende" in the other modes)
  - value `free − usual_rest`, the last line of „So rechnet Kassensturz"
  - status exactly as on the Übersicht
  - explain „Noch frei {eurWhole(free)}, abzüglich deiner üblichen Ausgaben bis dahin."
  - the lowest point stays in the chart (marker „Tiefster Stand" and the chart's name)
  - without `usual_rest` from the server: label „Tiefster Stand bis zum Gehalt", value `period_lowest.balance`, explain
    „Am {date} – danach kommt dein Gehalt." (salary mode) or „Am {date}." (otherwise)
  - salary late (W01): label „Voraussichtlich übrig – dein Gehalt ist noch nicht da", the explain starts with „Erwartet war
    es am {date}. Kassensturz rechnet bis dahin mit der nächsten Woche."; no salary marker, no „Gehalt am …"
- **Range control:** segmented [30 Tage | 60 Tage | 120 Tage], default 60. It is client-side slicing of `curve`.
- **Chart card:**
  - caption „Kontostand Alltagskonten", sub „ab heute, Tag für Tag"
  - `lineChart` height 200, `axis: "right"`
  - threshold: Puffer when `buffer > 0` (label „Puffer 300 €"), otherwise a 0 € line when the curve comes within 10 % of zero (label „0 €")
  - markers: Gehalt, Tiefster Stand, end
  - tooltip with that day's `events`
  - table view: Datum | Stand | Buchungen an dem Tag
- **Section „So rechnet Kassensturz":** the same group as the sheet, always visible.
- **Section „Bis zum Gehalt fällig"** (count on the right): every `forecast.upcoming` event up to `period.end`, as date-lead rows → contract.
- **Section „Auf Dauer":** a card with one sentence (`--t-body`):
  - runway date: „Wenn du so weitermachst, reicht dein Geld bis zum {date} ({relDay})."
  - `monthly_net ≥ 0`: „Im Schnitt kommt jeden Monat {eurWhole} mehr rein, als rausgeht." (W04: the head already says „Auf Dauer", and „übrig" is only for budgets)
  - otherwise: „Dein Geld reicht über ein Jahr. Im Schnitt geht aber jeden Monat {eurWhole} mehr raus, als reinkommt."
- **Last group:** row „Welche Konten zählen?" › → `#/einstellungen/konten`.
- **Empty** (no liquid account): empty state „Noch keine Prognose", text „Sobald ein Alltagskonto verbunden ist, rechnet Kassensturz hier Tag für Tag voraus.", button [Konto verbinden].
- **Desktop:** chart height 260. „So rechnet Kassensturz" and „Bis zum Gehalt fällig" sit side by side at ≥ 1200 px.

### 5.4 Hinweise `#/start/hinweise` (owner: start)

**Question.** „Was hat Kassensturz bemerkt?"

- **Header:** back „‹ Übersicht", large title „Hinweise". Subtitle: explain „Was Kassensturz in deinen Buchungen bemerkt hat.", context „{n} Hinweise".
- **Data:** `GET /api/insights`. Every item carries `url` (§7.6).
- **Groups:** `.group-head` „Neu" (dated within the last 7 days) and „Früher".
- **`hintRow(insight)`** (exported from `pages/hinweise.js`, imported by `start.js`), per §4.21:
  - title = `insight.title`, text = `insight.body`
  - the row links to `insight.url`
  - ✕ dismisses, as on the Übersicht
- **Empty state:** check-circle icon, „Alles erledigt", text „Kassensturz meldet sich, wenn etwas passiert – zum Beispiel wenn dein Gehalt da ist oder ein Abo teurer wird."
- **Last group:** row „Mitteilungen einstellen" › → `#/einstellungen/mitteilungen`.

### 5.5 Buchungen `#/buchungen` (owner: buchungen; booking sheet: foundation)

**Question.** „Was ist auf meinen Konten passiert?"

```
      │ Buchungen                    (+) (⚙) │
      │ Alle Umsätze deiner Konten. Tippe …   │ subtitle (explain 3×, then "734 Buchungen")
      │┌🔍 Händler, Zweck, Notiz oder Betrag ┐│ 36 px search, sticky under the nav bar
      │ (Alle)(Ausgaben)(Einnahmen)(Vorgemerkt)(Filter · 2) → chips
      │ (DKB Girokonto ✕)(Lebensmittel ✕)      │ active filters, only when set
      │ 23 Treffer · Summe −412,30 €           │ 13 ink-2
      │ Heute, Di. 1. Dez.          −1.942,54 €│ day head 15/600 ink-2, sticky
      │┌[🍴] Café Frischhut           −7,80 € ┐│ 60 px rows, tinted avatar
      ││     ◷ vorgemerkt · Café & Bäcker · Giro│
      ││[↑] Zinsen                    +2,92 € ││ money-in
      ││[🛒] Lidl 👥                  −65,71 € ││ shared glyph after the title
      ││[⇄] Max Mustermann         1.150,00 € ││ muted amount
      ││     Zwischen deinen Konten           ││
```

**Header.** Title „Buchungen"; actions: plus „Buchung von Hand eintragen" → new booking sheet; gear.

**Search.**
- `searchField({name: "q", placeholder: "Händler, Zweck, Notiz oder Betrag"})`.
- Sticky: `position: sticky; top: calc(var(--safe-top) + var(--navbar-h)); z-index: 15; background: var(--bg); padding: 8px 0;`
- Debounce 250 ms; the query updates via `app.setQuery`.

**Chips.**
- [Alle] [Ausgaben] [Einnahmen] [Vorgemerkt] map to `kind` = `""` / `expense` / `income` / `pending`.
- [Filter] opens the filter sheet. It reads „Filter · {n}" and is active when any of these is set: `account, category, tag, start/end, merchant, contract, kind ∉ chips`.

**Active filter chips** (removable, `.chip.removable`):
- the account name, the category name, the tag, „Lidl" (merchant), „Vertrag: Netflix", „1. Nov. – 30. Nov."
- ✕ removes that filter.

**Summary line** (`--t-footnote` `--ink-2`, `aria-live="polite"`):
- no filter: „{total} Buchungen"
- filtered: „{total} Treffer · Summe {eur(sum, sign)}"

**Tag filter = Sammlung.** When `tag` is set, a `.card` sits above the list:
- tag glyph + tag name in `--t-headline`
- meta „{total} Buchungen · Summe {eur(sum)}"
- `.btn.small` „Alle Stichwörter" → opens the Stichwort choice (filter sheet, Stichwort section)

**List.**
- Day groups. `.group-head`:
  - left: „Heute, Di. 1. Dez." / „Gestern, Mo. 30. Nov." / „Fr. 27. Nov."
  - right: the day sum (excluding transfers, withdrawals the cash book took over and not-counted bookings)
  - `position: sticky; top: calc(var(--safe-top) + var(--navbar-h) + 52px); background: var(--bg);`
- Then a `.group` of `txRow(tx)`:
  - Lead: avatar(group).
  - Title: merchant, else counterparty, else „Unbekannt". A shared glyph follows the title when `account_shared`.
  - Meta prefix by state:
    - pending: clock glyph + „vorgemerkt · "
    - transfer, and a withdrawal the cash book took over (`cash_book`, SW-02): ⇄ glyph + „Eigene Konten" (the short
      form, SW-12: it leaves room for the bank word, „Eigene Konten · DKB"); the title „Auf {other account}" /
      „Von {other account}" („Auf Bargeld"); the booking sheet of a cash-book withdrawal says under the hero „Ist in dein
      Bargeld-Konto gewandert – zählt nicht als Ausgabe."
    - excluded: „nicht mitgezählt · "
  - Meta: then category · account name.
  - End: the amount, signed. Income `.pos`; transfers and excluded `.muted`.
  - A receipt glyph (13 px, aria-label „Beleg vorhanden") shows in the end meta when `emails > 0`.
  - No chevron: a tap opens the booking sheet.

**Paging.**
- 50 per page, loaded by an IntersectionObserver sentinel.
- Fallback: `.btn.block` „Weitere laden".
- End: footnote „Das waren alle Buchungen."

**Deep link.** `?tx=ID` opens the booking sheet after the first render.

**Empty states.**

| Case | Icon | Title | Text | Action |
|---|---|---|---|---|
| No accounts | `list` | „Noch keine Buchungen" | „Verbinde ein Konto, dann erscheinen deine Umsätze hier von selbst." | [Konto verbinden]; under it the footnote link „Oder eine CSV-Datei importieren" → `#/einstellungen/import` |
| No results | `search` | „Nichts gefunden für „{q}"" (no query: „Keine passenden Buchungen") | „Du kannst nach Händler, Verwendungszweck, Notiz oder Betrag suchen, z. B. 15,99." | [Filter zurücksetzen] |

**First-time explanation.** The subtitle (§6.6).

**Desktop.** Single column, max 760 px. [P2] inspector panel at ≥ 1200 px.

#### 5.5.1 Filter sheet (large; title „Filter"; lead „Zurücksetzen"; trail close)

Groups:
- **„Zeitraum"** (radio rows with a check on the right):
  - „Alle"
  - „Dieser Gehaltsmonat" (label adapts to the period mode: „Dieser Monat")
  - „Letzter Gehaltsmonat"
  - „Letzte 90 Tage"
  - „Dieses Jahr"
  - „Eigener Zeitraum …" (reveals two date rows „Von" / „Bis")
- **„Konto"** (radio): „Alle Konten", „Nur Gemeinschaftskonto", „Nur private Konten", then each visible account.
- **„Kategorie"**: a picker row (value + chevron) → `pickCategory`.
- **„Stichwort"**: a picker row → a sheet listing `GET /api/tags` rows (tag, „{count} Buchungen", sum).
- **„Art"** (radio): „Alle", „Ausgaben", „Einnahmen", „Zwischen deinen Konten", „Vorgemerkt", „Ohne Kategorie", „Nicht mitgezählt" (`kind` = `""`/`expense`/`income`/`transfer`/`pending`/`uncategorized`/`excluded`).

Foot: primary „{n} Buchungen anzeigen". `n` updates live from `GET /api/transactions?…&limit=1` with a 250 ms debounce.

#### 5.5.2 Booking sheet: `openTransaction(id, {onChange})` (owner: foundation, `lib/shared.js`)

- Medium detent; drag up for large.
- Head: title „Buchung", trail „Fertig" (strong). „Fertig" saves a pending note or tag edit, then closes.

**Body, top to bottom:**
1. A centred block:
   - avatar lg
   - merchant in `--t-title2`
   - `.sheet-amount` 34/700, signed, income in `--money-in`
   - meta (`--t-subhead` `--ink-2`, centred): „Di., 1. Dez. · DKB Girokonto"
   - a tag row: „vorgemerkt" (neutral, clock), „Gemeinsam" (shared), „Apple Pay {card}" (neutral, card)
2. `.form-group`:
   - „Kategorie": avatar sm + value + chevron → `pickCategory` (stacked sheet)
   - „Vertrag": value + chevron → `#/vertraege/{id}` (closes the sheet), or the value „–" with no action
   - „Notiz": an inline input, placeholder „Hinzufügen …"
   - „Stichwörter": tag chips (`.chip.tagchip`) plus a „+" chip
     - „+" turns into an inline input with suggestions from `GET /api/tags`; Enter or comma adds the tag
     - tapping a chip closes the sheet and navigates to `#/buchungen?tag=<tag>`
     - each chip has a small ✕ to remove it
3. **Learning card** (inline, appears right after a category change when `similar_count > 0`). A `.card` with `--t-subhead`: „Auch die anderen {n} Buchungen von {merchant} auf ‚{category}' setzen – und alle künftigen?"
   - buttons: `.btn.small` „Für alle {n}" and `.btn.plain` „Nur diese"
   - Until it is answered, the change applies to this booking only (`PATCH {category_id, learn: false}`). „Für alle" sends `PATCH {category_id, learn: true}` and shows the toast „Gespeichert, {n} weitere angepasst."
4. **„Belege aus dem Postfach"** (only when `emails`): group-head, then rows (receipt glyph, subject, meta „sender · date").
5. **Verwendungszweck:** `--t-subhead` `--ink-2`, 2-line clamp, plain „Mehr" to expand.
6. **Disclosure „Details"** (collapsed): rows Empfänger/Auftraggeber, IBAN (mono), Mandatsreferenz (mono), Buchungsart.
7. **Disclosure „Weitere Optionen"** (collapsed):
   - switch row „Zwischen deinen Konten" (`transfer`), footer „Zählt weder als Einnahme noch als Ausgabe."
   - switch row „Nicht mitzählen" (`excluded`), footer „Zählt nicht zu Ausgaben, Budgets und Prognose – z. B. eine Auslage, die du zurückbekommst."
   - row „Händler umbenennen" → small sheet: text field, trail „Sichern"
   - row „Alle Buchungen bei {merchant}" › → `#/buchungen?merchant=<key>`
   - danger row „Buchung löschen" (only `source ∈ manual, csv, wallet`) → `actionSheet` „Buchung löschen?" [Löschen]

**Saving.**
- Category and switches save immediately (toast „Gespeichert.").
- Note and tags save on blur and on „Fertig".
- After any save: `invalidateCaches()` + `onChange()`.

#### 5.5.3 New booking sheet

- Title „Neue Buchung" (D14, one line; the lead line says what it is for), lead „Abbrechen", trail „Hinzufügen" (D06: every
  create sheet says „Hinzufügen", edit sheets „Sichern"), dimmed (`is-incomplete`) from the first frame until amount,
  account and date are valid.
- Body:
  - without a Bargeld-Konto (a visible manual account of type `cash`): one row at the top, „Für Bargeld legst du am besten
    ein Bargeld-Konto an." with the button „Bargeld-Konto anlegen" (`POST /api/accounts {name: "Bargeld", type: "cash"}`),
    which then becomes the chosen account (SW-02)
  - lead: „Für Bargeld und Ausgaben, die keine Bank meldet. Kassensturz überweist nichts."
  - segmented [Ausgabe | Einnahme]
  - `amountInput`
  - `.form-group`: „Händler" (text), „Kategorie" (picker), „Konto" (picker via `pickAccount`; preselected only the account
    the list is filtered by, or the Bargeld-Konto – never an account the bank or a CSV import reports, SW-02), „Datum"
    (date, the Mac's today; `min`/`max` = today − 10 years … today + 1 year, QA-14), „Notiz"
  - with an account that is not a Bargeld-Konto: footnote „Zählt zusätzlich zu den Buchungen deiner Bank."
- Rows dated after the Mac's today read „geplant · …" with the clock glyph (QA-14).
- Calls `POST /api/transactions`.

### 5.6 Ausgaben `#/ausgaben` (owner: ausgaben)

**Question.** „Wofür geht mein Geld drauf?"

**Data.**
- `GET /api/analysis/period?offset={p}&accounts=…` (or `month=`)
- `GET /api/analysis/trend?by=period&months={6|12}&accounts=…`
- `GET /api/budgets?offset={p}`

```
      │ Ausgaben                        (⚙)  │
      │ Wofür dein Geld in diesem Gehalts…    │ subtitle
      │ (‹) 27. Nov. – 23. Dez. (›)  (Alle Konten ⌄) │ filter row 44
      │┌[📅] Dein November im Rückblick     ›┐│ only first 7 days of a period
      │ Ausgegeben seit 27. Nov.              │ hero md
      │ 1.991,06 €                            │ 48/700
      │ ↓ 12 % weniger als üblich             │ delta (good-text)
      │ Üblich = Schnitt der letzten 6 Gehalts│ explain
      │ monate bis zum gleichen Tag.          │
      │ [Rein 3.049 € · wie üblich][Bilanz 1.058 € · davon 450 € gespart] tiles
      │ Nach Kategorien                1.991 €│
      │┌[⌂] Wohnen                 1.650,00 €┐│ ranked row: bar 6 px --data-ink
      ││    ███████████████████████████      ││
      ││    1 Buchung · wie üblich           ││
      ││[🛒] Lebensmittel            127,61 € ││
      ││    ██   Budget: noch 522 € übrig    ││
      ││ Alle 11 Kategorien              ⌄   ││
      │ Als Tabelle                           │
      │ Budgets                          Alle │
      │ Verlauf                               │ emphasis columns (6)
      │ Feste und flexible Kosten             │ neutral meter
      │ Einnahmen · Häufigste Händler         │
```

**Header.** Title „Ausgaben", gear. Subtitle per §6.6.

**Filter row** `.ausgaben-filter`. One row: `display: flex; align-items: center; gap: 8px; margin-top: 12px;`
- **Period stepper** `.stepper`: a capsule on `--fill` with two 44 px round plain buttons (‹ ›, 17 px chevrons in `--tint`) and the label `periodLabel(start, end)` in `--t-subhead` 600 tabular.
  - ›: disabled at `p = 0`.
  - ‹: disabled at the first period with data.
  - aria-labels „Voriger Zeitraum" / „Nächster Zeitraum".
- Spacer.
- `accountMenu` button: „Alle Konten ⌄" / „Gemeinschaftskonto ⌄" / „Privat ⌄" / „{account} ⌄".
- Changing either one updates the query (`p`, `accounts`) and re-renders. The previous content stays `.is-stale` while loading.

**Rückblick row.**
- A one-row `.group`: icon tile `calendar` (tint), title „Dein {label month} im Rückblick", meta „Was rein- und rausging und was teurer wurde.", chevron → `#/ausgaben/rueckblick/{YYYY-MM}`.
- On the running period: only while `days_elapsed ≤ 7` and the previous period is complete and has data.
- On a past period (`p < 0`): always, labelled with that period.

**Hero md.**
- Label:
  - running: „Ausgegeben seit {dateShortDE(start)}"
  - past: „Ausgegeben vom {start} bis {end}"
- Value: `expenses` (cents).
- Delta, from `expenses` vs `typical_spent`:
  - < −5 %: `{dir: "down", good: true, text: "{pct} weniger als üblich"}`
  - > +5 %: `{dir: "up", good: false, text: "{pct} mehr als üblich"}` – rendered in `--warning-text` (amber, arrow and
    words), never red: red is only for a balance below zero and an overspent budget (§1.1.3, W11)
  - otherwise: `{dir: "flat", good: null, text: "wie üblich"}`
  - Omitted when `history_periods < 2`.
- Explain (permanent):
  - running: „Üblich = Schnitt der letzten {n} Gehaltsmonate bis zum gleichen Tag."
  - past: „Üblich = Schnitt der {n} Gehaltsmonate davor."
  - no history: „Für einen Vergleich fehlt noch Verlauf – nach dem ersten vollen Gehaltsmonat geht es los."
  - In calendar mode, „Gehaltsmonate" reads „Monate".

**Tiles** (`.tiles`, 2 tiles on the page):
- „Rein" (the pair Rein / Raus names the totals everywhere, FR4-03; the hero sentence „Ausgegeben seit …" and the
  category tables' „Ausgegeben" column stay): `eurWhole(income)`; delta vs typical income („wie üblich" / „{pct} mehr als üblich" good / „{pct} weniger als üblich" in `--warning-text`, not red).
- „Übrig": `eurWhole(income − expenses)`; delta „davon {eurWhole(saved)} gespart" (`--ink-2`) when `saved > 0` and it
  fits into the Bilanz, else „{saved} auf Rücklagen". A scoped view (RN4-02) always says „{saved} auf Rücklagen": its
  Bilanz has the savings transfer already subtracted.
  - Negative: the value shows „−210 €" and the delta „mehr ausgegeben als eingenommen" (`--critical-text`, arrow up).

**Section „Nach Kategorien"** (`section-count` = `eurWhole(expenses)`).
- A `.group` of ranked rows (`a.item` → `#/ausgaben/kategorie/{id}?p={p}&accounts=…`):
  - avatar, title = group name, amount (cents)
  - body: `rankBar(total / max)`
  - meta:
    - „{count} Buchungen · wie üblich" (or „· {eurWhole(diff)} mehr als üblich" / „· {…} weniger als üblich", from `groups[].typical`)
    - with a budget: „Budget: noch {eurWhole(left)} übrig", plus an end tag when warn or over
  - chevron
- The top 6 rows show; then a disclosure row „Alle {n} Kategorien".
- Below the group: `tableView(["Kategorie", "Ausgegeben", "Üblich", "Anteil"], …)`.

**Section „Budgets"** (link „Alle" → `#/ausgaben/budgets`).
- With budgets:
  - Row 1: icon tile `target`, title „Noch {eurWhole(left_total)} in {n} Budgets", end tag: good „im Plan" / warning „{k} wird knapp" / critical „{k} überschritten".
  - Then the at-risk budgets (≤ 2) as on the Übersicht.
  - For a past period the row reads „{k} von {n} Budgets eingehalten".
- Without budgets: row „Budget festlegen", meta „Grenzen pro Kategorie – mit Warnung, bevor es knapp wird." → `#/ausgaben/budgets?new=1`.

**Section „Verlauf"** (`figure` card).
- Caption „Ausgaben pro Gehaltsmonat", sub „{6} Gehaltsmonate · tippe einen an".
- `columnChart`: values = `expenses` per period; `selected` = the period shown; `onSelect` → `setQuery({p})` + re-render; `average` = mean of the complete periods, label „Ø {eurWhole}".
- Table: „Gehaltsmonat | Rein | Raus | Übrig".

**Section „Feste und flexible Kosten"** (card).
- Sentence in `--t-body`: „{round(fixed/expenses·100)} % deiner Ausgaben sind feste Kosten."
- `meter(fixed/expenses, "neutral")`.
- Two rows (no avatar):
  - „Feste Kosten (Verträge)" `eurWhole(fixed)` › → `#/vertraege`
  - „Flexible Ausgaben" `eurWhole(variable)`
- Footer: „Feste Kosten sind Zahlungen aus deinen Verträgen."

**Section „Einnahmen"** (≤ 3 rows): avatar(einnahmen), name, `+amount` in `.pos` → `#/buchungen?category={id}&start&end`.

**Section „Häufigste Händler"** (≤ 5 rows, from `merchants`): avatar of the merchant's main group, title, meta „{count} Buchungen", amount → `#/buchungen?merchant={key}&start&end`.

**Empty states.**
- No data: empty state `chart`, „Noch keine Ausgaben", text „Sobald Buchungen da sind, siehst du hier, wofür dein Geld draufgeht.", button [Konto verbinden].
- A period without expenses: the hero shows „0,00 €", and the categories group becomes one row: „In diesem Zeitraum gab es keine Ausgaben."

**Desktop.** Two columns at ≥ 1200 px. The Verlauf has 12 periods at ≥ 1000 px.

**Round 3.**
- „Nach Kategorien": „Als Tabelle" sits inside the card, under the last row (D18).
- Budgets row 1 is the shared summary row of the Übersicht (`budgetSummaryRow`, D08): no lead, title „Alle {n} Budgets",
  meta „zusammen noch {eurWhole(left)} übrig" (or „zusammen {…} drüber"), end tag „im Plan" / „{k} wird knapp" /
  „{k} überschritten". The sum equals the rows (D01).
- Scoped views (one account, „Privat", the joint account): Bilanz = income + `transfers_in` − `transfers_out` − expenses;
  the tile „Eigene Konten" (signed net, meta „rein X · raus Y" / „von dir" / „an deine anderen Konten") only when one of
  the two is above 0 (ST-04).
- Under the Verlauf: one row „Rein und raus" (icon tile `chart`, meta „Die letzten 12 Gehaltsmonate"), the same name as
  the page it opens (FR4-03) → `#/ausgaben/jahr?accounts=…` (SW-05). The Bilanz tile explains itself „Rein minus raus".

#### 5.6.1 Rein und raus `#/ausgaben/jahr` (owner: ausgaben, `pages/jahr.js`, SW-05)

**Question.** „Wie lief das letzte Jahr?"

**Data.** `GET /api/analysis/trend?by=period&months=12&accounts=…` and `GET /api/analysis/period?accounts=…` (only for the
period words). No new endpoint.

**Layout.**
1. Back „‹ Ausgaben" (with the scope). Large title „Rein und raus". Subtitle „Die letzten 12 Gehaltsmonate" (calendar
   mode „Monate"), plus the scope sentence („Nur private Konten").
2. Tiles (`.tiles.three`, 2 + 1 on the phone): „Rein", „Raus", „Bilanz" – the sums of the 12 periods (scoped: the Bilanz
   with the own-accounts money, ST-04), explained „Rein minus raus". Every shown Bilanz (tile, table, tooltip) is whole
   Rein − whole Raus (+ the whole own-accounts part), so each row reads Rein − Raus = Bilanz to the euro (PH-07). Under
   them a footnote with the range and, while the newest period runs, „Der laufende Gehaltsmonat zählt mit dem, was
   bisher gebucht ist."
3. Card „Rein und raus pro Gehaltsmonat": legend (Rein `--money-in`, Raus `--data-ink`), grouped columns (one pair per
   period, tooltip with Rein, Raus and „Bilanz …"), a tap opens that period on Ausgaben. On the phone the 12 pairs need
   12 × 44 px: the chart scrolls inside its card (newest at the right edge), never the page. The € axis stands beside
   the scroller and never scrolls away; while earlier periods lie to the left, the left edge fades out (28 px mask) and
   the subtitle reads „12 Gehaltsmonate · wische für frühere, tippe einen an" (else „… · tippe einen an") (PH-03). The
   running period's pair is drawn at 45 % opacity and says „läuft noch" in its tooltip and name (FR4-04). „Als Tabelle"
   (Gehaltsmonat | Rein | Raus | Bilanz) inside the card.

**Empty.** Fewer than 2 periods: „Noch zu wenig Verlauf".

### 5.7 Kategorie `#/ausgaben/kategorie/:id` (owner: ausgaben)

**Data.** `GET /api/analysis/category/{id}?by=period&months={6|12}&offset={p}&accounts=…`

**Layout.**
1. Back „‹ Ausgaben". Large title = category name. Avatar lg in front of the title row, 12 px gap.
2. **Hero md:**
   - label „Ausgegeben seit {start}" (past: „… vom {start} bis {end}")
   - value: this period's total
   - delta vs typical, as on Ausgaben
   - explain (permanent): „Üblich: {eurWhole(average)} pro Gehaltsmonat."
3. **Budget.**
   - With a budget: a one-row group: dense meter with tick + text „noch {eur} übrig · {spent} von {available} €" + tag → `#/ausgaben/budgets?edit={id}`.
   - Without: `.btn` (secondary) „Budget festlegen" → `#/ausgaben/budgets?edit={id}`.
4. **Section „Verlauf":** emphasis columns of this category per period (selected = current `p`), Ø line, table. A
   segmented control „6 Gehaltsmonate | 12 Gehaltsmonate" picks the span (query `n`, default: what fits, 6 on the
   phone, 12 on the desktop); 12 on the phone scroll inside the card. Under the chart „In {n} Gehaltsmonaten: {eurWhole(sum)}"
   (SW-05).
5. **Section „Unterkategorien"** (only if more than 1): `.no-lead` ranked rows (name, amount, rank bar) → `#/buchungen?category={sub}&start&end`.
6. **Section „Häufigste Händler"** (≤ 5) → `#/buchungen?merchant=…`.
7. **Section „Letzte Buchungen"** (≤ 5 `txRow`), then the row „Alle Buchungen in {name}" › → `#/buchungen?category={id}&start&end`.

**Empty.** „In diesem Zeitraum keine Ausgaben in {name}." as a single row. The Verlauf still shows.

### 5.8 Rückblick `#/ausgaben/rueckblick/:month` (owner: ausgaben)

**Question.** „Wie lief mein letzter Monat?"

**Data.** `GET /api/review?month=YYYY-MM` (§7.8).

**Layout.**
1. Back „‹ Ausgaben". Large title „Dein {Monatsname}" (for example „Dein November"). Subtitle (not adaptive): `periodLabel`.
2. **Hero md:**
   - label „Übrig im {Monatsname}"
   - value `income − expenses`
   - delta vs typical net:
     - „mehr als in {k} der letzten {n} Monate" (good, up), or
     - „{Betrag} weniger als üblich" (down, `--warning-text`, never red), or
     - „wie üblich"
   - explain, one plain sentence (SW-19): when more was put aside than the Bilanz (`saved > left ≥ 0`) „Du hast {left} mehr
     eingenommen als ausgegeben und {saved} zurückgelegt – {saved − left} davon kamen aus deinem Kontostand.", else
     „Rein minus raus."
3. **Tiles** (`.tiles.three`; below 430 px 2 + 1: Rein and Raus side by side, Gespart across, QA-05):
   - „Rein": value, delta vs typical
   - „Raus": value, delta vs typical (less = good)
   - „Gespart": value, delta „{rate} % gespart", and „inkl. Gemeinschaftskonto" under it while a shared account counts (ST-22)
   - Under the tiles, one footnote per `income_moved` entry (ST-08): „{name}: diesmal zwei Zahlungen ({dates}) – darum mehr
     als üblich." / „{name}: diesmal keine Zahlung in diesem Gehaltsmonat."
4. **Section „Größte Kategorien":** top 3 rows: avatar, name, amount, meta „wie üblich" / „{eur} mehr als üblich" / „{eur} weniger als üblich".
5. **Section „Neu und teurer"** (hidden when empty): rows → `#/vertraege/{id}`:
   - new contract: tag neutral „neu", meta „{eur} {interval}"
   - price increase: tag warning „teurer", meta „{eur} teurer im Monat · seit {date}" (D10: words, no „+")
6. **Section „Budgets"** (hidden when none): one row per budget: avatar, name, tag good „eingehalten" or critical „überschritten", meta „{spent} von {available} €" / „{eur} drüber".
7. `.btn.block` (secondary) „Alle Ausgaben im {Monatsname}" → `#/ausgaben?month=YYYY-MM`.

**No charts on this screen** (dataviz form heuristic: stat tiles and lists).

**Empty.** „Noch kein Rückblick" / „Für {Monatsname} gibt es noch keine Daten." for the running or a future month; a
month before the current one (FR4-12): „Kein Rückblick" / „Für {Monatsname} hat Kassensturz keine Buchungen."

### 5.9 Budgets `#/ausgaben/budgets` (owner: budgets)

**Question.** „Halte ich meine Grenzen ein?"

**Data.** `GET /api/budgets` (`period`, `items`, `suggestions`): the existing API.

**Layout.**
1. **Header:** back „‹ Ausgaben", large title „Budgets", plus „Budget hinzufügen". Subtitle: explain „Grenzen pro Kategorie für diesen Gehaltsmonat.", context `periodLabel`.
2. **Hero md:**
   - label „Noch übrig in allen Budgets"
   - value: Σ `left`
   - status:
     - good „Du liegst im Plan"
     - warning „{k} Budget wird knapp" / „{k} Budgets werden knapp"
     - critical „{k} überschritten"
   - then `meterPair`:
     - money = Σ spent / Σ available, state from the worst item
     - time = day k / days total
     - texts „{pct} %" and „Tag {k} von {n}"
   - explain (permanent): „Ist ‚Geld' kürzer als ‚Zeit', gibst du langsamer aus, als die Zeit vergeht."
3. **Section „Deine Budgets":** one row per budget (`button.item`, min-height 80):
   - avatar, title, end = `--t-subhead` 600 „noch {eurWhole(left)}", or the tag when warn or over
   - body: meter with today tick (`tick = elapsed ratio`)
   - meta „{eurWhole(spent)} von {eurWhole(available)} € · {eur(per_day)} pro Tag"; plus „ · mit Übertrag {eurWhole(carry)}" when rollover carries something
   - tap → edit sheet
   - Footer: „Der Strich zeigt, wo du heute stehen dürftest."
4. **Section „Vorschläge"** (from `suggestions`):
   - rows: avatar, name, meta „üblich {eurWhole(avg)} im Monat"
   - end: `.btn.small` „+ {eurWhole(suggested)}" → `PUT /api/budgets/{id} {amount}` → toast „Budget {name}: {eur} pro Gehaltsmonat" with „Rückgängig" (`DELETE`)
   - the row moves into „Deine Budgets" (height transition `--dur-base`)

**Empty** (no budgets): empty state `target`, „Noch keine Budgets", text „Lege eine Grenze pro Kategorie fest, z. B. 250 € für Freizeit. Kassensturz warnt dich, bevor es knapp wird.", button [Budget festlegen]. „Vorschläge" still shows below.

**Edit / new sheet** (auto detent).
- Title = category name. Lead „Abbrechen", trail „Sichern".
- Body:
  - `amountInput("amount", …, {label: "Pro Gehaltsmonat"})`
  - line „Üblich: {eurWhole} pro Gehaltsmonat" (`--t-subhead` `--ink-2`)
  - `switchRow` „Rest in den nächsten Monat übertragen", help „Was du nicht ausgibst, kommt im nächsten Gehaltsmonat dazu – Überzogenes wird abgezogen."
  - existing budgets: danger plain „Budget löschen"
- **New:** first `pickCategory({kind: "expense", title: "Budget für …"})`, then this sheet.

**Query.**
- `edit={category_id}` opens the sheet for that category; it creates the budget when none exists.
- `new=1` starts the new flow.

### 5.10 Verträge `#/vertraege` (owner: vertraege)

**Question.** „Welche Verträge habe ich – und was kosten sie mich?"

**Data.** `GET /api/contracts` (+ `reserve`, §7.10).

```
      │ Verträge                     (+) (⚙) │
      │ Alles, was regelmäßig abgebucht wird… │
      │ Feste Kosten pro Monat                │ hero md
      │ 2.071,52 €                            │
      │ 24.858 € im Jahr. Kassensturz erkennt │ explain
      │ sie automatisch aus deinen Buchungen. │
      │┌[🐷] Rücklage für Jahresverträge      ┐│ opens sheet
      ││     74 € im Monat für 5 Verträge     ││
      ││[↻] Abos              1.380 € im Jahr ›││
      │ Jetzt wichtig                         │ ≤ 3 rows, hidden if none
      │┌[⏱] O2: Kündigungsfrist läuft ab    ›┐│
      ││    Spätestens kündigen bis 12. Dez. · in 11 Tagen
      │ [ Ausgaben 14 | Einnahmen 2 | Beendet 3 ]   (Kategorie ⌄)
      │ Wohnen                1.819 € pro Monat│ group head
      │┌[⌂] Hausverwaltung Schmid  1.650,00 €›┐│
      ││    monatlich · nächste am 1. Jan.    ││
```

**1. Header.** Title „Verträge", plus „Vertrag hinzufügen", gear. Subtitle per §6.6.

**2. Hero md.**
- Label „Feste Kosten pro Monat", value `monthly_out`.
- Explain (permanent): „{eurWhole(yearly_out)} im Jahr. Kassensturz erkennt sie automatisch aus deinen Buchungen."

**3. Group (two rows).**
- Row 1: icon tile `piggy`, title „Rücklage für Jahresverträge", meta „{eurWhole(reserve.monthly)} im Monat für {n} Verträge", chevron (both rows lead somewhere, SW-14) → Rücklage sheet. Hidden when `reserve.monthly === 0`.
- Row 2: icon tile `repeat`, title „Abos", end „{eurWhole(subscriptions_yearly)} im Jahr", chevron → `#/vertraege?filter=abos`.
  - That view shows a removable chip „Nur Abos ✕" above the list and lists only the contracts whose group is `freizeit`.

**4. Section „Jetzt wichtig"** (≤ 3, hidden when nothing applies), ordered by urgency:

| Case | Icon tile | Title | Meta |
|---|---|---|---|
| Deadline ≤ 30 days | `clock` on `--warning-soft` | „{name}: Kündigungsfrist läuft ab" | „Spätestens kündigen bis {date} · {relDay}" |
| Price increase ≤ 60 days | `arrow-up-right` warning | „{name} ist teurer geworden" | „+{eur} im Monat · Sonderkündigung meist möglich" |
| Overdue | `pause`, neutral | „{name} wurde nicht abgebucht" | „Erwartet am {date} – gekündigt?" |

Every row → `#/vertraege/{id}` (price rows with `?focus=preis`).

**5. List controls.**
- Segmented [Ausgaben {n} | Einnahmen {n} | Beendet {n}] (`seg`):
  - Beendet = `user_state = cancelled` or `status = ended`.
  - Contracts marked „Das ist kein Vertrag" are listed under Beendet in a final disclosure row „Kein Vertrag ({n})".
- Right-aligned above the list: menu button „Kategorie ⌄" (Kategorie | Nächste Zahlung | Preis) → `sort`.

**6. List.**
- **Sort „Kategorie":** `.group-head` „{group name}" / „{eurWhole(sum monthly)} pro Monat", then a `.group` of rows.
  - Row:
    - avatar, title = name (+ shared glyph)
    - meta „{interval label} · nächste {relDay or date}"; or a tag in place of the meta tail: „teurer" (warning), „Frist läuft ab" (warning), „nicht abgebucht" (neutral), „gekündigt" (neutral)
    - end = amount per payment without sign („1.650,00 €"); income `.pos` with „+"
    - for non-monthly contracts, end meta = interval („jährlich")
    - chevron
- **Sort „Nächste Zahlung":** one flat group of date-lead rows ordered by `next_date`.
- **Sort „Preis":** one flat group ordered by monthly cost, descending.

**7. Closing disclosure row** „So erkennt Kassensturz Verträge". Body: „Kommt eine Zahlung mindestens zweimal im gleichen Abstand vom gleichen Empfänger, gilt sie als Vertrag. Fehlt einer? Leg ihn mit + selbst an."

**Empty.** Empty state `doc`, „Noch keine Verträge", text „Sobald eine Zahlung zweimal im gleichen Abstand kommt, erkennt Kassensturz sie hier – meist gleich nach dem ersten Kontoabruf.", button [Vertrag selbst anlegen].

**Desktop.** Single column, max 760 px.

#### 5.10.1 Vertrag `#/vertraege/:id`

**Data.** `GET /api/contracts/{id}`.

1. **Header:** back „‹ Verträge" (detail page: the nav bar is always visible; `.page.detail`).
2. **Centred block:**
   - avatar lg
   - name in `--t-title1` (inline title)
   - hero md value = amount per payment
   - a line in `--t-body` `--ink-2`: „im Monat" / „im Jahr" / „{interval label}"
     - for non-monthly contracts a second line: „≈ {eur(monthly)} im Monat"
   - meta (`--t-subhead` `--ink-2`): „Nächste Zahlung {date} · {account}"; the account name keeps to one line and ends
     in „…" (QA-17, `.vt-meta-acct`), Details › Konto shows it whole
   - tags: „gekündigt", „nicht abgebucht", „Gemeinsam" (neutral, two-persons glyph: blue means „tippen", SW-13)
3. **Price card** (`id="preis"`), when `price_increase` (≤ 365 days) or `price_notice` (announced by e-mail, ≤ 60 days,
   W29). A `.card` on `--warning-soft`:
   - the announcement first: „Preisänderung angekündigt am {date} · {sender_domain}", then the subject only under the
     label „Betreff (Text des Absenders)" (third-party text, security-model §3.23)
   - title (`--t-headline`): „{eur(diff)} teurer seit {Monat}"; text „Vorher {old}: {eurWhole(per_year)} mehr im Jahr."
   - the Sonderkündigung sentence as the Hinweis words it: „Bis die neuen Preise gelten, darfst du meist kündigen
     (Sonderkündigungsrecht)." (after an increase that already applies: „Nach einer Preiserhöhung darfst du meist
     kündigen …"; older: „Ein Sonderkündigungsrecht gilt meist nur kurz nach einer Preiserhöhung …")
   - plain text button „Wegen der Preiserhöhung kündigen" (recent increase or announcement only) → the same Kündigen
     sheet with `reason=price`. The page has exactly one „Kündigungsschreiben" button (point 5, W14).
   - „Jetzt wichtig" counts a contract with a `price_notice` of the last 60 days like a recent increase.
4. **Section „Kündigung":** the group head „Was steht in deinem Vertrag?" above an iOS radio list (one row per preset,
   check mark trailing; W14): „Monatlich kündbar" | „1 Monat zum Laufzeitende" | „3 Monate zum Laufzeitende" |
   „Eigene …". Below it a `.form-group` with:
   - „Laufzeit bis": a date row, only for the two term presets and for „Eigene".
   - „Frist in Tagen": a number row, only for „Eigene".
   - Computed row (`--t-headline`):
     - monthly: „Kündigen: jederzeit, mit 1 Monat Frist"
     - term presets: „Spätestens kündigen bis {cancel_by}" (§1.4)
     - nothing set: hidden
   - Footers:
     - nothing set: „Wähle, wie der Vertrag gekündigt werden kann. Kassensturz erinnert dich 30 Tage vor der Frist."
     - term presets: „Läuft die Laufzeit ab, ohne dass du kündigst, verlängert sich der Vertrag meist um 12 Monate."
   - Mapping: §7.11.
5. **Buttons.**
   - `.btn.block` „Kündigungsschreiben": always the tinted secondary style, one per page (W14).
   - `.btn.plain` „Als gekündigt markieren" (when cancelled: „Doch nicht gekündigt").
6. **Section „Demnächst"** (up to 3 coming payments, D12): date tile; title = the date „Mo. 14. Dez." (the year
   only more than 300 days ahead); meta „in 12 Tagen · {account}"; end the signed amount. A date row without a meta
   line centres its title on the tile (`.item.date-lead:not(:has(> .body > .meta))`).
7. **Section „Zahlungen":** the last 6 bookings as `.no-lead` rows (date in `--t-body`, amount right). The first booking with a new, higher price gets the tag „teurer" – never for income (`direction` „in"): a salary raise or the partial first month of an income is no price increase, so its rows carry no tag (NEW-03). Then the row „Alle in Buchungen" › → `#/buchungen?contract={id}`.
8. **Section „Details":** a `.form-group`. Each field saves on blur via PATCH, with the toast „Gespeichert.".
   - „Name" (text → `user_name`)
   - „Kategorie" (picker → `user_category_id`); a long name wraps to a second line beside a centred chevron (SW-16)
   - „Konto" (value)
   - „Rhythmus": with `interval_auto` in the payload (a detected contract, SW-04) a menu row (chevron-down) with
     „Automatisch erkannt ({interval_auto})" first, then the intervals → `PATCH {user_interval}` (`null` = detected);
     the page is drawn again (per-month amount, „Demnächst"), with the toast „Gespeichert." and „Rückgängig" (FR4-17).
     An own rhythm that does not fit the last 3 payments (median gap more than 35 % away from the rhythm's days) gets
     one line under the row: „Deine letzten Zahlungen kamen etwa alle {N} Tage – „Noch frei“ rechnet jetzt
     {rhythm}." Without the field: plain value.
   - „Betrag": with `amount_auto`, a row › → sheet „Betrag" (amount field with „€", „Sichern"; footer „Mit diesem
     Betrag pro Zahlung rechnet Kassensturz ab jetzt …") → `PATCH {user_amount_cents}`; while a corrected amount is
     set the plain button „Automatisch erkannt ({eur(amount_auto)})" resets it (`null`).
   - „Anbieter-E-Mail" (`type="email"` → `provider_email`)
   - „Anbieter-Adresse" (textarea → `provider_address`)
   - „Notiz"
9. **Danger plain „Das ist kein Vertrag"** → `actionSheet`:
   - title „Kein Vertrag?"
   - message „Die Zahlungen bleiben in Buchungen, zählen aber nicht mehr als feste Kosten."
   - action [„Das ist kein Vertrag" danger]
   - Manual contracts show „Vertrag löschen" instead.

#### 5.10.2 Kündigen sheet (large; title „Kündigungsschreiben"; close circle)

**Body.**
1. `.form-group`:
   - „An": email, `inputmode="email" autocomplete="email"`, prefilled from `provider_email`
   - „Anschrift des Anbieters": textarea, optional, prefilled from `provider_address`
   - footer „E-Mail und Anschrift des Anbieters merkt sich Kassensturz für diesen Vertrag."
2. When a recent price increase or announcement exists, or the sheet was opened with „Wegen der Preiserhöhung
   kündigen": `switchRow` „Wegen der Preiserhöhung kündigen" (default on). It reloads the letter with `?reason=price`.
3. Letter preview: a `.card` in `--surface-sheet-row`, `font: var(--t-subhead); white-space: pre-wrap; max-height: 40dvh; overflow: auto;`
4. Footnote: „Viele Anbieter haben auf ihrer Website einen Kündigungsbutton – oft der schnellste Weg."

**Foot.**
- primary „In Mail öffnen": disabled until the address is valid, with the line „Trag oben die E-Mail-Adresse des
  Anbieters ein." under it while disabled (W14); opens `letter.mailto`
- secondary „Teilen …": `navigator.share({title: subject, text})`; hidden when unsupported
- plain „Text kopieren"

**Long letter.** When `mailto === null` (body > 1.800 characters), the E-Mail button first copies the text (toast „Text kopiert – füge ihn in die E-Mail ein.") and then opens `mailto:` with the subject only.

**After sending.** After any of the three actions, as soon as the page is visible again (immediately for Kopieren), an `actionSheet` asks: title „Hast du die Kündigung abgeschickt?", actions [„Als gekündigt markieren" bold], cancel „Später".

**Saving.** Address fields save with `PATCH` on first use.

#### 5.10.3 Rücklage sheet (auto detent; title „Rücklage für Jahresverträge"; close circle)

1. `.sheet-amount` „{eurWhole(monthly)} im Monat", centred.
2. Text (`--t-subhead` `--ink-2`, centred): „Diese Verträge kommen nicht jeden Monat. Leg dafür jeden Monat {eurWhole} zur Seite, dann trifft dich keine Jahresrechnung unvorbereitet."
3. `.group`: one row per `reserve.items` entry (avatar, name, meta „{eurWhole(amount)} im {Monat der nächsten Zahlung} · {interval}", end „{eur(monthly_share)}" with cents over „im Monat" (D05: never „/ Monat"; the header stays in whole euros), chevron → contract; closes the sheet).
4. `switchRow` „Rücklage von „Noch frei“ abziehen" – the same label as in Einstellungen › Berechnung (D17) – (`PATCH settings {reserve_in_free}`), help „Dann zieht Kassensturz jeden Gehaltsmonat {eurWhole} von „Noch frei“ ab."
5. ST-05 (with `forecast.reserve_held` from GET /api/overview): under the amount „Zurzeit angespart: {eurWhole(reserve_held)}",
   and the switch help reads „Kassensturz hält für jeden Jahresvertrag zurück, was sich seit der letzten Zahlung
   angesammelt hat. Im Monat der Zahlung wird es frei."

#### 5.10.4 New contract sheet

- Title „Vertrag hinzufügen", lead „Abbrechen", trail „Hinzufügen" (D06), dimmed from the first frame until amount, name
  and date are there.
- Body:
  - segmented [Ausgabe | Einnahme]
  - `amountInput`
  - rows: „Name", „Rhythmus" (the native picker of `INTERVALS`, shown with the 13 px chevron-down of the menu rows, D22), „Nächste Zahlung" (date), „Kategorie" (picker), „Konto" (picker)
  - footer: „Für Verträge, die Kassensturz nicht selbst erkennt, z. B. weil du sie bar bezahlst."

### 5.11 Konten `#/konten` (owner: konten)

**Question.** „Was habe ich wo – und ist alles verbunden?"

**Data.**
- `GET /api/wealth` (+ `capital_income_ytd`, `saver_allowance`, per-account connection fields, §7.12)
- `GET /api/goals`
- `GET /api/connections` (only for counts)

```
      │ Konten                       (+) (⚙) │
      │ Alle Konten, Depot und Sparziele …    │
      │ [attention rows]                      │
      │ Vermögen                              │ hero md
      │ 27.901,75 €                           │
      │ ↓ 1.114,51 € in 30 Tagen              │ delta (ink-2: decline is no alarm)
      │ Alles, was du hast: Konten, Tagesgeld │ explain
      │ und Depot, minus offene Kreditkarte.  │
      │┌ Vermögen · letzte 12 Monate ────────┐│ line 140, right axis
      │ Alltagskonten               7.082,20 €│ group head
      │╭ 🏦 DKB Girokonto         2.894,17 € ╮│ Wallet strips (-8 px overlap)
      │╭ 👥 DKB Gemeinschaftskonto 3.128,46 €╮│
      │╰ 💳 DKB Visa             −1.059,97 € ╯│
      │ Rücklagen & Depots         20.819,55 €│
      │╭ 🐷 DKB Tagesgeld          6.523,81 €╮│
      │╰ 📈 Trade Republic Depot 14.295,74 €╯│ sub: "⚠ Anmeldung nötig"
      │┌ (+) Konto verbinden                 ┐│
      ││ Bankverbindungen       2 aktiv     › ││
      │ Sparziele                        + Neu│
      │ Rücklagen                             │ Notgroschen, Kapitalerträge
```

**1. Header.** Title „Konten", plus „Konto verbinden" (→ `#/konten/verbinden`), gear. Subtitle per §6.6.

**2. Attention rows.**

**3. Hero md.**
- Label „Vermögen", value `total`.
- Delta from the chart's last segment (W17, B14: the history is sampled on today's day of month): `history[-1] −
  history[-2]`, „{eur} seit {dateShortDE(history[-2].date)}" (up → good; down → `--ink-2`; 0 → „Unverändert seit …"),
  so the arrow always matches the line. Fewer than 2 points: `change_30` „… in 30 Tagen". When a counted depot's
  `balance_date` is older than 7 days, the explain line adds „Depotwert vom {date}." (W30).
- Sample accounts (`demo`) say „Beispiel" instead of a sync time: wallet strip meta „Girokonto · Beispiel", the Konto
  card the same, the depot footer „Beispielkurse – sie ändern sich nicht." (W18). Long account names may take two
  lines in a strip instead of „…" (W48).
- Explain (permanent): „Alles, was du hast: Konten, Tagesgeld und Depot, minus offene Kreditkarte."

**4. Chart card** (only when `history.length ≥ 2`).
- Caption „Verlauf", sub „letzte 12 Monate" (D16: the hero right above already says „Vermögen").
- `lineChart` height 140, `axis: "right"`, end marker. Axis labels: the short German month of the Verlauf
  (`monthShortDE()` of lib/format.js: „Jan.", „Juli", „Sept."; another year adds „25"), the last one „heute".
- Table: Stand | Vermögen.

**5. Wallet.** Two buckets built from the visible accounts:
- „Alltagskonten": `include_liquid = 1`.
- „Rücklagen & Depots": the others that count toward net worth.
- Each bucket: a `.group-head` (name / bucket total), then `.wallet` strips (§4.20).
- Strip sub line:
  - „{type label} · {agoShort(connection_last_sync_at)}" (manual: „{type label} · von Hand")
  - shared: „Gemeinschaftskonto · …"
  - credit card: „Kreditkarte · offen"
  - connection `needs_login`: triangle + „Anmeldung nötig"
  - connection `error`: triangle + „Abruf fehlgeschlagen"
- Tap → `#/konten/{id}`.

**6. Group.**
- Row „Konto verbinden": icon tile `plus` on `--tint-fill`, title in `--tint` → `#/konten/verbinden`.
- Row „Bankverbindungen": value „{n} aktiv", or tag warning „{k} Anmeldung nötig", chevron → `#/konten/verbindungen`.

**7. Section „Sparziele"** (trailing link „+ Neu" → new-goal sheet).
- Rows (`a.item` → `#/konten/ziel/{id}`):
  - avatar with `--c: var(--cat-other)` and the goal's icon
  - title, end `--t-subhead` 600 „{progress} %"
  - body: meter (graphite; tick at `expected_now/target` when there is a deadline; state ok; done = full)
  - meta „{eurWhole(saved)} von {eurWhole(target)} € · {eurWhole(per_month_needed)} pro Monat bis {Monat Jahr}" (not „noch … im Monat", which reads as „still this month"; W21); without a deadline: „· noch {eur} bis zum Ziel"; a deadline that is over (`status` „overdue", `per_month_needed` null, QA-10): „· Zieldatum vorbei – noch {eurWhole(target − saved)}" instead of a rate (also in the Übersicht's goal row)
  - group footer „Der Strich zeigt, wo du heute stehen solltest." (when a goal has a deadline)
  - tag warning „hinkt hinterher" when `status === "behind"`; tag good „Erreicht" when done
- Empty: a single row (no avatar) with text „Spar auf etwas hin – Urlaub, Umzug, neues Rad. Kassensturz zeigt dir, wie viel du pro Monat zurücklegen musst." and an end `.btn.small` „Sparziel anlegen".

**8. Section „Rücklagen".** A group with two rows (`.item`, no chevron, min-height 80):
- **„Notgroschen":**
  - end tag: good „reicht {months} Monate" when `months ≥ target`, else warning „reicht {months} Monate"
  - body: meter `min(1, months/target)` (state ok/warn)
  - meta „{eurWhole(reserves)} decken {months} Monate deiner üblichen Ausgaben · Ziel {target} Monate"
  - in the minus (`reserves ≤ 0` or `months ≤ 0`, QA-08): tag critical „reicht nicht", no meter, meta „Deine Konten
    sind im Minus – es gibt keinen Notgroschen." Never „-0 Monate".
- **„Kapitalerträge {year}":**
  - end „{eurWhole(capital_income_ytd)}"
  - body: neutral meter `ytd / allowance`
  - meta „{eurWhole(ytd)} von {eurWhole(allowance)} steuerfrei (Sparer-Pauschbetrag)"
  - note (with an allowance, ST-12): „Ohne Gewinne aus Verkäufen und ohne Vorabpauschale. Ausschüttungen von
    Aktienfonds zählen nur zu 70 %." (no 70 % calculation per ISIN: the app cannot tell equity funds reliably)
  - above the allowance: tag warning „über dem Sparer-Pauschbetrag"
- Footer: „Notgroschen = Alltagskonten und Rücklagen geteilt durch deine üblichen Ausgaben pro Monat."

**Empty** (no accounts). Empty state `wallet`, „Noch keine Konten", text „Verbinde DKB, Trade Republic und Co. Kassensturz kann nur lesen, nie Geld bewegen.", button [Konto verbinden].

**Desktop.** Two columns at ≥ 1200 px.

#### 5.11.1 Konto `#/konten/:id` (owner: konten, `konto.js`)

**Question.** „Was ist auf diesem Konto passiert?" – bookings and balance first, the settings below them (lead
decision 4, SW-06).

**Data.** `GET /api/accounts` (find the id), `GET /api/connections`, `GET /api/accounts/{id}/history?days=90` (the
line), `GET /api/transactions?account={id}&limit=5` (the last bookings), for a depot `GET /api/wealth` (positions).

1. **Header.** Back „‹ Konten". `.page.detail`.
2. **`.wallet-card`** (the hero of this page). The same colour as the strip:
   - `min-height: 200px; border-radius: var(--r-lg); padding: 20px;` with sheen and the wallet shadow
   - top row: type glyph + institution (`--t-footnote` `--acct-ink-2`)
   - name in `--t-title2` `--acct-ink`, at most two lines then „…" (QA-17; the „Name" field below shows it whole)
   - balance in `--t-hero-md` `--acct-ink`; cents at 0.5 em; spoken „Kontostand …", for a depot „Depotwert …" (SW-17)
   - bottom row: IBAN masked „DE12 •••• •••• 3456" (mono footnote) + status sub line
3. When pending: row „Vorgemerkt" with the amount, chevron → `#/buchungen?account={id}&kind=pending`; footer
   „Buchungen, die die Bank schon angekündigt, aber noch nicht gebucht hat."
4. **Depot accounts:** section „Positionen" first (rows without avatar):
   - title = name; meta „{qty} Stück × {price}"; a smaller third line with the ISIN in mono; then the gain line with
     arrow „↑ +1.338,06 € seit Kauf · +15,6 %" (`--good-text` / `--critical-text` for a loss); when it wraps, the
     „·" stays at the end of the first line and the second starts with the percent (W20)
   - end = value
   - footer: a depot from a CSV export „Kurse aus deinem letzten {institution}-Export, Stand {date}. Neuer Stand mit
     dem nächsten Export." (`updated_at` = the date of the price, B16); a connected depot „Kurse von {institution},
     Stand {time}."; sample data „Beispielkurse – sie ändern sich nicht." (W30, W18)
5. **Chart card** „Kontostand" (a depot: „Depotwert"), sub „letzte 90 Tage" (a younger account: „seit {date}"):
   `lineChart` height 140, right axis, end marker, x labels „4. Sept." … „heute"; „Als Tabelle" (Tag | Kontostand).
   Left out when the endpoint is missing, answers 404 or has fewer than 2 points.
6. **Section „Letzte Buchungen"** with the link „Alle" (spoken „Alle Buchungen dieses Kontos") → `#/buchungen?account={id}`:
   the 5 newest bookings as `txRow` (date in the meta; a tap opens the booking sheet). No bookings: one quiet row „Noch
   keine Buchungen auf diesem Konto." (a depot shows nothing). The list cannot be loaded: the row „Buchungen ansehen" ›
   instead. The app says „Buchungen" everywhere; „Umsätze" only where it names the bank's own menu or file (FR4-05).
7. **Section „Einstellungen für dieses Konto"** (`h2`), in this order:
   - **Connected accounts:** group-head „Verbindung". Row: monogram, title connection name, meta „Aktualisiert
     {agoShort}" (or the status tag), end `.btn.small` „Aktualisieren" → `POST /api/connections/{cid}/sync` +
     `followJob`; row „Ältere Umsätze importieren" › → `#/einstellungen/import?account={id}`.
     **Manual accounts:** group-head „Kontostand", row „Kontostand ändern" → sheet with `amountInput` (`PATCH {balance}`).
   - **`.group-head` „Zählt zu"**, switch rows „Alltagskonten" (`include_liquid`) and „Vermögen" (`include_networth`);
     footer „Alltagskonten zählen für „Noch frei“ und die Prognose." A depot has no „Alltagskonten" switch (SW-17;
     shares never count for „Noch frei"), footer „Ein Depot zählt zum Vermögen, nie zu „Noch frei“." – a depot that
     was switched on anyway keeps the switch until it is off.
   - **`.group-head` „Art"**, switch „Gemeinschaftskonto" (`shared`), footer „Ein Gemeinschaftskonto teilst du mit
     deiner Partnerin oder deinem Partner." Not for a depot (unless it is switched on).
   - **Kontowecker** (only for liquid giro/cash accounts): row „Kontowecker" with value „unter {eurWhole}" or „Aus" →
     Kontowecker sheet: `amountInput` (label „Warnen unter"), preset chips „100 €" „200 €" „500 €", switch
     „Kontowecker für dieses Konto", footer „Kassensturz sagt dir Bescheid, sobald der Kontostand darunter fällt.";
     `PATCH /api/accounts/{id} {low_balance_cents}`; `null` = use the global setting, `0` = off. Other accounts get
     the footer „Den Kontowecker gibt es für deine Alltags-Girokonten." (W52)
   - row „Name" (inline text input, saves on blur) and switch „Ausblenden" (`hidden`), footer „Ausgeblendete Konten
     zählen nirgends mit."
8. Manual accounts only: danger „Konto löschen" → `actionSheet`.

#### 5.11.2 Sparziel `#/konten/ziel/:id` and the goal sheet (owner: konten, `ziele.js`)

**Detail page.**
1. Back „‹ Konten". Centred avatar lg + name in `--t-title2`.
2. **Hero md**, centred like the header above it (W43):
   - label „Gespart" (the name stands right above), value `saved`
   - status:
     - `on_track`: good „Im Plan"
     - `behind`: warning „Hinkt hinterher"
     - `done`: good „Erreicht"
     - `open`: no status
   - extra „ · {progress} % von {eurWhole(target)}"
   - meter (graphite; tick at the expected ratio when there is a deadline)
   - explain:
     - deadline: „Noch {eurWhole(target−saved)} – etwa {eurWhole(per_month_needed)} pro Monat bis {Monat Jahr}."
     - no deadline: „Noch {eur} bis zum Ziel."
     - done: „Geschafft. Du kannst das Ziel archivieren oder ein neues anlegen."
   - footer under the meter (deadline only): „Der Strich zeigt, wo du heute stehen solltest."
3. **Group:**
   - „Wo liegt das Geld": „{account name}" or „Selbst eingetragen"
   - „Bis wann": „Juni 2027" or „Ohne Datum"
   - „Ziel": „2.000 €"
4. **Buttons:**
   - manual goals: `.btn.block` secondary „Gesparten Betrag eintragen" → sheet „Gespart" (FR4-15: one line between Abbrechen and Sichern, like the contract's „Betrag") with a segmented control „Dazu | Neuer
     Stand" (SW-11). „Dazu" (default): an empty amount field with „€"; saves the current amount plus the entry, the
     line under it „Danach: 1.340 €". „Neuer Stand": the field prefilled with today's amount. The sentence under the
     field follows the choice. `PATCH {saved_cents}`.
   - done: secondary „Archivieren"
   - plain „Bearbeiten" → goal sheet
   - danger plain „Sparziel löschen" → `actionSheet`

**Goal sheet** `openGoalSheet(goal | null, {onSaved})`, exported from `ziele.js`. `vermoegen.js` imports it; both are in the same package.
- Title „Neues Sparziel" / „Sparziel bearbeiten". Lead „Abbrechen".
- Body:
  - `.form-group`: „Name" (placeholder „z. B. Urlaub Kreta"), `amountInput` „Ziel"
  - „Symbol": preset chips (radio, aria-labels) Reise `plane` · Zuhause `house` · Auto `car` · Geschenk `gift` · Herz `heart` · Ziel `target`
  - `switchRow` „Mit Zieldatum" → „Bis wann" (`<input type="month">`)
  - segmented „Wo liegt das Geld?" [Auf einem Konto | Selbst eintragen]
    - konto: picker row via `pickAccount({filter: savings and giro})`; footer „Der ganze Kontostand zählt für dieses Ziel."
    - selbst: `amountInput` „Schon gespart"
  - live line (`--t-subhead` `--ink-2`, `aria-live="polite"`): „Dafür legst du etwa {eurWhole} im Monat zur Seite." (only with a deadline)
- Edit: trail „Sichern". New: foot primary „Sparziel anlegen". One primary only.
- Calls `POST` / `PATCH /api/goals`.

### 5.12 Bankverbindungen and the connect assistant (owner: verbindungen)

#### 5.12.1 List `#/konten/verbindungen`

**Question.** „Sind alle meine Konten verbunden und aktuell?"

1. Back „‹ Konten". Large title „Bankverbindungen". Subtitle (permanent, lock glyph): „Nur lesen: Kassensturz kann kein Geld bewegen. Zugangsdaten liegen verschlüsselt auf deinem Server."
2. **Group:** one row per connection from `GET /api/connections`.
   - Lead: monogram 36.
   - Title = name.
   - Meta = one status line by `status_kind`:

     | `status_kind` | Meta | End |
     |---|---|---|
     | `ok` | check glyph in `--good-text` + „Aktuell · {agoShort(last_sync_at)} · {n} Konten" | – |
     | `auth_needed` | tag warning „Anmeldung nötig" | `.btn.small` „Anmelden" |
     | `error` | tag critical „Fehler" + `error_text` | – |
     | `running` | spinner + „Wird aktualisiert …" | – |
     | `new` | „Noch nicht abgerufen" | – |

   - Tap → manage sheet.
3. `.btn.primary.block` „Bank verbinden" → assistant.
4. **`.group-head` „Weitere Wege":**
   - „CSV-Datei importieren" › → `#/einstellungen/import`
   - „Apple Pay – Zahlungen sofort sehen" › → `#/einstellungen/applepay`
   - „E-Mail-Belege" → assistant at the E-Mail step (only when there is no IMAP connection yet)
5. **Group „Automatisch aktualisieren":**
   - row value „alle {h} Std." / „Aus" → `menu` [Aus, 3, 6, 12, 24 Std.] → `PATCH settings {sync_hours}`
   - footer: „DKB per Web-Login fragt jedes Mal eine Freigabe in der DKB-App ab und läuft deshalb nur, wenn du ‚Aktualisieren' tippst."
6. Footer: „Gemeinschaftskonten erkennt Kassensturz an zwei Kontoinhabern. Den Namen deiner Partnerin oder deines Partners trägst du unter Einstellungen › Angaben ein."

**Manage sheet** (title = connection name; close circle).
- Status line.
- `.btn.block` secondary „Jetzt aktualisieren".
- Rows:
  - „Zugangsdaten ändern" → assistant step 2 in edit mode
  - switch „Automatisch abrufen" (`auto_sync`)
  - the connection's accounts (› → `#/konten/{id}`)
  - Enable Banking only: „Freigabe gültig bis {date}" + `.btn.small` „Erneuern"
  - danger „Verbindung entfernen" → `actionSheet`: title „Verbindung entfernen?", message „Deine Buchungen bleiben erhalten.", actions [„Entfernen" danger] [„Entfernen und Buchungen löschen" danger]

**Query.**
- `login=ID` opens the assistant at step 2 for that connection (re-login).
- `edit=ID` opens the manage sheet.

#### 5.12.2 Connect assistant (phone-first, large sheet)

> **Superseded by build-plan §1.7 (read-only bank access).** The phone-first DKB login below (Anmeldename/Passwort,
> „Freigeben" in the DKB app from the sheet) is **not built**. As built: the assistant lists the banks; for the DKB it
> shows „Einmal am Mac einrichten" – step 1 the command `kassensturz bank` in the Mac command block (§4.29a), step 2
> „Kassensturz richtet dort einen Lesezugang bei der DKB ein (über den Dienst Enable Banking). Nach deinem
> Bank-Passwort fragt es nie.", step 3 „Lesezugriff bei der Bank erlauben" in Bankverbindungen – and the CSV way for
> the card and older bookings. „In der App lässt sich bewusst kein Bankzugang anlegen." Every other bank gets the CSV
> way only („So kommen deine Umsätze herein"), lead „Deine Umsätze holt Kassensturz aus einer CSV-Datei, die
> du im Online-Banking exportierst. So gibst du nirgends deine Zugangsdaten ein." – for Trade Republic „in der App"
> instead of „im Online-Banking" (W04b). The lead never names the bank (the sheet title and the hero do; „Die Umsätze
> von Deutsche Bank" would be wrong German); step 1 „Im Online-Banking der {Bank im Dativ} die Umsätze öffnen." inflects
> it („der Deutschen Bank", otherwise the name as it is: „der ING", „der Sparkasse"). E-Mail-Belege: outside the
> Mac install one sentence where it is set up, one line on what it does, the command `kassensturz yahoo einrichten`
> and „Fertig" (W24). The rest of this section is kept as the original design record.

**Sheet behaviour.**
- Not dismissable by the overlay while a job runs. ✕ then asks: „Verbinden abbrechen?" [Abbrechen (danger)] [Weiter verbinden].
- Head: lead = „Zurück" (plain, steps 2+), title = step title, trail = close.
- Under the head: `.steps` row, centred: „Schritt {k} von 3" in `--t-footnote` `--ink-2`, plus three 6 px dots (current `--tint`, others `--fill-2`).

**Step 1 — title „Konto verbinden".**
- `searchField` „Bank suchen" (filters client-side; `GET /api/banks?q=` for the full list).
- `.group-head` „Beliebt":
  - DKB: meta „Girokonto, Kreditkarte, Tagesgeld"
  - Trade Republic: meta „Konto und Depot"
- `.group-head` „Weitere Banken": from `GET /api/banks` (Sparkasse, ING, comdirect, N26, Volksbank, Commerzbank, Postbank, Deutsche Bank, Consorsbank), meta „über die offizielle Bank-Schnittstelle".
- `.group-head` „Weitere Wege":
  - „E-Mail-Belege", meta „PayPal, Klarna und Online-Shops"
  - „Apple Pay", meta „Kartenzahlungen sofort sehen" (→ applepay page)
  - „CSV-Datei", meta „ältere Umsätze aus dem Online-Banking" (→ import)
  - „Bargeld", meta „ein Konto, das du selbst führst" → manual account sheet: „Name" (default „Bargeld"), `amountInput` „Kontostand", trail „Sichern"
  - „Aus Finanzguru umziehen" (icon tile `file`), meta „Deine Buchungen aus der Finanzguru-App" → step „Aus Finanzguru
    umziehen" (SW-01, lead decision 3): three numbered steps – export the bookings as a CSV file in the Finanzguru
    app (no Finanzguru menu path is named: it may change), keep the file in „Dateien", then „Weiter zum Import",
    there „CSV-Datei wählen" with the Zielkonto on „Automatisch erkennen" – the footer „Jedes Konto aus Finanzguru landet
    in seinem eigenen Konto. Buchungen, die deine DKB-Verbindung schon hat, überspringt Kassensturz." and the
    primary „Weiter zum Import" → `#/einstellungen/import` (FR4-13: it opens no file picker itself, so it does not
    say „Datei wählen"). The sheet „So bekommst du die CSV-Datei" has a „Finanzguru" block with the same words.
- Rows are monogram rows with no chevron (they move to the next step).
- **Test instance:** every bank row is disabled (opacity .4) with meta „In der Testversion aus". A notice card sits at the top: „In der Testversion sind Bankverbindungen aus. Installiere Kassensturz auf deinem eigenen Rechner oder Server, um echte Konten zu verbinden."

**Step 2 — title „Bei {Bank} anmelden".**
- Centred monogram 56 + name.
- Fields come from the recommended connector's `fields` (non-advanced only):

  | Bank / connector | Fields |
  |---|---|
  | DKB (`dkb_web`) | „Anmeldename" (`autocomplete="username"`), „Passwort" (`current-password`, eye toggle) |
  | Trade Republic | „Handynummer" (`type="tel"`, `autocomplete="tel"`, placeholder „+49 176 12345678"), „PIN" (`inputmode="numeric"`, `type="password"`, 4 digits) |
  | E-Mail | „E-Mail-Adresse", „App-Passwort" (help text from the connector), provider detected from the address |

- **Banks only reachable through Enable Banking**, when `needs_setup` is true:
  - notice „Für {Bank} braucht Kassensturz einmalig einen kostenlosen Zugang bei Enable Banking. Das richtest du am besten am Rechner ein."
  - `.btn.plain` „So geht's" (the existing guide text in a sheet)
  - `.btn.plain` „Trotzdem hier eingeben" (shows Application-ID and Schlüssel)
  - When the server already has Enable Banking credentials, there are no fields at all, just the text: „Du meldest dich gleich direkt bei {Bank} an und gibst Kassensturz dort die Freigabe zum Lesen."
- Footnote with lock glyph: „Kassensturz kann nur lesen, nie überweisen. Deine Zugangsdaten liegen verschlüsselt auf deinem Server."
- DKB with `dkb_web` adds the footnote: „Bei jedem Abruf fragt die DKB eine Freigabe in der DKB-App ab. Auf dem Rechner, auf dem Kassensturz läuft, öffnet sich dafür kurz ein Chrome-Fenster."
- Foot: primary „Verbinden".
  - DKB only, below it: plain „Andere Methode" → a method list sheet. Rows: „Web-Login (inkl. Kreditkarte)" with tag neutral „empfohlen"; „FinTS/HBCI" meta „braucht eine kostenlose Produkt-ID von fints.org"; „PSD2 über Enable Banking" meta „ruft automatisch ab, braucht einen Enable-Banking-Zugang". Unavailable methods show their `available` reason and are disabled.
- On submit: `POST /api/connections {type, name, values}`, then:
  - if `needs_authorization`: `POST …/authorize` → step 3a
  - else: `POST …/sync` → step 3 with `watchJob`

**Step 3 — title „Freigeben".**

| Job state | What step 3 shows |
|---|---|
| Waiting (`prompt.kind === "wait"`) | phone glyph 56 in a 96 px `--tint-soft` circle (scale 1 → 1.06, 2 s alternate, only under `no-preference`); `--t-title2` centred „Bestätige die Anmeldung in der {prompt.app}-App." (no app: `prompt.message`); text `--ink-2` „Öffne die {app}-App und tippe auf ‚Freigeben'. Danach geht es hier von selbst weiter."; footnote tabular „Wartet seit 0:42"; plain „Abbrechen" (`POST /api/jobs/{id}/cancel`) |
| Code / TAN (`prompt.kind === "code"` or `"text"`) | title „Code eingeben"; text `prompt.message` (Trade Republic: „Gib den 4-stelligen Code aus der Trade-Republic-App oder SMS ein."); `.code-input` 28/700 tabular, centred, `inputmode="numeric" autocomplete="one-time-code"`; image prompt shown above on a white card; primary „Bestätigen" → `POST /api/jobs/{id}/answer` |
| Choice | one row per option |
| Running, no prompt | spinner + the last log line („Lade DKB Girokonto …") |

- **App switching:** `watchJob` resumes immediately on `visibilitychange` when the user comes back from the DKB or Trade Republic app.
- **3a (PSD2 redirect):** text „Gib die Freigabe direkt bei {Bank}." + primary „Zu {Bank}" (opens `url`). In the installed PWA it opens Safari; the callback page there completes the authorisation on the server. On `visibilitychange` the assistant polls `GET /api/connections` until the connection status is `authorized`/`ok` or a job runs, then continues.

**Step 4 — title „Fertig".**
- Check-circle.fill 56 in `--good`. `--t-title2` „Fertig – {n} Konten gefunden".
- Group: one row per account of this connection:
  - title = name, meta „{eur(balance)} · {type label}"
  - switch „Alltagskonto" (`include_liquid`, default on for giro and credit, off for savings and depot)
  - detected joint account: tag shared „Gemeinsam" + footnote „Zwei Kontoinhaber erkannt – das ist ein Gemeinschaftskonto."
- Notice card (info): „Die {Bank} liefert beim ersten Mal meist nur 90 Tage. Ältere Umsätze kannst du als CSV-Datei aus dem Online-Banking nachladen." + plain „CSV importieren" → `#/einstellungen/import?account={first id}`.
- Foot: primary „Fertig". It PATCHes the changed switches, closes, navigates to `#/konten`, and shows the toast „{Bank} verbunden".
  - If demo data is still loaded, an `actionSheet` comes first: title „Beispieldaten entfernen?", message „Ab jetzt siehst du deine echten Zahlen.", action [„Beispieldaten entfernen" bold], cancel „Behalten".

**Errors** (job `error` / `needs_user`, or a refused create). Shown in place of step 3:
- exclamation-circle 48 in `--critical`, `--t-title2` „Das hat nicht geklappt", then one plain sentence by `job.error_kind` (§7.13):

  | `error_kind` | Sentence |
  |---|---|
  | `credentials` | „{Bank} hat die Anmeldung abgelehnt. Prüfe Anmeldename und Passwort." Append „ Noch {n} Versuche." when the bank reports it. |
  | `approval_timeout` | „Die Freigabe in der App kam nicht rechtzeitig. Versuch es noch einmal." |
  | `bank_down` | „{Bank} ist gerade nicht erreichbar. Versuch es später noch einmal." |
  | `network` | „Keine Verbindung zum Internet. Prüfe dein WLAN oder den Mobilfunk." |
  | `unavailable` | the connector's `available` text |
  | `unknown` | the friendly `job.error` |

- Foot: primary „Erneut versuchen" (back to step 2, fields kept except secrets) + plain „Abbrechen".

**Re-login and edit** (`?login=ID`).
- Starts at step 2 with the bank fixed and only the secret field(s) asked, plus any `secret_bound_fields`.
- `PATCH /api/connections/{id} {values}` → sync → step 3.
- Step 4 is replaced by the toast „{Bank} aktualisiert" and closing.

#### 5.12.3 Apple Pay `#/einstellungen/applepay`

Same functions as today, restyled with §4 components:
- back „‹ Einstellungen", large title „Apple Pay"
- subtitle (permanent): „Kartenzahlungen erscheinen sofort, noch bevor die Bank sie bucht."
- numbered steps in a group, introduced by „Die fett gedruckten Wörter findest du genau so in der App Kurzbefehle."
  (the Shortcuts labels stay exact); step 4 „Lege drei Textfelder an – die Namen genau so abtippen: amount, merchant,
  card." Footer: „Das klappt nur, wenn dein iPhone Kassensturz erreicht – so wie beim Öffnen dieser App. Nur
  kontaktlose Apple-Pay-Zahlungen lösen den Kurzbefehl aus." (no „Tailscale" on the page; W23)
- the link shown once after „Link erstellen"/„Link erneuern" (`.btn` „Link kopieren")
- the link's state (OWN-02, `GET /api/wallet` `has_link`, `revoked_at`):
  - no link (`has_link` false, a fresh install): row „Link für den Kurzbefehl" meta „Noch kein Link erstellt"; the
    primary `.btn.block` „Link erstellen" (plus glyph) sits below the steps, where they lead to it
  - revoked (`revoked_at` set, after the Notfall-Sperre or „Überall abmelden"): a warning callout above everything,
    „Dein Link wurde gesperrt – erstelle einen neuen."
  - a link (`has_link` true): meta „Eingerichtet"; „Link erneuern" with the refresh glyph as the tinted secondary
    `.btn.block` right under the row in „Dein Link", with the confirm sheet „Link erneuern?"
  - Einstellungen › „Apple Pay" reads „An", or „Nicht eingerichtet" without a link
- card → account mapping rows as menu rows: value in `--ink-2` with the chevron-down, like Einstellungen' menu rows
- „Letzte Zahlungen" rows

### 5.13 Einstellungen `#/einstellungen` (owner: einstellungen)

**Root** (modal presentation, §2.6). Large title „Einstellungen", trail „Fertig". Groups with sentence-case `.group-head`, `.item.setting` rows:

| Group head | Row (icon) | Value | Target |
|---|---|---|---|
| „Konten & Daten" | Bankverbindungen (`link`) | „{n} aktiv" or tag warning „{k} Anmeldung nötig" | `#/konten/verbindungen` (leaves the modal) |
| | Konten (`bank`) | „{n}" | `#/einstellungen/konten` |
| | Apple Pay (`card`, the one glyph of Apple Pay everywhere, D09) | „An" / „Nicht eingerichtet" (no link, OWN-02) | `#/einstellungen/applepay` |
| | Import & Export (`upload`) | – | `#/einstellungen/import` |
| „Auswertung" | Kategorien & Regeln (`tag`) | – | `#/einstellungen/kategorien` |
| | Berechnung (`calendar`) | „Gehaltsmonat" / „Kalendermonat" / „Stichtag {d}." | `#/einstellungen/berechnung` |
| „Mitteilungen" | Mitteilungen (`bell`) | „An · {k} von 16" / „Aus" | `#/einstellungen/mitteilungen` |
| „Darstellung" | segmented [Automatisch \| Hell \| Dunkel] inside the group (padding 8 × 16) | – | sets or removes `data-theme`, saved in `localStorage["ks-theme"]`, updates the theme-color meta |
| „Über dich" | Angaben (`shared`) | owner name | `#/einstellungen/angaben` |
| „Hilfe" | So funktioniert Kassensturz (`info`) | – | `#/einstellungen/hilfe` |
| (no head) | Sicherheit (`lock`) | „In Ordnung" or tag „{k} Probleme" / „{k} zum Ansehen"; footer „Selbstprüfung, angemeldete Geräte und die Notfall-Sperre." | `#/einstellungen/sicherheit` |
| (demo only) | „Beispieldaten entfernen", centred, `--critical-text` | – | `actionSheet` → `POST /api/demo/remove` |
| | „Abmelden", centred, `--critical-text` | – | `POST /api/auth/logout` |

Footer: „Kassensturz {version} · Deine Daten liegen nur auf deinem Mac. Die App lädt nichts von fremden Servern." On the
test copy „… nur in dieser Testversion." (W45).

**Sub-pages** (back „‹ Einstellungen"; large titles):

- **„Konten"** (`/konten`):
  - All accounts, including hidden and manual ones. Rows: icon tile by type, name (at most two lines, then „…", QA-17), meta „Girokonto · Alltagskonto · Gemeinsam" / „ausgeblendet", chevron → `#/konten/{id}` (leaves the modal).
  - `.btn` secondary „Konto von Hand anlegen" → sheet: Name, Art (menu over `ACCOUNT_TYPES`), Kontostand, switch Gemeinschaftskonto.
  - Footers:
    - „Alltagskonten sind die Konten, von denen du im Alltag bezahlst. Sie zählen für „Noch frei“."
    - group head „Rücklagen & Depots" (one joiner „&" in group labels), footer „Rücklagen und Depots zählen nur zum Vermögen."
    - „Überweisungen zwischen deinen Konten zählen weder als Einnahme noch als Ausgabe."
- **„Kategorien & Regeln"** (`/kategorien`):
  - Existing functions with the new components: segmented [Kategorien | Regeln], groups per main category with sub-categories, sheets for create, rename and delete, a rules list with delete.
  - Group heads „Ausgaben" and „Einnahmen & Sparen" (never „Umbuchungen", §1.4).
  - Footer: „Eingebaute Kategorien sind fest. Eigene Unterkategorien kannst du umbenennen und löschen."
- **„Import & Export"** (`/import`, query `account=ID` preselects the target account). As built (build-plan §1.6, lead
  decision 10):
  - Group „CSV importieren": menu row „Zielkonto" („Automatisch erkennen" default; **sample accounts (`demo`) are never
    offered**, a remembered or linked sample account falls back to „Automatisch erkennen"), row „CSV-Datei wählen"
    (multiple), then result notices per file. A 400 from the import shows its own `detail`. A file with several
    accounts (a Finanzguru export, `accounts` has more than one entry, SW-01) reads „56 neue Buchungen in 2 Konten
    übernommen" with one line per account („ING Girokonto · 40 neu · 2 schon da") and „Buchungen ansehen" →
    `#/buchungen?account={id},{id}`; with one entry (or without the field) the single-account notice stays.
  - Footer „Doppelte Buchungen erkennt Kassensturz und überspringt sie. Passt kein Konto, entsteht ein neues." While
    sample accounts exist: „Echte Umsätze landen in einem eigenen Konto, nie in den Beispielkonten – „Beispieldaten
    entfernen“ löscht sie nicht."
  - Group „Sichern und Exportieren" (only on the Mac; no export or download in the app, security-model §3.13): the
    backup row (`GET /api/backup/status` `text`; its `command` in the Mac command block of §4.29a), „Buchungen
    exportieren" with `export_command` (and the same with `--jahr {year}`), „Sicherung zurückspielen" with
    `kassensturz wiederherstellen` – each in the shared command block, never inside a sentence. Test copy: one plain
    sentence each that this exists only in the Mac install.
- **„Berechnung"** (`/berechnung`):
  - Group „Zeitraum": radio rows „Gehaltsmonat (bis zum nächsten Gehalt)" / „Kalendermonat" / „Fester Stichtag" (+ day row 1–28). Footer „Bestimmt, bis wann „Noch frei“ rechnet und was ein Gehaltsmonat ist."
  - Group:
    - „Puffer" (amount row), footer per §1.4
    - switch „Rücklage von „Noch frei“ abziehen" (the same label as in the Rücklage sheet, D17), footer „Zieht die monatliche Rücklage für deine Jahresverträge (siehe Verträge) von „Noch frei“ ab."
    - „Notgroschen-Ziel" (menu 1–12 „Monate")
    - „Sparer-Pauschbetrag": segmented [1.000 € | 2.000 €], footer „2.000 € bei Zusammenveranlagung."
- **„Angaben"** (`/angaben`):
  - „Dein Name", footer: it signs the Kündigungsschreiben; Kassensturz stores no address of yours (security-model §3.23)
  - „Partner/in", footer „Daran erkennt Kassensturz Überweisungen deiner Partnerin oder deines Partners aufs Gemeinschaftskonto."
- **„Sicherheit"** (`/sicherheit`), lead decisions 3, 6 and 7 (W02). Calm, in this order:
  1. **Self-check:** the summary card (state, one sentence; the „Entwicklungsversion/Testversion" line only when no
     „Betriebsart" check says it already), then the groups „Muss behoben werden" and „Zum Ansehen", then the
     disclosure „Alles andere ist in Ordnung" / „Alle Prüfungen". Each check row: `detail` (plain German), „Lösung:"
     `fix` (one sentence, no commands or file names), the `command` in the Mac command block, and one line with
     „So geht das am Mac" and „Details ⌄" (the technical `details`, hidden until tapped; the disclosure's chevron-down
     4 px after the word, turned when open, FR4-14). A tip (contract `tip`, OWN-14:
     ok, nothing broken, e.g. no update check for 60 days, no Time Machine) has the blue „i" dot instead of ✓, „Tipp:"
     instead of „Lösung:" before its `fix` and its `command` block; it stays among the ok rows (first in the list, the
     disclosure meta adds „· 1 Tipp") and never counts as „zum Ansehen". Footer „Kassensturz prüft das
     alle 10 Minuten." The Einstellungen badge counts every finding as before (contract `warnings`).
  2. **„Notfall-Sperre"** directly after the self-check: danger row „Notfall-Sperre auslösen" (action sheet first),
     the last Notfall-Sperre as a disclosure, footer „Handy verloren oder eine Anfrage in deiner Bank-App, die nicht von
     dir kommt? … Aufheben kannst du sie nur am Mac." and below it the block `kassensturz entsperren`.
  3. **„Angemeldete Geräte"**: one row per session („Abmelden"), then danger „Auf allen Geräten abmelden" in the same
     group; footer „Nach 30 Tagen meldet sich jedes Gerät von selbst ab."
  4. **„Automatisch sperren"** (menu row, a longer time needs the password) and
  5. **„Am Mac einstellen"** (row without chevron, opens a sheet) in one group: the sheet holds „Passwort ändern",
     „Nach einem Neustart" (Automatisch entsperren: value, the server's `auto_unlock_text`, the command), „Freigegebene
     Geräte" (the read-only device list) and „Selbstprüfung" – each with one plain sentence („Aus Sicherheitsgründen
     geht das nur am Mac.") and its command block.
  6. **„Mitteilungen › Geräte"**, footer „Beträge in Mitteilungen siehst du nur auf Geräten, die du unter
     Einstellungen › Mitteilungen bestätigt hast."
  7. „Datenordner" (path + „Kopieren"), ≥ 1000 px only.
  - **Test copy** (`mode` `test-instance`, lead decision 3): „Notfall-Sperre auslösen" and „Auf allen Geräten
    abmelden" are shown as plain grey text (`aria-disabled`, `--ink-3`) with the footer „In der Testversion
    ausgeschaltet. In deinem Kassensturz am Mac beendet sie sofort alle Anmeldungen." (resp. „… meldet das sofort alle
    Geräte ab.") and never call the endpoints; the „Am Mac einstellen" sheet holds one sentence: „Das stellst du in
    deinem Kassensturz am Mac ein – in der Testversion gibt es das nicht."
- **„So funktioniert Kassensturz"** (`/hilfe`):
  - Group „Die drei Regeln": three rows, each with a live sample on the left (a `.btn.small` „Tippen", a `.tag.good` „im Plan", a row with a chevron) and the rule text from §1.3.
  - Group „Begriffe": one multi-line row per term. Title = term; meta = definition, wrapping allowed. Terms: Noch frei, Bilanz, Gehaltsmonat, Alltagskonten, Rücklagen, Feste Kosten, Flexible Ausgaben, Puffer, Rücklage für Jahresverträge, Zwischen deinen Konten, Gemeinschaftskonto, üblich, vorgemerkt, nicht mitgezählt, Hinweise, Kontowecker, Stichwörter, Notgroschen, Sparer-Pauschbetrag, Kündigungsfrist, Sonderkündigungsrecht (W52).
  - `.btn.block` secondary „Einführung noch einmal ansehen" → `showWelcome({replay: true})`.

**Mitteilungen** `/mitteilungen` (`mitteilungen.js`):
1. **Group.**
   - switch row „Mitteilungen auf diesem Gerät" (`enablePush` / `disablePush`)
   - footer = state text (`PUSH_HELP`)
   - when `needs-install`: row „So geht's" → `showHomeScreenHelp()`
   - when on: plain „Probe-Mitteilung senden" (`POST /api/push/test`)
2. **Three groups of switches** (`PATCH settings {push_types: {kind: bool}}`). Each row has the title and a sample line as meta, in `--t-footnote`. While this device gets no Mitteilungen, the groups are dimmed and disabled (`aria-disabled`, no tint) with the line „Gilt, sobald Mitteilungen auf diesem Gerät an sind." (as iOS does, W38):

   | Group head | Row (kind) | Sample line |
   |---|---|---|
   | „Kontostand & Gehalt" | „Gehalt ist da" (`salary`) | „Dein Gehalt von 3.038,50 € ist eingegangen." |
   | | „Gehalt fehlt noch" (`salary_missing`) | |
   | | „Es wird knapp" (`forecast`) | |
   | | „Konto im Minus" (`overdrawn`) | |
   | | „Kontowecker" (`low_balance`) | |
   | | „Größere Ausgabe" (`unusual`) | |
   | | „Doppelt abgebucht" (`duplicate`) | |
   | | „Geld zurück" (`refund`) | |
   | „Verträge" | „Neuer Vertrag" (`contract_new`) | |
   | | „Teurer geworden" (`price`) | |
   | | „Nicht abgebucht" (`overdue`) | |
   | | „Kündigungsfrist" (`notice`) | |
   | „Rückblicke" | „Monatsrückblick" (`review`) | |
   | | „Fürs Wochenende" (`weekend`) | „Freitags: wie viel fürs Wochenende frei ist." |
   | | „Budgets" (`budget`) | |
   | | „Sparziel erreicht" (`goal`) | |

   One footer under the last switch group: „Gilt für alle Geräte, auf denen Mitteilungen an sind." (D11)
3. **Group „Immer an"** (D11): the security kinds, never switchable. Each row: title, a one-line meta in
   `--t-footnote` that says when it comes, and a trailing „Immer an" in `--ink-2` (no switch):
   „Bankfreigabe läuft ab" – „Bevor dein Lesezugang bei der Bank endet."; „Unbekannte Lastschrift" – „Jemand bucht
   zum ersten Mal per Lastschrift bei dir ab."; „Mini-Überweisung mit Text" – „Jemand schickt dir Cent-Beträge mit
   einer Nachricht."; „Viele Fehlversuche bei der Anmeldung" – „Jemand hat oft ein falsches Passwort eingegeben.";
   „Sicherheitsprüfung braucht dich" – „Die Selbstprüfung auf deinem Mac hat etwas gefunden."; „Neues Gerät für
   Mitteilungen" – „Ein weiteres Gerät bekommt ab jetzt Mitteilungen." Footer „Diese Mitteilungen schützen dich.
   Deshalb lassen sie sich nicht ausschalten."
4. **Group „Kontowecker":** row „Warnen unter" (no icon tile: no other row on the page has one, D11) value „{eurWhole}" / „Aus" → sheet (amount, preset chips 100/200/500 €, switch „Kontowecker an") → `PATCH settings {low_balance_cents}`. Footer „Gilt für alle Alltagskonten. Einzelne Konten stellst du im Konto ein."
5. Footer (left-aligned like every footnote): „Höchstens 3 Mitteilungen auf einmal. Alle Hinweise siehst du auch in der Übersicht."

---

## 6. First-run onboarding

Onboarding is one welcome sheet, plus things that stay on screen: the demo pill, the Einrichten checklist, adaptive subtitles and permanent explain lines. There is no carousel and there are no coach marks. The concrete UI belongs to the foundation package (`lib/onboarding.js`, `app.js`), except the checklist, which belongs to start.

### 6.1 Welcome sheet: `showWelcome({replay})`

**When it shows.**
- Once, right after the first successful login, or after setting the password.
- Only when `app.state.intro_seen` is false and `localStorage["ks-intro-seen"] !== "1"`.
- Replay is available from Einstellungen › „So funktioniert Kassensturz".
- When the user makes a choice, the app sets both flags: `PATCH settings {intro_seen: true}` and the localStorage key. The localStorage access is wrapped in try/catch.

**Presentation.**
- Large sheet, `dismissible: false`.
- No grabber, no close circle. The user leaves only through one of the two choices.
- At 390 × 844 with the default text size it MUST fit without scrolling. At larger text sizes it scrolls; the foot stays sticky.

**Content, top to bottom:**
1. App icon, 64 px, radius 14, centred, 24 px from the top.
2. „Willkommen bei Kassensturz" in `--t-title1`, centred.
3. **Live example card.** A `.card` in `--surface-sheet-row` containing the real `hero()` component at `size: "md"`:
   - label „Noch frei bis zum Gehalt" (no date)
   - value „1.000 €" (a round amount that appears nowhere else, W23)
   - the card is `aria-hidden="true"`; screen readers read one sentence instead: „Beispiel: So zeigt Kassensturz, was
     bis zum Gehalt frei ist."
   - status good „Reicht bis zum Gehalt"
   - a `.tag.neutral` „Beispiel" in the top-right corner
   - This is the real component, not an image, so the user recognises it later.
4. One sentence in `--t-body` `--ink-2`: „Kassensturz liest deine Konten, zieht Miete, Abos und Sparraten ab und zeigt dir, was bis zum Gehalt wirklich frei ist."
5. Three icon rows. Each has a 28 px glyph in `--ink-2` (D22: the only tint on the sheet is its button), a title in `--t-headline` and text in `--t-subhead` `--ink-2`; 12 px gap between rows:
   - `doc` „Verträge im Blick" – „Abos und feste Kosten erkennt Kassensturz von selbst – und hilft beim Kündigen."
   - `bell` „Rechtzeitig Bescheid" – „Gehalt da, Preiserhöhung, Kündigungsfrist: direkt aufs Handy."
   - `lock` „Nur lesen, nur für dich" – „Kassensturz kann kein Geld bewegen. Deine Daten bleiben auf deinem Mac." („in dieser Testversion" on a test copy)
6. **Foot:**
   - primary „Konto verbinden"
   - plain „Erst mit Beispieldaten ansehen" when there is no data, or „Weiter mit Beispieldaten" when demo data is already loaded
   - **OWN-01 (lead decision 2):** where GET /api/onboarding says `demo_allowed: false` (the owner's Mac) the second
     button is a plain „Später" (marks the sheet seen, stays on the page) and no screen offers sample data (also not
     the Übersicht's empty state). Without the field (an older server) only a test copy offers them.

**Choices.**
- **„Konto verbinden"** → *(if `isIOSSafariNotInstalled()`: the home-screen step, §6.2)* → set the flags → `#/konten/verbinden`.
- **„Erst mit Beispieldaten ansehen"** → `POST /api/demo/load` when there is no data → *(the iOS step, if needed)* → set the flags → `#/start`.
- **Replay** shows the same sheet. Both buttons then only close it; nothing is loaded or navigated.

### 6.2 Home-screen step: `showHomeScreenHelp()`

**Condition.** iOS Safari, not installed: `/iphone|ipad/i` user agent, `navigator.standalone === false`, and not `(display-mode: standalone)`.

**Shown:**
- inside the welcome sheet (the content is replaced, `--dur-base` crossfade),
- or as its own medium sheet from the checklist and from the Mitteilungen page.

**Content.**
1. The `share` glyph, 28 px in `--tint`, inside a 64 px `--tint-soft` circle.
2. `--t-title1` „Auf den Home-Bildschirm".
3. `--t-body` `--ink-2`: „Dann startet Kassensturz wie eine App und kann dir Mitteilungen schicken."
4. A group of 4 numbered rows, for both Safari layouts (the compact one with the ••• button and the one with the share
   button in the bar, W23). The lead is a 28 px circle with the number in `--t-headline`:
   - „Tippe unten auf [••• glyph 17] (oder direkt auf [share glyph 17] Teilen)."
   - „Tippe auf ‚Teilen'."
   - „Wähle ‚Zum Home-Bildschirm'."
   - „Lass den Schalter ‚Als Web-App' an und tippe ‚Hinzufügen'." (never the phrase „…-App öffnen": the prompt scan
     in tests/test_security_model.py reserves it for the consent sheet)
5. Footnote: „Danach öffnest du Kassensturz über das neue Symbol und meldest dich dort einmal an."
6. Foot:
   - primary „Mache ich jetzt": closes; the flags are set; no navigation
   - plain „Später": continues with the action chosen before

The order „install first, then connect" is deliberate. On iOS the installed web app has its own storage, so the user logs in once more there anyway.

### 6.3 Demo mode

- **Demo pill** on every root tab (§4.23). The old big banner is removed.
- **Trust line:** none on the Übersicht – the demo pill at the top already says „Beispieldaten" (say it once, W48).
- **„Einrichten"** shows with step 1 open.
- **Removing demo data:**
  - Einstellungen › „Beispieldaten entfernen", or
  - automatically offered after the first real connection (§5.12.2, step 4). After removal: toast „Beispieldaten entfernt – ab jetzt siehst du deine echten Zahlen."

### 6.4 Test instance (`test_instance` true; demo is preloaded)

- **Login:** the „Testversion" notice (§5.1).
- **Welcome:**
  - primary „Beispieldaten ansehen" (just closes)
  - the plain button is replaced by the footnote „Testversion: Bankverbindungen sind hier aus. Nach 15 Minuten ohne Nutzung wird alles zurückgesetzt."
  - The data resets on the server, so the welcome shows again after a reset. That is fine.
- **Demo pill:** reads „Testversion mit Beispieldaten" and is a non-interactive `<span>`.
- **„Einrichten":** hidden.
- **Connect assistant:** disabled rows plus the notice (§5.12.2).
- **The rest is identical**, so the owner can judge the real design here.

### 6.5 Empty data (no demo, no accounts)

The Übersicht shows the no-accounts state (§5.2), and every other root tab shows its empty state with exactly one action. Nothing is blank, and no number reads „0 €" without an explanation.

### 6.6 Adaptive subtitles (§4.4)

| Key / screen | `explain` (first 3 visits) | `context` (afterwards) |
|---|---|---|
| `start` Übersicht | – (the hero label already says what the number is: the context line shows from the first visit, W47) | „Gehaltsmonat 27. Nov. – 23. Dez. · Tag 5 von 27" |
| `buchungen` | „Alle Umsätze deiner Konten. Tippe eine Buchung an, um sie einzuordnen." | „734 Buchungen" |
| `ausgaben` | „Wofür dein Geld in diesem Gehaltsmonat draufgeht."; a past period: „Wofür dein Geld im Oktober draufging." | „Stand heute, 9:12" |
| `vertraege` | „Alles, was regelmäßig abgebucht wird – automatisch erkannt." | „14 Verträge und Abos" |
| `konten` | „Alle Konten, Depot und Sparziele – und was du insgesamt besitzt." | „6 Konten · 2 Bankverbindungen" |
| `budgets` | „Grenzen pro Kategorie für diesen Gehaltsmonat." | `periodLabel` |
| `prognose` | „So entwickeln sich deine Alltagskonten, wenn du so weitermachst wie bisher." | „Alltagskonten · 3 Konten" |
| `hinweise` | „Was Kassensturz in deinen Buchungen bemerkt hat." | „7 Hinweise" |

### 6.7 Permanent explain lines (never hidden)

| Screen | Explain line under the hero |
|---|---|
| Übersicht | „Miete, Abos und Sparraten bis dahin sind schon abgezogen." |
| Prognose | „Am {date} – danach kommt dein Gehalt." |
| Ausgaben | „Üblich = Schnitt der letzten 6 Gehaltsmonate bis zum gleichen Tag." |
| Kategorie | „Üblich: {eur} pro Gehaltsmonat." |
| Rückblick | „Rein minus raus. Davon hast du {eur} auf Rücklagen gelegt." |
| Budgets | „Ist ‚Geld' kürzer als ‚Zeit', gibst du langsamer aus, als die Zeit vergeht." |
| Verträge | „{eur} im Jahr. Kassensturz erkennt sie automatisch aus deinen Buchungen." |
| Konten | „Alles, was du hast: Konten, Tagesgeld und Depot, minus offene Kreditkarte." |
| Sparziel | „Noch {eur} – etwa {eur} pro Monat bis {Monat Jahr}." |

### 6.8 Automated screenshots

Screenshot scripts MUST skip the welcome sheet with `context.addInitScript(() => localStorage.setItem("ks-intro-seen", "1"))`. One extra script MUST screenshot the welcome sheet itself (light and dark, 390 px).

---

## 7. New features and the backend they need

Only features worth their cost are included; the inventory's „skip" list stays skipped (§2.8). Each feature lists its UI placement, the backend work, and acceptance criteria (AC).

**The backend package owns everything in §7.** The page packages consume it.

**Conventions.**
- Amounts in requests are text parsed with `parse_amount` (as today) or explicit `*_cents` integers.
- Amounts in responses are integer cents.
- Dates are ISO.
- Errors are German `ValueError` messages, as today.

### 7.1 Database migration 4 (append to `MIGRATIONS` in `db.py`)

```sql
ALTER TABLE contracts ADD COLUMN notice_kind TEXT;            -- 'monthly' | 'term_end' | 'custom' | NULL
ALTER TABLE contracts ADD COLUMN provider_email TEXT;
ALTER TABLE contracts ADD COLUMN provider_address TEXT;
ALTER TABLE contracts ADD COLUMN user_salary INTEGER;          -- NULL = detected, 1 = user says salary, 0 = user says not
ALTER TABLE accounts  ADD COLUMN low_balance_cents INTEGER;    -- NULL = use the global setting, 0 = off for this account
ALTER TABLE goals     ADD COLUMN icon TEXT NOT NULL DEFAULT 'target';
ALTER TABLE goals     ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
ALTER TABLE goals     ADD COLUMN sort INTEGER NOT NULL DEFAULT 0;
```

New settings, added to `SETTINGS` in `app.py` with validation in `PATCH /api/settings`:

| Key | Default | Validation |
|---|---|---|
| `reserve_in_free` | `false` | bool |
| `low_balance_cents` | `null` | null or int ≥ 0 |
| `push_types` | `{}` | dict `{kind: bool}`; unknown kinds are rejected |
| `saver_allowance_cents` | `100000` | int ≥ 0 |
| `owner_address` | `""` | text ≤ 300 |
| `intro_seen` | `false` | bool |
| `setup_dismissed` | `false` | bool |
| `salary_confirmed` | `false` | bool |

**AC.**
- An existing database at version 3 migrates without data loss. A test opens a v3 database and checks the columns and the old rows.
- `GET /api/settings` returns all new keys with their defaults.

### 7.2 Same period everywhere („Gehaltsmonat") — first backend batch

**UI.** Ausgaben, Kategorie, Budgets, Rückblick and the Übersicht all use the same period. The Ausgaben stepper reads „‹ 27. Nov. – 23. Dez. ›".

**Engine** (`engine/forecast.py`, `engine/analysis.py`).
- `Period` gains:
  - `label_month`: `YYYY-MM` of the period's middle day
  - `salary_date`: salary mode only = `end + 1 day`
- `period_at(db, offset, today) -> Period | None`. `offset` = 0 is `current_period()`, −1 the period before, and so on.
  - Salary mode: the boundaries are the booking dates of the salary contract's incoming transactions, sorted. Period k = [d_k, d_{k+1} − 1 day]. Beyond the oldest salary booking it returns `None`.
  - Calendar mode and Stichtag mode: shift by whole months.
- `period_for_month(db, "YYYY-MM")` returns the period whose `label_month` matches (search offsets 0 … −36).
- `period_report(db, period, account_ids, today)` returns everything `month_report` returns today, plus:
  - `start, end, label_month, label` (German month name), `mode`, `running`, `days_total`, `days_elapsed`
  - `typical_spent`, `typical_income`: the average over the ≤ 6 previous complete periods inside the imported history, each cut to the same number of days as `days_elapsed`; `null` when fewer than 2 exist
  - `history_periods`
  - `groups[]` with `typical` (same-day-count average) and `average` (full-period average)
  - `groups[].budget`: `{available, spent, left, state}` or `null`, current period only
  - `merchants[]`: top 10 over all groups, `{name, key, total, count, group_key, icon}`
  - `first_offset`: the oldest offset that has data

**API.**
- `GET /api/analysis/period?offset=0&month=&accounts=` → `period_report`. `month` wins over `offset`. 404 „Kein Zeitraum mit Daten." when there is none.
- `GET /api/analysis/trend?by=period&months=6&end_offset=0&accounts=` → oldest first: `[{start, end, label_month, label_short, income, expenses, saved, net, fixed, running}]`. `label_short` is like „Nov." or „Juni". Without `by=period` the behaviour is unchanged.
- `GET /api/analysis/category/{id}?by=period&months=6&offset=0&accounts=` → `{category, series: [{start, end, label_short, total, running}], current_total, average, typical, subcategories: [{id, name, total}], merchants: [{name, key, total, count}] (5), bookings (5, as today)}`.
- `GET /api/budgets?offset=-1` → `budget_status` for that period, with `today = min(today, period.end)`.
- `/api/analysis/month` stays unchanged for compatibility.

**AC.**
- With the demo fixture (`demo_db`, `TODAY`), all of these return the same `start`/`end`:
  - `GET /api/overview` → `forecast.period`
  - `/api/analysis/period?offset=0`
  - `/api/budgets` → `period`
- `period_report(offset=0, all accounts).expenses == overview.summary.expenses`.
- `trend?by=period&months=6` returns 6 rows whose boundaries touch without gaps.
- `month=` round-trips: `period_for_month(p.label_month) == p`.

### 7.3 Übersicht data, auth state, setup and salary confirmation

**`GET /api/auth/state`** adds `demo`, `has_data` and `intro_seen`.

**`GET /api/overview`** keeps every current field and adds:

| Field | Content |
|---|---|
| `upcoming_week` | ≤ 5 items `{date, name, amount, contract_id, category_id, category, group_key, icon, is_salary}` from today to today + 6, sorted by date |
| `upcoming_week_count`, `upcoming_week_sum` | totals for the same window |
| `hints` | ≤ 2 insights (same shape as `/api/insights`, including `url` and `kind`) |
| `hints_count` | |
| `budgets_at_risk` | ≤ 2 `budget_status` items with state `over` (first) or `warn` |
| `budgets_count`, `budgets_ok_count`, `budgets_left` | |
| `liquid` | `{total, accounts: [{id, name, type, balance, shared, connection_status, connection_last_sync_at}]}` |
| `goal_top` | goal object (§7.7) or `null`: not archived and not done; the earliest deadline, else the highest progress |
| `setup` | `{has_real_account, salary_confirmed, salary_candidate: {contract_id, name, amount, day} \| null, dismissed}` |
| `last_sync_at` | the maximum over non-demo connections, or `null` |
| `connections_count` | |

`forecast` adds:
- `period.salary_date`
- `reserve` (cents, 0 when off)
- `curve[i].events: [{name, amount}]` on days that have events

**Salary confirmation.**
- `PATCH /api/contracts/{id}` accepts `is_salary: true|false` and writes `user_salary`.
- `true` also sets `user_salary = 0` on every other incoming contract with a detected salary, and sets the settings `salary_confirmed` and `salary_contract_id`.
- `recurring.effective()` returns `is_salary = COALESCE(user_salary, is_salary)`. `current_period()` and every salary query use the effective value.
- `salary_candidate` = the effective salary contract with the highest amount, or `null`.

**AC.**
- The caps hold server-side. A test seeds 10 upcoming events, 5 insights and 4 at-risk budgets and asserts 5, 2 and 2.
- Confirming a different contract as salary changes `forecast.period` in the next `GET /api/overview`.

### 7.4 Phone-first connect assistant (improve multibanking)

**UI.** §5.12, reached from Konten (+), Einrichten step 1, the demo pill, the welcome sheet and Einstellungen › Bankverbindungen.

**Backend.**
- New `kassensturz/connectors/banks.py` with a static, curated list. `GET /api/banks?q=` returns:
  - `{items: [{key, name, monogram, products, popular, methods: [{type, label, available: null | reason, recommended}], recommended, needs_setup}], test_instance}`
  - **DKB** methods, in order: `dkb_web` (recommended when available), `fints`, `enablebanking` (`bank: "DKB"`). `recommended` = the first available method; when none is available it is `dkb_web` with its reason.
  - **Trade Republic**: `traderepublic`.
  - **Sparkasse, ING, comdirect, N26, Volksbank, Commerzbank, Postbank, Deutsche Bank, Consorsbank**: `enablebanking` with `bank` = the name.
    - `needs_setup` is true unless an Enable Banking connection with an `app_id` already exists.
  - `q` filters case-insensitively by name.
  - On the test instance every method has the existing „In der Testversion aus …" reason.
- **`POST /api/connections`:**
  - accepts `copy_credentials_from: <connection_id>`, which copies `app_id` and `private_key` server-side from that Enable Banking connection
  - when no `redirect_url` is given, sets it to `{request.base_url}api/eb/callback`, so the phone's https origin is used
- **`GET /api/connections`**: every item adds:
  - `status_kind` (`ok` | `auth_needed` | `error` | `running` | `new`)
  - `error_text` (friendly German)
  - `accounts` with `shared, holders, include_liquid, include_networth`
- **`Job.as_dict()`** adds:
  - `error_kind` (`credentials` | `approval_timeout` | `bank_down` | `network` | `unavailable` | `unknown`), classified in `sync._run` from the exception type and message (HTTP 401/403 → credentials, timeouts while waiting → approval_timeout, HTTP 5xx → bank_down, `requests.ConnectionError` → network)
  - `attempts_left` (int or `null`; only when a connector reports it)
- The **`eb_callback`** success page links to `/#/konten/verbindungen`.
- **`PATCH /api/accounts/{id}`** accepts `low_balance_cents` (§7.6).

**AC.**
- `GET /api/banks` returns DKB with `recommended` set and a reason on every unavailable method.
- An Enable Banking connection created through the API from origin `https://example.ts.net` stores `redirect_url = https://example.ts.net/api/eb/callback`.
- A job that fails with HTTP 401 reports `error_kind = "credentials"`.
- Frontend: on an iPhone the full flow DKB → app approval → „Fertig – 3 Konten gefunden" works without leaving the sheet except for the bank app; returning from the bank app continues within 1 s.

### 7.5 Hinweise: deep links, kinds and push per type (improve alarms)

**UI.** Hinweise rows link to their target. Einstellungen › Mitteilungen has the 3 groups with 16 switches (§5.13).

**Backend** (`engine/insights.py`, `push.py`).
- `insight_kind(row)` maps the stored `type`, plus details, to the push kinds:

  | Stored type | Kind |
  |---|---|
  | `salary` | `salary` |
  | `overdue`, salary contract | `salary_missing` |
  | `forecast` | `forecast` |
  | `overdrawn` | `overdrawn` |
  | `low_balance` | `low_balance` |
  | `unusual` | `unusual` |
  | `duplicate` | `duplicate` |
  | `refund` | `refund` |
  | `contract` | `contract_new` |
  | `price` (contract or e-mail) | `price` |
  | `overdue`, other | `overdue` |
  | `notice` | `notice` |
  | `review` | `review` |
  | `budget` | `budget` |
  | `goal` | `goal` |
  | (weekend note) | `weekend` |

- `insight_url(row)`, the first match wins:

  | Insight data | URL |
  |---|---|
  | `contract_id` | `#/vertraege/{id}` (price: `?focus=preis`) |
  | `transaction_ids` | `#/buchungen?tx={first}` |
  | type `budget` | `#/ausgaben/budgets` |
  | `month` | `#/ausgaben/rueckblick/{month}` |
  | `account_id` | `#/konten/{id}` |
  | `goal_id` | `#/konten/ziel/{id}` |
  | type `forecast` | `#/start/prognose` |
  | otherwise | `#/start/hinweise` |

- `list_insights()` adds `kind` and `url`.
- `POST /api/insights/{id}/restore` sets `dismissed = 0`.
- `push.notify_insights()` sends a hint when `push_types.get(kind, DEFAULT_ON[kind])` is true and the other rules allow it (the existing 3-per-run cap and weekly re-push throttle).
  - `DEFAULT_ON`: all kinds are on, except `unusual`, `contract_new` and `overdue`, which are off by default.
  - Within `budget`, only „überschritten" (severity `warn`) pushes.
  - `url` = `/` + `insight_url`.
  - `weekend_note()` respects `push_types.weekend`.
- **Review per period:** in the first 7 days of the current period, create `review:{label_month of previous period}` with `month` = that label month, title „Dein {Monatsname} im Rückblick".

**AC.**
- Every insight from `/api/insights` has a `url` that matches a §2.3 route.
- With `push_types = {"price": false}`, a new price insight is not pushed, but it is listed.
- The service worker's `notificationclick` opens the exact URL (unchanged code path).

### 7.6 Kontowecker (add)

**UI.** Einstellungen › Mitteilungen › Kontowecker (global); Konto › Kontowecker (per account); delivered as a Hinweis and a push.

**Backend.**
- `insights.generate()`, for each visible account with `include_liquid = 1` and type `giro` or `cash`:
  - `threshold = account.low_balance_cents if not NULL else settings.low_balance_cents`; skip when it is `None` or 0.
  - When `balance < threshold`, record the first day below in setting `low_balance_since[account_id]` (keep it once set). Emit key `low_balance:{id}:{since}`, type `low_balance`, severity `warn`:
    - title „{name} unter {eurWhole(threshold)}"
    - body „Kontostand {eur(balance)}."
    - data `account_id`
  - When `balance ≥ threshold`, delete the entry. `low_balance` is added to `VOLATILE`, so the insight disappears.

**AC.**
- Crossing below the threshold creates exactly one insight and at most one push.
- Staying below on later syncs creates no new one.
- Going above and below again creates a new one.

### 7.7 Sparziele (add)

**UI.** Konten › Sparziele, `#/konten/ziel/:id`, the goal sheet, and at most one row on the Übersicht (§5.11.2).

**Backend.** New `engine/goals.py` + API.
- `GET /api/goals?archived=0` → `[goal]`, where goal = `{id, name, icon, target, saved, account_id, account_name, deadline, created_at, progress, months_left, per_month_needed, expected_now, status, archived}`.
- `POST /api/goals {name, target, icon, deadline: "YYYY-MM" | null, account_id | null, saved}`
- `PATCH /api/goals/{id}` (the same fields + `archived`, `sort`)
- `DELETE /api/goals/{id}`

**Computations.**

| Field | Rule |
|---|---|
| `saved` | the linked account's `balance_cents` when `account_id` is set, else `saved_cents` |
| `deadline` | stored as the last day of the month |
| `progress` | `min(1, saved/target)` |
| `months_left` | ≥ 1; whole months from today to the deadline, inclusive |
| `per_month_needed` | `ceil(max(0, target − saved) / months_left)`, only with a deadline |
| `expected_now` | `target × elapsed/total` days from `created_at` to the deadline |
| `status` | `done` when `saved ≥ target`; `open` without a deadline; `on_track` when `saved ≥ 0.95 × expected_now`; else `behind` |

- Insight on reaching a goal: key `goal:{id}:done`, type `goal`, severity `good`, title „Sparziel erreicht: {name}", body „{eurWhole(target)} sind zusammen – geschafft."
- `demo.py` adds a goal „Urlaub Kreta": target 2.000 €, saved 1.240 € manual, deadline June next year, icon `plane`.

**AC.**
- Create, edit, archive and delete round-trip through the API.
- The status math is covered by unit tests at fixed dates.
- `overview.goal_top` picks the earliest deadline.

### 7.8 Rückblick screen (improve)

**UI.** §5.8, reached from the Hinweis, the push, and Ausgaben.

**Backend.** `GET /api/review?month=YYYY-MM` returns:

| Field | Content |
|---|---|
| `period` | `{start, end, label_month, label}` |
| `income`, `expenses`, `saved`, `net` | totals for the period |
| `typical` | `{income, expenses, net}`: average of the ≤ 6 previous complete periods |
| `net_rank` | `{better_than, of}` |
| `groups_top` | 3 × `{id, key, name, icon, total, typical}` |
| `contracts_new` | `[{id, name, amount, interval_label}]`: `first_date` inside the period |
| `price_increases` | `[{id, name, old, new, date, per_month_diff}]`: change date inside the period |
| `budgets` | `[{category_id, name, group_key, icon, available, spent, state}]`: the outcome for that period |

404 when the period has no bookings.

**AC.** For demo data, `review?month=<previous label month>` returns non-empty `groups_top`, and its `expenses` equal `analysis/period?month=<same>`.

### 7.9 Budgets (improve, frontend only)

**UI.**
- Übersicht shows at-risk budgets only.
- Ausgaben shows the Budgets block and the inline budget note per category.
- `#/ausgaben/budgets` has the Geld/Zeit hero and one-tap suggestions (§5.9).

**Backend.** Nothing beyond §7.2 (`offset`) and §7.3 (`budgets_at_risk`). `PUT` and `DELETE` exist.

**AC.** A suggestion becomes a budget in one tap, with undo, and the row moves without a page reload.

### 7.10 Rücklage für Jahresverträge (add)

**UI.**
- Verträge row → Rücklage sheet with the list and the switch.
- Einstellungen › Berechnung switch.
- „So rechnet Kassensturz" row (§5.3, §5.10.3).

**Backend.**
- `GET /api/contracts` adds `reserve: {monthly, items: [{id, name, interval_label, amount, yearly, monthly_share, next_date, group_key, icon}]}`.
  - Included: contracts that are active (`user_state` not `ignored`/`cancelled`, `status` ≠ `ended`), outgoing, not of category kind `neutral`, with an interval of 2 months or more (`bimonthly`, `quarterly`, `fourmonthly`, `halfyearly`, `yearly`).
  - `monthly_share = round(yearly / 12)`; `monthly = Σ monthly_share`.
- `build_forecast()`: when `reserve_in_free` is on, it subtracts `reserve.monthly` once per period: `free −= reserve`, and returns `reserve`. Forecast insights use the same value.

**AC.**
- Toggling the setting lowers `forecast.free` by exactly `reserve.monthly`.
- The „So rechnet Kassensturz" table still sums to `free`.

### 7.11 Kündigungsfrist presets (improve)

**UI.** Vertrag › Kündigung chips and the computed line (§5.10.1).

**Backend.**
- `PATCH /api/contracts/{id}` accepts `notice_kind`, and maps the presets as follows:

  | Chip | `notice_kind` | `cancel_notice_days` | `term_end` |
  |---|---|---|---|
  | Monatlich kündbar | `monthly` | 30 | `NULL` |
  | 1 Monat zum Laufzeitende | `term_end` | 30 | from the client |
  | 3 Monate zum Laufzeitende | `term_end` | 90 | from the client |
  | Eigene … | `custom` | from the client | optional |

- The contract payload adds `notice_kind` and `cancel_by`:
  - For `term_end` and `custom` with a `term_end`: the effective term end rolls forward in 12-month steps while it lies in the past, and `cancel_by = effective_term_end − cancel_notice_days`.
  - `monthly`: `cancel_by = null` and `cancel_text = "jederzeit, mit 1 Monat Frist"`.
- The `notice` insight uses the same computation.
- `recurring.py`: a newly detected contract in sub-category `abos` (Streaming & Abos) with `notice_kind IS NULL` gets `monthly`/30.

**AC.** Setting „3 Monate zum Laufzeitende" with `term_end = 2027-03-31` yields `cancel_by = 2026-12-31`. 30 days before that a `notice` insight exists.

### 7.12 Kündigen per E-Mail / Teilen, Sonderkündigungsrecht (improve)

**UI.** The Kündigen sheet (§5.10.2) and the price card (§5.10.1).

**Backend.**
- `PATCH` accepts `provider_email` (validated as an e-mail) and `provider_address`.
- `GET /api/contracts/{id}/letter?reason=price` returns `{subject, text, to, mailto}`:
  - `to` = `provider_email` or `null`
  - `mailto` = `mailto:{to}?subject=…&body=…` (RFC 6068 encoded) when `to` is set and the body has ≤ 1.800 characters, else `null`
- The letter uses `owner_address` instead of „[Straße Hausnummer] / [PLZ Ort]", and `provider_address` instead of „[Anschrift des Anbieters]", whenever they are set.
- With `reason=price` it adds the sentence: „Wegen der Preiserhöhung mache ich von meinem Sonderkündigungsrecht Gebrauch und kündige zum frühestmöglichen Zeitpunkt, spätestens zum Inkrafttreten der neuen Preise."
- The contract payload adds `price_increase`: `{old, new, date, per_year}` for the latest increase within 365 days, else `null`.

**AC.**
- `mailto` decodes back to the exact subject and text.
- A body longer than 1.800 characters yields `mailto: null`.
- No address placeholder remains once both addresses are set.

### 7.13 Stichwörter als Sammlung (improve)

**UI.** Tag chips in the booking sheet, the Buchungen tag card, and the Stichwort filter (§5.5).

**Backend.**
- `GET /api/transactions?tag=Urlaub%20Kreta`: exact, case-insensitive match against any comma-separated element of `tags` (trimmed).
- `GET /api/tags` → `[{tag, count, sum}]`, sorted by count descending.

**AC.** A booking tagged „Urlaub Kreta, Hochzeit" is found by `tag=hochzeit`. It is not found by `tag=Urlaub`.

### 7.14 Kapitalerträge vs. Sparer-Pauschbetrag (improve)

**UI.** Konten › Rücklagen meter (§5.11); the amount is set in Einstellungen › Berechnung.

**Backend.** `GET /api/wealth` adds:
- `capital_income_ytd`: the sum of `amount_cents` in sub-category `kapitalertrag`, current calendar year, `excluded = 0`, not transfers. Negative tax corrections in the same category reduce it.
- `saver_allowance`: from the setting.
- Per account: `connection_status`, `connection_last_sync_at`, `connection_name`.

**AC.** The demo year-to-date sum equals the sum of the demo „Zinsen & Dividenden" bookings this year.

### 7.15 CSV export by year (improve)

**UI.** Einstellungen › Import & Export: year chips + button.

**Backend.** `GET /api/export/transactions.csv?year=2026` filters by booking year. The filename becomes `kassensturz-2026.csv`. Without `year` the behaviour is unchanged.

**AC.** Only rows of that year. Formula-safe cells unchanged (existing test still green).

### 7.16 Onboarding state (improve)

**Backend.**
- `intro_seen`, `setup_dismissed` and `salary_confirmed` settings (§7.1).
- `auth/state` and `overview.setup` fields (§7.3).
- `demo.py` MUST make every Übersicht and Verträge block demonstrable. Add the following when missing:
  - a non-monthly outgoing contract set (e.g. Kfz-Versicherung jährlich 412 € im März, Rundfunkbeitrag vierteljährlich 55,08 €)
  - one contract with a price increase within the last 60 days
  - one contract with `notice_kind = term_end` whose `cancel_by` lies within 30 days of the demo date
  - the goal from §7.7

**AC.** With fresh demo data, the Übersicht shows every section listed in §1.2 and the Verträge page shows „Jetzt wichtig" and the Rücklage row.

### 7.17 Backend test file

`tests/test_redesign.py` (new) covers every AC in §7.1–§7.16 with the existing fixtures (`db`, `demo_db`, `client`; `TODAY = 2026-11-30`). The full suite (`uv run pytest`) MUST stay green. Existing tests may be adjusted only where a contract deliberately changed. Each such change is listed in the package report.

---

## 8. Work packages, build order and quality gates

### 8.1 Ownership

Every repo file has exactly one owner. A package edits only the files it owns. If a shared helper is missing or buggy, work around it inside your own files and name the needed change in your report (the ui-guide rule).

| Key | Package | Owns (repo-relative) | Depends on |
|---|---|---|---|
| `foundation` | Tokens, components, shell, router, onboarding, booking sheet | `kassensturz/web/styles.css`, `kassensturz/web/app.js`, `kassensturz/web/index.html`, `kassensturz/web/lib/dom.js`, `kassensturz/web/lib/charts.js`, `kassensturz/web/lib/format.js`, `kassensturz/web/lib/shared.js`, `kassensturz/web/lib/api.js`, `kassensturz/web/lib/jobs.js`, `kassensturz/web/lib/push.js`, `kassensturz/web/lib/onboarding.js` (new), `kassensturz/web/lib/LICENSE-lucide.txt` (new), `kassensturz/web/icon.svg`, `kassensturz/web/icon-180.png`, `kassensturz/web/icon-192.png`, `kassensturz/web/icon-512.png`, `kassensturz/web/manifest.webmanifest`, `kassensturz/web/sw.js`, `docs/ui-guide.md` | – |
| `backend` | All API, engine and DB work in §7 | `kassensturz/api/app.py`, `kassensturz/db.py`, `kassensturz/push.py`, `kassensturz/sync.py`, `kassensturz/jobs.py`, `kassensturz/demo.py`, `kassensturz/config.py`, `kassensturz/engine/*.py` (incl. new `goals.py`), `kassensturz/connectors/*.py` (incl. new `banks.py`), `tests/test_redesign.py` (new), `tests/test_api.py`, `tests/test_engine.py`, `tests/test_push.py`, `tests/test_connectors.py`, `tests/test_hosted.py`, `tests/conftest.py` | – |
| `start` | Übersicht, Prognose, Hinweise | `kassensturz/web/pages/start.js`, `kassensturz/web/pages/start.css`, `kassensturz/web/pages/prognose.js` (new), `kassensturz/web/pages/hinweise.js` (new) | foundation, backend |
| `buchungen` | Buchungen list, filter sheet, new booking | `kassensturz/web/pages/buchungen.js`, `kassensturz/web/pages/buchungen.css` | foundation, backend |
| `ausgaben` | Ausgaben, Kategorie, Rückblick | `kassensturz/web/pages/analyse.js`, `kassensturz/web/pages/analyse.css`, `kassensturz/web/pages/rueckblick.js` (new) | foundation, backend |
| `budgets` | Budgets page and sheets | `kassensturz/web/pages/budgets.js`, `kassensturz/web/pages/budgets.css` | foundation |
| `vertraege` | Verträge, Vertrag, Kündigen, Rücklage | `kassensturz/web/pages/vertraege.js`, `kassensturz/web/pages/vertraege.css` | foundation, backend |
| `konten` | Konten, Konto, Sparziele | `kassensturz/web/pages/vermoegen.js`, `kassensturz/web/pages/vermoegen.css`, `kassensturz/web/pages/konto.js` (new), `kassensturz/web/pages/ziele.js` (new) | foundation, backend |
| `einstellungen` | Einstellungen and sub-pages, Mitteilungen | `kassensturz/web/pages/mehr.js`, `kassensturz/web/pages/mehr.css`, `kassensturz/web/pages/mitteilungen.js` (new) | foundation, backend |
| `verbindungen` | Bankverbindungen, connect assistant, Apple Pay | `kassensturz/web/pages/verbindungen.js`, `kassensturz/web/pages/verbindungen.css` | foundation, backend |

`docs/design-spec.md` (this file) is read-only for all packages.

### 8.2 Build order

The order follows Instrument's migration order: tokens → shared components → shell and redirects → Übersicht → other tabs → new features.

1. **Phase A, in parallel: `foundation` and `backend`.**
   - `foundation` ships the tokens with the legacy aliases first. It then re-screenshots every old route, so nothing breaks mid-way.
   - After that it ships the components, then the shell and router with the redirects.
   - Untouched pages MUST keep working through the aliases and the class mapping (§3.5, §4.30).
2. **Phase B, in parallel: every page package**, once its dependencies are done. Start with `start`, because the Übersicht defines the look.
3. **Phase C, integration** (main session):
   - remove the legacy aliases (§3.5)
   - run the full screenshot set (all routes × light/dark × mobile/desktop)
   - run the five-second test (§1.2)
   - fix the findings
   - publish to the test instance

### 8.3 Quality gates (every package, before it reports done)

1. **Screenshots.**
   - Use `serve-demo.sh` on your own port.
   - Use a Playwright script that sets `ks-intro-seen` (§6.8).
   - Cover every route you own: mobile 390 px light **and** dark, and desktop 1360 px light.
   - Look at every image. Zero console errors. No „NaN", „undefined" or „null" text.
2. **Layout.**
   - `document.documentElement.scrollWidth <= 390` on every owned route.
   - Nothing overlaps the tab bar at the end of the page (`--content-bottom`).
3. **Targets.** Every interactive element you render has a ≥ 44 × 44 hit area: its own box, or the `::after` extension of the shared class.
4. **Text size.**
   - One screenshot with `html { font-size: 130% }` injected: nothing clipped, nothing overflowing.
   - One with `prefers-reduced-motion: reduce` emulated, and one with `forced-colors: active` as a smoke test.
5. **Contrast.** Only tokens; no hard-coded colours in page CSS (`grep -E "#[0-9a-fA-F]{3,8}" pages/<yours>.css` finds nothing). No legacy alias in your files.
6. **Copy.** Strings exactly as in this spec; „du" everywhere; no English UI words.
7. **Charts.** Every chart has a working „Als Tabelle", an `aria-label` answer sentence, and a hover/focus tooltip (§4.13).
8. **Backend only:** `uv run pytest` green; new endpoints documented in `docs/ui-guide.md` (the foundation package owns that file, so the backend reports the endpoint list to the integration step instead).

---

## 9. Risks, mitigations and the decision log

### 9.1 Risks

1. **DKB from the phone.**
   - The recommended DKB method (`dkb_web`, which includes the credit card) is interactive on every sync and opens a Chrome window **on the machine that runs Kassensturz**.
   - It works only if that machine has a desktop session and Chrome. It never auto-syncs.
   - Mitigations:
     - the assistant says so in plain words;
     - FinTS (needs a free product ID from fints.org, which takes weeks) and PSD2 via Enable Banking (auto-sync, needs a free Enable Banking account best set up at a computer) sit behind „Andere Methode";
     - `GET /api/banks` reports availability.
   - Test this first on the owner's real server.
2. **Reaching the server from the phone.**
   - The phone needs the owner's Kassensturz over https, for example through Tailscale or a Cloudflare tunnel.
   - The Render test instance has bank connections switched off on purpose.
   - Decide this before the connect flow is tested for real.
3. **iOS web-app storage.** The installed web app does not share cookies or storage with Safari. That is why the home-screen step comes before connecting, and why the user logs in once more after installing (§6.2).
4. **Web Push on iOS** works only for the installed web app (iOS 16.4+). Einrichten step 3 and Mitteilungen detect this and explain it.
5. **Status bar in standalone.** With `default` style the status bar strip may not match `#F2F2F7` exactly. Check on a real iPhone. „black-translucent" is not an option, because its text is always white.
6. **Dynamic Type.**
   - Shared tokens are in rem.
   - Page CSS MUST use the tokens. Hard px text sizes would stay fixed while shared text scales.
   - The hero, large titles and tab labels are capped with `min()`.
   - Test at 130 % and at iOS AX sizes.
7. **Glass performance.** At most 4 blurred surfaces; never on rows. Solid fallbacks for reduced transparency, increased contrast and missing `backdrop-filter`.
8. **Browser features.**
   - `color-mix()` needs Safari 16.2+ (fallback rule in §4.8).
   - `linear()` easing needs 17.2+.
   - View Transitions need 18+.
   - The layout depends on none of them.
9. **Router complexity.** Per-tab stacks, the modal presentation and transitions all live in vanilla `app.js`. Keep each concern in a small, separate function. Pull to refresh, drag between detents and the desktop inspector are [P2].
10. **Gehaltsmonat history.**
    - Period boundaries come from salary bookings. A missed or late salary makes one period longer.
    - With no salary contract, everything falls back to calendar months, consistently on every screen.
11. **Legal wording.**
    - The Sonderkündigungsrecht is always hedged („meist", „in der Regel"). It is never a promise.
    - The Sparer-Pauschbetrag is a setting (1.000 € or 2.000 €).
12. **`mailto:` length and `navigator.share`.** Bodies over 1.800 characters fall back to copying the text. „Teilen …" is hidden where unsupported.
13. **Settings behind the gear.** Some users may not find the gear. Mitigations: the same place on every root tab, deep links from Einrichten, attention rows. The five-second test checks the „Wo kündigst du ein Abo?" path, and the integration step watches whether testers find Einstellungen.
14. **Context marks below 3:1.** `--data-muted` columns are legal only because the selected column is labelled, every column has a tooltip, and „Als Tabelle" exists. Removing any of the three breaks the dataviz rules.

### 9.2 Decision log (where the concepts disagreed)

| Topic | Decision | Source |
|---|---|---|
| Base concept, period, vocabulary, Dynamic Type | Klartext | winner |
| Token values, glass fallbacks, tab-bar contrast | Klarsicht token file, merged with rem type and legacy aliases | Klarsicht + Instrument |
| Hero | unboxed on the page, cents in `--ink-2` at half size, permanent explain line, text link „Wie rechnet Kassensturz das?" instead of a lone (i) | Klarsicht + Instrument + judge 2 |
| Tab 5 | „Konten" (Vermögen as its hero, „+" to connect) | judge 2 graft (C1/C2) |
| Analyse tab name | „Ausgaben" | Klartext |
| Budgets location | inside Ausgaben (`#/ausgaben/budgets`) plus at-risk rows on the Übersicht | Klartext |
| Einstellungen | gear on the large-title row, modal page with „Fertig" | Klarsicht graft |
| Onboarding | one welcome sheet with a live hero example and two choices, plus the iOS home-screen step; no carousel | C1 + C2 grafts |
| Tips | adaptive subtitles (localStorage), no tip cards, no server-side `tips_seen` | judge 2 graft |
| Hinweise on the Übersicht | ≤ 2 plain rows; no notification stack with ghost layers | judge 1 graft |
| Category colour | only in tinted avatars (Klartext mix); ranked bars graphite, one hue | Klartext + C1/C2 dataviz fix |
| Emphasis columns | selected `--data-ink`, context `--data-muted`, 6 slots of 54 px on the phone | Instrument + Klartext |
| Wallet strips | only on Konten, at most 6 per group, 8 px overlap, status line per strip | Klarsicht graft |
| Prognose detail | range control 30/60/120 Tage, 200 px, one right-hand axis, solid labelled Puffer line | Klarsicht graft |
| Budgets hero | Geld vs. Zeit pair of bars on one scale; meter list; no rings | Instrument graft |
| Contract „Kündigungsschreiben" | secondary by default, primary only when the deadline is ≤ 30 days away or the price rose ≤ 60 days ago | Klarsicht graft |
| Übersicht caps | enforced by `GET /api/overview` | Instrument graft |
| Connect flow | connector choice hidden, `visibilitychange` resume, plain errors with one „Erneut versuchen" | Instrument graft |
| Composition / segmented bars | dropped this release (the Wallet group totals carry it) | design lead: one colour system for accounts |
| Phase 2 | pull to refresh, detent dragging between sizes, desktop inspector, passkeys, live Enable Banking bank list | judge 2 graft |

