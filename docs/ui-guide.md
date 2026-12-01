# UI guide (for whoever builds or changes a page)

Kassensturz's web app is plain ES modules, no build step, no framework. Source: `kassensturz/web/`.
German UI, informal „du". Money from the API is always **integer cents**. The design is
`docs/design-spec.md` („Klartext"); this guide is the practical contract of the shared code (§4.29)
and wins over older notes. Security rules come from `docs/security-model.md` and win over both.

## 1. Files and who edits them

| File | What it is | Owner |
|---|---|---|
| `index.html`, `manifest.webmanifest`, icons | page shell, theme colours, app icon | foundation |
| `styles.css` | tokens (§3.1), every shared component (§4), legacy mapping (§4.30) | foundation |
| `lib/dom.js` | templates, icons, page header, hero, rows, controls, sheets, menus, toasts | foundation |
| `lib/charts.js` | line chart, emphasis columns, meters, ranked bars, table view | foundation |
| `lib/format.js` | money, dates, percentages (German rules of §1.5) | foundation |
| `lib/shared.js` | booking rows, booking sheet, pickers, attention rows, account menu | foundation |
| `lib/onboarding.js` | welcome sheet, home-screen help | foundation |
| `app.js` | shell, router, navigation (F2 takes it over for login/security) | foundation → F2 |
| `lib/api.js`, `lib/jobs.js`, `lib/push.js`, `sw.js` | API client, jobs, push, service worker | F2 |
| `pages/<name>.js` + `pages/<name>.css` | one page package each (design-spec §8.1) | page agents |

If a shared helper is missing or buggy, **do not edit it**: work around it in your page and name the
needed change in your report.

## 2. Page module contract

```js
export const css = "start";   // stylesheet: a name in pages/ ("start" -> pages/start.css), or true = pages/<module>.css
export const shell = 2;       // REQUIRED for rebuilt pages: you get the new route shape, no legacy shims
export async function render(view, route, app) {
  // view  : the .page element to fill (mount(view, html`…`)); it is laid out but invisible until
  //         render resolves (or 300 ms pass), so charts can measure their width.
  // route : {name, parts, path, query, hash, tab, params: {id, month, section}, parent: {label, href} | null}
  //         e.g. #/ausgaben/kategorie/12?p=-1 -> parts ["ausgaben","kategorie","12"], params.id "12"
  // app   : navigate(hash, {replace}), refresh() (keeps scroll, re-reads app.state), setQuery(obj),
  //         back(), closeModal(), state {demo, test_instance, has_data, intro_seen}
  return () => {};             // optional cleanup (timers, observers, window listeners)
}
```

- Routes, parents and redirects are design-spec §2.3/§2.4 (in `app.js`). A route whose module does not
  exist yet shows „Seite nicht gefunden" – create `pages/<module>.js` and it works.
- **`shell = 2`**: without it, `app.js` treats the module as an old page: it rewrites
  `einstellungen/berechnung` to the old parts `["mehr","einstellungen"]`, adds a gear (or „Fertig") to an
  old `.page-head` and widens the page to 1080 px. Rebuilt pages export `shell = 2` and call `pageHeader`.
- Wide desktop layouts: `view.classList.add("wide")` (max 1080 px at ≥ 1000 px). Detail pages get their
  top padding automatically (the shell sees the `.navbar.detail` from `pageHeader({back})`).
- Deep links into sheets (`?tx=ID`, `?edit=`, `?new=1`): open the sheet after your first render.
- `app.refresh()` re-renders into a hidden element and swaps it in when your `render` resolves (the old
  view fades to 50 % after 150 ms). Do not show a skeleton for refreshes.

## 3. Rules every page follows

- **Tokens only.** No hex colours, no `font-size` in px for text (`grep -E "#[0-9a-fA-F]{3,8}" pages/<yours>.css`
  must find nothing). Text uses `font: var(--t-…)` + `letter-spacing: var(--ls-…)` or a `.t-*` class.
  Stop using the legacy aliases (`--accent`, `--line`, `--gap`, `--radius`, `--page`, `--positive`, …).
- **Text colours**: `--ink`, `--ink-2`, `--ink-3`, `--tint`, `--money-in`, `--money-alert`, `--*-text`,
  `--ink-inverse`, `--acct-ink*`. Never a series colour as text. Tint only means „tap here".
- **44 × 44** for every target: use the shared classes (they carry `::after` hit areas).
- **One `.btn.primary` per screen or sheet**, low on the screen or in `.sheet-foot`.
- Amounts in rows and tables: `tabular-nums`, `nowrap`; hero and tile values proportional.
  Income green with „+", expenses in ink, red only below zero or over budget.
- No horizontal page scroll at 390 px (only `.chips` and `.table-scroll` scroll sideways).
- **CSP** (security-model §3.8): no inline `on…=` handlers, no inline `<script>`, nothing from other
  servers. `style="…"` attributes are allowed. Build markup with `` html`…` `` (escapes); use `raw()`
  only for markup you built yourself. Third-party text (merchants, purpose, hint subjects) is data:
  never in a sentence that reads like a system message; the purpose is shown as „Text des Absenders".
- **Storage** (security-model §3.12): `localStorage` holds only `ks-theme` (and F2's deep link). Pages
  store nothing; per-session UI state may use `sessionStorage` (wrapped in try/catch).
- German copy exactly as in the design spec; no English UI words.

## 4. Helpers (`lib/dom.js`)

Unchanged: `html`, `raw`, `esc`, `mount`, `on(root, type, selector, fn)`, `$`, `$$`, `formData(form)`.

| Helper | Returns / does |
|---|---|
| `icon(name, {size, filled, cls, stroke})` | inline SVG; unknown names → `dots`; `ICON_NAMES` lists all (§4.27 set + category glyphs, old aliases work) |
| `CHEVRON`, `LOGO` | 9 × 15 row chevron (rows that open a page); the app mark on `--tint-fill` |
| `pageHeader({title, subtitle, actions, settings = true, back, inline, modal, attention})` | navbar + title row + subtitle + demo pill + sentinel (§4.4). `subtitle`: string or `{key, explain, context}` (adaptive). `actions: [{icon, label, href \| action}]` (round buttons, `data-action`). Gear added on root pages; `back: {label, href}` makes a detail page; `modal: true` = Einstellungen root with „Fertig" |
| `setAttention(count)` | gear dot + aria-label for connections that need a login (Übersicht/Konten call it) |
| `hero({label, cents \| whole, size: "lg"\|"md", status: {tone, text, extra}, delta: {dir, good, text}, explain, link: {label, action \| href}, valueLabel, id})` | the one number (§4.5). Cents at half size in `--ink-2`; negative values red; `link.action` → `data-action` |
| `setHeroExplain(root, text \| null)` | temporary explain text while scrubbing; `null` restores |
| `section({title, link: {label, href}, count, body, foot, id, cls})` | `.section` with head and footer |
| `group(rows, {footer, tag, cls})` | inset grouped list |
| `row({lead, title, titleGlyph, meta, amount, amountTone, end, endMeta, href, action, data, chevron, kind, value, cls, label})` | `.item`: `<a>` with `href`, `<button data-action>` with `action`, else `<div>`. `amount` = cents (signed, income green) or text; `kind`: `data`\|`setting`\|`plain`\|`danger`; chevron defaults to on for `href` |
| `avatar(groupKey, icon, {size: 29\|36\|56})` (compat `avatar(g, i, true)`) | tinted category squircle |
| `monogram("DKB", {size})`, `iconTile(name, {tint, tone})`, `dateTile(iso)`, `statusDot(tone)` | row leads |
| `tag(tone, text, iconName)` | `good`\|`warning`\|`critical`\|`neutral`\|`shared`, glyph + word |
| `disclosure({title, lead, meta, amount, body, open, id})` | disclosure row + collapsible body |
| `segmented({name, options: [{value, label}], value, label})` | emits bubbling `change` CustomEvent (`event.detail.value`) on `[data-seg=name]`; ←/→ work |
| `chips(items, {name, radio, label, wrap})` | items `{label, value, active, menu, removable}`; radio chips emit `change` on `[data-chips=name]`; removable chips have `[data-remove=value]` |
| `menu(anchorEl, [{value, label, checked, danger, separatorBefore}], {label})` | popover → Promise<value \| undefined> |
| `switchRow({name, label, help, checked, disabled})`, `amountInput(name, cents, {label})`, `searchField({name, placeholder, value, cancel})` | form pieces (§4.19); the search field has clear + phone „Abbrechen" built in |
| `sheet(title, content, {detent = "auto", lead, trail, foot, onClose, wide, dismissible, className, ariaLabel})` | → `{element, body, foot, close(value), done, setTitle, setDetent, markClean, markDirty}`. `lead`/`trail` = `{label, action(sheetApi) \| "close", strong, disabled}`; no trail = close circle. With a `lead`, edits make an overlay tap ask „Änderungen verwerfen?". Old content keeps working: `[data-close]` closes, `.sheet-actions` is styled |
| `actionSheet({title, message, actions: [{label, value, danger, bold}], cancel})` | → Promise<value \| undefined>; desktop: centred alert |
| `confirmDialog(title, text, {confirm, danger})` | → Promise<boolean> (compat) |
| `toast(message, {error, action: {label, onClick}, timeout})`, `showError(error)` | glass toast, at most 2 |
| `busy(button, asyncFn)` | spinner replaces the leading glyph, width locked, `aria-busy` |
| `copyText(text)` | clipboard + toast „Kopiert." |
| `emptyState({icon, title, text, action})` | `action` = markup or `{label, href \| action, primary}`; compat positional form |
| `skeleton("list" \| "hero" \| "start" \| n)` | whole-page shapes; a number = only n rows (inside a page) |

## 5. Charts (`lib/charts.js`, dataviz rules, design-spec §4.13)

```js
lineChart(el, {points: [{x: "2026-12-10", y: cents, events: [{name, amount}]}], height: 96 | 140 | 200,
  axis: "right" | "none", markers: [{index, label}], threshold: {value, label}, format,
  onScrub(point | null, index), onTap(), ariaLabel: "Tiefster Stand 4.820 € am 22. Dezember"});
columnChart(el, {data: [{label: "Nov.", title, value, rows: [{name, value}], running}], selected,
  onSelect(i), average: {value, label}, height: 160, ariaLabel});
meter(ratio, "ok" | "warn" | "over" | "neutral", tick, {valuetext, dense});
meterPair({money, moneyState, time, moneyText, timeText});
rankBar(ratio);                     // inside .item .body, one hue for the whole list
tableView(headers, rows, numericCols);  // „Als Tabelle" – every chart needs one
groupColor(key);                    // "var(--cat-…)"; GROUP_COLORS, OTHER_COLOR, seriesColor, legend, segmentedBar: compat only
```

- Compact line (`axis: "none"`): no ticks; the first and last marker labels become captions under it.
  The threshold is drawn only when the data comes within 10 % of it.
- Pass 6 columns below 1000 px, 12 above (each slot must stay ≥ 44 px wide).
- Markup: `<div class="card"><figure class="chart-card"><figcaption><span class="chart-title">…</span>
  <span class="chart-sub">…</span></figcaption><div class="chart" id="…"></div>${tableView(…)}</figure></div>`.
- Refetch: put `.is-stale` on the chart (opacity .5) until new data arrives; no skeleton.

## 6. Formatting (`lib/format.js`)

New: `eurWhole(cents, {sign})` „1.991 €" · `eurAxis(cents)` „28 Tsd. €" · `eurSpoken(cents)` „6.374,14 Euro" ·
`dateShortDE(iso)` „23. Dez." (year only if not this year) · `relDay(iso)` „heute … in 3 Tagen", else the date ·
`weekdayShort(iso)` „Mi." · `dayHead(iso)` „Heute, Di. 1. Dez." · `periodLabel(start, end)` „27. Nov. – 23. Dez." ·
`pctWords(ratio, {more, less})` „12 % weniger" („genauso viel" at 0) · `timeHM(isoUtc)` „9:12" ·
`agoShort(isoUtc)` „vor 2 Std." · `maskIban(iban)` „DE…1234" · `todayISO()`.
Unchanged: `eur(cents, {sign, round})`, `eurParts`, `dateDE`, `dateShort`, `dayLabel`, `relativeDays`,
`monthLabel`, `shiftMonth`, `currentMonth`, `pct` (now with a no-break space), `timeAgo`, `parseEuro`,
`centsToInput`, `INTERVALS`, `ACCOUNT_TYPES`, `MONTHS`, `WEEKDAYS`. Minus is always U+2212.

## 7. Shared pieces (`lib/shared.js`, `lib/onboarding.js`)

- `txRow(tx, {showDate, showAccount})` – `<button class="item tx-row" data-tx>`; `txListByDay(items)` –
  `.group-head.day-head` + `.group` per day (make the heads sticky in your page CSS).
- `openTransaction(id, {onChange})` – the booking sheet of §5.5.2 (category with the learning card,
  note, tags, „Text des Absenders", details with masked IBAN, switches, rename, delete). Resolves on close.
- `pickCategory({title, current, kind})` → id · `pickAccount({title, current, filter})` → id ·
  `accountMenu(anchorEl, current)` → `""`\|`"shared"`\|`"private"`\|`"<id>"`\|undefined.
- `attentionRows(attention)` – `.group.attention` for connections with `needs_login`/`error`.
- `categories()`, `accounts()`, `invalidateCaches()`, `accountOptions()` – unchanged.
- `showWelcome({replay})` → `"connect"`\|`"demo"`\|`"later"` · `showHomeScreenHelp()` → `"now"`\|`"later"` ·
  `isIOSSafariNotInstalled()`. The shell shows the welcome once after login (server flag `intro_seen`).

## 8. Class catalogue (markup without a helper)

- Card header link (Prognose card): `<a class="card-link" href><span><span class="t">Prognose</span><span class="s"> · Alltagskonten, 60 Tage</span></span>${CHEVRON}</a>`
- Hint row (§4.21): `<a class="item hint" href><span class="hint-tile warn|alert|good">${icon}</span><span class="body"><span class="title">…</span><span class="text">…</span></span><button class="hint-x" aria-label="Hinweis ausblenden">${icon("close")}</button></a>`
- Checklist (§4.24): `.group.checklist` with `.item` (`.done` for finished steps), lead `<span class="check-circle [done]">${icon("check", {stroke: 3})}</span>`, current step ends with `.btn.small`.
- Trust line: `<p class="trust-line">Stand: heute, 9:12 · alle Konten aktuell <button class="btn plain">Aktualisieren</button></p>`
- Stat tiles: `.tiles[.three] > .tile > .label + .value + .delta[.good|.bad]`.
- Wallet strips (Konten only): `.wallet[role=list] > a.wallet-strip[style="--acct: var(--acct-giro); z-index: n"] > .ws-top (icon, .ws-name, .ws-balance) + .ws-sub`.
- Forms in sheets: `.form-group > .form-row` (`label` + control, or `button.form-row.as-button` with `.label` + `.form-value`), `.section-foot` for explanations, `.field-error` for validation (with `aria-invalid`).
- Sheet hero (booking/contract): `.sheet-hero` > `avatar(…, {size: 56})`, `.merchant`, `.sheet-amount[.pos]`, `.meta`, `.tag-row`.
- Buttons: `.btn` (secondary tint), `.primary`, `.block`, `.plain[.strong]`, `.small`, `.danger[.filled]`, `.icon`; `.menu-btn`.
- Legacy classes still styled (§4.30) – do not use them in rebuilt pages: `.page-head`, `.card-head`, `.section-title`, `.badge.*`, `.callout.*`, `.kpis/.kpi`, `.list-day`, `.btn.ghost`, `.linklike`, `.an-back` …, and the utilities `.muted .faint .small .tiny .row .stack .grid .mt-*`.

## 9. Testing your page

- Server with demo data on your own port (password `kassensturz-test`):
  `…/scratchpad/tools/serve-demo.sh <port> <repo-dir>`; stop with `kill $(cat …/tools/run/<port>.pid)`.
  Start it with output redirected (`> /dev/null 2>&1`), otherwise a pipe keeps the shell waiting.
- Screenshots + console errors: `NODE_PATH=$(npm root -g) node …/tools/shots.js <port> <outdir> both both <routes…>`.
  Your own Playwright scripts must skip the welcome sheet:
  `context.addInitScript(() => localStorage.setItem("ks-intro-seen", "1"))` (§6.8).
- Gates (design-spec §8.3): mobile 390 light + dark and desktop 1360; zero console errors; no
  „NaN/undefined/null"; `scrollWidth <= 390`; 44 px targets; one shot with `html { font-size: 130% }`,
  one with reduced motion, one with `forcedColors: "active"`; every chart with „Als Tabelle", an
  answer-sentence `aria-label` and a hover/focus tooltip.

## 10. Open decisions (for the lead)

- **Adaptive subtitles** (§4.4) want a persistent visit counter `ks-visits`, and the welcome a
  persistent `ks-intro-seen`; security-model §3.12 allows only `ks-theme` in `localStorage`. The
  foundation therefore counts visits in `sessionStorage` (explain for the first 3 visits of each app
  session, then context) and relies on the server flag `intro_seen` for the welcome. Allowing the two
  keys (no financial data in them) is a one-line change in `lib/dom.js` / `lib/onboarding.js`.
- Per-tab stacks are kept in memory (not `sessionStorage["ks-tabs"]`): they may contain search
  queries, and they survive everything except a reload.
