# Build plan: redesign + read-only security („Weg 1")

This file is the lead's decision record for the implementation. It sits on top of two specs:

- `docs/security-model.md` — security. **It always wins** over the design spec (see its §3.21).
- `docs/design-spec.md` — look, navigation, screens and new features.

Where this file says something different from either spec, **this file wins**.

## 1. Lead decisions (override the specs)

1. **No release signing.** The owner has no signing key and must not have to manage one. Drop the
   "signed, newer tags only" rule of security-model §3.17. `update-mac.command` instead:
   fetches the chosen version over HTTPS from `github.com/marcosthn01/kassensturz`, runs the
   **installed** guard-rail scanner against the new tree before any of its code runs, shows the
   summary in German and needs the owner to type `ja`. Keep the previous version for rollback.
   Record the residual risk honestly ("Wer dein GitHub-Konto übernimmt, könnte ein schädliches
   Update vorbereiten. Aktiv wird es erst, wenn du am Mac ja tippst, und die Prüfung meldet
   verbotene Änderungen.").
2. **macOS-only parts must degrade clearly.** Everything that calls macOS or Tailscale tools
   (`fdesetup`, `security`, `launchctl`, `sandbox-exec`, `tailscale …`, `pmset`, `tmutil`) goes
   through one small wrapper with timeouts, is unit-tested with recorded/mocked outputs, and maps
   unknown or garbled output to the state `unknown` with a German explanation. Nothing here can be
   run on a real Mac; `kassensturz check` must make every result understandable to a non-expert.
3. **Sandbox**: implement it (security-model §3.22). If `sandbox-exec` is missing or the canary
   check fails, `kassensturz setup` explains it and asks the owner once whether to continue
   without it; the answer is stored and shown in the self-check (yellow, not red).
4. **Test copies keep working.** Render/Docker test mode (`KASSENSTURZ_TEST_INSTANCE=1`) keeps
   honouring `KASSENSTURZ_INITIAL_PASSWORD` (the owner's running Render copy depends on it) and
   loads the demo household; without it the login screen shows the public demo password
   `kassensturz-demo`. Test mode never holds real accounts. Self-update stays test-mode-only.
5. **No phone snapshot** (security-model §3.12). **E-mail receipts come back, but only as the
   isolated Yahoo receipts fetcher of §4** (the owner insists the Yahoo mailbox is part of it). The
   web server itself never holds a mail credential and never imports `imaplib`/`smtplib`.
6. **Exports**: only in the Terminal (`kassensturz export`), design-spec §7.15 becomes a CLI option
   (`--jahr 2026`).
7. **Bank access**: DKB (giro, joint account, Visa if the bank returns it) only via Enable Banking
   AIS; the key pair is created with `kassensturz bank` on the Mac. Trade Republic only via its CSV
   export. Apple Pay via the Shortcut webhook (write-only). CSV import stays for every bank.
8. **German UI, "du"**, no English UI words; follow the design spec's vocabulary (§1.4).

## 2. Lanes and file ownership

Agents edit only files they own. Nobody runs git (the lead commits).

| Lane | Agent | Owns |
|---|---|---|
| backend | B1 read-only core | connectors removal, `sync.py`, `jobs.py`, `connectors/enablebanking.py`, new `net.py`, `cli_bank.py`, `security_migration.py`, `db.py`, `pyproject.toml`, `uv.lock`, `api/app.py`, `__main__.py`, tests it touches, new `tests/test_security_model.py` |
| backend | B2 redesign backend | design-spec §7 (minus the conflicts in security-model §3.21): `engine/*.py` (incl. `goals.py`), `db.py` (migration), `api/app.py`, `demo.py`, `push.py` kinds, tests; writes **`docs/api-contract.md`** |
| backend | B3 auth & secrets | security items `auth-sessions`, `vault-keychain-rotation`, `revoke-everywhere`, `push-privacy`, `security-headers`, `logging-redaction`; updates `docs/api-contract.md` |
| backend | B4 data & ops | `encrypted-backups`, `terminal-export`, `wallet-hardening`, `data-minimisation`, `modes-no-self-update`, `tr-csv-holdings`, `network-gate`, `self-check`; wires the setup lane's CLI into `__main__.py`; updates `docs/api-contract.md` |
| setup | S1 Mac setup | new files only: `install-mac.command`, `update-mac.command`, `uninstall-mac.command`, `macos/` (sandbox profile, LaunchAgent template), `kassensturz/setup_mac.py`, `kassensturz/macos.py` (tool wrapper), `kassensturz/update_scan.py`, `kassensturz/cli_setup.py` (exposes `register(subparsers)` for B4 to wire), `start.command`, `start.bat`, `tests/test_setup_mac.py`, `tests/test_update_scan.py` |
| docs | D1 | `README.md`, `docs/security-model.md` (updates for the decisions above), `docs/mac-einrichtung.md` (step-by-step for the owner, German, with what he clicks) |
| web | F1 foundation (visual) | design-spec foundation files: `web/styles.css`, `web/index.html`, `web/lib/dom.js`, `web/lib/charts.js`, `web/lib/format.js`, `web/lib/shared.js`, `web/lib/onboarding.js`, icons, manifest, `docs/ui-guide.md`. **Not** `app.js`, `lib/api.js`, `lib/jobs.js`, `lib/push.js`, `sw.js` until F2. It may make the minimal `app.js` shell changes needed for the new tab bar/navigation, as long as the login code stays as it is. |
| web | F2 foundation (secure shell) | `web/app.js`, `web/lib/api.js`, `web/lib/jobs.js`, `web/lib/push.js`, `web/sw.js` per security-model web-shared items, against `docs/api-contract.md` |
| web | P* pages | one agent per design-spec page package, plus the security web-page items for that page |

`docs/api-contract.md` is the single place where the backend lane documents every endpoint, request and
response field, error code and push kind that the web lane may use.

## 3. Quality gates (every agent)

- `…/dev/bin/python -m pytest -q -p no:cacheprovider -W ignore` green (path in the prompt).
- New behaviour has tests; security guarantees have guard-rail tests.
- Web agents: design-spec §8.3 gates (screenshots light/dark mobile + desktop, no console errors,
  no NaN/undefined/null, no horizontal scroll at 390 px, 44 px targets, tokens only).
- Report: what was done, files changed, open points, anything another lane must know.

## 4. Yahoo receipts: isolated, read-only fetcher (package M1, after the backend lane)

The owner requires his Yahoo mailbox to be connected. It is built as a separate, privilege-separated
helper so that the guarantees of the security model still hold for the web server.

1. **Separate process and package.** New top-level package `kassensturz_mail/` (not imported by
   `kassensturz/`), started by its own LaunchAgent (e.g. every 30 minutes) with its own sandbox
   profile `macos/kassensturz-mail.sb`: outbound only TCP 993 plus DNS, write access only to the
   spool folder `~/Kassensturz-Daten/mail-spool/`, read access only to its own program files. No
   listening socket, no access to the Kassensturz database or vault.
2. **Credential.** A Yahoo *app password* (revocable in Yahoo's account security), entered only in the
   Terminal with `kassensturz yahoo einrichten` and stored in the login keychain (service name
   `kassensturz-yahoo`, via `kassensturz/macos.py`, password on stdin, never argv). Only the fetcher
   reads it. `kassensturz yahoo entfernen` deletes it. The web app shows only the status and the
   Terminal command; there is no form for it.
3. **Read-only by construction.** TLS with certificate and hostname verification against
   `imap.mail.yahoo.com:993`; `EXAMINE` (never `SELECT`), `BODY.PEEK[]`, `UID SEARCH` with `FROM`
   restricted to an allowlist of receipt senders (Amazon, PayPal, Apple, Lieferando, Zalando, DB,
   Uber, Spotify, Netflix, … configurable in `kassensturz_mail/senders.txt`) and `SINCE` the last run.
   Guard-rail tests fail on `smtplib`, `STORE`, `APPEND`, `COPY`, `MOVE`, `EXPUNGE`, `DELETE`,
   `SELECT`, `.select(`, `uid('store'`, and on any `imaplib` import outside `kassensturz_mail/`.
4. **Data minimisation.** The fetcher parses each receipt (merchant, total amount, date, order number,
   sender domain, at most the subject) with pure parsing code and writes one JSON file per receipt
   (0600) to the spool. Raw mails are never stored. The server imports and deletes spool files, then
   runs the existing receipt matching.
5. **Status and limits.** The fetcher writes `status.json` (last run, count, fixed error codes, never
   mail text). Caps: at most 200 mails per run, 2 MB per mail, 60 s per run.
6. **Docs.** Security model: new section for the fetcher with its residual risk (whoever controls the
   unlocked Mac can read the keychain item, like any mail app on the Mac; the app password can only
   read and send mail, the fetcher itself can only read; revoke it at Yahoo). `docs/mac-einrichtung.md`:
   how to create the app password at Yahoo and run `kassensturz yahoo einrichten`.
