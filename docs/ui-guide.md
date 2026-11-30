# UI guide (for whoever builds or changes a page)

Kassensturz's web app is plain ES modules, no build step. Source: `kassensturz/web/`.
German UI text throughout, informal "du". Money from the API is always **integer cents**.

## Files

| File | What it is | Who may edit |
|---|---|---|
| `index.html`, `app.js` | shell, login, router, navigation | shell owner only |
| `styles.css` | design tokens and shared components | shell owner only |
| `lib/api.js` | `api.get/post/patch/put/del/upload(path, body)`, `qs({..})` | shell owner only |
| `lib/dom.js` | `html` template, `raw`, `esc`, `mount`, `on`, `$`, `$$`, `formData`, `icon(name)`, `avatar(groupKey, iconName, small)`, `sheet(title, content, {wide, onClose})`, `confirmDialog`, `toast`, `showError`, `busy(button, asyncFn)`, `copyText`, `skeleton(n)`, `emptyState(icon, title, text, actionHtml)` | shell owner only |
| `lib/format.js` | `eur(cents, {sign, round})`, `eurShort`, `eurParts`, `dateDE`, `dateShort`, `dayLabel`, `relativeDays`, `monthLabel(month, short)`, `shiftMonth`, `currentMonth`, `pct`, `timeAgo`, `parseEuro(text)`, `centsToInput`, `INTERVALS`, `ACCOUNT_TYPES`, `MONTHS` | shell owner only |
| `lib/charts.js` | `columnChart(el, {data, series, height, selected, onSelect})`, `lineChart(el, {points, markers, threshold, xLabel, height})`, `segmentedBar(parts)`, `legend(items)`, `tableView(headers, rows, numericCols)`, `meter(ratio, state, tickRatio)`, `GROUP_COLORS`, `OTHER_COLOR`, `seriesColor(i)` | shell owner only |
| `lib/shared.js` | `txRow(tx)`, `txListByDay(items)`, `openTransaction(id, {onChange})`, `pickCategory({current, title, kind})`, `categories()`, `accounts()`, `accountOptions(list, selected)`, `invalidateCaches()` | shell owner only |
| `lib/jobs.js` | `followJob(job)` – shows progress and answers bank prompts (app approval, TAN) of a sync job | shell owner only |
| `pages/<name>.js` (+ optional `pages/<name>.css`) | one page each | that page's owner |

If a shared file has a bug or lacks something you need, **do not edit it**: work around it inside your page and
describe the needed change in your report.

## Page module contract

```js
export const css = true;            // optional: loads pages/<name>.css once
export async function render(view, route, app) {
  // view: the container element to fill (use mount(view, html`...`))
  // route: { name, parts, path, query }  e.g. #/analyse/kategorie/12?month=2026-10
  //        -> name "analyse", parts ["analyse","kategorie","12"], query {month: "2026-10"}
  // app: { navigate(hash), refresh(), setQuery(obj) }   (setQuery updates the URL without re-rendering)
  return () => {};                  // optional cleanup (timers, listeners on window/document)
}
```

Routes and their modules (`app.js`): `start`, `buchungen`, `analyse` (+ `analyse/kategorie/:id`),
`vertraege` (+ `vertraege/:id`), `budgets`, `vermoegen`, `mehr` (+ `mehr/konten`, `mehr/kategorien`, `mehr/import`,
`mehr/einstellungen`), `mehr/verbindungen` and `mehr/applepay` → `pages/verbindungen.js`.
`pages/start.js` is the reference implementation: copy its patterns.

## Templating and events

- Always build markup with `` html`...` `` – it escapes interpolated values. Use `raw()` only for trusted markup.
- Attach behaviour by delegation: `on(view, "click", "[data-action=save]", (event, el) => …)`.
- After a change that affects other numbers, call `app.refresh()` (re-renders the page keeping scroll) or re-render
  your part. Show success with `toast("…")`, failures with `showError(error)`.
- Wrap async button actions with `busy(button, async () => …)`.
- Forms in sheets: `const s = sheet("Titel", html`<form>…</form>`); … s.close()`.

## Design rules

