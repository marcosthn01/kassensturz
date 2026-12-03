# Kassensturz API contract (for the web lane)

This file is the **only** source the web lane builds from (build-plan §2). It lists every endpoint
the web app may call, with method, path, query and body fields, the response shape (field names and
types), the error codes, and the push kinds.

- Maintained by the backend lane. **B2** (redesign backend) wrote it; **B3** (auth & secrets) filled in
  login, sessions, idle lock, step-up, the Notfall-Sperre, push devices and the security headers (§1.1, §1.5,
  §3.1, §3.17); **B4** (data & ops) added the network gate, blocked mode of the self-check, backups and the
  Terminal export, the Apple-Pay link hardening, the test-copy refusals and the Sicherheit status (§1.1, §1.4,
  §3.15, §3.18, §3.19); **X1** (follow-ups) changed the receipts in the booking detail (§3.4), the strict
  Sparer-Pauschbetrag (§3.16), the contract link of „Preisänderung angekündigt" (§2.10), the Tailnet-Lock
  decision of the self-check (§3.19) and the pins (§7); **M1** (Yahoo receipts) added `GET /api/mail/status` (§3.20),
  the self-check row `mail` (§3.19) and the Yahoo receipts in `emails` (§7); **I2** (backend integration) added
  `POST /api/auth/lock` (§1.5, §3.1), the booking `note` on create (§3.4), the fair running-period „üblich"
  (`typical_fixed`/`typical_variable`, §2.7, §3.5), the budget `total` and `nested_in` (§2.8, §3.6), the contract fixes
  (price after an increase, `cancelled_at`, the end of a cancelled contract, contracts by hand, the letter's recipient;
  §2.9, §3.7, §3.8), `version` and the global `auto_sync` with `sync_hours` 6/12/24 (§3.16), masked rule patterns
  (§3.14), the pinned `devices` and the `neutral` flag (§3.19), `attention[].last_sync_at` (§3.2), `is_salary` in the
  forecast curve (§2.6) and `consent_max_days` (§2.13), and checked every route against the code. No entry is
  „planned" any more. **F-backend (final review, round 1)** added: split bookings (`split`, `part_amount_cents`,
  `splits`, `PUT`/`DELETE /api/transactions/{id}/split`, §2.4, §3.4), the merchant ranking (`GET
  /api/analysis/merchants`, §3.5), `transfers_in` (§3.5), `price_notice` (§2.9), `from_transaction` for „Als Vertrag
  markieren" (§3.7), the letter recipient for payment processors (§3.7), the Vermögen history on the same day of
  month (§3.10), `updated_at` of depot positions = Stand des Kurses (§3.10), the Check shape with `command` and
  `details` and the backup `command`/`export_command` (§3.15, §3.19), the test-copy refusals of the Notfall-Sperre,
  „Überall abmelden" and other visitors' sessions (§3.1), the duplicate Hinweis link and the answer-first Hinweis
  bodies (§2.10), demo-safe CSV import and demo removal (§3.13, §3.15), the verbatim merchant rename (§3.4), the
  6-period budget suggestions (§3.6), the group name „Sparen & eigene Konten" (§2.3) and the masked `address` of the
  mail status (§3.20). **Backend fixes (round 1)** added: label months by the salary's own month, periods back to the
  first booking and the late salary (`salary_late`, §2.1, §2.6), `usual_rest` and the status rule (§2.6), the pending
  match of expected contract bookings (§2.6), the budget amount history, full carry and calm „wird knapp" (§2.8, §3.6),
  calendar-month notice deadlines and the preset `min_term` (§3.8), split parts in `capital_income_ytd` (§3.10), the
  CSV target account rules, bank layouts, `created` and the balance rules (§3.15), the bank list without Enable Banking
  for other banks (§3.12), the 4-accesses-a-day budget of a bank connection (§2.12), the IBAN-masked search (§3.4),
  `Cache-Control: no-cache`, the build id and gzip of the web files (§1.1), the 403 of `POST /api/demo/remove` on a
  test copy (§3.13), Apple Pay matching (§3.18) and the 404 for impossible ids (§1.3).
- Ground truth is `kassensturz/api/app.py`; the shapes here are covered by tests
  (`tests/test_redesign.py`, `tests/test_api.py`).
- Precedence: `docs/build-plan.md` > `docs/security-model.md` > `docs/design-spec.md`. Every place where
  this contract differs from design-spec §7 is listed in §6.

---

## 1. Conventions

### 1.1 Transport and headers