- Mobile first (390 px wide is the main target), then desktop ≥ 1000 px with the sidebar. No horizontal page scroll.
- Use the existing components: `.page-head` (h1 + `.sub` + `.actions`), `.card` / `.card.tight` with `.card-head`,
  `.list` + `.item` rows (`.body` > `.title` + `.meta`, `.end` > `.amount` + `.meta`), `.kpis` > `.kpi`,
  `.btn` (`.primary`, `.ghost`, `.small`, `.icon`, `.danger`, `.block`), `.field` + `.input`, `.check`,
  `.segmented`, `.chips` > `.chip.active`, `.badge` (`.good .warn .alert .info .accent`),
  `.callout` (`.good .warn .alert .info`), `.meter`, `.empty`, `.section-title`, `.grid.cols-2/.cols-3`, `.stack`,
  `.row.between`, `.muted .faint .small .tiny .num .pos .neg`, `.copybox`, `ol.steps`, `table.data`.
- Only page-specific rules go into `pages/<name>.css`; use the CSS variables (`--surface`, `--ink-2`, `--accent` …),
  never hard-coded colors (light and dark mode must both work).
- Amounts: `eur(cents, {sign: true})` for bookings (income gets `+` and class `pos`), expenses in normal ink.
- Charts: one axis only; categorical colors only from `GROUP_COLORS`/`seriesColor`; a legend for ≥ 2 series;
  `tableView` below every chart; status colors (`--good/--warning/--critical`) only for status, always with text.
- Every list needs an empty state; every loading view a `skeleton()`.
- Texts: short, concrete, friendly German. No English UI words.

## API (all under `/api`, JSON, cents)

Read `kassensturz/api/app.py` for exact shapes. Most used:

- `GET overview` · `GET accounts` · `PATCH accounts/{id}` · `POST accounts` · `DELETE accounts/{id}`
- `GET transactions?q&account&category&start&end&kind(income|expense|transfer|pending|uncategorized|excluded)&merchant&contract&limit&offset`
  → `{items, total, sum}` · `GET/PATCH/DELETE transactions/{id}` · `POST transactions`
- `GET analysis/month?month=YYYY-MM&accounts=(shared|private|1,2)` · `GET analysis/trend?months=12&accounts` ·
  `GET analysis/category/{id}?months=12&accounts`
- `GET contracts` → `{items, monthly_out, yearly_out, monthly_in, subscriptions_yearly}` · `GET/PATCH contracts/{id}` ·
  `POST contracts` · `DELETE contracts/{id}` (manual only) · `GET contracts/{id}/letter`
- `GET budgets` → `{period, items, suggestions}` · `PUT/DELETE budgets/{category_id}`
- `GET wealth` · `GET insights` · `POST insights/{id}/dismiss`
- `GET categories` (groups with `children`) · `POST/PATCH/DELETE categories` · `GET/POST/DELETE rules`
- `GET connectors` · `GET/POST connections` · `PATCH/DELETE connections/{id}` · `POST connections/{id}/sync` → job ·
  `POST connections/{id}/authorize` → `{url}` · `POST connections/{id}/authorize/complete {url}` → `{…, job}` ·
  `POST sync-all` → `{jobs}` · `GET jobs/{id}` · `POST jobs/{id}/answer|cancel`
- `POST import/csv` (multipart `file`, optional `account_id`) · `GET export/transactions.csv` · `GET export/backup`
- `GET/PATCH settings` · `GET/PATCH wallet` · `POST wallet/token` · `POST hooks/wallet/{token}` (public, Apple Pay)
- `POST demo/load|remove` · `POST refresh` · `POST password {old,new}` · `POST auth/logout`

## Testing your page

A test server with demo data: `PORT=85xx DATA=<own dir> <scratchpad>/run/serve.sh` (run in background;
password `kassensturz-test`). Screenshot + console errors:
`PORT=85xx NODE_PATH=$(npm root -g) node <scratchpad>/run/shot.js "<route>" out.png mobile|desktop light|dark`.
Write your own Playwright scripts for interactions (open sheets, submit forms). Look at the screenshots.