| Rule | Detail |
|---|---|
| Base | Same origin as the web app. All API paths start with `/api/`. |
| Format | JSON request and response bodies (`Content-Type: application/json`), except `POST /api/import/csv` (multipart) and `GET /api/eb/callback` (HTML page). |
| CSRF | **Every request that is not `GET`/`HEAD`** under `/api/` (except `/api/hooks/…`) must carry `X-Kassensturz: 1`. If the browser sends an `Origin` header, it must be exactly our origin (mac mode: `https://<pinned host>`; elsewhere the page's own origin). Otherwise: **403** `{"detail": "Ungültige Anfrage."}`. Never send `Origin` yourself; `fetch` does it. |
| Activity | Send `X-Kassensturz-Activity: 1` **only on requests the user started** (a tap, a page opened by the user, a form sent). **Never** on `/api/jobs*`, `/api/auth/state`, polling, timers, auto-refresh or prefetch. Only these requests restart the idle timer (§1.5). The server ignores the header on `/api/jobs*`, `/api/auth/state` and `/api/health`. |
| Session | Cookie `ks_session` (dev mode, test instance) or `__Host-ks_session` (mac mode: `Secure; HttpOnly; Path=/; SameSite=Strict`, no `Domain`), `Max-Age` 30 days. The client never reads or sets it. Every `/api/` path except `/api/auth/*`, `/api/health`, `/api/eb/callback`, `/api/hooks/*` and `/api/emergency/bank` needs it. Missing, ended or older than 30 days: **401** `{"detail": "Bitte anmelden.", "login": true}`. |
| Caching | All `/api/` responses carry `Cache-Control: no-store`. The service worker must never cache `/api/`. Every other response (the web files, `/`, `/sw.js`) carries `Cache-Control: no-cache` and an `ETag`: the browser revalidates (304) instead of running old files after an update. |
| Build id | `GET /` (index.html) and `GET /sw.js` are served with the placeholder `__KS_BUILD__` replaced by the build id (`{version}-{first 10 hex of sha256 over every file under web/, sorted path + bytes}`), in `<meta name="ks-build" content="__KS_BUILD__">` and `const CACHE = "kassensturz-shell-__KS_BUILD__"`. A new version therefore installs a new service worker and cache on the next start. |
| Compression | Web text files (js, css, html, webmanifest, svg) over 1 KB are sent gzip-compressed when the request accepts gzip (`Vary: Accept-Encoding`). `/api/` answers are never compressed. |
| Body caps | Checked before the body is read: `/api/auth/*` and `/api/emergency*` 4 KB, `/api/hooks/*` 20 KB, `/api/import/csv` 20 MB + 64 KB, everything else 256 KB. Over the cap: **413** `{"detail": "Die Anfrage ist zu groß."}`. |
| Unknown paths | Any unknown `/api/…` path or method: **404** `{"detail": "Nicht gefunden."}` (after the login check: without a session it is 401). |
| Network gate (Mac) | On the real installation every request — pages, static files, `/api/…` — is answered only when it comes through `tailscale serve` from a **pinned device of the owner** (security-model §3.5). Anything else gets **403 with an empty body** (no JSON, no `detail`): show „Kassensturz ist von diesem Gerät aus nicht erreichbar." The client cannot do anything about it; the owner adds the device on the Mac (`kassensturz geraete hinzufuegen`). |
| Security headers | On **every** response (pages, `sw.js`, static files, the EB callback page, every error): `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=(), bluetooth=(), serial=(), hid=()`, `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-origin`, and over https `Strict-Transport-Security: max-age=31536000`. So: **no inline `<script>`, no `on…=` attributes, no `eval`, no external URLs** (scripts, styles, fonts, images, `fetch`); `style="…"` attributes and `data:` images are fine. |
| Wipe | Logout, logout everywhere, ending the own session in the session list and the Notfall-Sperre answer with `Clear-Site-Data: "cache", "storage"` and delete the cookie. The client also wipes itself (security-model §3.12). |

### 1.2 Values

| Kind | Format |
|---|---|
| Money | Integer **cents** in every response (`amount`, `amount_cents`, `balance`, `total`, …). Negative = money out. Requests take either a `*_cents` integer or a text amount parsed like German input (`"1.234,56"`, `"12,5"`, `"-20"`; a JSON number in an amount-text field counts as euros), as documented per field. Amounts the server writes into a text (Hinweis bodies, error sentences) use the real minus sign U+2212 („Kontostand −39.719,00 €“), like `web/lib/format.js` (QA-15). |
| Dates | ISO `YYYY-MM-DD`. Months are `YYYY-MM`. Timestamps are ISO UTC strings (`2026-11-30T08:12:00Z`). The exception is job `started_at` / `finished_at`, which are Unix seconds (float). |
| Booleans | JSON `true`/`false`. A few older account flags come back as `0`/`1` integers; they are marked per field. |
| Texts | Every error and status text is German, uses „du" and can be shown as is. Third-party text (counterparty names, the purpose text) is data: show it labelled, never inside a system sentence (security-model §3.23). |
| IBANs | Always masked in responses: `"DE…5678"` (country code and the last four). A full IBAN never leaves the server. |

### 1.3 Errors

Every error body is a JSON object with a German `detail` string, plus the extra keys listed here.

| Status | When | Body |
|---|---|---|
| 400 | Invalid input: wrong type, unknown key, an amount out of range, broken JSON (`"Ungültige Daten."`), a malformed query parameter (`"Ungültige Anfrage."`) | `{detail}` |
| 400 | A new password that breaks the policy (dev-mode setup only) | `{detail}` |
| 401 | Not logged in, or the session ended (30 days, logout, revoked) | `{detail: "Bitte anmelden.", login: true}` → login form |
| 401 | **Idle lock**: the session exists but had no user activity for 5 minutes (setting `idle_lock_minutes`), or the client locked it (`POST /api/auth/lock`) | `{detail: "Kassensturz ist gesperrt. Bitte gib dein Passwort ein.", locked: true}` → wipe, unlock form (§1.5) |
| 401 | Wrong password (`/api/auth/*`, `/api/emergency/bank`) or throttled („Zu viele Fehlversuche …") | `{detail}` (no `login`, no `locked`) |
| 403 | Missing `X-Kassensturz` header or a foreign `Origin`; an action the test instance refuses; a password endpoint (Terminal only) | `{detail}` |
| 403 | **Step-up** needed: the last password entry is older than 120 s | `{detail: "Bitte bestätige das mit deinem Passwort.", step_up: true}` → confirm, retry once (§1.5) |
| 404 | Unknown id, or no period with data; an id beyond SQLite's integers (≥ 2^63) answers `{detail: "Nicht gefunden."}` | `{detail}` (e.g. `"Kein Zeitraum mit Daten."`) |
| 409 | Bank consent renewal outside its window | `{detail, renewal_allowed: false}` |
| 409 | The owner must act first (e.g. give a bank consent) | `{detail}` |
| 413 | Body over its cap | `{detail: "Die Anfrage ist zu groß."}` |
| 415 | `/api/auth/*` body not sent as JSON | `{detail}` |
| 423 | The vault is locked (an action needs it: sync, revoke, test push) | `{detail, locked: true}` (no `blocked`) |
| 423 | **Notfall-Sperre** active | `{blocked: "remote_lock", detail}` (§1.4) |
| 429 | Too many password checks queued | `{detail}` |
| 502 | Enable Banking or the network could not be reached | `{detail}` (a fixed German text). An Enable Banking call without an answer (no network, timeout) says which service (OWN-09): „Enable Banking (der Dienst für deinen Bankzugang) antwortet gerade nicht. Hat dein Mac Internet? Versuch es in ein paar Minuten noch einmal." The generic texts say „der Dienst", never „der Server" |
| 500 | Unexpected error | `{detail: "Unerwarteter Fehler. Die Einzelheiten stehen im Protokoll am Mac."}` |
| 503 | **Blocked mode**: the server serves no data | `{blocked: "<reason>", detail}` (§1.4) |

FastAPI's English validation errors never reach the client: a malformed query or path parameter answers
**400** `{"detail": "Ungültige Anfrage."}`.

### 1.4 Blocked mode

While the server is blocked, every `/api/` path except `GET /api/health` and `GET /api/auth/state` (and the
few paths listed per reason) answers **503** (**423** for `remote_lock`) `{"blocked": "<reason>", "detail":
"<German text with the fix>"}`. `GET /api/auth/state` then reports the same reason in `blocked`, and
`logged_in` is `false`. The phone shows a full-screen explanation with `detail` (security-model §4.7).
Blocked mode is checked before the session, so the explanation also reaches a device that is not logged in.

| `blocked` | Status | Meaning | Still answered |
|---|---|---|---|
| `migration` | 503 | The read-only switch has not run yet. Fix on the Mac: `kassensturz setup`. | — |
| `remote_lock` | **423** | **Notfall-Sperre** (§3.1). Every session has ended. Fix only on the Mac: `kassensturz entsperren`. Show the per-step result of the lock if you still have it, and — when it said `bank_pending` — the password form for `POST /api/emergency/bank`. | `POST /api/emergency/bank` |
| `password_change` | 503 | Mac mode: the stored password is weaker than the policy (e.g. from an old version). Fix on the Mac: `kassensturz passwort`. | `/api/auth/*`, `POST /api/emergency`, `POST /api/logout-everywhere` |
| `serve_unverified` | 503 | Mac mode: the Tailscale serve check has not succeeded in the last 2 minutes (also right after a start). Usually clears itself within a minute. | — |
| a self-check id: `mode`, `sandbox`, `filevault`, `bind`, `tailscale`, `devices`, `serve`, `tailnet_lock`, `connectors`, `vault`, `eb_app` | 503 | Mac mode: a blocking check of §3.19 failed (or, except `eb_app`, could not be verified). `detail` is „<Titel>: <detail> Lösung: <fix> Am Mac im Terminal: <command>" (the last part only when the check has a command). Fix on the Mac; `kassensturz check` shows the same. | — |

Order when several apply: `migration`, `remote_lock`, the self-check ids (in the table order of §3.19), `serve_unverified`,
`password_change`. Outside mac mode (dev, test copy) the self-check never blocks.

### 1.5 Login, idle lock and step-up: what the client must do

The server enforces all of this; the client only has to react to the answers (security-model §3.6, §3.7, §3.12).

1. **Start.** `GET /api/auth/state` (no activity header). `blocked` → full-screen explanation. `logged_in: false`
   → login form. `logged_in: true, locked: true` → unlock form. On a test instance with `demo_password`, show it on
   the login form („Passwort der Testversion: kassensturz-demo").
2. **Login form.** Hidden `<input name="username" autocomplete="username" value="kassensturz">` and a password field
   with `autocomplete="current-password"` (Face ID fills it). `POST /api/auth/login {password}`.
3. **Idle lock.** The server locks a session after 5 minutes (1–15, setting `idle_lock_minutes`) without a request
   that carried `X-Kassensturz-Activity: 1`. Any data request then answers **401 `{locked: true}`**. The client
   keeps its own timer of real input (pointer, touch, keyboard) and, after the same time — and on `visibilitychange`
   to visible or `pageshow` when that time has passed — **wipes the view's DOM and every in-memory datum first**,
   then shows the unlock form. When the client's own timer wipes the screen it also calls **`POST /api/auth/lock`**
   (CSRF header, no body, no step-up, no activity header): the server locks this browser's session at the same moment
   instead of up to a minute later. It is idempotent and harmless for a session that is already locked (and for a
   browser without a session: then it changes nothing); it never ends the session and never touches another one.
   `POST /api/auth/unlock {password}` → `{ok: true}`; then reload the current view. A locked session (idle or by
   `lock`) can still `POST /api/emergency`, `POST /api/logout-everywhere` and `POST /api/auth/logout`, and only the
   password opens it again: neither the activity header nor a longer `idle_lock_minutes` does, and a step-up
   confirmed before the lock no longer counts.
4. **Step-up.** A sensitive action answers **403 `{step_up: true}`** when the last password entry (login, unlock or
   confirm) is older than 120 seconds. Ask for the password (Face ID), `POST /api/auth/confirm {password}` →
   `{ok: true, valid_seconds: 120}`, then **retry the original request once**. Wrong password: 401 `{detail}`;
   ask again. Endpoints with step-up: `POST /api/connections/{id}/authorize`, `PATCH /api/connections/{id}` with
   `name`, `DELETE /api/connections/{id}`, `DELETE /api/accounts/{id}` (when it has bookings), `POST /api/wallet/token`,
   `POST /api/push/subscribe`, `POST /api/push/devices/{id}/confirm`, `PATCH /api/settings` with
   `push_details: true` (switching on) or a longer `idle_lock_minutes`. Right after login or unlock no extra prompt
   is needed for 120 seconds (e.g. to switch Mitteilungen back on after a new login).
5. **Protective actions never need step-up:** locking the own session (`POST /api/auth/lock`), logout, logout
   everywhere, ending a session, removing a push device, „Freigabe beenden", the Notfall-Sperre.
6. **Not in the app at all:** setting, changing or resetting the password (`kassensturz setup`, `kassensturz
   passwort`, `kassensturz reset-password`), automatic unlocking (`kassensturz auto-entsperren an|aus`), lifting the
   Notfall-Sperre (`kassensturz entsperren`). Show these as text („Am Mac ändern: Terminal → kassensturz passwort").
7. **Reacting to statuses** (in this order): 503/423 with `blocked` → blocked screen; 401 with `login` → wipe, login
   form; 401 with `locked` → wipe, unlock form; 403 with `step_up` → confirm and retry once; 423 with `locked` (no
   `blocked`) → „Bitte einmal mit deinem Passwort anmelden" (the vault needs the password: unlock or confirm opens it).
8. **Logout and wipe.** On logout, logout everywhere, ending the own session, and after the Notfall-Sperre: unsubscribe
   push (browser), delete Cache Storage, clear `localStorage` and `sessionStorage`, unregister the service worker,
   reload. The server sends `Clear-Site-Data` as well.

---

## 2. Shared objects

Field lists are complete. A type such as `int|null` means the field is always present and may be `null`.

### 2.1 Period

Used as `period` in the budgets, review and category reports. The forecast has its own `period` object (§2.6).

| Field | Type | Meaning |
|---|---|---|
| `start`, `end` | date | First and last day (both included) |
| `mode` | `"salary"`\|`"calendar"`\|`"day"` | Gehaltsmonat, Kalendermonat, or fixed Stichtag |
| `label_month` | `YYYY-MM` | The month the period's salary belongs to: the start month for nominal pay days 1–24, the following month from the 25th (a salary due on the 31st or the 1st and paid on 30 Oct starts „November"; calendar mode: the month itself; Stichtag mode: the same rule with the Stichtag). Never the middle day. Consecutive periods always have different labels (an older one that would collide gets the month before). „Dein November" = `2026-11`. This is the key for `?month=`. |
| `label` | string | German month name of `label_month` („November") |
| `label_short` | string | Short month name like `Intl` gives it („Nov.", „Juni", „Sept.") |
| `salary_date` | date\|null | Salary mode only: the day after `end` (the next salary) |
| `days_total` | int | Days in the period |
| `days_elapsed` | int | Days from `start` to today, both included (0 before, `days_total` after) |
| `running` | bool | Today lies inside the period |

**Periods are the same everywhere** (design-spec §1.1 rule 6). The Übersicht, Ausgaben, Kategorie,
Budgets and Rückblick all use these periods. In salary mode the periods run from one salary booking to
the day before the next one; the boundaries are the booking days of every contract that is or was the salary
(`is_salary` or the owner's answer, ended ones included: a job change keeps the older periods). When the next
salary is late (its expected day has come and it has not), the running period lasts until it arrives, at least
until today + 6 days, so the contract payments of the next week still count (see `salary_late`, §2.6). Without a
salary in the last 45 days, salary mode falls back to calendar months (`mode` then says `calendar`). In calendar
and Stichtag mode the periods shift by whole months. Offsets: `0` is the running period, `-1` the one before, and
so on, back to the first booking (calendar and Stichtag mode: at least `-36`; salary mode: before the first salary
booking the periods are calendar months, `mode` `calendar`). Only the `months` parameter of trend and category is
capped at 1–36.

### 2.2 Account

`GET /api/accounts`, `GET /api/wealth` (`groups[].accounts`), `GET /api/overview` (`accounts`).

| Field | Type | Notes |
|---|---|---|
| `id` | int | |
| `name`, `institution` | string | `institution` is `""` for an account made by hand unless the owner named one (older placeholder „Manuell“ rows are migrated to `""`). `name` **never holds a full IBAN** (security-model §3.23): every writer and every reader passes it through one helper (`engine.text.account_label`: every IBAN masked „DE…1234“, no direction marks, one line, at most 60 characters, a longer name cut at a word boundary with „…“); migration 10 rewrote stored names once. The same holds for every other place an account name appears (`account_name` of bookings and contracts, `peer.account_name`, `transfer_account_name`, `forecast.accounts[].name`, `liquid.accounts[].name`, goals, Hinweis subjects) |
| `type` | string | `giro`, `credit`, `cash`, `savings`, `depot`, `other` |
| `currency` | string | `EUR` |
| `balance_cents` | int\|null | |
| `balance_date` | date\|null | |
| `include_liquid` | 0\|1 | Alltagskonto: counts for „Noch frei" and the Prognose |
| `include_networth` | 0\|1 | Counts for Vermögen |
| `hidden` | 0\|1 | Ausgeblendet: counts nowhere. Its detected contracts keep their `id` and every setting of the owner, but while it is hidden they are left out of `GET /api/contracts` (items, sums, `reserve`), the forecast, budgets, Hinweise and the Rückblick (§2.9) |
| `shared` | 0\|1 | Gemeinschaftskonto |
| `holders` | string | Account holders as the bank reports them („Max Mustermann und Lena Schneider") |
| `demo` | 0\|1 | Sample data |
| `sort` | int | |
| `connection_id` | int\|null | null = manual or imported account |
| `low_balance_cents` | int\|null | Kontowecker for this account: `null` = use the global setting, `0` = off |
| `low_balance_effective` | int\|null | Kontowecker in effect: own value, else the global `low_balance_cents`. `null` = off. Always `null` for accounts that are not watched (hidden, not an Alltagskonto, or not `giro`/`cash`). |
| `created_at` | timestamp | |
| `iban` | string\|null | **Masked** („DE…5678") |
| `connection_type` | string\|null | `enablebanking`, `demo`, or null |
| `connection_name` | string\|null | |
| `connection_status` | string\|null | `ok`, `new`, `error`, `needs_login` |
| `connection_last_sync_at` | timestamp\|null | |
| `pending` | int | Sum of pending (vorgemerkt) bookings, cents |
| `manual` | bool | true when the account has no connection (its balance can be edited) |

### 2.3 Category info (part of bookings, contracts, events)

| Field | Type | Notes |
|---|---|---|
| `category_id` | int\|null | |
| `category` | string | Name of the (sub)category; `"Ohne Kategorie"` when none |
| `category_kind` | `expense`\|`income`\|`neutral` | |
| `group_key` | string | Key of the main category (avatar colour and icon), `"ohne"` when none |
| `group` | string | Name of the main category |
| `icon` | string | Icon name of the main category (`dots` when none) |

Main categories (`group_key` → name, icon):
`wohnen` Wohnen `home` · `lebensmittel` Lebensmittel `cart` · `essen` Essen & Trinken `utensils` ·
`mobilitaet` Mobilität `car` · `shopping` Shopping `bag` · `freizeit` Freizeit `ticket` · `reisen` Reisen `plane` ·
`gesundheit` Gesundheit `heart` · `versicherungen` Versicherungen `shield` · `finanzen` Finanzen `landmark` ·
`bildung` Bildung `graduation` · `familie` Familie & Haustier `users` · `geschenke` Geschenke & Spenden `gift` ·
`bargeld` Bargeld `banknote` · `sonstiges` Sonstiges `dots` · `einnahmen` Einnahmen `income` (kind income) ·
`umbuchungen` Sparen & eigene Konten `repeat` (kind neutral). (The key stays `umbuchungen`; a database with the old
built-in name „Sparen & Umbuchungen" or „Umbuchungen" is renamed at start, a name the owner chose stays.)

### 2.4 Booking (list item)

`GET /api/transactions` items, `bookings` in the category report.

| Field | Type | Notes |
|---|---|---|
| `id`, `account_id` | int | |
| `booking_date` | date | |
| `amount_cents` | int | negative = money out |
| `currency` | string | |
| `counterparty` | string | Third-party name as the bank reports it |
| `merchant` | string\|null | Cleaned merchant name |
| `merchant_key` | string\|null | Stable key (for `?merchant=`) |
| `category_src` | string\|null | `user`, `rule`, … |
| `is_transfer` | 0\|1 | Zwischen deinen Konten |
| `excluded` | 0\|1 | nicht mitgezählt |
| `status` | `booked`\|`pending`\|`reserved` | `pending`/`reserved` = vorgemerkt |
| `note` | string | The owner's note |
| `tags` | string | Stichwörter, comma-separated as stored |
| `tag_list` | string[] | The same, split and trimmed |
| `contract_id` | int\|null | |
| `source` | string | `enablebanking`, `csv`, `manual`, `wallet`, `demo`, … |
| `sender_text` | string | **Third-party text** (the purpose / Verwendungszweck). Show it only under the label „Text des Absenders". |
| `account_name` | string | |
| `account_shared` | 0\|1 | |
| `transfer_account_id` | int\|null | „Zwischen deinen Konten“: the other account of the transfer; `null` when `is_transfer` is 0 or the other side is unknown (SW-12). For a `cash_book` booking: the cash account |
| `transfer_account_name` | string\|null | That account's name (masked like every account name, §2.2); `null` in the same cases. Show „an {name}“ (money out) / „von {name}“ (money in) |
| `cash_book` | bool | A withdrawal the owner's cash account took over (§2.7, SW-02): `is_transfer` stays 0 and the category stays „Bargeldabhebung“ (kind expense), but it counts like „Zwischen deinen Konten“: it is listed under `kind=transfer`, not under `kind=expense`, and is left out of `sum`. `transfer_account_id`/`transfer_account_name` name the cash account. Show it like a transfer: „Auf {transfer_account_name}“, the amount muted without „+“, left out of day sums. `false` for every other booking |
| `emails` | int | Number of linked receipts |
| `split` | bool | The owner split this booking across categories („aufgeteilt", §3.4). Show the split glyph and „aufgeteilt" in the meta line. The booking's own category info below is then only its former category; the parts count instead |
| `part_amount_cents` | int\|null | Only where a list is about one category: in `GET /api/transactions?category=` and the category report's `bookings`. For a split booking the sum of its parts in that category (incl. sub-categories), signed like `amount_cents`; show it as the row amount („Teil von {amount_cents}"). `null` for a booking that is not split, and everywhere else |
| + category info | | §2.3 |

The raw purpose field `purpose`, `raw` and full IBANs are never part of a booking. `counterparty`, `merchant`,
`sender_text` and `note` have every IBAN inside the text masked (`"Miete DE…4931"`), in every response (lists,
detail, contract bookings, category report, CSV import answer).

### 2.5 Event (expected contract booking)

`forecast.upcoming[]`, the source of `overview.upcoming_week[]`.

| Field | Type |
|---|---|
| `date` | date |
| `amount` | int (cents, signed) |
| `name` | string (contract name, the owner's name for it if set) |
| `contract_id`, `category_id` | int / int\|null |
| `category`, `group_key`, `icon` | string |
| `is_salary` | bool |
| `variable` | bool (amount varies) |
| `overdue` | bool (expected earlier, not seen yet) |

`overview.upcoming_week[]` items have exactly: `date, name, amount, contract_id, category_id, category, group_key, icon, is_salary`.

### 2.6 Forecast

`overview.forecast` (or `null` when there are no accounts at all).

| Field | Type | Meaning |
|---|---|---|
| `today` | date | |
| `period` | object | `{start, end, mode, label, label_month, salary_date, days_total, days_left, days_elapsed}`. `label` is the old phrase („bis zum nächsten Gehalt"). `days_left` counts today. |
| `balance` | int | Kontostand Alltagskonten |
| `pending` | int | Vorgemerkte Zahlungen (≤ 0 usually) |
| `income_in` | int | Erwartete Einnahmen bis zum Periodenende |
| `fixed_out` | int | Noch fällige Verträge und Sparraten (positive number) |
| `buffer` | int | Puffer (setting `buffer_cents`) |
| `reserve` | int | Rücklage für Jahresverträge subtracted this period: `reserve_held` when `reserve_in_free` is on, else 0 |
| `reserve_held` | int | What should be put aside **now** for the contracts of `reserve.items` (always computed, also when the switch is off): per contract with amount A, `monthly_share` s and `next_date` d, n = the number of whole periods from the period end until d (the smallest k ≥ 0 with `add_months(period.end, k) ≥ d`); held = 0 when n = 0 (the payment falls into this period and is in `fixed_out` already), else `max(0, A − n·s)`. So the reserve builds up by about s per period until the payment is due and is 0 right after it: „Noch frei“ moves by about −s per period, never by the whole amount (ST-05) |
| `reserve_monthly` | int | The monthly reserve (same as `GET /api/contracts` → `reserve.monthly`); kept for the „So rechnet Kassensturz“ explanation |
| `reserve_in_free` | bool | |
| `free` | int | **Noch frei** = `balance + pending + income_in − fixed_out − buffer − reserve` (the „So rechnet Kassensturz" table sums to it exactly) |
| `per_day` | int | `free / days_left` |
| `pace` | int | Usual flexible spending per day: the spending outside contracts on Alltagskonten of the last 90 days per day, **without one-off big purchases** („Größere Ausgabe“ rule: per category the median of the last 365 days; with ≥ 5 bookings a booking ≥ max(4 × median, 100 €) is unusual, with fewer the comparison with all spending) |
| `pace_excluded` | `{amount: int, count: int}` | The one-off purchases left out of `pace` (cents ≥ 0, how many), e.g. `{amount: 64900, count: 1}` for the MediaMarkt purchase of the demo. Show „ohne einmalige Käufe (649 €)“ when `count` > 0 |
| `spent_variable` | int | Flexible spending in this period so far |
| `usual_rest` | int | The usual flexible spending the forecast assumes from today to the period end (`pace × (days_left − 1)`, ≥ 0). „Übliche Ausgaben bis zum Gehalt" |
| `projected_end` | int | What is expected to be left at the period end: `free − usual_rest` (so the Puffer and the reserve are subtracted, like in `free`) |
| `shortfall` | int | `−projected_end` when negative, else 0 |
| `status` | `ok`\|`tight`\|`short` | Hero status: Reicht / Wenig Spielraum / Es fehlen {shortfall}. `short` when `projected_end < 0`; else `tight` when `projected_end < max(7 × pace, 50 €)`, when `free < 0` (the Puffer is attacked) or while `salary_late` is set; else `ok` |
| `salary_late` | `{expected: date}`\|null | The salary has not come by the 2nd business day after its expected date (`expected`). From that day the Hinweis „Gehalt noch nicht da" appears — exactly then and only for this contract (the salary contract of §2.1: the owner's confirmed salary, else the detected one); another income that is overdue gets „Noch nicht eingegangen". While it is late the period runs on (§2.1): the late salary is not counted in `income_in`; it is expected on `period.salary_date` |
| `period_lowest` | `{balance, date}` | Lowest point until the period end |
| `lowest` | `{balance, date}` | Lowest point over the whole horizon |
| `runway` | `{date, days, horizon_days}` | First day below 0 (`date`/`days` null if never within the horizon) |
| `monthly_net` | int | Average left over per month in the long run („Auf Dauer“): `monthly_in − monthly_out − monthly_savings − pace × 30.44`, where the three sums are exactly those of `GET /api/contracts` (every active shown contract counted with its rhythm, e.g. 12 times a year for a monthly one), so a contract due today counts the same today and tomorrow (ST-01) |
| `curve` | `[{date, balance, events?}]` | Today + 120 days. `events` = `[{name: string, amount: int, is_salary: bool}]`, present only on days with contract bookings. In salary mode the first event with `is_salary: true` lies on `period.salary_date` (a test pins it): place the „Gehalt“ marker by `is_salary`. |
| `upcoming` | Event[] | Expected bookings in the next 30 days |

An expected contract booking that is already there is counted once: a pending (vorgemerkt) booking of an
Alltagskonto in the period, or a booked one without a contract, of the same contract (same merchant, or the same
creditor id and mandate reference), within ±20 % of the amount and inside the contract's grace window
(max(5 days, a quarter of its rhythm)) stands for that expected booking. It then appears in neither `fixed_out`,
`upcoming`, `upcoming_week` nor the `curve` (the vorgemerkt rent is in `pending` only).
| `has_salary` | bool | |
| `accounts` | `[{id, name, balance}]` | The Alltagskonten |

### 2.7 Summary (spending in a date range)

`overview.summary`, and the base of the period report.

| Field | Type |
|---|---|
| `start`, `end` | date |
| `income`, `expenses`, `saved`, `net`, `fixed`, `variable` | int (`net = income − expenses − saved`; `fixed` = expenses from contracts, `variable = expenses − fixed`) |
| `count` | int (number of expense bookings) |
| `savings_rate` | number\|null (percent, one decimal) |
| `groups` | `[{id, key, name, icon, total, fixed, variable, count, categories: [{id, name, total}], merchants: [{name, total}] (≤ 8)}]`, largest first. `fixed` = the group's contract bookings, `variable` = the rest; `fixed + variable = total` |
| `incomes` | `[{id, name, total}]` |

**Bargeld with a cash account (SW-02).** As soon as the owner keeps a visible cash account (an account made by hand
with `type` `cash`, not hidden; the oldest one counts), a withdrawal (category „Bargeldabhebung“, money out) on any
other account booked **on or after the day that cash account was created** is money moved between own accounts
(kind `transfer`): it counts in no Ausgaben, budget, Bilanz, Rückblick, pace or Hinweis — the cash purchases entered
on the cash account count instead. Each such withdrawal (booked, not excluded) is credited **once** to the cash
account's balance by the next evaluation (`transactions.cash_credited`, migration 10); deleting or excluding it later
does not take that back (the owner corrects the cash balance by hand). Withdrawals from before the cash account
existed stay Bargeld expenses. Without a cash account nothing changes. The page explains the rule in the Bargeld setup
and the + sheet. In the booking lists and the detail such a withdrawal carries `cash_book: true` with
`transfer_account_id`/`transfer_account_name` of the cash account (§2.4); `GET /api/transactions?kind=transfer` lists
it, `kind=expense` does not, and it is not in the list's `sum` (§3.4). A withdrawal from before the cash account's
first day has `cash_book: false` and stays under `kind=expense`. So a cash purchase **on the cash account dated before
its first day** is refused (it would count twice: the withdrawal that paid it is still a Bargeld expense):
`POST /api/transactions` answers 400 „Dein Bargeld-Konto gibt es erst seit dem {1. Dez. 2026}. Was du davor bar bezahlt
hast, zählt schon über die Abhebung.“ (RN4-03). The CSV import is held to the same rule: a file imported into the
cash account (`account_id`) with a booking before its first day answers the same 400, and a file that names an IBAN or
a card number never goes into the cash account (§3.15); nothing is stored then. Bookings on other manual accounts are
not affected.

### 2.8 Budget status

`GET /api/budgets` items, `overview.budgets_at_risk[]`, `overview.budgets[]`, category report `budget`.

| Field | Type | Notes |
|---|---|---|
| `category_id` | int | |
| `key`, `name`, `icon`, `group_key` | string | |
| `amount` | int | Budget per period: the amount valid at the period's start (a changed amount applies from the period it was changed in; earlier periods keep theirs). A budget exists from the period that contains its `created_at` on: for a period that ends before that day it is not listed at all (`GET /api/budgets?offset=…`, the Rückblick) (ST-02) |
| `rollover` | bool | Rest in den nächsten Gehaltsmonat übertragen |
| `carry` | int | Carried over from every earlier period since the budget began, **including the period that contains its `created_at`** (negative = overspent before). Each period adds its own amount minus its spending (spending clamped at 0, so a period with only refunds adds its amount, not more); the running carry never goes below minus one period's amount, so `available` is never negative |
| `available` | int | `amount + carry` (≥ 0) |
| `spent` | int | In this period, **≥ 0**: only money that has gone, i.e. bookings dated up to `min(today, period end)` (the cut of the Ausgaben analysis, QA-04); refunds lower it, but never below 0 (D01) |
| `refunded` | int | `max(0, −raw spending)`: when the refunds of the period are larger than its spending, the rest (cents ≥ 0), e.g. a Shopping budget with only a 59,95 € refund: `spent` 0, `refunded` 5995, `left` = `available`. 0 otherwise |
| `left` | int | `available − spent` |
| `projected` | int | `spent` + the usual spending outside contracts per day (last 90 days before the period, bookings of a contract and one-off big purchases – the „Größere Ausgabe“ rule, as for the pace – left out) × days left + the contract payments of the category still expected in the period + the **future-dated bookings** of the category in the period (e.g. vorgemerkte direct debits with a later date; they are in `projected` only, never in `spent`, QA-04) |
| `per_day` | int | What may still be spent per remaining day: `max(0, available − spent − expected) / remaining days`, where `expected` = the contract payments of the category still expected in the period and its future-dated bookings (as in `projected`), so the room per day leaves space for them (ST-16; 0 for a past period or when nothing is left). A future-dated booking of a contract's merchant within ±20 % stands for that expected payment (it is counted once) |
| `ratio` | number | `spent / available` |
| `state` | `ok`\|`warn`\|`over` | `over` when `spent > available`; else `warn` when `ratio ≥ 0.8` („fast aufgebraucht") or when the projection is clearly over („wird knapp": `projected > available × 1.10` and `projected − available ≥ 20 €`, and in the first 7 days of a period only when more than half of `available` is already spent); else `ok` |
| `nested_in` | int\|null | A sub-category budget whose main category has a budget too: that main category's id (its budget already contains this spending and amount). `null` for a budget that stands on its own. **Leave nested budgets out of every sum** (or use `GET /api/budgets` → `total`). |

One rule for refunds everywhere (D01): `spent`, `left`, `per_day`, `ratio`, `state` and `projected` use the clamped
`spent`, and `GET /api/budgets` → `total` sums the same clamped values over the top-level budgets, so
`total.left == Σ items.left` (top-level) and `overview.budgets_left` equals it.

### 2.9 Contract

`GET /api/contracts` items and `GET /api/contracts/{id}`.

| Field | Type | Notes |
|---|---|---|
| `id` | int | |
| `name` | string | The owner's name for it (`user_name`) if set, else the detected one |
| `merchant_key` | string\|null | |
| `account_id` | int\|null | |
| `account_name` | string\|null | |
| `account_shared` | bool | |
| `direction` | `out`\|`in` | |
| `interval`, `interval_label` | string | §5.2. **Effective**: the owner's `user_interval` when set, else the detected rhythm |
| `amount_cents` | int | Per payment, signed. **Effective**: the owner's `user_amount_cents` when set, else the detected amount: the median of the last three payments. After a price increase of an outgoing contract (the latest `price_history` entry is an increase) it is the new price at once (the median of the payments since the change), so it matches `price_increase.new`; a price cut or a change of an income waits for the median |
| `interval_auto`, `amount_auto` | string / int | The detected (or, for a contract added by hand, the entered) rhythm and amount, also while the owner corrected them (SW-04) |
| `user_interval` | string\|null | The owner's correction of the rhythm (an interval key of §5.2), `null` = detected |
| `user_amount_cents` | int\|null | The owner's correction of the amount per payment, signed like the contract, `null` = detected. Detection never overwrites `user_*` values; every evaluation (forecast, budgets, Rücklage, monthly sums, letter) uses the effective values |
| `monthly`, `yearly` | int | Cost per month / year (positive), from `amount_cents` |
| `variable` | 0\|1 | |
| `first_date`, `last_date`, `next_date` | date\|null | A contract added by hand has no bookings: once its `next_date` has passed, it moves to the next date of its rhythm (at creation and with the daily refresh), so it never stays „Erwartet am …" in the past |
| `due_day` | int\|null | Nominal day of month (before weekend shifts). Contracts added by hand keep the day as entered |
| `occurrences` | int | |
| `status` | `active`\|`overdue`\|`ended` | |
| `is_salary` | bool | Effective: the owner's answer (`user_salary`) wins over the detection |
| `user_salary` | int\|null | `null` = detected, 1 = owner said salary, 0 = owner said not |
| `user_state` | `""`\|`confirmed`\|`ignored`\|`cancelled` | `ignored` = „Das ist kein Vertrag" |
| `cancelled_at` | date\|null | The day the owner marked it as cancelled (`user_state` `cancelled`); `null` otherwise. Read-only; it fixes the cancelled contract's end (§3.8) |
| `user_name` | string\|null | |
| `user_category_id` | int\|null | |
| `notice_kind` | `monthly`\|`term_end`\|`min_term`\|`custom`\|null | Kündigungsfrist preset (§3.8) |
| `cancel_notice_days` | int\|null | |
| `term_end` | date\|null | As entered |
| `effective_term_end` | date\|null | The term end rolled forward in 12-month steps (see §3.8); for a cancelled contract the end its cancellation was in time for (it does not roll on, also once it has passed) |
| `cancel_by` | date\|null | „Spätestens kündigen am" |
| `cancel_text` | string\|null | `monthly` (and `min_term` after its minimum term): `"jederzeit, mit 1 Monat Frist"`; `custom` with notice days and **no** term end: `"jederzeit, mit {n} Tagen Frist"` („1 Tag“ singular; `cancel_by` stays null, ST-19) |
| `provider_email` | string\|null | |
| `provider_address` | string\|null | Multi-line text |
| `price_history` | `[{date, old, new}]` | Signed amounts per payment |
| `price_increase` | `{old, new, date, diff, per_month, per_year}`\|null | Latest increase within 365 days (outgoing only; `old`/`new`/`diff` per payment, positive) |
| `price_notice` | `{date, sender_domain, subject_text}`\|null | A price change **announced by e-mail** (a receipt mail of kind `price_change` from the last 60 days whose sender matches this contract, the same match as the Hinweis „Preisänderung angekündigt", §2.10; the latest one). `date` = the mail's date; `sender_domain` and `subject_text` exactly as for booking receipts (§3.4: only the domain, never the address; the subject as third-party text, ≤ 120 characters). Show it on the contract page under `?focus=preis` („Per E-Mail angekündigt am {date}", then `subject_text` under „Betreff (Text des Absenders)"). `null` when there is none |
| `reserve` | bool | Counted in the Rücklage für Jahresverträge |
| `note` | string | |
| `manual` | 0\|1 | Added by hand (can be deleted) |
| `created_at`, `updated_at` | timestamp | |
| + category info | | §2.3 |

`GET /api/contracts/{id}` adds `bookings: [{id, booking_date, amount_cents, sender_text}]` (all, newest first) and
`upcoming: [date]` (≤ 6 next expected dates within 370 days). A **cancelled** contract (`user_state` `cancelled`) lists
no date after its `effective_term_end`, and none at all when it has no term end (e.g. „Monatlich kündbar") or once that
end has passed; the forecast (§2.6, `overview.upcoming_week`) leaves out the same payments. A contract that is not
cancelled renews, so its dates go on past `effective_term_end`.

**Detection keeps the owner's settings.** A detected contract that is not found again (its bookings were excluded,
its account was deleted) is deleted only when it carries nothing the owner set. With any of `user_state`, `user_name`, `note`,
`user_category_id`, `user_salary`, `cancelled_at`, `provider_email`, `provider_address`, `term_end`, or a
`notice_kind`/`cancel_notice_days` other than the automatic „monthly, 30 days" start of a subscription
(„Streaming & Abos"), its `status` becomes `ended` instead; a later detection of the same direction, merchant and
rhythm takes the same row (same `id`, name, note, notice settings) up again. The detected contracts of a **hidden
account** are not touched at all while it is hidden (detection does not see its bookings, their links stay):
`GET /api/contracts` (items and sums), `reserve`, the forecast, budgets, Hinweise and the Rückblick leave them out
until the account is shown again, and then they carry on with the same `id`. `GET /api/contracts/{id}` still answers
for them. Contracts added by hand (`manual: 1`) are listed as before.

**The salary is followed month by month** (detection, before any grouping by amount). One rule decides what is the
same salary from the same payer: it comes around the same day every month, at its level (what its normal months
bring). An amount far from that level is a one-off until it repeats; then it is the salary's new level:

| Amount against the level | One-off | Lasting: the new level |
|---|---|---|
| Less than half | A bonus or an Erstattung beside the salary: never the salary; the salary is still expected | At least a fifth of the level, and it repeats (±25 %): two months in a row instead of the salary (Elternteilzeit), or the first months of the salary (Azubi months before the Übernahme). `price_history` shows the change |
| More than 25 % above | A bonus month (Weihnachtsgeld in the salary booking, also split over two months): it is the salary, `amount_cents` leaves it out | Three months in a row (Teilzeit to Vollzeit, Übernahme): `amount_cents` follows from the third month, `price_history` dates the change to the first |

In detail: from one salary booking the next is expected one month later. Of the payer's bookings within ±7 days of
that day that bring at least half of the salary's level (the smaller of the last salary and the median of the last
three; that median leaves out the bookings at the start that are not part of the salary, see below, so one bonus
month does not raise the bar and an Erstattung before the first salary does not lower it), the one whose amount is
closest to the previous salary is the salary, however much larger it is (Weihnachtsgeld in it); of two that are
equally close (within ±1 %, at least 5 cents) the one nearer the expected day, then the earlier one. A smaller booking
in that window (a bonus of 1.000 € a week before a salary of 3.000 €, an Erstattung) is not the salary, not even while
that month's salary has not come: then the salary is still expected (`salary_late`, §2.6) and the period does not
start. A month without such a booking takes one up to 14 days away whose amount is within ±25 % (a salary that came
late). A month without either takes its smaller booking of at least a fifth of the level (the one nearest the expected
day) when the month after confirms the drop, once that month's expected day has come: within ±7 days of it a booking
within ±25 % of the smaller one, and within ±14 days of it none of half the level or more. So after a lasting drop
the salary of the first reduced month still counts as missing (`salary_late`) until the second reduced one comes, and
from then on both are the salary; a bonus a week before the next salary day confirms nothing while that salary has not
come. A month without any of these is skipped.
Bookings at the start of the salary that bring less than half of its median are not part of it (an Erstattung of
150 € a month before the first salary, a first partial month of a third) unless the next salary repeats the amount
(±25 %) and it brings at least a fifth of the median (Azubi months); a first partial month of half the salary or more
is part of it as well. The salary's `amount_cents` is the median of its last three normal months: a month more than
25 % above the median of the last twelve is a bonus month, unless three or more such months come in a row (a raise;
among them a month more than 25 % above their own median is still a bonus month). The payer's other bookings (an
extra payment at an older salary amount, a booking on a second account, a separate Weihnachtsgeld, a bonus, a
second part) never join or start the salary contract: they become a contract of their own (`is_salary` false) only
when they recur at least 3 times on their own rhythm. A payer whose booking days lie 20 days apart or less (weekly
wages) keeps the grouping by amount.

### 2.10 Insight (Hinweis)

`GET /api/insights`, `overview.hints[]`, `overview.insights[]`, `POST /api/insights/{id}/restore`.

| Field | Type | Notes |
|---|---|---|
| `id` | int | |
| `type` | string | Stored type (§5.6) |
| `kind` | string | Push kind (§4); use this to group, filter and pick an icon |
| `severity` | `alert`\|`warn`\|`good`\|`info` | |
| `title` | string | **Fixed wording** without third-party names („Teurer geworden", „Kontostand unter 3.500 €") |
| `subject` | string | The counterparty, merchant, contract, account or goal it is about (≤ 40 characters, may be `""`). Render it as data („Betrifft: Netflix"), never inside the title sentence. |
| `body` | string | One or two German sentences, **the answer first** (the list clamps it to two lines). Dates in a body are written „13. Dez." (the year only when it is not the current year, „13. Dez. 2027"), never „13.12.2026" and never relative („morgen": bodies are stored). Whole-euro amounts where the body compares („sonst meist um 40 €") |
| `date` | date | |
| `dismissed` | bool | |
| `data` | object | Ids and numbers only: `contract_id`, `transaction_ids`, `account_id`, `goal_id`, `connection_id`, `category_id`, `email_id`, `month`, `amount_cents`, `salary`, and for „Doppelt abgebucht?" `merchant_key` (`[a-z0-9]`, ≤ 40), `start`, `end` (dates) (any subset). „Preisänderung angekündigt" (from a receipt mail) has `email_id`, plus `contract_id` when the mail's sender is one of the contracts (see below) |
| `url` | string | The app route it opens (§2.3 of the design spec): `#/vertraege/{id}` (price: `?focus=preis`), `#/buchungen?merchant={key}&start={d1}&end={d2}` („Doppelt abgebucht?": both bookings are listed; without a merchant key `#/buchungen?tx={first id}`), `#/buchungen?tx={id}`, `#/ausgaben/budgets`, `#/ausgaben/rueckblick/{YYYY-MM}`, `#/konten/{id}`, `#/konten/ziel/{id}`, `#/konten/verbindungen?edit={id}`, `#/start/prognose`, or `#/start/hinweise` |

Order: newest first, then by severity (alert, warn, good, info).

Body wording (titles stay fixed; a stored Hinweis gets the new body at the next re-evaluation):

| Hinweis | Body |
|---|---|
| Kündigungsfrist läuft ab | „Bis {13. Dez.} kündigen, sonst verlängert sich der Vertrag." |
| Budget wird knapp | „{over} über Plan, wenn du so weitermachst. Noch {left} übrig bis zum Gehalt." (calendar mode „… bis Monatsende.", Stichtag mode „… bis {day}.") Both amounts in whole euros like the budget rows („6 € über Plan … Noch 160 € übrig …"); a positive amount under 1 € reads „weniger als 1 €". The other budget bodies („Budget fast aufgebraucht", „Budget überschritten") use whole euros the same way |
| Größere Ausgabe | „{amount} für {Kategorie} – sonst meist um {typical, whole euros}." when compared within the category (≥ 5 bookings in the last 365 days); with fewer, compared with all spending (ST-11): „{amount} für {Kategorie} – deine Ausgaben liegen sonst meist um {typical}." The same rule leaves such one-off purchases out of `forecast.pace` (§2.6) |
| Dein {Monat} im Rückblick | „Rein {income}, raus {expenses}, gespart {saved}." (whole euros; the words of the Rückblick tiles) plus „Am meisten ging für {Gruppe} drauf." |
| Doppelt abgebucht? | „Zweimal {amount}, am {d1} und {d2}. Ist eine davon falsch, hol sie bei deiner Bank zurück – bei einer Lastschrift geht das 8 Wochen lang." |
| Preisänderung angekündigt | „Für diesen Vertrag wurde per E-Mail eine Preisänderung angekündigt. Bis die neuen Preise gelten, darfst du meist kündigen." (no contract match: „Ein Anbieter hat per E-Mail eine Preisänderung angekündigt. Bis die neuen Preise gelten, darfst du meist kündigen.") |

**„Preisänderung angekündigt"** (`type` `price`, `kind` `price`, from a stored receipt mail of kind `price_change`):
when exactly one outgoing, not ended contract matches the mail's sender (its display name, merchant hint or the
company part of its domain against the contract's merchant key, name or the owner's name for it), the Hinweis is
about that contract: `subject` = the contract's name, `data` = `{contract_id, email_id}`, `url` =
`#/vertraege/{id}?focus=preis`, `body` „Für diesen Vertrag wurde per E-Mail eine Preisänderung angekündigt. …".
Otherwise (no match, or several contracts match) it keeps the general form: `subject` = the sender's display name
or, when that is empty or an address, only its domain (never the address), `data` = `{email_id}`, `url` =
`#/start/hinweise`.

**„Bankfreigabe bald erneuern"** (`type`/`kind` `consent_expiry`, security-model §3.4): appears when an Enable
Banking consent (`connections.consent_until`) ends within 14 days — exactly the window in which the connection
reports `renewal_allowed: true` — and becomes „Bankfreigabe abgelaufen" (`severity` `alert`) after the end.
`subject` = the connection's name, `data` = `{connection_id}`, `url` = `#/konten/verbindungen?edit={id}`. It is
pushed once with the always-on kind `consent_expiry` (§4) and disappears by itself after the renewal.

### 2.11 Goal (Sparziel)

| Field | Type | Notes |
|---|---|---|
| `id` | int | |
| `name` | string | ≤ 60 |
| `icon` | `plane`\|`house`\|`car`\|`gift`\|`heart`\|`target` | |
| `target` | int | cents |
| `saved` | int | The linked account's balance when `account_id` is set, else `saved_manual` |
| `saved_manual` | int | The amount entered by hand (kept when an account is linked) |
| `account_id`, `account_name` | int\|null, string\|null | Linked account („Auf einem Konto") |
| `deadline` | date\|null | Last day of the deadline month |
| `deadline_month` | `YYYY-MM`\|null | |
| `created_at` | date | |
| `progress` | number | `min(1, saved/target)`, 4 decimals |
| `months_left` | int\|null | With a deadline: whole months from this month to the deadline month, both counted, at least 1; **0** when the deadline month lies before this month and the goal is not reached (`overdue`) |
| `per_month_needed` | int\|null | With a deadline: `ceil(max(0, target − saved) / months_left)`; `null` when `overdue` |
| `expected_now` | int\|null | With a deadline: `target × elapsed/total` days from `created_at` to the deadline (the meter tick) |
| `status` | `done`\|`on_track`\|`behind`\|`open`\|`overdue` | `done` when `saved ≥ target`; `open` without a deadline; `overdue` when the deadline month lies before this month (QA-10: „Frist vorbei“, no rate); `on_track` when `saved ≥ 0.95 × expected_now`; else `behind`. A deadline in this month keeps a rate |
| `archived` | bool | |
| `sort` | int | |

### 2.12 Job

`POST /api/connections/{id}/sync`, `GET /api/jobs`, `GET /api/jobs/{id}`, `connection.job`, `overview.jobs[]`.

| Field | Type | Notes |
|---|---|---|
| `id` | string | |
| `title` | string | „DKB aktualisieren" |
| `status` | `running`\|`done`\|`error`\|`needs_user`\|`cancelled` | |
| `log` | string[] | Last ≤ 8 progress lines („Lade DKB Girokonto ··5678 …") |
| `result` | object\|null | When done: counts (`buchungen_neu`, `konten`, `auswertung`). When the run did not contact the bank (the bank allows 4 accesses per 24 hours, security-model §3.4): `{buchungen_neu: 0, text}` with the fixed sentence „Gerade aktualisiert." or „Die Bank erlaubt 4 Abrufe am Tag. Der nächste geht ab {HH:MM} Uhr." (also the last `log` line); the job is `done` and the connection keeps its status |
| `error` | string\|null | Always a fixed German sentence; show it as is |
| `error_kind` | string\|null | §5.4; null while running or when done |
| `attempts_left` | null | Always null (no read-only connector reports login attempts) |
| `connection_id` | int\|null | |
| `started_at`, `finished_at` | number\|null | Unix seconds |

A job **never asks anything**: there is no prompt, no code, no TAN, and no `/answer` endpoint
(security-model §3.2). Polling a job must not send the activity header.

### 2.13 Connection (Bankverbindung)

`GET /api/connections` items. Only Enable Banking connections exist. Demo data has no connection here.

| Field | Type | Notes |
|---|---|---|
| `id` | int | |
| `type` | `"enablebanking"` | |
| `name`, `label`, `bank` | string | `bank` e.g. „DKB" |
| `status` | `new`\|`ok`\|`error`\|`needs_login` | Raw status |
| `status_kind` | `running`\|`setup`\|`auth_needed`\|`error`\|`new`\|`ok` | **Use this for the status line** (§5.5) |
| `error_text` | string\|null | Friendly German line for the status (`last_error`, or the text of `status_kind`) |
| `last_sync_at` | timestamp\|null | |
| `last_error` | string\|null | Fixed German text |
| `auto_sync` | bool | Automatisch abrufen (this connection's own switch) |
| `auto_hours` | number\|null | The rhythm of unattended fetches in hours: the setting `sync_hours` (6, 12 or 24), else 6. `null` when automatic fetching is off for all connections (setting `auto_sync: false`); this connection's own `auto_sync` is separate |
| `created_at` | timestamp | |
| `needs_authorization` | bool | true (Enable Banking needs a consent) |
| `setup_complete` | bool | `kassensturz bank` finished on the Mac. When false: show „Einmal am Mac einrichten." and the command `kassensturz bank` separately in the shared command block, never inside the sentence. |
| `valid_until` | timestamp\|null | Consent expiry („Freigabe gültig bis …") |
| `consent_max_days` | int\|null | The longest consent this bank gives Kassensturz, in days: the bank's `maximum_consent_validity` from Enable Banking's bank list, recorded when the last consent was started, capped at the 180 days Kassensturz asks for. `null` until a consent was started with this version, or when the bank list did not say. For the text „gilt höchstens {n} Tage" (fall back to 180 when `null`). Readable while the vault is locked |
| `renewal_allowed` | bool | Show „Erneuern" **only** when true (no consent, or it ends within 14 days) |
| `accounts` | `[{id, name, type, balance_cents, shared, holders, include_liquid, include_networth, hidden}]` | flags as 0/1 |
| `job` | Job\|null | The running sync, if any |

---

## 3. Endpoints

### 3.1 Health, auth, sessions and Notfall-Sperre

#### `GET /api/health`
No login. → `{"ok": true}`. Answered even in blocked mode.

#### `GET /api/auth/state`
No login, no activity header. Answered even in blocked mode.
→ `{setup: bool, logged_in: bool, locked: bool, blocked: string|null, test_instance: bool, demo_password: string|null}`
- `setup`: a password exists. `logged_in`: this browser has a valid session (false while `blocked`).
  `locked`: that session is idle-locked (§1.5).
- `demo_password`: only on a test instance whose password is the public demo password (`"kassensturz-demo"`);
  show it on the login form. Otherwise `null`.
- Nothing else, on purpose (security-model §3.6): read `demo`, `has_data`, `intro_seen` from `GET /api/onboarding`
  after login (§3.13); the vault state is `unlocked` in `GET /api/overview`.

#### `POST /api/auth/setup`
Dev mode only. Body `{password: string}` (JSON, ≤ 4 KB). Sets the first password and logs in (cookie). → `{ok: true}`.
Errors: **403** in mac mode („Das Passwort legst du am Mac fest: Terminal → kassensturz setup") and on the test instance
(its password is fixed, see `demo_password`); 400 password policy (at least 12 characters, at most 1024, not one of
the 10,000 most common passwords, without „kassensturz"); 401 `"Es ist bereits ein Passwort gesetzt."`; 415, 413, 429.

#### `POST /api/auth/login`
No login. Body `{password}`. → `{ok: true}` + cookie (a session the browser had before ends). The password entry counts as
step-up for 120 s. Errors: 401 `"Falsches Passwort."`; 401 „Zu viele Fehlversuche. Bitte N Sekunden warten." (throttle
per device; 60 failures per 15 minutes overall); 415 (not JSON), 413, 429 (too many password checks queued).
After 10 failed or refused attempts within 15 minutes the owner's devices get the push `failed_logins`.

#### `POST /api/auth/unlock`
Needs the (idle-locked or not) session cookie. Body `{password}`. → `{ok: true}`; the session is open again and the
entry counts as step-up. Errors: 401 `{detail, login: true}` (no session: log in instead), 401 `{detail}` wrong password
or throttled, 415, 413, 429.

#### `POST /api/auth/confirm`
Step-up. Needs an open (not idle-locked) session. Body `{password}`. → `{ok: true, valid_seconds: 120}`.
Errors: 401 `{login: true}`, 401 `{locked: true}` (use unlock instead), 401 `{detail}` wrong password or throttled.

#### `POST /api/auth/lock`
Locks this browser's own session at once, exactly like the idle lock (§1.5 step 3). CSRF header like every POST; no
body; no step-up (it only protects); never sends or needs the activity header. → `{ok: true}`, always: also when the
session is already locked (nothing changes) and when there is no session (nothing to lock). Afterwards every data
request answers 401 `{locked: true}` until `POST /api/auth/unlock {password}`. Other sessions, the cookie and the push
devices stay as they are. Blocked mode answers 503/423 like any other path (§1.4).

#### `POST /api/auth/logout`
→ `{ok: true}`; ends this session (and the push devices it added), deletes the cookie, `Clear-Site-Data`.

#### `POST /api/logout-everywhere`
„Überall abmelden" (no step-up). Body `{rotate_wallet?: bool}` (default `true`: the Apple-Pay link stops working;
the switch „Apple-Pay-Link beenden", default on). → `{ok: true, wallet: "rotated"|"kept"}`. `rotated` means the
link was **ended** (OWN-02): no new hidden link is made, `GET /api/wallet` then has `has_link: false` and `revoked_at`
set; the owner makes a new one with „Link erstellen“ when he needs it. Ends **every** session
and removes **every** push device; deletes the cookie; `Clear-Site-Data`. 400 for another key or a non-boolean.
**Test instance:** always **403** `{detail: "In der Testversion ausgeschaltet. In deinem Kassensturz am Mac meldet das
alle Geräte ab."}` (the public test copy is shared by many visitors; one must not log out the others). Nothing changes.

#### `POST /api/password`
Always **403** `{detail: "Am Mac ändern: Terminal → kassensturz passwort"}`. The page shows that text instead of a form.

#### `GET /api/sessions`
The session list (Einstellungen › Sicherheit), most recently used first.
→ `[{id: string (16 hex), label: string, device: string|null, created: timestamp, last_used: timestamp, locked: bool, current: bool}]`
- `label`: a coarse name from the browser („iPhone · Safari", „iPhone · Home-Bildschirm", „Mac · Safari", „Gerät").
- `device`: the pinned Tailscale device name (mac mode), else `null`.
- `current`: this browser's session. Show „Dieses Gerät".
- **Test instance:** the list holds only this browser's own session (`current: true`), never another visitor's.

#### `DELETE /api/sessions/{id}`
„Abmelden" for one session (no step-up). → `{ok: true, current: bool}`; when `current` is true, it was this browser's
session: the answer carries `Clear-Site-Data` and deletes the cookie; wipe and show the login form. 404
`"Sitzung nicht gefunden."`. The session's push devices are removed with it. **Test instance:** only the caller's own
session id is accepted; any other id answers 404 `"Sitzung nicht gefunden."` and ends nothing.

#### `POST /api/emergency`
**Notfall-Sperre** from any signed-in device (no step-up; also from an idle-locked session). Body: none.
→ 200 `{steps: {...}, bank_pending: bool, since: timestamp, detail: string}` with `Clear-Site-Data` and the cookie deleted.
Every step reports its own result:

| Step | Values | Show |
|---|---|---|
| `bank` | `revoked` · `no_session` · `none` · `not_revoked` | „Bankfreigabe beendet" · „Es bestand keine Bankfreigabe" · (nothing) · **„Bankfreigabe konnte nicht beendet werden"** with the two ways to finish: password form (`POST /api/emergency/bank`) or „Application im Control Panel von Enable Banking löschen" |
| `sessions` | `ended` · `failed` | „Alle Anmeldungen beendet" |
| `push` | `removed` · `failed` | „Alle Geräte für Mitteilungen entfernt" |
| `wallet` | `rotated` · `failed` | „Apple-Pay-Link beendet (der alte funktioniert nicht mehr)" — `rotated` = the link was ended, no new one exists until the owner makes one (OWN-02) |
| `vault` | `locked` | „Tresor gesperrt" |
| `keychain` | `deleted` · `absent` · `unavailable` · `failed` | „Schlüssel aus dem Schlüsselbund gelöscht" · „Kein Schlüssel im Schlüsselbund" · (nothing) · „Schlüssel ließ sich nicht löschen" |
| `remote_lock` | `set` · `failed` | „Kassensturz auf allen Geräten gesperrt" · „Die Sperre ließ sich nicht setzen"; the command `kassensturz entsperren` comes separately in the shared command block |

`bank_pending` is true exactly when `bank` is `not_revoked`. Afterwards every request gets **423**
`{blocked: "remote_lock"}` (§1.4). Keep the result in memory to show it; it cannot be fetched again over the network.
**Test instance:** always **403** `{detail: "In der Testversion ausgeschaltet. In deinem Kassensturz am Mac beendet die
Notfall-Sperre sofort alle Anmeldungen."}`; nothing is locked (a Render copy cannot run `kassensturz entsperren`, and
one visitor must not lock out all the others). `GET /api/auth/state` stays unblocked. Show the explanation instead of
the button.

#### `POST /api/emergency/bank`
Only while the Notfall-Sperre holds and its bank step failed. **No session needed** (they all ended); needs the CSRF
header. Body `{password}` (≤ 4 KB). Kassensturz unwraps the key, ends the consent at Enable Banking and drops the key
again; it creates no session. → 200 `{bank: "revoked"|"no_session", detail}`; **502** `{bank: "not_revoked", detail}`
(Enable Banking not reachable; `detail` names the Control Panel as the other way); 401 wrong password or throttled;
**409** `{detail: "Es gibt keine Bankfreigabe, die noch beendet werden muss.", bank: null}` when there is nothing to
finish (or no lock). **Test instance:** always **403** with the same `detail` as `POST /api/emergency` there.

#### `GET /api/emergency`
The last Notfall-Sperre, for the Sicherheit page once Kassensturz is unlocked again.
→ `{last: {since, by: "app"|"terminal", steps: {...as above}, bank_pending: bool, bank_finished_at: timestamp|null,
lifted_at: timestamp|null}|null, history: [{at, by}]}` (`history`: the last 10).

#### Terminal commands (for texts on the Sicherheit page)
`kassensturz passwort` (change), `kassensturz reset-password` (forget; the vault is deleted), `kassensturz
auto-entsperren an|aus` (vault key in the login keychain for unattended syncing after a restart), `kassensturz notfall`
(Notfall-Sperre from the Mac), `kassensturz entsperren` (lift it; new vault key; the bank consent must be given again),
`kassensturz check` (self-check), `kassensturz export [datei] [--jahr 2026]` (CSV, unencrypted), `kassensturz sicherung`
(encrypted backup now), `kassensturz wiederherstellen <datei>` (restore a backup), `kassensturz setup`, `kassensturz geraete
[hinzufuegen | entfernen <name>]` (devices that may open Kassensturz), `kassensturz bank` (bank access),
`kassensturz umstieg erledigt` (tick off the migration to-dos), `kassensturz yahoo einrichten` (Yahoo receipts: the app
password only here, §3.20), `kassensturz yahoo status`, `kassensturz yahoo jetzt`, `kassensturz yahoo entfernen`.
`kassensturz --help` lists them all.

### 3.2 Übersicht

#### `GET /api/overview`
Everything the Übersicht needs in one call. **The caps of design-spec §1.2 are enforced here.**

| Field | Type | Notes |
|---|---|---|
| `today` | date | |
| `has_data` | bool | Any account exists. false → empty state „Noch keine Konten". |
| `demo` | bool | Sample data loaded |
| `test_instance` | bool | |
| `forecast` | Forecast\|null | §2.6; null without accounts |
| `summary` | Summary\|null | §2.7 for the running period up to today. Its `expenses` equals `GET /api/analysis/period?offset=0` → `expenses`. |
| `attention` | `[{id: int, name: string, bank: string, status: string, status_kind: string, error: string\|null, last_sync_at: timestamp\|null}]` | Connections whose `status_kind` is `auth_needed`, `error` or `setup` (attention rows). `error` = the connection's `error_text`; `last_sync_at` = its last successful fetch (for „Umsätze seit 3 Tagen nicht aktualisiert."), `null` when never |
| `upcoming_week` | Event-lite[] | **≤ 5**, from today to today + 6, sorted by date (§2.5) |
| `upcoming_week_count` | int | All events in that window |
| `upcoming_week_sum` | int | Their sum (signed) |
| `hints` | Insight[] | **≤ 2**, the most important: security warnings (`consent_expiry`, `new_creditor`, `mini_transfer`) first, then by severity (alert, warn, good, info), newest first within each |
| `hints_count` | int | All undismissed Hinweise („Alle {n}") |
| `budgets_at_risk` | BudgetStatus[] | **≤ 2**, state `over` first, then `warn` |
| `budgets_count` | int | All budgets (section shown only when > 0) |
| `budgets_ok_count` | int | Budgets with state `ok` |
| `budgets_left` | int | Σ `left` over the budgets that stand on their own (`nested_in` null), so no booking counts twice; equals `GET /api/budgets` → `total.left` |
| `liquid` | `{total, accounts: [{id, name, type, balance, shared, connection_status, connection_last_sync_at}]}` | Alltagskonten (visible, `include_liquid`) |
| `goal_top` | Goal\|null | Not archived, not done; earliest deadline, else highest progress |
| `setup` | object | `{has_real_account: bool, salary_confirmed: bool, salary_candidate: {contract_id, name, amount, day}\|null, dismissed: bool}` (Einrichten) |
| `last_sync_at` | timestamp\|null | Latest sync over real connections (null in demo) — the trust line |
| `connections_count` | int | Real connections |
| `unlocked` | bool | Vault unlocked |
| `jobs` | Job[] | Running jobs |
| `accounts` | Account[] | All accounts (older pages) |
| `insights` | Insight[] | ≤ 8 (older pages) |
| `budgets` | BudgetStatus[] | All budgets of the running period (older pages) |
| `emergency` | object\|null | As in `GET /api/wealth` |
| `security` | `{red: [{id, title, detail, fix, command}]}` | Red self-check results (§3.19): open migration to-dos (`migration`), a Notfall-Sperre whose bank step is unfinished (`emergency`). Show each as a banner on the Übersicht with `fix` (and `command` as copyable monospace text when not null); it cannot be dismissed in the app. Empty list = nothing to show. |

`salary_candidate.day` is the day of month the salary usually arrives. The candidate is the effective salary
contract with the highest amount.

### 3.3 Accounts

#### `GET /api/accounts`
→ Account[] (§2.2), all accounts including hidden ones, ordered by `sort`, `id`.

#### `POST /api/accounts`
Manual account („Bargeld", „Konto von Hand anlegen").
Body: `{name: string (1–60), type?: account type (default "cash"), institution?: string (≤ 60, default ""), balance?: amount text, shared?: bool, holders?: string, iban?: string}`.
→ `{id}`. Without `institution` the account has none (`""`; show e.g. „Von Hand angelegt"). Errors 400 (name, type,
unparseable balance, an `iban` that is not a string); **403** on the test instance when an `iban` is given
(„In der Testversion lassen sich keine Konten mit IBAN anlegen …").

#### `PATCH /api/accounts/{id}`
Only these keys; any other key → 400 `"Dieses Feld lässt sich hier nicht ändern."`

| Key | Type | Rule |
|---|---|---|
| `name` | string | 1–60 after trimming |
| `type` | string | account type |
| `include_liquid`, `include_networth`, `hidden`, `shared` | bool (or 0/1) | |
| `holders` | string | ≤ 120 |
| `sort` | int | 0 … 1,000,000 |
| `low_balance_cents` | int ≥ 0 \| null | Kontowecker: `null` = global setting, `0` = off |
| `balance` | amount text (a JSON number counts as euros) | **Manual accounts only** (400 for a connected account) |

→ `{ok: true}`. Errors 400, 404 `"Konto nicht gefunden."`.

#### `DELETE /api/accounts/{id}`
Deletes the account **and its bookings**. → `{ok: true}`. **Step-up** (403 `{step_up: true}`) when the account has bookings.

#### `GET /api/accounts/{id}/history?days=90`
Balance history of one account (SW-06, the line on the account page). `days` 30–365 (default 90; outside → clamped).
→ `{points: [{date: date, balance: int}]}`, oldest first, one point per day from `today − days` up to today. Computed
from the current balance minus the booked bookings after each day (the rule of the Vermögen history; vorgemerkte
bookings are ignored), so the last point equals `balance_cents` and the difference between two days equals the
booked bookings in between. An account without a balance → `{points: []}`. 404 `"Konto nicht gefunden."` for an
unknown or hidden account.

### 3.4 Bookings and Stichwörter

#### `GET /api/transactions`
Query (all optional):

| Param | Meaning |
|---|---|
| `q` | Text search (merchant, counterparty, purpose, note, tags, and the name of the booking's category and of its main category: „Restaurant“ finds the Restaurant bookings), or an amount to match the absolute amount: `49,99`, `1.234,56`, `−12,49` (also with `-`), `12,49 €`; a whole number (`2051`) matches the amount or the text. The text search **ignores letter case, umlauts and accents** („MÜNCHEN“, „münchen“ and „muenchen“ find the same; „öko“ finds „Ökomarkt“). It sees the texts **as every answer shows them, IBANs masked** („DE…2051", security-model §3.23): searching for the digits of a masked IBAN finds nothing, its last four digits do. `%` and `_` are searched literally |
| `account` | Comma-separated account ids, or `shared` (Gemeinschaftskonten) / `private` |
| `category` | Category id; a main category includes its sub-categories |
| `start`, `end` | Date range (booking date) |
| `kind` | `income`, `expense`, `transfer`, `pending`, `excluded`, `uncategorized`. The same rule as the reports (ST-15): `expense` = not „Zwischen deinen Konten“ and a category of kind expense (refunds in expense categories included, so `sum` is −Ausgaben; a Kreditkartenabrechnung counts as expense, as in the reports; a withdrawal the cash book took over, `cash_book`, §2.7, does not); `income` = not a transfer and a category of kind income; `transfer` = „Zwischen deinen Konten“, a category of kind neutral (Sparen & eigene Konten, e.g. a Sparplan) or a withdrawal the cash book took over (`cash_book: true`) |
| `contract` | Contract id |
| `merchant` | `merchant_key` (with `start`/`end` this lists e.g. both bookings of „Doppelt abgebucht?") |
| `tag` | **Stichwort**: exact, case-insensitive match against one comma-separated element, trimmed. `tag=hochzeit` finds „Urlaub Kreta, Hochzeit"; `tag=Urlaub` does not find „Urlaub Kreta". |
| `limit` | 1–500, default 100 |
| `offset` | Paging |

→ `{items: Booking[], total: int, sum: int}`. `sum` covers all matches, without excluded bookings, transfers and
withdrawals the cash book took over (`cash_book`, §2.7). With `category`: a split booking is listed when one of its parts lies in that category (or a sub-category), not by
its former category; its row carries `part_amount_cents`, and `sum` adds the part amounts, not the whole booking.

#### `GET /api/transactions/{id}`
→ Booking (§2.4) plus:

| Field | Type |
|---|---|
| `value_date` | date\|null |
| `counterparty_iban` | string\|null (masked) |
| `booking_text` | string („Lastschrift", „Kartenzahlung") |
| `creditor_id`, `mandate_ref` | string\|null |
| `merchant_override` | string\|null |
| `transfer_peer_id`, `transfer_account_id` | int\|null |
| `emails` | `[{id, date, sender_domain, subject_text, amounts: int[], kind}]` linked receipts, oldest first (see below) |
| `wallet` | `{ts, merchant, card}`\|null (Apple Pay) |
| `contract` | `{id, name, user_name, interval}`\|null |
| `peer` | `{id, account_name}`\|null (other side of a transfer) |
| `similar` | `[{id, booking_date, amount_cents}]` (≤ 8, same merchant) |
| `similar_count` | int |
| `splits` | `[{id, category_id, category, category_kind, group_key, group, icon, amount_cents}]` — the parts of a split booking in the owner's order, `amount_cents` signed like the booking; they sum exactly to `amount_cents`. `[]` when the booking is not split |
| `can_split` | bool | The booking may be split (not a transfer, not vorgemerkt). Show „Aufteilen" only then |

Linked receipts (security-model §3.23, data minimisation):

| Field | Type | Notes |
|---|---|---|
| `id` | int | |
| `date` | date | The mail's date |
| `sender_domain` | string | Only the domain of the sender's address, lower-case (`"amazon.de"`); `""` when it is not a plain domain. The address itself (its part before the @ can hold a customer number or a name) and the sender's free display name are **never** sent. |
| `subject_text` | string | The mail's subject as **third-party text**: one line, at most 120 characters (cut with „…"), invisible and direction-changing characters removed. Show it only under the label „Betreff (Text des Absenders)", never inside a sentence of the app. |
| `amounts` | int[] | Amounts found in the mail, in cents (≤ 6) |
| `kind` | `receipt`\|`invoice`\|`paypal` | |

Errors: 404 `"Buchung nicht gefunden."`.

#### `PATCH /api/transactions/{id}`
Body (any subset of these keys; any other key → 400 `"Dieses Feld lässt sich hier nicht ändern."`):

| Key | Type | Effect |
|---|---|---|
| `note` | string | ≤ 500 (must be a string) |
| `tags` | string (comma-separated) or string[] | Stichwörter: trimmed, each ≤ 40 characters, duplicates (any case) once, total ≤ 200 characters (else 400 `"Zu viele Stichwörter."`) |
| `excluded` | bool | nicht mitgezählt (JSON boolean) |
| `merchant` | string | Rename the merchant of **this booking**, ≤ 80 (`""` resets). The name is used **as typed** (spaces squeezed): „Rossmann Drogerie" stays „Rossmann Drogerie", it is never mapped back to a brand. Its `merchant_key` becomes the name's letters and digits. |
| `transfer` | bool | Mark as / unmark from „Zwischen deinen Konten" (JSON boolean). Marking a split booking as transfer removes its split |
| `category_id` | int | Set the category (must exist). **A split booking** answers 400 „Diese Buchung ist aufgeteilt. Ändere die Kategorien unter „Aufteilen" oder heb die Aufteilung auf." |
| `learn` | bool | With `category_id`: also apply to similar bookings (creates a rule) (JSON boolean) |

→ `{ok: true, changed_others: int, undo_id: string|null}`. Errors 400, 404. `undo_id` (an opaque random string) is
set when `learn` created a rule; `null` otherwise.

#### `POST /api/transactions/learn-undo`
„Rückgängig“ after „Für alle {n}“ (SW-09). Body `{undo_id: string}` (the write header as for every change).
The server keeps the last 20 undo records in memory for 15 minutes (a restart forgets them). It puts every booking
that the learning re-categorised back to its old category and source — only where the booking still has the learned
category and source `rule` (a booking the owner changed in between is left alone) —, deletes the created rule (if it
still exists), restores the rule it replaced, and re-evaluates. → `{restored: int}`. Unknown or expired `undo_id` →
404 `"Rückgängig geht nicht mehr."` (also when it was used already). The booking the owner changed himself keeps his
category (undo it with a `PATCH` of its own).

#### `PUT /api/transactions/{id}/split`
„Aufteilen": split one booking across categories (Finanzguru „Buchung aufteilen"). It changes only Kassensturz's
own evaluation, never anything at the bank. Body `{parts: [{category_id: int, amount_cents: int}]}`:

- 2 to 10 parts, in the order shown; each `category_id` must exist (any category, also income or Sparen);
- each `amount_cents` is a JSON integer ≠ 0 with **the booking's sign** (an expense of −50,00 € → parts like
  `-3000` and `-2000`);
- the parts sum **exactly** to the booking's `amount_cents` (cents, no rounding on the server: the page puts the rest
  into the last part, e.g. 10,00 € in three → 3,33 + 3,33 + 3,34).

Replaces an earlier split of the same booking. → `{ok: true, splits: [...]}` (as in the booking detail).
Errors 400 (nothing is stored): „Bitte 2 bis 10 Teile angeben.", „Unbekannte Kategorie.", „Bitte für jeden Teil einen
Betrag angeben." (missing, 0, not an integer), „Alle Teile brauchen dasselbe Vorzeichen wie die Buchung.", „Die Teile
ergeben zusammen {x}, die Buchung hat {y}." , „Eine Buchung zwischen deinen Konten lässt sich nicht aufteilen.",
„Vorgemerkte Buchungen lassen sich erst aufteilen, wenn sie gebucht sind."; 404 `"Buchung nicht gefunden."`.

From then on **every evaluation counts the parts instead of the whole booking**: the period report and its groups,
categories and merchants (§3.5), the category report (the booking appears once with `part_amount_cents`), budgets,
the Rückblick, „üblich", the Hinweise that compare categories („Größere Ausgabe", budgets), the forecast's usual
spending, the merchant ranking and the Terminal export (one line per part). The whole booking stays in the booking
list (with `split: true`), its balance effect is unchanged, and contract detection still sees the whole payment.

#### `DELETE /api/transactions/{id}/split`
„Aufteilung aufheben": the booking counts whole again in its own category. → `{ok: true}` (also when it was not
split). 404 `"Buchung nicht gefunden."`.

#### `POST /api/transactions`
Manual booking. Body `{account_id: int, amount: amount text, date?: date (default today), direction?: "out" (default)|"in", counterparty?: string, purpose?: string, category_id?: int (must exist), note?: string (≤ 500)|null}`.
`date` must lie between today − 10 years (1 Jan of that year) and today + 1 year (QA-14; the date input uses the same
`min`/`max`, from `onboarding.today`); otherwise (also an absurd date like 9999-12-31) 400 „Bitte ein Datum zwischen
{1. Jan. 2016} und {2. Dez. 2027} wählen.“ (German dates, computed from the Mac's today).
→ `{id}`. The note is stored with the booking in the same request (the „Notiz" of the new-booking sheet; no second
`PATCH` needed). A manual account's balance moves with it. Errors 400 `"Bitte ein Konto wählen."`, `"Bitte Betrag und
Datum angeben."`, `"Bitte einen Text angeben."` (a `note` that is not a string), `"Die Notiz darf höchstens 500 Zeichen
lang sein."`, on the cash account (§2.7) with a date before its first day „Dein Bargeld-Konto gibt es erst seit dem
{1. Dez. 2026}. Was du davor bar bezahlt hast, zählt schon über die Abhebung.“ (RN4-03); nothing is stored then.

#### `DELETE /api/transactions/{id}`
Only manual, Apple Pay and CSV bookings. → `{ok: true}`. 400 for bank bookings
(`"Bankbuchungen lassen sich nicht löschen, nur aus der Auswertung ausschließen."`), 404.

#### `GET /api/tags`
Stichwörter as collections. → `[{tag: string, count: int, sum: int}]`, most used first (ties alphabetically).
`tag` is the most frequent spelling. `sum` leaves out excluded bookings and transfers.

### 3.5 Ausgaben, Kategorie, Rückblick (periods)

#### `GET /api/analysis/period`
Query: `offset` (int ≤ 0, default 0), `month` (`YYYY-MM`, wins over `offset`), `accounts` (as in §3.4).
→ Summary (§2.7) **plus** the Period fields (§2.1) and:

| Field | Type | Notes |
|---|---|---|
| `offset` | int | Resolved offset (useful with `month=`) |
| `first_offset` | int | Oldest offset with data (disable ‹ there) |
| `counted_until` | date | `min(today, end)` |
| `left` | int | `income − expenses` („Übrig") |
| `typical_spent` | int\|null | „Üblich" for `expenses`, from the ≤ 6 previous complete periods; null when fewer than 2 exist. **Past period:** their average (whole periods). **Running period:** `typical_variable + min(fixed, typical_fixed)` — the flexible spending compared „bis zum gleichen Tag", the contract payments counted as usual up to a whole usual period. So rent on day 5 this time and on day 6 last time is never „11-mal so viel"; only flexible spending above the usual or fixed costs above a whole usual period make it more. |
| `typical_variable` | int\|null | Average flexible spending (bookings without a contract) of those periods; for the running period each cut to the same number of days. null with < 2 periods. Compare with `variable`. |
| `typical_fixed` | int\|null | Average contract spending of those periods, always over **whole** periods. null with < 2 periods. Compare with `fixed`. |
| `typical_income` | int\|null | Average income of those periods; null with < 2 periods. **Past period:** their average (whole periods). **Running period:** the same fair rule as for spending (ST-14): the income outside contracts to the same day plus `min(contract income so far, typical whole-period contract income)` — so the salary that came on day 1 is not „mehr als üblich“ and a normal month never reads „6 % weniger als üblich“. It equals `typical` of the Einnahmen group in `GET /api/analysis/category/{id}?by=period`. |
| `income_fixed`, `income_variable` | int | Income from contracts (salary, regular payments) and the rest; `income_fixed + income_variable = income` |
| `history_periods` | int | How many periods „üblich" is based on |
| `groups[]` | | Summary groups (with `fixed`, `variable`, §2.7) plus `typical`, `typical_variable`, `typical_fixed` (the same rules per group; `typical_*` are null without history), `average` (full-period average), `previous` (previous period's total or null), `budget` (`{available, spent, left, state}` or null; running period only) |

Page rule for the running period („mehr als üblich – nur durch feste Kosten"): `expenses > typical_spent` while
`variable ≤ typical_variable` means the extra comes only from contract payments (`fixed > typical_fixed`); the same per
group. For a past period `typical_spent` is simply the average of whole periods (`≈ typical_variable + typical_fixed`,
±1 cent rounding).
| `merchants` | `[{name, key, total, count, group_key, icon}]` | Top 10 over all groups |
| `previous` | `{income, expenses, saved}`\|null | The period before |
| `month`, `history_months`, `avg_expenses`, `avg_income` | | Compatibility with `/api/analysis/month` |
| `transfers_in` | int\|null | Only with `accounts` (a scope): money that came **into** the scoped accounts from the owner's other accounts — the sum (cents, ≥ 0) of incoming booked bookings marked „Zwischen deinen Konten" (`is_transfer`) whose other side is outside the scope or unknown, in the counted days. Not income (it is the owner's own money), so `income`/`left` do not contain it; show it as its own line („Von deinen Konten eingezahlt", e.g. the monthly 1.150 € into the joint account). `null` without `accounts` |
| `transfers_out` | int\|null | The mirror (ST-04): money that went **out of** the scoped accounts to the owner's other accounts outside the scope (or an unknown own account) — outgoing booked transfers, cents ≥ 0, counted days only (e.g. the 1.150 € from „Privat“ into the joint account). `null` without `accounts`. **Scoped Bilanz** = `income + transfers_in − transfers_out − expenses`; the scoped Bilanzen of „Privat“ and the joint account then add up to the unscoped one. Show it as „An deine anderen Konten“ |

Errors: 404 `"Kein Zeitraum mit Daten."` (offset > 0, before the first data, or an unknown month), 400 bad month.

#### `GET /api/analysis/merchants`
The **full merchant ranking** of one period („Alle Händler"). Query as `GET /api/analysis/period`: `offset`, `month`,
`accounts`. Same period, same accounts and the same exclusions (no transfers, no excluded bookings, savings are not
spending, split bookings count by their parts).
→ `{period: Period, offset: int, total: int, items: [{name: string, key: string|null, total: int, count: int, group_key:
string, icon: string}]}` — every merchant with spending in the period's counted days (`start` … `min(today, end)`),
`total` positive cents (refunds lower it; merchants whose total is ≤ 0 are left out), `count` = number of bookings,
sorted by `total` (highest first, then by name). `name` is the cleaned merchant name („Unbekannt" when there is none,
then `key` is `null`); `key` is the `merchant_key` for `#/buchungen?merchant=`. `group_key`/`icon` = the main category of
its largest spending. **Cash withdrawals** (category „Bargeldabhebung“) are not a merchant and are left out of the
ranking (and of the period's `merchants`); such a booking's own `merchant` is „Geldautomat“ (`merchant_key`
`geldautomat`), never the bank (FR4-08). Top-level `total` = Σ `items[].total` (equals the period's `expenses` when no
merchant nets to ≤ 0 and there was no withdrawal). Errors as `GET /api/analysis/period`.

#### `GET /api/analysis/trend?by=period`
Query: `by=period`, `months` (1–36, default 12; the number of periods), `end_offset` (≤ 0, default 0), `accounts`.
→ oldest first, periods before the first booking left out:
`[{start, end, label_month, label_short, offset, income, expenses, saved, net, left, fixed, running}]`.
Consecutive rows touch (`end + 1 day = next start`). With `accounts` every row also carries `transfers_in` and
`transfers_out` (as in `GET /api/analysis/period`).
Without `by` (or `by=month`) the old calendar trend stays: query `months`, `end` (`YYYY-MM`), `accounts` →
`[{month, income, expenses, saved, net, fixed, groups: {group_key: total}}]`. Other `by` → 400.

#### `GET /api/analysis/category/{id}?by=period`
Query: `by=period`, `months` (1–36, number of periods in `series`), `offset` (≤ 0), `accounts`.

| Field | Type |
|---|---|
| `category` | `{id, key, parent_id, name, kind, icon}` |
| `period` | Period (§2.1) of `offset` |
| `offset`, `first_offset` | int |
| `series` | `[{start, end, label_month, label_short, offset, total, running}]`, oldest first |
| `current_total` | int (this period) |
| `current_fixed` | int (the contract part of `current_total`) |
| `average` | int\|null (complete periods in the series) |
| `typical` | int\|null (≤ 6 previous periods; null with < 2). Past period: their average. Running period: `typical_variable + min(current_fixed, typical_fixed)`, the rule of `typical_spent` above |
| `typical_variable` | int\|null (the flexible part of those periods; same-day cut for the running one) |
| `typical_fixed` | int\|null (the contract part of those periods, whole periods) |
| `subcategories` | `[{id, name, total}]` (main categories only) |
| `merchants` | `[{name, key, total, count}]` (≤ 5) |
| `bookings` | Booking[] (≤ 5, newest first; a split booking once, with `part_amount_cents` = its part in this category) |
| `budget` | BudgetStatus\|null (running period only) |

Totals are positive for spending (and for income in income categories). Errors: 404 unknown category or no period.
Without `by=period`: the old calendar report (`end`, `months`) → `{category, series: [{month, total}], average, merchants: [{name, total}], bookings: Booking[]}`.

#### `GET /api/analysis/month` (older pages)
Query `month` (`YYYY-MM`, default this month), `accounts`. → Summary + `month, history_months, avg_expenses, avg_income, previous, first_month`; groups carry `average`, `previous`. Use `/api/analysis/period` in new pages.

#### `GET /api/review?month=YYYY-MM`
Rückblick for the period whose `label_month` is `month`.

| Field | Type | Notes |
|---|---|---|
| `period` | Period | |
| `offset` | int | |
| `income`, `expenses`, `saved`, `net`, `left` | int | `left = income − expenses` („Übrig im {Monat}"); `expenses` equals `analysis/period?month=` |
| `savings_rate` | number\|null | |
| `typical` | `{income, expenses, net, left, periods}`\|null | Average of the ≤ 6 previous complete periods (for a running period each cut to the same number of days; the page shows „läuft noch" then). In salary mode a period that starts before the first salary booking (the calendar stub before it) is never part of „üblich“ (ST-09), here, in `GET /api/analysis/period` and in the budget suggestions |
| `net_rank` | `{better_than: int, of: int}` | In how many of those periods `left` was lower („mehr als in {k} der letzten {n} Monate") |
| `groups_top` | `[{id, key, name, icon, total, typical}]` | ≤ 3 |
| `contracts_new` | `[{id, name, amount, direction, interval, interval_label}]` | First booking inside the period, and only a contract that really started then (ST-20): a detected contract counts as new only when its first booking lies at least one rhythm (its interval in days, at least 28) after the first imported booking of its account (a contract that runs since before the import is not „neu“); a contract added by hand only after the first booking overall |
| `income_moved` | `[{contract_id, name, count, dates: [date]}]` | ST-08, a note only (the period stays cash-based): every active monthly incoming contract other than the salary whose bookings in the period are not exactly one — `count` 0 (it moved into a neighbouring period) or ≥ 2 (two payments landed here), with their dates. Show „{name}: diesmal {count}-mal ({dates})“. `[]` when nothing moved |
| `price_increases` | `[{id, name, old, new, date, per_month_diff}]` | Increases dated inside the period (`old`/`new` per payment) |
| `budgets` | `[{category_id, name, group_key, icon, available, spent, left, state, nested_in}]` | Outcome for that period (`nested_in` as in §2.8); a budget created after the period is not listed (§2.8) |

Errors: 400 missing or bad month (`"Bitte den Monat als JJJJ-MM angeben."`), 404 `"Für diesen Monat gibt es noch keine Daten."`.

### 3.6 Budgets

#### `GET /api/budgets?offset=0`
→ `{period: Period, offset: int, items: BudgetStatus[], total: {available: int, spent: int, left: int, count: int},
suggestions: [{category_id, key, name, icon, group_key, average, suggested}]}`.
`items` are sorted by `ratio`, highest first. For a past period, `projected == spent` and `per_day == 0`.
`total` is the hero sum with **every booking once**: over the budgets with `nested_in: null` only, of the clamped
values (§2.8, D01), so `total.left == Σ items.left` over those budgets. When a main
category and one of its sub-categories both have a budget (Essen & Trinken 240 € and Lieferdienst 60 €), both items
count the delivery booking in `spent`, but the total counts the main budget alone (its amount and spending contain the
sub-category). `count` = how many budgets the total covers. `overview.budgets_left == total.left`.
`suggestions` (main categories without a budget; `average` = the average spending of the **last 6 complete periods**
inside the imported history — the same window as „üblich" everywhere else (Ausgaben, Hilfe, budget sheet); fewer when
the history is shorter; `suggested` rounded up to 10 €) are always for now.
404 when there is no such period.

#### `PUT /api/budgets/{category_id}`
Body `{amount_cents: int > 0}` or `{amount: amount text}`, plus `rollover?: bool`. Creates or replaces. → `{ok: true}`.
A changed amount is stored in the budget's amount history (table `budget_amounts`, migration 9) valid from the
current period's start: the running period and later ones use it, past periods keep the amount they had.
Errors 400 `"Bitte einen Betrag angeben."`, 404 unknown category.

#### `DELETE /api/budgets/{category_id}`
→ `{ok: true}` (also used for „Rückgängig").

### 3.7 Verträge

#### `GET /api/contracts`

| Field | Type | Notes |
|---|---|---|
| `items` | Contract[] | §2.9, ordered by direction then size |
| `reserve` | `{monthly: int, items: [{id, name, interval, interval_label, amount, yearly, monthly_share, next_date, category_id, group_key, icon}]}` | **Rücklage für Jahresverträge**: active outgoing contracts (not ignored, cancelled or ended), not savings (category kind neutral), every 2 months or less often. `monthly_share = round(yearly / 12)`, `monthly = Σ monthly_share`. |
| `monthly_out`, `yearly_out` | int | Feste Kosten (active outgoing, without savings) |
| `monthly_savings` | int | Savings plans and standing transfers to savings |
| `monthly_in` | int | Regular income |
| `subscriptions_yearly` | int | Contracts in the group `freizeit` („Abos") |

„Jetzt wichtig" is computed by the page from the items: `cancel_by` ≤ 30 days away, `price_increase.date`
≤ 60 days ago, `status == "overdue"`.

#### `GET /api/contracts/{id}`
→ Contract with `bookings` and `upcoming` (§2.9; a cancelled contract has no dates after its `effective_term_end`).
404 `"Vertrag nicht gefunden."`.

#### `PATCH /api/contracts/{id}`
Body (any subset of these keys; any other key → 400 `"Dieses Feld lässt sich hier nicht ändern."`):

| Key | Type | Rule |
|---|---|---|
| `user_state` | `""`\|null\|`confirmed`\|`ignored`\|`cancelled` | `ignored` = „Das ist kein Vertrag". Setting `cancelled` records today as `cancelled_at` (kept while it stays cancelled); any other value clears it |
| `user_name` | string\|null | ≤ 80; `""`/null resets |
| `user_category_id` | int\|null | |
| `note` | string | ≤ 500 |
| `notice_kind` | see §3.8 | Kündigungsfrist preset |
| `cancel_notice_days` | int 1–730 | With `notice_kind` per §3.8; without it sets the raw value (null clears) |
| `term_end` | date\|null | idem |
| `provider_email` | string | A valid e-mail address (≤ 254), `""` clears |
| `provider_address` | string | ≤ 300, multi-line; `""` clears |
| `is_salary` | bool | „Ist das dein Gehalt?" (§3.9) |
| `user_interval` | interval key\|null | „Rhythmus korrigieren“ (SW-04): the contract's rhythm from now on; `null` resets to the detected one. Unknown key → 400 „Unbekannter Rhythmus.“. With a rhythm of its own `next_date` becomes the last booking date plus the new rhythm |
| `user_amount_cents` | int (cents, > 0)\|null | „Betrag korrigieren“: the amount per payment (stored with the contract's sign); `null` resets. 0, negative or above 1 Mio € → 400 „Bitte einen Betrag zwischen 0,01 € und 1.000.000 € angeben.“ |

→ `{ok: true}`. Errors 400 (German), 404.

#### `POST /api/contracts`
Body `{name: string (≤ 80), amount: amount text, interval: interval key, next_date: date, direction?: "out" (default)|"in", category_id?: int, account_id?: int}`
(ids must exist). → `{id}`. The day of month of `next_date` becomes `due_day` (monthly-type rhythms), and a `next_date`
that has passed is moved to the next date of the rhythm that is not in the past (weekends shift as for bookings:
20 Dec 2026, a Sunday, → 21 Dec). 400 `"Bitte Name, Betrag, Rhythmus und nächstes Datum angeben."` and other German texts.

**„Als Vertrag markieren"** (from the booking sheet): body `{from_transaction: int, interval?: interval key (default
"monthly"), name?: string, next_date?: date, direction?: "out"|"in"}`. Kassensturz copies from that booking the name
(its merchant name, else the counterparty), the amount, the direction (from its sign), the account, the category and
the `merchant_key`; `name` overrides the copied name; `next_date` defaults to the booking date plus one rhythm (moved
forward like above). For **income** (a positive booking) the body must say `direction: "in"` (else 400 „Diese Buchung
ist eine Einnahme. Bitte „Einnahme“ wählen."); a `direction` that contradicts the booking's sign → 400 „Die Richtung
passt nicht zu dieser Buchung.".
The booking gets this contract at once, and from then on later bookings **of the same account with the same
`merchant_key`** whose amount lies within ±20 % of the contract amount are linked to it too (payments list, price
history and „Teurer geworden" work as for a detected contract). The contract counts as added by hand (`manual: 1`,
can be deleted). → `{id}`. Errors: 404 `"Buchung nicht gefunden."`; 400 „Eine Buchung zwischen deinen Konten ist kein
Vertrag." (transfer), „Diese Buchung ist nicht mitgezählt. Zähl sie erst wieder mit." (excluded), „Diese Buchung hat
keinen Betrag." (0 cents).

#### `DELETE /api/contracts/{id}`
Only manual contracts (others: nothing happens). → `{ok: true}`.

#### `GET /api/contracts/{id}/letter?reason=`
Kündigungsschreiben. `reason`: empty or `price` (else 400).
→ `{subject: string, text: string, to: string|null, mailto: string|null, reason: "price"|null}`
- `to` = `provider_email`.
- `mailto` = `mailto:{to}?subject=…&body=…`, RFC 6068 encoded (UTF-8 percent-encoding, line breaks as `%0D%0A`).
  It is only present when `to` is set **and** `text` has ≤ 1,800 characters; otherwise `null` (then copy the
  text and open `mailto:` with the subject only).
- `reason=price` adds: „Wegen der Preiserhöhung mache ich von meinem Sonderkündigungsrecht Gebrauch und kündige
  zum frühestmöglichen Zeitpunkt, spätestens zum Inkrafttreten der neuen Preise."
- The recipient block is the company line (the counterparty of the latest booking, else the contract's name), then the
  lines of `provider_address`, which replace „[Anschrift des Anbieters]". **When the latest booking came through a
  payment service** (PayPal, Klarna, … — the merchant cleaner reports a `via`), the company line is the contract's own
  name (the owner's name for it, else the detected one, e.g. „Spotify"), never the payment service, and the sentence
  revoking the SEPA mandate is left out (that mandate belongs to the payment service and pays other things too).
  Otherwise the letter adds „Das SEPA-Lastschriftmandat (Mandatsreferenz …) widerrufe ich zum Vertragsende." when the
  booking has a mandate reference. `mailto` always carries the same text. When the first `provider_address` line names
  the same company as the company line, the company line is left out, so the name never appears twice (SW-03): both
  are folded (letter case, umlauts and accents), „+“, „&“ and „und“ count as the same word, punctuation is dropped,
  and the word sets are equal or overlap by a Jaccard similarity ≥ 0.8 („Telefonica Germany GmbH + Co. OHG“ =
  „Telefónica Germany GmbH & Co. OHG“). And when that first line contains a legal form (GmbH, mbH, AG, OHG, KG, SE, UG,
  e.V., Ltd, Inc), the bank's creditor name is never added: the owner's address names the company already. The owner's own address is **never stored** (security-model §3.21): the letter keeps „[Straße Hausnummer]" and
  „[PLZ Ort]" for the owner to fill in. The owner's name comes from the setting `owner_name` („[Dein Name]" when empty).

### 3.8 Kündigungsfrist presets (`notice_kind`)

| Chip | Body | Stored |
|---|---|---|
| Monatlich kündbar | `{notice_kind: "monthly"}` | days 30, no term end → `cancel_by: null`, `cancel_text: "jederzeit, mit 1 Monat Frist"` |
| 1 Monat zum Laufzeitende | `{notice_kind: "term_end", cancel_notice_days: 30, term_end: "YYYY-MM-DD"}` | |
| 3 Monate zum Laufzeitende | `{notice_kind: "term_end", cancel_notice_days: 90, term_end: "YYYY-MM-DD"}` | |
| Mindestlaufzeit, danach monatlich | `{notice_kind: "min_term", term_end: "YYYY-MM-DD"}` (`term_end` = end of the minimum term, required) | days 30 |
| Eigene … | `{notice_kind: "custom", cancel_notice_days: n, term_end?: date}` | without `term_end`: `cancel_by: null`, `cancel_text: "jederzeit, mit {n} Tagen Frist"` („1 Tag“) |
| (none) | `{notice_kind: null}` | clears all three |

`term_end` requires a term end and exactly 30 or 90 days; `min_term` requires a term end; `custom` requires
1–730 days. Otherwise 400.
**Calendar months**: for `term_end` (and `min_term`) 30 days mean 1 month and 90 days 3 months: `cancel_by` is the
latest day X with `add_months(X, n) ≤ effective_term_end` (`add_months` clamps to the month's last day, § 188 (3) BGB;
ST-18): 31 Dec with 3 months → 30 Sep; 31 Mar with 1 month → 28 Feb; 30 Mar 2027 → 28 Feb 2027; 28 Mar 2027 → 28 Feb
2027; 30 Apr → 31 Mar. `custom` counts plain days: `cancel_by = effective_term_end − cancel_notice_days`. The term
end rolls forward in 12-month steps from the original `term_end` (`add_months(term_end, 12·k)`, so 29 Feb 2024
rolls to 29 Feb 2028) while it lies in the past, **and once more when its `cancel_by` has passed** (the contract
renewed), so `cancel_by` is always the next date that still matters. Examples: `term_end` 2027-03-31 with 90 days
→ `cancel_by` 2026-12-31; 2027-12-31 with 90 days → 2027-09-30; 2027-12-31 with 30 days → 2027-11-30; 2028-02-29
with 90 days → 2027-11-30.
**`min_term`** (§ 309 Nr. 9 BGB): until `cancel_by` (= `term_end` minus 1 calendar month, the rule above) has
passed, `cancel_by` is that day and `effective_term_end` is `term_end`; afterwards `cancel_by` and
`effective_term_end` are `null` and `cancel_text` is „jederzeit, mit 1 Monat Frist" (no 12-month roll). Its
Hinweis says „Bis … kündigen, sonst läuft der Vertrag danach weiter – dann monatlich kündbar."
**A cancelled contract** (`user_state` `cancelled`) does not renew: its `effective_term_end` is the first term end whose
`cancel_by` was not before `cancelled_at` (the cancellation was in time for it), and it stays there, also after
`cancel_by` and after the end itself have passed (a contract marked before `cancelled_at` existed uses today instead).
A cancelled contract with a term end but no notice days ends at that term end (rolled while it lies before the
cancellation), `cancel_by` `null`. Without a term end it has no `effective_term_end`: a cancelled „Monatlich kündbar"
(or `min_term` after its minimum term) contract keeps its payments due up to `cancelled_at` + 1 month, a `custom`
one those due up to `cancelled_at` + `cancel_notice_days` (the due day before weekend shifts counts: a fee due on
1 Jan and booked on 4 Jan still comes when the contract ends on 2 Jan), then no `upcoming` dates and no forecast
payments (§2.9). Without a notice preset (or without `cancelled_at`) it has none at all.
A Hinweis „Kündigungsfrist läuft ab" appears from 30 days before `cancel_by`.
Newly detected contracts in „Streaming & Abos" start as `monthly`.

### 3.9 Salary confirmation („Ist das dein Gehalt?“)
`PATCH /api/contracts/{id} {is_salary: true}`: only for incoming contracts (else 400). That contract becomes
the salary; every other incoming contract that counted as salary gets `user_salary = 0`. The settings
`salary_confirmed = true`, `salary_contract_id` and `period_mode = "salary"` are set. The Gehaltsmonat
changes immediately (next `GET /api/overview`).
`{is_salary: false}` marks it as not the salary (and clears `salary_confirmed` if it was the confirmed one).
„Ich bekomme kein festes Gehalt" = `PATCH /api/settings {period_mode: "calendar", salary_confirmed: true}`.

### 3.10 Konten: Vermögen, Kapitalerträge, Sparziele

#### `GET /api/wealth`

| Field | Type | Notes |
|---|---|---|
| `total` | int | Vermögen (visible accounts with `include_networth`) |
| `groups` | `[{type, label, total, accounts: Account[]}]` | By account type (Girokonten, Kreditkarten, Bargeld, Sparkonten, Depots, Sonstiges) |
| `history` | `[{date, value}]` | 12 points, oldest first, on **the same day of month as today**: `history[k].date` = today minus (11 − k) months, clamped to that month's length (31 Mar → 28/29 Feb); `history[-1]` is today, `history[-2]` the same day one month earlier. Months before any data are left out (then fewer points). The hero change is `history[-1].value − history[-2].value` „seit {history[-2].date}", so the arrow always matches the chart |
| `change_30` | int\|null | Change in 30 days (kept for older pages) |
| `change_since_start` | int\|null | Change since `history[0].date` (kept for older pages) |
| `positions` | `[{id, account_id, account_name, isin, name, quantity, price, value_cents, cost_cents, currency, updated_at}]` | Depot positions. For Trade Republic they come from the imported CSV trade history (§3.15): `quantity` = buys − sells, `price` = the last price in the export, `cost_cents` = average cost. `updated_at` = **Stand des Kurses**: for positions from a CSV export the time of the trade whose price is used (ISO timestamp, or a date `YYYY-MM-DD` when the export has no time), never the import time; show „Kurs vom {date}". Live sources (none today) would use the time of their price. |
| `emergency` | `{reserves, monthly_expenses, months: number\|null, target_months, basis_months?}` | Notgroschen. `monthly_expenses` = the average Ausgaben of the last up to 6 complete periods (Gehaltsmonate) inside the imported history — the same window and filters as „üblich“ (ST-13); `basis_months` = how many. `months` = `reserves / monthly_expenses` (one decimal), **0** (never negative, never `-0.0`) when `reserves ≤ 0` (QA-08: accounts in the minus); `reserves` stays the real, possibly negative sum; `null` without expenses |
| `capital_income_ytd` | int | Kapitalerträge this calendar year: sum of the booked „Zinsen & Dividenden" bookings and its sub-categories (not excluded, not transfers, not on hidden accounts; tax corrections lower it). Split bookings count by their parts: only a part in this category counts, also when the booking itself is elsewhere. Realised gains from sales are **not** included (not reliably computable from the exports; the page says so) |
| `capital_income_year` | int | The year |
| `saver_allowance` | int | Sparer-Pauschbetrag (setting `saver_allowance_cents`, default 100000) |

#### `GET /api/goals?archived=0`
`archived`: `0` (default), `1`, or `all`; anything else → 400. → Goal[] ordered by `sort`, then oldest first.

#### `GET /api/goals/{id}`
→ Goal. 404 `"Sparziel nicht gefunden."`.

#### `POST /api/goals`
Body:

| Key | Type | Rule |
|---|---|---|
| `name` | string | required, 1–60 |
| `target` / `target_cents` | amount text / int | required, > 0 |
| `icon` | goal icon | default `target` |
| `deadline` | `YYYY-MM`\|null | not in the past; stored as the last day of that month |
| `account_id` | int\|null | a visible account; then `saved` follows its balance |
| `saved` / `saved_cents` | amount text / int | ≥ 0, „Schon gespart" (manual goals) |

→ the new Goal. Errors 400 with a German `detail`.

#### `PATCH /api/goals/{id}`
The same keys (each optional), plus `archived: bool` and `sort: int (0–1,000,000)`. A deadline that is not changed
may lie in the past. → the updated Goal. Errors 400, 404.

#### `DELETE /api/goals/{id}`
→ `{ok: true}`; its Hinweis disappears. 404 when unknown.

Reaching a goal creates the Hinweis „Sparziel erreicht" (kind `goal`, subject = goal name, url `#/konten/ziel/{id}`).

### 3.11 Hinweise

#### `GET /api/insights`
→ Insight[] (§2.10), up to 100, undismissed only.

#### `POST /api/insights/{id}/dismiss`
→ `{ok: true}`. 404 `"Hinweis nicht gefunden."`.

#### `POST /api/insights/{id}/restore`
„Rückgängig" after dismissing. → the Insight (with `dismissed: false`). It is not pushed again. 404.

### 3.12 Bankverbindungen, connect assistant, jobs

There is **no form for credentials anywhere** (security-model §3.3). A new Enable Banking connection is set up only
on the Mac with `kassensturz bank` (a second bank: `kassensturz bank --weitere`). Trade Republic and the DKB Visa
card come in by CSV import.

#### `GET /api/banks?q=`
The connect assistant's list. `q` filters by name (case-insensitive, ≤ 60 characters).

```
{items: [{
   key: string,              // dkb, traderepublic, sparkasse, ing, comdirect, n26, volksbank, commerzbank,
                             // postbank, deutschebank, consorsbank
   name: string, monogram: string, products: string, popular: bool,
   methods: [{
     type: "enablebanking" | "csv",
     label: string,          // "Über die offizielle Bank-Schnittstelle" | "CSV-Datei aus dem Online-Banking"
     available: null | string,   // null = possible; else the German reason (e.g. on the test instance)
     recommended: bool,      // exactly one method per bank
     setup: "terminal" | "import",
     setup_command?: string, // enablebanking: "kassensturz bank" or "kassensturz bank --weitere"
     csv_format?: string     // csv: "dkb", "traderepublic" or "generic"
   }],
   recommended: string,      // the recommended method's type
   needs_setup: bool,        // Enable Banking possible but not set up for this bank yet → "Am Mac einrichten"
   connection_ids: int[]     // existing connections for this bank
 }],
 test_instance: bool}
```
DKB: `enablebanking` (recommended) then `csv` (for the Visa card). Every other bank, Trade Republic included: `csv`
only (recommended, `needs_setup` false): Enable Banking is set up only for the DKB (build-plan §1.7).

#### `GET /api/connectors`
→ `[{type: "enablebanking", label, institution, description, fields: [], auto_hours, needs_authorization: true,
secret_bound_fields: [], available: null|string, setup: "terminal", setup_command: "kassensturz bank"}]`.
On the test instance `available` carries the reason.

#### `GET /api/connections`
→ Connection[] (§2.13).

#### `PATCH /api/connections/{id}`
Body `{name?: string (1–60), auto_sync?: bool}`. **Any other key** (including `values`) → 400 with a German
pointer to `kassensturz bank`. → `{ok: true}`. **Step-up** when `name` is in the body (renaming); `auto_sync` alone needs none.

#### `DELETE /api/connections/{id}?delete_data=false`
Removes the connection; its consent is ended at Enable Banking first when possible. `delete_data=true` also deletes
its accounts and bookings. → `{ok: true, bank: "revoked"|"no_session"|"not_revoked"}`. **Step-up** (always).

#### `POST /api/connections/{id}/revoke`
„Freigabe beenden" (no step-up: it only protects).
→ 200 `{result: "revoked"|"no_session"}`; 423 `{result: "not_revoked", detail}` (vault locked);
502 `{result: "not_revoked", detail}` (Enable Banking not reachable; `detail` names the EB Control Panel as the fallback).

#### `POST /api/connections/{id}/authorize`
Starts the bank consent. → `{url}` (always `https://…enablebanking.com/…`; open it in the browser).
Errors: **409** `{detail, renewal_allowed: false}` while the consent is valid for more than 14 more days; 423 vault
locked; 400 fixed EB text (no key or app id); 502 network; 403 on the test instance; **403 `{step_up: true}`** (step-up,
checked after the test-instance refusal).
Show the consent sheet text of security-model §3.4 before opening the URL.

#### `GET /api/eb/callback`
The bank redirects the browser here. HTML page (not JSON) with fixed German texts in the app's own look (OWN-10:
system font, the colours of `web/styles.css` for light and dark, an inline check mark on success, no external
resource, no script). On success it starts a sync and says „Fertig: 1 Konto verbunden." / „Fertig: 2 Konten
verbunden.", then „Wechsle zurück zur Kassensturz-App auf deinem Home-Bildschirm – dort geht es von selbst weiter."
— **no link** (it would open Safari, not the Home-Screen app). Error pages keep their texts in the same look. The web
app never calls it.

#### `POST /api/connections/{id}/sync`
→ Job. 423 `{detail, locked: true}` when the vault is locked; 400 `"Verbindung nicht gefunden."`.

#### `POST /api/sync-all`
→ `{jobs: Job[]}` (one per real connection). 423 when locked.

#### `GET /api/jobs` → Job[] (running). `GET /api/jobs/{id}` → Job, 404 `"Vorgang nicht gefunden."`.
#### `POST /api/jobs/{id}/cancel` → `{ok: true}`.

### 3.13 Onboarding

#### `GET /api/onboarding`
First-run state (design-spec §7.16), after login.
→ `{intro_seen: bool, setup_dismissed: bool, salary_confirmed: bool, demo: bool, has_data: bool, test_instance: bool,
demo_allowed: bool, today: date}`. `demo_allowed` is **false in the Mac installation** (OWN-01: offer „Beispieldaten
ansehen“ only when true). `today` is the Mac's date (QA-19): use it for „heute“ and the date inputs' `min`/`max`,
not the phone's clock.
Set the flags with `PATCH /api/settings` (`intro_seen`, `setup_dismissed`, `salary_confirmed`).

#### `POST /api/demo/load`
Loads the sample household (14 months). → `{transactions: {…}, pipeline: {…}}`. 400 when real accounts exist.
**403** in the Mac installation („Auf deinem Mac gibt es keine Beispieldaten. Sie zeigt dir die Testversion.“, OWN-01);
development and test copies keep it. Safety net for older Mac databases: there the first real account (bank
connection, CSV import, an account by hand) removes any sample data left in the database, in the same transaction, so
forecast and Vermögen never mix sample and real money. `kassensturz demo` refuses on the Mac too.
The household shows every block: salary, rent and subscriptions, a joint account, a Visa card, Tagesgeld,
a Trade Republic account and depot; four budgets: Lebensmittel (650 €, with Übertrag), Shopping (300 €; „überschritten"
while the MediaMarkt purchase of 10 days ago lies in the period), and Essen & Trinken and Freizeit, whose amounts (whole
10 €, at least 50 €) are fitted to the generated spending on the day the demo is loaded (never over). Under the calm
„wird knapp" rule (§2.8) they usually read `ok`: a budget only warns when its projection is clearly over. Further: a yearly and a quarterly contract (Rücklage),
a price increase within 60 days (Netflix), O2 with „1 Monat zum Laufzeitende" and `cancel_by` in 11 days,
the Sparziel „Urlaub Kreta", a Kontowecker on the joint account, the Stichwort „Urlaub Kreta", and a Rückblick
Hinweis in the first days of the period.

#### `POST /api/demo/remove`
→ `{ok: true}`. **403** on a test copy („In der Testversion bleiben die Beispieldaten für alle Besucher."): there the
sample household is shared by every visitor; it is loaded afresh at every start and once a day, and whatever a visitor
wrote (Sparziele, budgets, contracts, own rules and categories, names) goes with it. Removes the sample data, its
budgets, goal and Kontowecker state. **It never deletes a real booking:**
a sample account that holds anything that is not sample data (a booking typed by hand, an Apple-Pay payment, a CSV
booking — any `source` other than `demo` —, or an Apple-Pay event or depot position that is not from the sample
household) becomes a normal account (`demo` 0, no connection) and keeps those; only its sample bookings are deleted
there. Every other sample account is deleted with its bookings.

#### `POST /api/refresh`
Re-evaluates everything (categories, transfers, contracts, Hinweise). → counts object. Slow; show a spinner.

### 3.14 Categories and rules

#### `GET /api/categories`
→ `[{id, key, parent_id: null, name, kind, icon, color, sort, builtin, children: [{id, key, parent_id, name, kind, icon, color, sort, builtin}]}]`.

#### `POST /api/categories`
Body `{parent_id: main category id, name: string}` (own sub-category, ≤ 40). → `{id}`. 400.

#### `PATCH /api/categories/{id}`
Body `{name}`. → `{ok: true}`.

#### `DELETE /api/categories/{id}`
Own sub-categories only (400 `"Eingebaute Kategorien lassen sich nicht löschen."`). Its bookings become uncategorised. → `{ok: true}`.

#### `GET /api/rules`
→ `[{id, field, op, pattern, category_id, amount_sign, source, created_at, category: string, merchant: string|null}]`.
`pattern` never holds a full IBAN (security-model §3.23): a rule with `field` `iban` shows it masked (`"DE…5678"`),
and an IBAN typed into a text rule is masked inside the text (`"Miete DE…5678"`). Delete rules by `id`, never by
`pattern`. `merchant` is the merchant's name for `field` `merchant`, else null.

#### `POST /api/rules`
Body `{pattern: string (≤ 100), category_id: int, amount_sign?: -1|0|1}`. → `{ok: true}` (re-evaluates). 400.

#### `DELETE /api/rules/{id}` → `{ok: true}`.

### 3.15 Import and export

#### `POST /api/import/csv`
Multipart form: `file` (the CSV, ≤ 20 MB, ≤ 50.000 bookings), optional `account_id`. Recognises DKB (giro, Visa,
2023 and 2024 formats), Trade Republic Transaktionsexport, ING, Sparkasse (CAMT), comdirect (only its Girokonto
section; Kreditkarte and Depot sections are skipped with a warning), Volksbank (old and new), Commerzbank,
Postbank/Deutsche Bank, Consorsbank, N26 (old and new), the **Finanzguru export** (all accounts in one file, see below)
and similar CSVs; duplicates are skipped. UTF-16, any line
ending and Excel's quoting are understood; a line that cannot be read is reported in `warnings` („{n} Zeilen konnten
nicht gelesen werden.").
→ `{format: string, account_id: int, created: bool, inserted: int, skipped: int, warnings: string[], contracts: int,
depot_account_id: int|null, accounts: [{id: int, name: string, created: bool, inserted: int, skipped: int}]}`
(`created`: a new account was made for the file). `accounts` lists every account the file went into, for **every**
format (one entry for a single-account file; `name` masked like every account name, §2.2); `account_id` and `created`
at the top are the first account's, `inserted` and `skipped` the sums over all accounts, so a page that shows only the
top fields stays right. Show „{inserted} neue Buchungen in {n} Konten“ when `accounts` has more
than one entry. 400 with a German reason when nothing
could be read („Die Datei ist keine lesbare CSV-Datei. Bitte die Originaldatei aus dem Online-Banking wählen, nicht
eine in Excel oder Numbers gespeicherte.", „Die Datei hat mehr als 50.000 Buchungen. Exportiere einen kürzeren
Zeitraum.", …); **403** on the test instance („In der Testversion lassen sich keine Kontoauszüge einlesen …",
before the file is read). A malformed form (not `multipart/form-data`, no `file` part with a file name, an
`account_id` that is not a whole number, more than 8 parts) → 400 „Ungültige Anfrage.". The form is read in the
worker thread together with the import, never on the event loop, so other requests keep answering (< 50 ms) while a
big file is imported.
**Target account** without `account_id`: the account with the file's own IBAN (preamble or own-account column, never
a counterparty's); a credit card by type `credit` and the card's last four digits (`external_id` `csv:card:{last4}`
first, else another import key ending in those digits of a card account **without** IBAN — a card with an IBAN is
found only by its IBAN); Trade Republic its one account; a file without IBAN the one account remembered for its bank (`csv:bank:{bank}`), never
one per file name. **A new account's name** never comes from the file name and never holds an IBAN: „{Bank} Konto ··1234"
(last four digits of the IBAN), „DKB Kreditkarte ··1234", „Importiertes Konto" without a known bank; at most 60
characters. A „Gemeinschaftskonto" (or an export with two holders) is created with `shared` 1. **Balance**: only a
balance the file really holds (ING „Saldo", comdirect „Neuer Kontostand", Postbank „Kontostand", Volksbank „Saldo nach
Buchung" of the newest row, the DKB preamble), dated by the file, and only when that date is not older than the stored
one; any other file leaves the balance alone (a new account then has none, `null`, and the owner can enter it).
Trade Republic: after every import the cash balance is the sum of all booked cash bookings of the account, dated by
the newest one; `warnings` says „Exportiere den ganzen Zeitraum …" when the file does not reach back to the oldest
stored booking. **When that sum is negative** (Trade Republic cash cannot be; the export does not reach back far enough)
the balance is not set — the previous one stays, or there is none — and `warnings` carries the same sentence, also on a
first import (RT3-02). **A Trade Republic export goes only into the Trade Republic account** (institution „Trade
Republic“, type `giro`, made by a Trade Republic import) or a new one the import creates: an `account_id` of any other
account answers **400** „Diese Datei ist ein Trade-Republic-Export. Wähl „Automatisch erkennen“ oder dein
Trade-Republic-Konto.“ before anything is stored (another account's balance is never overwritten).
**Never into sample data:** the automatic recognition (no `account_id`: by IBAN, card number, or the Trade Republic
account) only ever picks a real account (`demo` 0); with the sample household loaded a real export gets its own new
account, even when its IBAN equals a sample IBAN. An `account_id` of a sample account answers **400** „Beispielkonten
nehmen keine echten Umsätze auf. Wähl „Automatisch erkennen“ oder ein eigenes Konto." and stores nothing. So removing
the sample data (§3.13) never touches imported bookings. In the Zielkonto picker offer only accounts with `demo: 0`.
**Trade Republic** (Transaktionsexport): the cash bookings go to the TR account; buys, sells and savings plans also
update the depot account „Trade Republic Depot" (type `depot`, `depot_account_id`) and its positions from the whole
imported history. Importing the same file again adds nothing. Shares without money (gifts, transfers in) are not
counted; `warnings` then says so, as it does when a sale has no matching purchase in the imported files.
**Finanzguru export** (SW-01; `format` „Finanzguru (CSV)“; recognised by the columns „Referenzkonto“ and
„Analyse-Hauptkategorie“): one file holds the bookings of every account Finanzguru knows. Each booking goes to **its
own account** by its „Referenzkonto“ IBAN: the existing real account with that IBAN (also a bank connection's), else a
new account (name from „Name Referenzkonto“, IBAN-masked; type `savings` for Tagesgeld/Extra-Konto/Sparkonto, `credit`
for Kreditkarte/Visa/Mastercard, else `giro`; the bank from the name's first word: DKB, ING, Sparkasse, comdirect, N26,
Commerzbank, Postbank, Consorsbank, Volksbank …). Payee = „Begünstigter/Auftraggeber“ (never Finanzguru's category
word), purpose, IBAN, mandate and creditor id are taken over; Finanzguru's category becomes a hint (its sub-category
first, then its main category, mapped to Kassensturz's categories; unknown → Kassensturz's own guess; the owner's
rules always win). „Analyse-Umbuchung“ = ja marks money between own accounts (neither income nor spending; „Sparen“
when its main category is Sparen). Balance: per account the „Kontostand“ of its newest row that has one, dated by that
row — never on a connected account or over a newer stored balance. Bookings are stored with `source` `finanzguru`:
a booking that a bank CSV or the bank connection already delivered (same account, same amount, ±2 days, similar
names) is skipped, and a later bank sync skips the Finanzguru ones, so nothing counts twice; importing the same file
again adds nothing. Finanzguru bookings can be deleted like CSV bookings. A chosen Zielkonto (`account_id`) is only
allowed when the file holds exactly one Referenzkonto; otherwise **400** „Diese Finanzguru-Datei enthält mehrere
Konten. Wähl „Automatisch erkennen“, dann landet jede Buchung in ihrem Konto.“
**Finanzguru account key (SEC4-01).** A Referenzkonto with an IBAN is found and created by its IBAN
(`external_id` `csv:{IBAN}`). Without an IBAN only a **credit card** (type `credit`) is keyed by the last four digits of
its reference (`csv:card:{last4}`); a Girokonto/Tagesgeld without IBAN (e.g. „Depot 123-457311“) is keyed by its name
(`csv:finanzguru:{letters and digits of „Name Referenzkonto“, ≤ 40}`), so a card and a Tagesgeld whose references end in
the same four digits become two accounts. Accounts made by earlier imports keep their keys: a Girokonto/Tagesgeld
without IBAN that an import before this rule made under `csv:card:{last4}` (type not `credit`) is still found by the
last four digits of its reference when no account has its name key — the name key is preferred, and no second account
is made. A credit card whose `csv:card:{last4}` already belongs to such a Girokonto/Tagesgeld is created as
`csv:kreditkarte:{last4}` (found again by its last four digits), so a card's bookings never land in the Tagesgeld.
Before anything is stored every part's destination is resolved (an existing account or the key of a new one), and the
import stores each part in exactly that destination — it never resolves again while storing, so an account an earlier
part of the same file creates cannot take a later part. When two parts of one file would land in the same account (the
same existing account or the same new key), the file is refused with **400** „Zwei Konten in dieser Datei lassen sich
nicht auseinanderhalten. Exportiere sie in Finanzguru einzeln und importiere sie nacheinander.“ So `accounts` never
lists an id twice. **At most 20 accounts per file (SEC4-04):** a Finanzguru file with more than 20 Referenzkonten that have
bookings answers **400** „Diese Datei enthält mehr als 20 Konten. Exportiere in Finanzguru nur deine eigenen Konten.“
and creates nothing.
**A file of another account is refused (SEC4-02).** With an `account_id`: when the file names its own IBAN (any
format: the DKB preamble, Finanzguru's Referenzkonto, …) and the chosen account has a different IBAN — or the chosen
account has none but another real account (`demo` 0) has exactly the file's IBAN — the answer is **400** „Diese Datei
gehört zu einem anderen Konto ({IBAN masked, e.g. DE…3000}). Wähl „Automatisch erkennen“ oder das passende Konto.“
(never the full IBAN); nothing is stored. A chosen account without IBAN whose IBAN no other account has takes the file
as before (bookings and the dated balance). IBANs are compared without spaces and without invisible format characters
(zero-width space U+200B, word joiner U+2060, BOM U+FEFF, soft hyphen U+00AD, direction marks — every Unicode `Cf`
character), so an IBAN with a zero-width space between its digits is the same IBAN. **Card files:** a credit-card file (a Finanzguru
card, a DKB Visa CSV, any file read as type `credit`) goes only into an account of type `credit`, and never into a
card account made by an import for another card (`external_id` `csv:card:{NNNN}` / `csv:kreditkarte:{NNNN}` with other
digits): **400** with the same sentence and the card's last four digits, „… ({··7311}) …“ („(Kreditkarte)“ when the
file shows no card number); nothing is stored. **The cash account** (§2.7) as `account_id`: a file that names an IBAN
or a card number never belongs there (a bank export) — **400** with the same sentence („(DE…5678)“, „(··1234)“) — and a
file with a booking before the cash account's first day answers **400** „Dein Bargeld-Konto gibt es erst seit dem
{30. Nov. 2026}. Was du davor bar bezahlt hast, zählt schon über die Abhebung.“ (RN4-03); nothing is stored.
**Implausible balance (SEC4-03).** A balance in a file (any format, also Finanzguru's „Kontostand“) above 10 Mio €
(either sign) is ignored like an empty cell — the account then takes no balance from the file — and `warnings` says
once „Ein Kontostand in der Datei ist unplausibel und wurde nicht übernommen.“ **All or nothing:** the parts of one
file are stored in one database transaction; when any part fails, no account and no booking of the file remains.

#### Export: **not available in the app**
There is no export over the network (security-model §3.13): `/api/export/…` answers 404. The full CSV export is
`kassensturz export [datei] [--jahr 2026]` in the Mac's Terminal (design-spec §7.15 becomes the `--jahr` option,
build-plan §1.6). The web app must not link to `/api/export/` (a guard test forbids it in `web/`).

#### `GET /api/backup/status`
For the row „Sicherungen" on the Import-&-Export page. No file names, no paths.
→ `{set_up: bool, last_at: timestamp|null, count: int, old_password_count: int, text: string, command: string|null,
export_text: string, export_command: string}`.
Show `text` as is: plain German without any command („Sicherungen legt der Mac jeden Tag verschlüsselt an. Letzte:
1. Dez., 3:02 Uhr." — the year only when it is not the current one —, before setup „Die verschlüsselten Sicherungen
sind noch nicht eingerichtet. Richte sie einmal am Mac ein.", on the test instance „Sicherungen gibt es nur in deiner
Mac-Installation."). `command`: the Terminal command to show as copyable monospace text below it (`"kassensturz
sicherung"` when not set up, else `null`; always `null` on the test instance). `export_text` („Eine Tabelle aller
Umsätze erstellst du am Mac.") with `export_command` `"kassensturz export"` (copyable, never a button that runs
anything). `old_password_count` > 0: backups that only the previous password opens (after `kassensturz
reset-password`). There is no download, upload or restore in the app.

### 3.16 Settings

#### `GET /api/settings`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `period_mode` | `"salary"`\|`"calendar"`\|`"day:N"` (N 1–28) | `salary` | Zeitraum |
| `buffer_cents` | int ≥ 0 | 0 | Puffer |
| `owner_name` | string ≤ 80 | `""` | Dein Name (letters) |
| `partner_name` | string ≤ 80 | `""` | Partner/in (joint-account transfers) |
| `emergency_months` | int 0–24 | 3 | Notgroschen-Ziel |
| `sync_hours` | `6`\|`12`\|`24`\|null | null | „Automatisch abrufen alle": the rhythm of unattended fetches in hours; null = the default (6 h). PSD2 allows at most four unattended fetches a day, so nothing shorter exists. Anything else (`0`, `3`, `8`, `"6"`, `true`) → 400 `"Automatisch abrufen: bitte alle 6, 12 oder 24 Stunden."`; a different value stored by an older version is reported as null and used as 6 h. |
| `auto_sync` | bool | true | **Global** „Automatisch abrufen": `false` stops every unattended fetch of every connection (the connections keep their own `auto_sync` switch, which counts again once this is `true`). Fetching by hand („Aktualisieren") is not affected. A JSON boolean only. |
| `reserve_in_free` | bool | false | Rücklage für Jahresverträge von „Noch frei" abziehen |
| `low_balance_cents` | int ≥ 0\|null | null | Kontowecker for all Alltagskonten (null or 0 = off) |
| `push_types` | `{kind: bool}` | every switchable kind with its default | Mitteilungen per kind (§4). Always all 16 switchable kinds. |
| `saver_allowance_cents` | `100000`\|`200000` | 100000 | Sparer-Pauschbetrag: 1.000 € or 2.000 € (Zusammenveranlagung). Used by `GET /api/wealth` (`saver_allowance`). A stored value that is neither (older versions) is reported as 100000. |
| `intro_seen` | bool | false | Welcome sheet seen |
| `setup_dismissed` | bool | false | „Einrichten" hidden |
| `salary_confirmed` | bool | false | Gehalt answered |
| `push_details` | bool | false | „Beträge in Mitteilungen zeigen". Switching **on** needs step-up; off does not. Only confirmed devices get amounts (§3.17). |
| `idle_lock_minutes` | int 1–15 | 5 | „Automatisch sperren nach". A **longer** value needs step-up; a shorter one does not. |
| `auto_unlock` | bool | false | **Read-only.** Automatic unlocking after a restart (vault key in the login keychain). Only `kassensturz auto-entsperren an\|aus` changes it; always `false` outside mac mode. |
| `auto_unlock_text` | string | | **Read-only.** The German status line for it („An: …", „Aus: …", or that this computer has no keychain), plain German without a command. Show it as is. |
| `auto_unlock_command` | string\|null | | **Read-only.** The Terminal command that switches it (`"kassensturz auto-entsperren an"` / `"… aus"`), shown as copyable monospace text under `auto_unlock_text`; `null` when there is nothing to switch (no keychain). |
| `data_dir` | string | | **Read-only.** The data folder as the owner reads it, without the macOS user name (`~/Kassensturz-Daten`; shown ≥ 1000 px) |
| `version` | string | | **Read-only.** The program version (`"1.0.0"`), for the footer „Kassensturz {version} · …" |

There is no `wallet_file` any more: the Apple-Pay text file in iCloud Drive is gone (security-model §3.15).

There is **no `owner_address`** (security-model §3.21, §3.23).

#### `PATCH /api/settings`
Body: any subset of the keys above except `data_dir`, `version`, `auto_unlock`, `auto_unlock_text` and
`auto_unlock_command` (`data_dir`, `version`, `auto_unlock_text` and `auto_unlock_command` count as unknown keys).
**Unknown keys (including `owner_address`, `password` and `wallet_file`) → 400 `"Unbekannte Einstellung."`; nothing is stored then.**
`auto_unlock` → 400 („„Automatisch entsperren“ stellst du am Mac um: Terminal → kassensturz auto-entsperren an oder aus").
Step-up (403 `{step_up: true}`, nothing stored): `push_details: true` while it is off; `idle_lock_minutes` above the current value.
Each value is validated (400 with a German `detail`): booleans must be JSON booleans, amounts integer cents,
`push_types` a dict of known switchable kinds to booleans (security kinds cannot be switched off). `push_types` merges:
send one switch at a time (`{push_types: {price: false}}`). `saver_allowance_cents` must be the JSON integer `100000`
or `200000` (no string, no float, no `null`), else 400 `"Sparer-Pauschbetrag: bitte 1.000 € oder 2.000 € wählen."`
and nothing is stored. → `{ok: true}`.

Einstellungen › Berechnung (design-spec „Sparer-Pauschbetrag": segmented [1.000 € | 2.000 €], footer „2.000 € bei
Zusammenveranlagung."): `PATCH /api/settings {saver_allowance_cents: 100000|200000}`; the current value comes from
`GET /api/settings`.

### 3.17 Push notifications

Every device is bound to the session that added it and disappears with it (logout, session list, logout everywhere,
Notfall-Sperre, the 30-day end of the session, a password change in the Terminal). Pushes go out only while the vault is
unlocked (the VAPID private key lives there). Only `https://` endpoints of `web.push.apple.com`, `fcm.googleapis.com`,
`updates.push.services.mozilla.com` and `*.notify.windows.com` are accepted.

#### `GET /api/push`
No state change. → `{available: bool, public_key: string|null, amounts: bool, devices: Device[]}`
- `public_key`: the VAPID application server key (base64url); `null` before the vault was first opened (log in once).
- `amounts`: the setting `push_details`.
- Device: `{id: string (12 hex), label: string, created: timestamp, host: string, confirmed: bool, current: bool}`. Never the
  full endpoint (a capability URL); `host` is e.g. `web.push.apple.com`. `current`: added from this session.

#### `POST /api/push/subscribe`
**Step-up.** Body `{subscription: {endpoint, keys: {p256dh, auth}}, label?: string (≤ 60)}` (other keys of the browser's
`PushSubscription.toJSON()` are ignored). → `{devices: int, id: string}`. The new device is bound to this session; a device
with the same endpoint is replaced; at most 10. **Every other device gets the push `new_push_device`.** A new device gets no
amounts until it is confirmed. Errors: 403 `{step_up: true}`; 400 `"Ungültiges Push-Abo."` (endpoint not on the allowlist,
not https, longer than 1024, or keys missing/odd); 423 `{locked: true}` when the vault is locked.

#### `POST /api/push/check`
Body `{endpoint}`. → `{known: bool, public_key: string|null}`. `known` is true only when this endpoint is a device **of this
session**. **On every app start** (after login/unlock): if the browser has a subscription, unsubscribe it in the browser when
`known` is false **or** its `options.applicationServerKey` differs from `public_key` (security-model §3.11). `enablePush()`
always unsubscribes before subscribing.

#### `POST /api/push/unsubscribe`
Body `{endpoint}`. → `{ok: true}` (also when unknown).

#### `DELETE /api/push/devices/{id}`
„Entfernen" on the Sicherheit page (no step-up). → `{ok: true}`; 404 `"Gerät nicht gefunden."`.

#### `POST /api/push/devices/{id}/confirm`
„Bestätigen" on the Sicherheit page: this device may show amounts (when `push_details` is on). **Step-up.** → `{ok: true}`;
404 `"Gerät nicht gefunden."`.

#### `POST /api/push/test`
Sends kind `test`. → `{sent: int}`; 400 `"Die Mitteilung kam nicht an. Ist das Gerät noch angemeldet?"`; 423 `{locked: true}`
when the vault is locked („Mitteilungen gehen nur, solange der Tresor entsperrt ist …").

### 3.18 Apple Pay

The link of the iPhone Shortcut can only **write** payments, never read. Only a SHA-256 hash of its token is stored
(security-model §3.15), so the server cannot show the link again: it is shown **once**, right after „Link erneuern".
Logout everywhere (default) and the Notfall-Sperre make the old link stop working.
A payment counts at once as a vorgemerkt booking. It is linked to the bank's booking of the same amount (a day before
to 8 days after) that names the shop (the first five letters of its name in the counterparty or merchant), or — without
such a name — to the only booking of that amount within a day of the payment; never to an unrelated booking of the
same amount days later. After 14 days without a booking the vorgemerkt booking stops counting; after 22 days the
payment is given up and no longer looked at.

#### `GET /api/wallet`
No state change; no link. → `{has_link: bool, available: bool, cards: string[], mapping: {card: account_id},
default_account: int|null, events: [{id, ts, merchant, amount_cents, card, tx_id, pending_tx_id}]}`.
`has_link`: a link exists (it was shown when it was made); **false on a fresh install** (OWN-02: no hidden random
link is made at setup). `available`: false on the test instance (no link there). `revoked_at`: UTC timestamp\|null —
set when a link that existed was ended by the Notfall-Sperre or „Überall abmelden“ (then `has_link` is false and the
old link answers 404); `null` when no link was ever revoked or after a new link was made. Show „Der Apple-Pay-Link
wurde beendet. Erstell einen neuen, wenn du ihn wieder brauchst.“ when it is set.
Page text: „Den Link siehst du nur einmal, direkt nach „Link erneuern“."

#### `POST /api/wallet/token`
„Link erstellen“ / „Link erneuern". **Step-up.** → `{path: "/api/hooks/wallet/<token>", detail}`. Show `path` (as a
full URL with the page's origin) **this once**, with a copy button and `detail`; never store it in the browser. The old
link stops working at once; `revoked_at` is cleared. 403 on the test instance.

#### `PATCH /api/wallet`
Body `{mapping?: {card: account_id}, default_account?: int|null}` (ids as integers). Any other key (also the old
`file`) → 400 `"Dieses Feld lässt sich hier nicht ändern."`. → `{ok: true}`.

#### `POST /api/hooks/wallet/{token}`
Called by the iPhone Shortcut through Tailscale, not by the web app. No session, no CSRF header, ≤ 20 KB, at most
60 payments per hour (then 429 `"Zu viele Zahlungen in kurzer Zeit. Später noch einmal."`).
→ `{ok: true, transaction_id}`; 404 unknown link (also on the test instance); 422 `"Kein Betrag erkannt."`.

### 3.19 Sicherheit: self-check

#### `GET /api/security/status`
Einstellungen › Sicherheit (security-model §4.7). Login required. No state change.
→ `{mode: "mac"|"dev"|"test-instance", checks: Check[], red: int, warnings: int, devices: Device[], devices_note: string|null}`
where Check is `{id, status: "ok"|"warn"|"fail"|"unknown", title, detail, fix, command, details, effect:
"block"|"red"|"warn", neutral: bool, tip: bool}`. Every text is written for the owner, who is not technical:

| Field | Content |
|---|---|
| `detail` | What the result means for the owner, plain German, one or two sentences. No command, file, package or version names, no „Terminal:", no jargon without a short explanation (Schlüsselbund, Tresor-Schlüssel, Tailnet …). |
| `fix` | One plain action sentence („Aktualisiere Kassensturz einmal am Mac.") **without** commands, file or package names; `""` when there is nothing to do. |
| `command` | Exactly one Terminal command (`^kassensturz [a-z0-9 -]+$`, e.g. `"kassensturz update"`) to show as copyable monospace text under `fix` („Am Mac im Terminal eingeben"), or `null`. Never a button that runs it. |
| `details` | Optional technical detail (may name packages, files, versions: „Abweichend: pytest 9.2.0 statt 9.1.1 (festgelegt in uv.lock)."); `""` when there is none. The page shows it only behind a „Details" disclosure. |

`neutral: true` only with `status` `ok`: a note with nothing to do, e.g. the Yahoo
receipts that are not set up („Nicht eingerichtet (freiwillig) …") or do not exist outside the Mac — show a neutral
symbol (–) instead of ✓. `tip: true` only with `status` `ok` and a `fix`: a hint with nothing broken (OWN-14), e.g.
`updates` after 60 days without looking for a new version, `timemachine` without any Time Machine, `vault` when the key
is missing in the keychain — show an info symbol (i) and „Tipp“ instead of ✓, with its `fix` and `command` like a
warning; it stays out of `warnings` and the „zum Ansehen“ count. Every other row has `tip: false`.
`red` counts `fail` results with effect `red`; `warnings` counts `warn` and `unknown`.
`kassensturz check` in the Terminal prints the same `detail`, `fix`, `command` and `details`, each on its own line.

`devices` are the devices that may open Kassensturz (security-model §3.5), **read-only**: they change only in the Mac's
Terminal (`kassensturz geraete hinzufuegen | entfernen <name>`); there is no endpoint and no button for them.
Device = `{name: string, os: string, this_mac: bool, last_seen: timestamp|null}`: `name` as Tailscale names the device
(the name `kassensturz geraete entfernen` takes), `os` like `"iOS"` or `"macOS"` (`""` when unknown), `this_mac` true for
the Mac Kassensturz runs on (only when the owner pinned it), `last_seen` the last use of Kassensturz from that device in a
session that still exists (null when unknown, e.g. after logging out). The names are the owner's own device names: show
them as data. `devices_note`: `null` when the list has devices; else one German sentence to show instead: outside the Mac
installation (dev, test copy) „Freigegebene Geräte gibt es nur in der Installation auf deinem Mac.", on a Mac without
pins „Noch keine Geräte zugelassen.", with an empty list „Kein Gerät zugelassen." The sentence never carries a command:
the „Am Mac einstellen" sheet shows `kassensturz geraete` in its own command block right below it.

On the Mac the check list holds every check below in this order, as of the last run (every 10 minutes; `tailscale`,
`devices` and `serve` every minute); a check that has not run yet is `unknown` („Noch nicht geprüft."). In dev mode and
on the test instance only the checks without a Mac tool appear, and `mode` is `warn` (dev: „Das ist eine
Entwicklungsversion. Verbinde hier nie echte Konten – deine echte Installation läuft auf deinem Mac."; test instance:
„Das ist die öffentliche Testversion mit Beispieldaten. Gib hier nie echte Daten ein – deine echte Installation läuft
auf deinem Mac."; no `command`). **On the test instance** the `backup` row is `ok` with `neutral: true`, `detail`
„Sicherungen gibt es nur in deiner Mac-Installation.", `fix` `""`, `command` `null`.

| id | Title | effect |
|---|---|---|
| `mode` | Betriebsart | block |
| `sandbox` | Sandbox | block (warn when the owner chose to run without it) |
| `filevault` | FileVault | block |
| `bind` | Nur auf diesem Mac erreichbar | block |
| `tailscale` | Tailscale | block |
| `devices` | Freigegebene Geräte | block (a new, unpinned device of the owner: warn) |
| `serve` | Tailscale-Freigabe | block |
| `peers` | Fremde Geräte im Tailscale-Netz | warn |
| `tailnet_lock` | Tailnet Lock | block; warn when the owner decided in `kassensturz setup` to run without it (stored on the Mac, not in the database). A Mac that is „locked out" (lock on, Mac not signed) stays `fail`. Once Tailnet Lock is on, `kassensturz check` in the Terminal (or the next `kassensturz setup`) removes that decision and says so in one line, so switching it off later blocks again. |
| `node_key` | Tailscale-Schlüssel des Macs | warn |
| `local_users` | Andere Benutzer und Programme | warn |
| `connectors` | Nur lesende Bankzugänge | block |
| `eb_consent` | Bankfreigabe | warn; no connection yet: `ok` with `neutral: true` |
| `eb_app` | Enable-Banking-Application | block on `fail`; `unknown` (e.g. vault locked, Enable Banking unreachable) does not block; no connection yet: `ok` with `neutral: true` |
| `vault` | Tresor | block |
| `files` | Dateirechte | warn (repaired automatically) |
| `timemachine` | Time Machine | warn; no Time Machine at all: `ok` (the note in `detail`, the tip in `fix`) |
| `backup` | Verschlüsselte Sicherungen | warn |
| `macos` | Mac-Einstellungen | warn |
| `packages` | Programmversionen | warn |
| `updates` | Updates | always `ok` (Mac only; reads `setup.json`): after 60 days without looking for a new version the `detail` says „Seit N Tagen nicht nach Updates geschaut.", `fix` and `command` `"kassensturz update"` are a tip |
| `push` | Mitteilungen | warn |
| `mail` | Belege aus dem Yahoo-Postfach | warn: an error of the fetcher, no run for 2 hours, the receipts stuck on one mail (`stuck`), or running without its sandbox — in the Terminal run the installed `de.kassensturz.mail` agent must start the fetcher through `/usr/bin/sandbox-exec -f <program>/macos/kassensturz-mail.sb` unless the owner declined the sandbox. Not set up: `ok` with `neutral: true`, the detail „Nicht eingerichtet (freiwillig)." and `command` `"kassensturz yahoo einrichten"` (nothing to do); outside the Mac installation `ok`, `neutral: true`, „Gibt es nur in der Installation auf deinem Mac." |
| `emergency` | Notfall-Sperre | red |
| `migration` | Umstiegs-Liste | red; a fresh install without a list: `ok` with `neutral: true` |

Show a symbol per status (ok ✓, warn !, fail ✗, unknown ?; `neutral` –; `tip` i), `title`, `detail` and, unless `ok`
without `tip`, `fix` and `command`; `details` only behind „Details".
There is no button to dismiss or change anything here; every fix happens on the Mac. A blocking failure never reaches
this page (the server is in blocked mode, §1.4).

### 3.20 Belege aus dem Yahoo-Postfach (status only)

Receipts from the owner's Yahoo mailbox are fetched by a separate, read-only helper on the Mac (build-plan §4,
security-model §3.24); the server never holds a mail credential. The app has **no form** for the mailbox: no address
field, no password field, no switch. It shows only this status and the Terminal command. Matched receipts appear in
the booking detail as before (`GET /api/transactions/{id}` → `emails[]`, §3.4).

#### `GET /api/mail/status`
Login required. No state change.
→ `{available: bool, configured: bool, address: string|null, state: "off"|"waiting"|"ok"|"warn", last_run: string|null,
count: int|null, imported: int, error: string|null, stale: bool, text: string, command: string|null}`

| Field | Meaning |
|---|---|
| `available` | `false` outside the Mac installation (dev, test copy): then `configured` is `false`, `command` is `null` and `text` is „Belege aus deinem Yahoo-Postfach gibt es nur in der Installation auf deinem Mac." |
| `configured` | The owner ran `kassensturz yahoo einrichten` (and not `… entfernen`). |
| `address` | Masked, e.g. `"m…@yahoo.de"` (first character and domain only); `null` when not configured, and `null` when the stored value does not come out masked (no „…"). Never the full address. |
| `state` | `off` not set up · `waiting` set up, first run still pending (less than 2 hours) · `ok` last run fine · `warn` an error, or no run for more than 2 hours. |
| `last_run` | ISO time (UTC) of the fetcher's last run, or `null`. |
| `count` | Receipts the last run found, or `null` before the first run. |
| `imported` | Receipts from the mailbox stored in Kassensturz so far. |
| `error` | A fixed German sentence when the last run failed (e.g. „Yahoo hat die Anmeldung abgelehnt. Wurde das App-Passwort widerrufen? Richte die E-Mail-Belege am Mac mit einem neuen App-Passwort neu ein."), or when the fetcher got stuck on one mail twice in a row and skipped it (`stuck`), else `null`. Never text from Yahoo or a mail. |
| `stale` | `true` when the fetcher has not run for more than 2 hours (Mac asleep, logged out, agent gone). |
| `text` | One German line to show as it is, without a command, e.g. „Letzter Abruf: 1. Dez., 10:30 Uhr · 3 neue Belege." or „Nicht eingerichtet (freiwillig)." (the command is `command`). |
| `command` | The Terminal command to show (copyable, never a button that runs anything): `"kassensturz yahoo einrichten"` when not set up or when the app password was refused, else `"kassensturz yahoo status"`; `null` outside the Mac. |

Page (Konten › Bankverbindungen › „E-Mail-Belege", and the connect assistant's „E-Mail-Belege" row): a status sheet with
`text`, the masked `address` when set, `error` when present, and `command` as monospace text with the hint
„Am Mac im Terminal eingeben". Explain in one line: „Ein eigenes kleines Programm liest nur Kaufbelege aus deinem
Yahoo-Postfach – es kann nur lesen. Das App-Passwort (ein Passwort nur für Kassensturz, das du bei Yahoo erzeugst)
gibst du nur am Mac ein." Never ask for a mail address or a password anywhere in the app. The server's sentences
(`text`, `error`, the self-check row `mail`, the Terminal) call the fetcher „das Belege-Programm" and the thing to set
up again „die E-Mail-Belege" („Richte die E-Mail-Belege am Mac neu ein."); none carries a command.

---

## 4. Push kinds

The server sends **kinds, never texts** (security-model §3.11). Each push payload is
`{"kind": string, "url": string}`. It carries `"amount_cents": int` only when the owner switched on amounts
(`push_details`) and the device is confirmed (`POST /api/push/devices/{id}/confirm`); `sw.js` then formats it itself
(„Neuer Hinweis: 49,99 €"). `url` always matches `^/#/[A-Za-z0-9/_?=&.%-]*$`. Anything else becomes `/#/start`.
`sw.js` shows **its own** fixed text per kind: title always „Kassensturz", unknown or missing kind → „Neuer Hinweis".
`title`/`body` in a payload must be ignored.

| Kind | Source | Switchable (`push_types`) | Default | Suggested `sw.js` text |
|---|---|---|---|---|
| `salary` | Hinweis „Dein Gehalt ist da" | yes | on | „Dein Gehalt ist da" |
| `salary_missing` | „Gehalt noch nicht da" | yes | on | „Dein Gehalt ist noch nicht da" |
| `forecast` | „Es wird knapp" / „Wenig Spielraum" | yes | on | „Es wird knapp bis zum Gehalt" |
| `overdrawn` | „Konto im Minus" | yes | on | „Ein Konto ist im Minus" |
| `low_balance` | Kontowecker | yes | on | „Kontowecker: Kontostand unter deiner Grenze" |
| `unusual` | „Größere Ausgabe" | yes | **off** | „Größere Ausgabe" |
| `duplicate` | „Doppelt abgebucht?" | yes | on | „Doppelt abgebucht?" |
| `refund` | „Geld zurück" | yes | on | „Geld zurück" |
| `contract_new` | „Neuer Vertrag erkannt" | yes | **off** | „Neuer Vertrag erkannt" |
| `price` | „Teurer geworden" / „Preisänderung angekündigt" (opens the contract when the mail's sender matches one, §2.10) | yes | on | „Ein Vertrag wird teurer" |
| `overdue` | „Nicht abgebucht" / „Noch nicht eingegangen" | yes | **off** | „Eine erwartete Zahlung fehlt" |
| `notice` | „Kündigungsfrist läuft ab" | yes | on | „Eine Kündigungsfrist läuft ab" |
| `review` | „Dein {Monat} im Rückblick" | yes | on | „Dein Monatsrückblick ist da" |
| `budget` | „Budget überschritten" (only this one is pushed; „wird knapp" is not) | yes | on | „Ein Budget ist überschritten" |
| `goal` | „Sparziel erreicht" | yes | on | „Sparziel erreicht" |
| `weekend` | Friday note (not a Hinweis) | yes | on | „Deine Wochenend-Übersicht ist da" |
| `consent_expiry` | „Bankfreigabe bald erneuern" / „abgelaufen" (14 days before the end, §2.10) | no, always | — | „Bankfreigabe bald erneuern" |
| `new_creditor` | „Neue Lastschrift von einem unbekannten Gläubiger" | no, always | — | „Neue Lastschrift von einem unbekannten Gläubiger" |
| `mini_transfer` | „Mini-Überweisung mit Text" | no, always | — | „Mini-Überweisung mit Text – Vorsicht" |
| `test` | `POST /api/push/test` | — | — | „So sehen Mitteilungen aus" |
| `failed_logins` | 10 failed or refused logins within 15 minutes (once per 15 minutes) | — | — | „Ungewöhnlich viele Fehlversuche bei der Anmeldung" |
| `security_check` | the self-check: a red result (at most once a week) or a block (at most once a day per reason) | — | — | „Sicherheitsprüfung braucht dich" |
| `new_push_device` | another device was added (`POST /api/push/subscribe`); not sent to the new one | — | — | „Neues Gerät für Mitteilungen angemeldet" |
| `start_failure` | the Mac server refused to start (port or socket taken); only if auto-unlock is on, at most once an hour | — | — | „Kassensturz konnte nicht starten" |
| `insight` | any other Hinweis | — | — | „Neuer Hinweis" |

Rules: at most 3 pushes per run; a Hinweis that disappears and comes back is pushed at most once a week; pushes only
for Hinweise created in the last 2 days. The switchable kinds are exactly the 16 rows of design-spec §5.13
(Mitteilungen), in that order and grouping: Kontostand & Gehalt = `salary, salary_missing, forecast, overdrawn,
low_balance, unusual, duplicate, refund`; Verträge = `contract_new, price, overdue, notice`; Rückblicke = `review,
weekend, budget, goal`.

---

## 5. Enumerations

### 5.1 Account types
`giro` Girokonto · `credit` Kreditkarte · `cash` Bargeld · `savings` Tagesgeld/Sparkonto · `depot` Depot · `other` Sonstiges.

### 5.2 Contract intervals (`interval` → `interval_label`)
`weekly` wöchentlich · `biweekly` alle 2 Wochen · `monthly` monatlich · `bimonthly` alle 2 Monate ·
`quarterly` vierteljährlich · `fourmonthly` alle 4 Monate · `halfyearly` halbjährlich · `yearly` jährlich.
The Rücklage für Jahresverträge covers `bimonthly` … `yearly`.

### 5.3 Goal icons
`plane` Reise · `house` Zuhause · `car` Auto · `gift` Geschenk · `heart` Herz · `target` Ziel.

### 5.4 Job `error_kind`

| Value | Meaning | Suggested sentence (show `job.error` below it) |
|---|---|---|
| `consent` | The bank consent is missing, expired or ended (also HTTP 401/403 on an account call) | „Die Freigabe bei {Bank} muss erneuert werden." → „Erneuern" when `renewal_allowed` |
| `credentials` | Enable Banking refused or lacks the application key or id (HTTP 401/403 outside a consent) | „Der Bankzugang muss am Mac neu eingerichtet werden." The command `kassensturz bank` comes separately (the web shows it in `commandBlock`), never inside the sentence |
| `bank_down` | The bank or Enable Banking answers with an error | „{Bank} ist gerade nicht erreichbar. Versuch es später noch einmal." |
| `rate_limit` | The bank's daily limit for unattended access | „Für heute lässt {Bank} keine weiteren Abrufe zu." |
| `network` | No connection, timeout, TLS problem | „Keine Verbindung zum Internet. Prüfe dein WLAN oder den Mobilfunk." |
| `locked` | Vault locked | „Bitte einmal mit deinem Passwort anmelden." |
| `cancelled` | Cancelled by the owner | — |
| `unknown` | Anything else | the friendly `job.error` |

There is no `approval_timeout` and no `unavailable` (those belonged to the removed login connectors).

### 5.5 Connection `status_kind`

| Value | When | Status line |
|---|---|---|
| `running` | a sync job runs | spinner + „Wird aktualisiert …" |
| `setup` | `kassensturz bank` not finished | „Einmal am Mac einrichten." (`error_text`); the command `kassensturz bank` only in the shared command block |
| `auth_needed` | no valid consent (or the bank ended it) | tag „Freigabe nötig" + „Erneuern" when `renewal_allowed`; `error_text` „Lesezugriff bei der Bank erlauben." unless `last_error` says more |
| `error` | the last sync failed | tag „Fehler" + `error_text` |
| `new` | never synced | „Noch nicht abgerufen" |
| `ok` | synced | „Aktuell · {agoShort(last_sync_at)} · {n} Konten" |

### 5.6 Insight `type` (stored) → `kind`
`salary`→`salary` · `overdue` (salary)→`salary_missing` · `overdue` (other)→`overdue` · `forecast` · `overdrawn` ·
`low_balance` · `unusual` · `duplicate` · `refund` · `contract`→`contract_new` · `price` · `notice` · `review` ·
`budget` · `goal` · `consent_expiry` · `new_creditor` · `mini_transfer`; anything else → `insight`.
Hinweise of kinds `forecast`, `budget`, `overdue`, `overdrawn`, `notice`, `low_balance` and `consent_expiry`
disappear on their own when the condition no longer holds.

---

## 6. Differences from design-spec §7 (and why)

| Design spec | This contract | Reason |
|---|---|---|
| §7.1 „migration 4" | Migration **5** in `db.py` (4 is the read-only switch). Adds `insights.subject` too. | build order (B1 took 4); security-model §3.23 |
| §7.1 setting `owner_address`; §7.12 letter uses it | Not stored; PATCH refuses it; the letter keeps the owner placeholder | security-model §3.21, §3.23 |
| §7.1 `push_types` default `{}` | `GET` returns the full merged map `{kind: bool}` | so the page never guesses defaults |
| §7.3 `auth/state` adds `demo`, `has_data`, `intro_seen` | They are in `GET /api/onboarding` (login required) | security-model §3.6 keeps `auth/state` minimal |
| `auth/state` has `unlocked` | `locked` (idle lock) and `demo_password` (test instance only) instead; the vault state is `overview.unlocked` | security-model §3.6, §3.7; build-plan §1.4 |
| Passwort ändern, App-Sperre on the phone only, „Automatisch entsperren" switch | Terminal only (`kassensturz passwort`, `auto-entsperren`); server-side idle lock with the activity header; read-only status | security-model §3.6, §3.7, §3.10, §3.21 |
| §7.4 DKB methods `dkb_web`, `fints`, TR `traderepublic` | Methods are only `enablebanking` and `csv`; TR is CSV-only | security-model §3.1, §3.21 |
| §7.4 `POST /api/connections`, `copy_credentials_from`, redirect URL from `request.base_url` | Gone (404); `kassensturz bank` on the Mac; the redirect URL is pinned | security-model §3.3 |
| §7.4 `status_kind` values | adds `running` and `setup` | Terminal setup |
| §7.4 `error_kind` values (`credentials`, `approval_timeout`, `bank_down`, `network`, `unavailable`, `unknown`) | `consent`, `credentials`, `bank_down`, `rate_limit`, `network`, `locked`, `cancelled`, `unknown`. A 401 during a sync means the consent ended → `consent`; a 401 outside a consent → `credentials`. | read-only Enable Banking only |
| §7.5 Hinweis titles like „{name} ist teurer geworden" | Fixed titles + separate `subject` | security-model §3.23 |
| §7.5 kinds | adds the always-on security kinds `consent_expiry`, `new_creditor`, `mini_transfer` | security-model §3.4, §3.23 |
| §7.6 Kontowecker title „{name} unter {X €}" | „Kontostand unter {X €}", `subject` = account name | §3.23 |
| §7.7 goal Hinweis title „Sparziel erreicht: {name}" | „Sparziel erreicht", `subject` = name | §3.23 |
| §7.10 reserve | Also lowers `projected_end` (status and forecast Hinweise use the same value) | „Forecast insights use the same value" |
| §7.11 cancel_by roll | Also rolls forward once the `cancel_by` of the current term has passed | the contract renewed; the next deadline is what matters |
| §7.15 CSV export by year | Not in the API; `kassensturz export --jahr` in the Terminal | build-plan §1.6, security-model §3.13 |
| „Komplette Sicherung" download; Apple-Pay text file in iCloud; Apple-Pay link always visible | Encrypted backups on the Mac with a status line (`GET /api/backup/status`); no file path setting; link shown once | security-model §3.13, §3.15 |
| §7.8 `net_rank` | Ranks by `left = income − expenses` (what the Rückblick hero shows) | consistency with the page |
| Budgets of a past period | `per_day = 0`, `projected = spent` | the period is over |
| §5.5 booking sheet „Belege aus dem Postfach": row „subject", meta „sender · date" | `emails[]` has `sender_domain` (no sender name, no address) and `subject_text`; the row shows `subject_text` under the label „Betreff (Text des Absenders)", the meta „{sender_domain} · {date}" | security-model §3.23 (data minimisation, third-party text) |
| §5.12.2 assistant step „E-Mail-Belege" with „E-Mail-Adresse" and „App-Passwort"; „Bankverbindungen › E-Mail-Belege" | No fields: a status sheet from `GET /api/mail/status` with the Terminal command `kassensturz yahoo einrichten`; Yahoo only | build-plan §4, security-model §3.21, §3.24 (the server never holds a mail credential) |
| §7.1 `saver_allowance_cents` int ≥ 0 | Only `100000` or `200000` | the two legal values (design-spec Einstellungen: segmented [1.000 € \| 2.000 €]) |
| §5.12.1 „Automatisch abrufen" menu [Aus, 3, 6, 12, 24] | `auto_sync: false` is „Aus"; `sync_hours` only 6, 12 or 24 (no 3) | PSD2 RTS Art. 36(5): at most four unattended fetches a day (security-model §3.4) |
| §7.2 „üblich" of the running period cut to the same day | Only the flexible part is cut; contract payments count by whole-period averages (`typical_fixed`) | a payment a day earlier must not read as „11-mal so viel wie üblich" |
| §2.8 dropped „Buchung aufteilen" | Split bookings exist (`PUT`/`DELETE /api/transactions/{id}/split`, `split`, `splits`, `part_amount_cents`); every evaluation counts the parts | Lead decision (final review): every Finanzguru function; it changes only Kassensturz's evaluation, never anything at the bank |
| §5 Konten › Vermögen chart on month ends | `history` on the same day of month as today; the hero change is `history[-1] − history[-2]` | the arrow must match the chart (lead decision, final review) |

---

## 7. Database (for reference)

Migration 5 (`kassensturz/db.py`): `contracts.notice_kind`, `contracts.provider_email`, `contracts.provider_address`,
`contracts.user_salary`, `accounts.low_balance_cents`, `goals.icon` (default `target`), `goals.archived`, `goals.sort`,
`insights.subject`. Existing Hinweis titles are rewritten to the fixed wording. A version-3 database migrates
without data loss (test `test_a_version_3_database_migrates_without_data_loss`).
Migration 6: `contracts.cancelled_at` (the day a contract was marked as cancelled, §3.8) and accounts made by hand
(`external_id` `manual:…`, no connection) with the old placeholder institution „Manuell" get `institution = ''`.
Migration 7 (final review): table `splits(id, tx_id → transactions ON DELETE CASCADE, category_id → categories ON DELETE
SET NULL, amount_cents, sort, created_at)` for „Buchung aufteilen" (§3.4). A contract made from a booking (§3.7) is a
manual contract with `merchant_key` set; the contract refresh links later bookings of that merchant and account within
±20 % and fills its dates, payments and `price_history`; detection then makes no second contract for that merchant.
The Yahoo app password lives in `~/Library/Application Support/Kassensturz-Abholer/app-passwort` (0600, folder 0700),
read only by the fetcher (security-model §3.24); `state.json` of the fetcher may carry `stuck_uid`.
Settings added by I2: `auto_sync` (global „Automatisch abrufen"); `sync_hours` now only 6, 12 or 24. A session record
may carry `locked: 1` (locked by `POST /api/auth/lock` until the password); a connection's plain `config` may carry
`consent_max_days`.
Settings added: `reserve_in_free`, `low_balance_cents`, `push_types`, `saver_allowance_cents`, `intro_seen`,
`setup_dismissed`, `salary_confirmed`, plus internal `salary_contract_id`, `low_balance_since`, `demo_goals`.

Settings of B3 (never sent to the client as stored; no schema migration):
- `auth` `{salt, hash, n, weak, demo, set_at}` · `vault` `{salt, n, wrapped, check}` (`check` = fingerprint of the vault key,
  so every process notices a rotation in the Terminal).
- `sessions` `{sha256(token): {id, created, seen, last_auth, step_up_at, label, device, push}}` (Unix seconds; changed only
  with single `json_set`/`json_remove` statements, so a Terminal command that ends sessions is never undone).
- `push_subscriptions` `[{id, subscription: {endpoint, keys}, label, created, session, confirmed}]`;
  `vapid` `{public, private_blob}` (private key encrypted with the vault key); `push_details`, `idle_lock_minutes`.
- `remote_lock` `{since, by: "app"|"terminal"}`; `emergency` `{since, by, steps, bank_pending, bank_finished_at, lifted_at?}`;
  `emergency_log` (last 10); `wallet_token_hash`; `auto_unlock`.

Settings of B4 (never sent to the client as stored; no schema migration):
- `backup` `{public_key, key_id, private: {kdf: "scrypt", n, r, p, salt, nonce, ciphertext}, created}` (the backup key
  pair; the private half only wrapped by the app password) · `backup_state` `{last_at, last_file, last_error, last_try,
  last_auto_day}`.
- `security_check_push` `{red_at, block_at, block_id}` · `start_failure_push_at`.
- `tailnet` (written by `kassensturz setup`): `{host, owner_login, owner_user_id, self_stable_id, self_ips, devices:
  [{stable_id, name, label, os, ips}], mac_pinned, transport, serve_target, socket, port, pinned_at}`. The former
  optional keys `tailnet_lock_optional` and `self_identity_optional` are ignored: the owner's decision to run without
  Tailnet Lock (V13) lives in `~/.config/kassensturz/setup.json` (`tailnet_lock.owner_accepted_without`, next to
  `sandbox.owner_accepted_without`), which the sandboxed server can read but not change; the Mac's own browser (V1)
  passes the gate without an identity header only when the owner pinned the Mac (security-model §8).
- Receipts of the Yahoo fetcher (M1, security-model §3.24; no schema migration): `emails` rows with `message_id`
  `yahoo:<32 hex>`, `connection_id` NULL, `sender_name` = the merchant name from the fetcher's sender list,
  `sender_addr` = `@<domain>` (never an address), `snippet` = the order number or `''`. Files:
  `~/Kassensturz-Daten/mail-spool/` (0700; `beleg-*.json` waiting for import, the fetcher's `status.json` and
  `state.json`) and `~/.config/kassensturz/yahoo.json` (masked address, date, sandbox decision).
- The plain `wallet_token` of older versions is hashed into `wallet_token_hash` at start and deleted; `wallet_file`
  is ignored. Files: encrypted backups `~/Kassensturz-Sicherungen/kassensturz-YYYY-MM-DD.kbak` (0600), the server's
  self-check report `~/Kassensturz-Daten/run/selfcheck.json` (0600).
