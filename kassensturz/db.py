"""SQLite storage: one connection per thread, schema migrations by user_version.

Amounts are integer cents, dates are ISO strings (YYYY-MM-DD), timestamps are UTC ISO strings.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE connections (
        id INTEGER PRIMARY KEY,
        type TEXT NOT NULL,
        name TEXT NOT NULL,
        config TEXT NOT NULL DEFAULT '{}',
        secrets BLOB,
        state BLOB,
        status TEXT NOT NULL DEFAULT 'new',
        last_sync_at TEXT,
        last_error TEXT,
        auto_sync INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );

    CREATE TABLE categories (
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL UNIQUE,
        parent_id INTEGER REFERENCES categories(id),
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        icon TEXT NOT NULL DEFAULT '',
        color TEXT NOT NULL DEFAULT '',
        sort INTEGER NOT NULL DEFAULT 0,
        builtin INTEGER NOT NULL DEFAULT 1
    );

    CREATE TABLE accounts (
        id INTEGER PRIMARY KEY,
        connection_id INTEGER REFERENCES connections(id) ON DELETE SET NULL,
        external_id TEXT,
        name TEXT NOT NULL,
        institution TEXT NOT NULL DEFAULT '',
        type TEXT NOT NULL DEFAULT 'giro',
        iban TEXT,
        currency TEXT NOT NULL DEFAULT 'EUR',
        balance_cents INTEGER,
        balance_date TEXT,
        include_liquid INTEGER NOT NULL DEFAULT 1,
        include_networth INTEGER NOT NULL DEFAULT 1,
        hidden INTEGER NOT NULL DEFAULT 0,
        shared INTEGER NOT NULL DEFAULT 0,
        holders TEXT NOT NULL DEFAULT '',
        demo INTEGER NOT NULL DEFAULT 0,
        sort INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX idx_accounts_external ON accounts(connection_id, external_id);

    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        uid TEXT NOT NULL,
        booking_date TEXT NOT NULL,
        value_date TEXT,
        amount_cents INTEGER NOT NULL,
        currency TEXT NOT NULL DEFAULT 'EUR',
        counterparty TEXT NOT NULL DEFAULT '',
        counterparty_iban TEXT,
        purpose TEXT NOT NULL DEFAULT '',
        booking_text TEXT NOT NULL DEFAULT '',
        creditor_id TEXT,
        mandate_ref TEXT,
        e2e_ref TEXT,
        status TEXT NOT NULL DEFAULT 'booked',
        source TEXT NOT NULL DEFAULT '',
        merchant TEXT,
        merchant_key TEXT,
        merchant_override TEXT,
        category_id INTEGER REFERENCES categories(id),
        category_src TEXT,
        category_hint TEXT,
        is_transfer INTEGER NOT NULL DEFAULT 0,
        transfer_peer_id INTEGER,
        transfer_account_id INTEGER,
        excluded INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        tags TEXT NOT NULL DEFAULT '',
        contract_id INTEGER,
        raw TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        UNIQUE(account_id, uid)
    );
    CREATE INDEX idx_tx_date ON transactions(booking_date);
    CREATE INDEX idx_tx_account_date ON transactions(account_id, booking_date);
    CREATE INDEX idx_tx_merchant ON transactions(merchant_key);
    CREATE INDEX idx_tx_category ON transactions(category_id);
    CREATE INDEX idx_tx_contract ON transactions(contract_id);

    CREATE TABLE rules (
        id INTEGER PRIMARY KEY,
        field TEXT NOT NULL,
        op TEXT NOT NULL,
        pattern TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
        amount_sign INTEGER NOT NULL DEFAULT 0,
        source TEXT NOT NULL DEFAULT 'user',
        created_at TEXT NOT NULL,
        UNIQUE(field, op, pattern, amount_sign)
    );

    CREATE TABLE contracts (
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        merchant_key TEXT,
        category_id INTEGER REFERENCES categories(id),
        account_id INTEGER,
        direction TEXT NOT NULL,
        interval TEXT NOT NULL,
        amount_cents INTEGER NOT NULL,
        variable INTEGER NOT NULL DEFAULT 0,
        first_date TEXT,
        last_date TEXT,
        next_date TEXT,
        occurrences INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'active',
        is_salary INTEGER NOT NULL DEFAULT 0,
        price_history TEXT NOT NULL DEFAULT '[]',
        user_state TEXT NOT NULL DEFAULT '',
        user_name TEXT,
        user_category_id INTEGER,
        cancel_notice_days INTEGER,
        term_end TEXT,
        note TEXT NOT NULL DEFAULT '',
        manual INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE budgets (
        category_id INTEGER PRIMARY KEY REFERENCES categories(id) ON DELETE CASCADE,
        amount_cents INTEGER NOT NULL,
        rollover INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );

    CREATE TABLE balance_snapshots (
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        date TEXT NOT NULL,
        balance_cents INTEGER NOT NULL,
        PRIMARY KEY (account_id, date)
    );

    CREATE TABLE positions (
        id INTEGER PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
        isin TEXT NOT NULL,
        name TEXT NOT NULL,
        quantity REAL NOT NULL,
        price REAL,
        value_cents INTEGER NOT NULL,
        cost_cents INTEGER,
        currency TEXT NOT NULL DEFAULT 'EUR',
        updated_at TEXT NOT NULL,
        UNIQUE(account_id, isin)
    );

    CREATE TABLE emails (
        id INTEGER PRIMARY KEY,
        connection_id INTEGER REFERENCES connections(id) ON DELETE CASCADE,
        message_id TEXT NOT NULL UNIQUE,
        date TEXT NOT NULL,
        sender_name TEXT NOT NULL DEFAULT '',
        sender_addr TEXT NOT NULL DEFAULT '',
        subject TEXT NOT NULL DEFAULT '',
        snippet TEXT NOT NULL DEFAULT '',
        amounts TEXT NOT NULL DEFAULT '[]',
        merchant_hint TEXT,
        kind TEXT NOT NULL DEFAULT 'receipt',
        tx_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
        score REAL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_emails_tx ON emails(tx_id);
    CREATE INDEX idx_emails_date ON emails(date);

    CREATE TABLE wallet_events (
        id INTEGER PRIMARY KEY,
        ts TEXT NOT NULL,
        merchant TEXT NOT NULL DEFAULT '',
        amount_cents INTEGER,
        card TEXT NOT NULL DEFAULT '',
        raw TEXT,
        tx_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
        pending_tx_id INTEGER,
        created_at TEXT NOT NULL
    );

    CREATE TABLE insights (
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL UNIQUE,
        type TEXT NOT NULL,
        severity TEXT NOT NULL DEFAULT 'info',
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        date TEXT NOT NULL,
        dismissed INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );

    CREATE TABLE goals (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        target_cents INTEGER NOT NULL,
        saved_cents INTEGER NOT NULL DEFAULT 0,
        account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
        deadline TEXT,
        created_at TEXT NOT NULL
    );

    CREATE TABLE sync_log (
        id INTEGER PRIMARY KEY,
        connection_id INTEGER,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        status TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        stats TEXT NOT NULL DEFAULT '{}'
    );
    """,
    # 2: push notifications
    """
    ALTER TABLE insights ADD COLUMN notified INTEGER NOT NULL DEFAULT 0;
    UPDATE insights SET notified=1;
    """,
    # 3: nominal day of month a contract is due on (before weekend shifts)
    """
    ALTER TABLE contracts ADD COLUMN due_day INTEGER;
    """,
    # 4: read-only installation (security-model §3.2). Connector secrets and state move into one
    # encrypted `vault_blob`; the `secrets` column is dropped, so an old program version can never
    # store a PIN or password in this database again (its INSERT fails). `consent_until` is the
    # plain expiry date of the bank consent, for status lines and reminders without the vault.
    # Applied here only on databases with nothing to wipe; otherwise `kassensturz setup` runs it
    # (kassensturz/security_migration.py), after listing what the owner has to change.
    """
    ALTER TABLE connections ADD COLUMN vault_blob BLOB;
    ALTER TABLE connections ADD COLUMN consent_until TEXT;
    ALTER TABLE connections DROP COLUMN secrets;
    ALTER TABLE connections DROP COLUMN state;
    """,
    # 5: redesign (design-spec §7.1; it calls this "migration 4", which the read-only switch took).
    # Notice presets, the provider's address for the cancellation letter, the owner's answer to
    # "Ist das dein Gehalt?", the Kontowecker per account, Sparziele, and the `subject` of a Hinweis
    # (security-model §3.23: titles are fixed wording, a third-party name only appears in `subject`).
    # There is deliberately no `owner_address` (security-model §3.21).
    """
    ALTER TABLE contracts ADD COLUMN notice_kind TEXT;
    ALTER TABLE contracts ADD COLUMN provider_email TEXT;
    ALTER TABLE contracts ADD COLUMN provider_address TEXT;
    ALTER TABLE contracts ADD COLUMN user_salary INTEGER;
    ALTER TABLE accounts ADD COLUMN low_balance_cents INTEGER;
    ALTER TABLE goals ADD COLUMN icon TEXT NOT NULL DEFAULT 'target';
    ALTER TABLE goals ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE goals ADD COLUMN sort INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE insights ADD COLUMN subject TEXT NOT NULL DEFAULT '';
    UPDATE insights SET title = CASE
        WHEN key LIKE 'mailprice:%' THEN 'Preisänderung angekündigt'
        WHEN type = 'salary' THEN 'Dein Gehalt ist da'
        WHEN type = 'price' THEN 'Teurer geworden'
        WHEN type = 'contract' THEN 'Neuer Vertrag erkannt'
        WHEN type = 'overdue' AND title = 'Gehalt noch nicht da' THEN title
        WHEN type = 'overdue' AND title LIKE 'Noch nicht eingegangen%' THEN 'Noch nicht eingegangen'
        WHEN type = 'overdue' THEN 'Nicht abgebucht'
        WHEN type = 'notice' THEN 'Kündigungsfrist läuft ab'
        WHEN type = 'duplicate' THEN 'Doppelt abgebucht?'
        WHEN type = 'unusual' THEN 'Größere Ausgabe'
        WHEN type = 'refund' THEN 'Geld zurück'
        WHEN type = 'budget' AND title LIKE '%überschritten' THEN 'Budget überschritten'
        WHEN type = 'budget' AND title LIKE '%wird knapp' THEN 'Budget wird knapp'
        WHEN type = 'budget' THEN 'Budget fast aufgebraucht'
        WHEN type = 'overdrawn' THEN 'Konto im Minus'
        ELSE title END;
    UPDATE insights SET body = '' WHERE type = 'salary' OR key LIKE 'mailprice:%';
    """,
    # 6: the day a contract was marked as cancelled (its effective term end stays the one the cancellation was
    # in time for, api-contract §3.8), and no placeholder institution „Manuell“ for accounts made by hand.
    """
    ALTER TABLE contracts ADD COLUMN cancelled_at TEXT;
    UPDATE accounts SET institution = '' WHERE institution = 'Manuell' AND connection_id IS NULL
        AND external_id LIKE 'manual:%';
    """,
    # 7: „Buchung aufteilen“ (api-contract §3.4): a booking split across categories. The parts sum exactly to the
    # booking's amount and carry its sign; every evaluation counts the parts instead of the whole booking. Only
    # Kassensturz's own evaluation changes, never anything at the bank. Deleting the booking deletes its parts.
    """
    CREATE TABLE splits (
        id INTEGER PRIMARY KEY,
        tx_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
        category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        amount_cents INTEGER NOT NULL,
        sort INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_splits_tx ON splits(tx_id);
    CREATE INDEX idx_splits_category ON splits(category_id);
    """,
    # 8: indexes for the lookups every refresh makes: Apple-Pay events by booking, and the pending bookings.
    """
    CREATE INDEX IF NOT EXISTS idx_wallet_tx ON wallet_events(tx_id);
    CREATE INDEX IF NOT EXISTS idx_wallet_pending ON wallet_events(pending_tx_id);
    CREATE INDEX IF NOT EXISTS idx_tx_pending ON transactions(account_id) WHERE status<>'booked';
    """,
    # 9: the amount history of a budget (api-contract §2.8). Every period uses the amount valid at its start, so a
    # changed amount neither rewrites the past periods nor makes the carry-over jump. One row per budget from its
    # start; a new budget (any INSERT) starts its history afresh.
    """
    CREATE TABLE budget_amounts (
        category_id INTEGER NOT NULL REFERENCES budgets(category_id) ON DELETE CASCADE,
        amount_cents INTEGER NOT NULL,
        valid_from TEXT NOT NULL,
        PRIMARY KEY (category_id, valid_from)
    );
    INSERT INTO budget_amounts(category_id, amount_cents, valid_from)
        SELECT category_id, amount_cents, substr(created_at, 1, 10) FROM budgets;
    CREATE TRIGGER budget_amounts_new AFTER INSERT ON budgets BEGIN
        DELETE FROM budget_amounts WHERE category_id = NEW.category_id;
        INSERT INTO budget_amounts(category_id, amount_cents, valid_from)
            VALUES (NEW.category_id, NEW.amount_cents, substr(NEW.created_at, 1, 10));
    END;
    """,
    # 10: review round 3. `cash_credited`: a cash withdrawal credited once to the owner's cash account (api-contract
    # §2.7, SW-02); the bookings stored before this version count as credited (the owner kept that balance by hand).
    # The owner's correction of a contract's rhythm and amount (§2.9, SW-04). Account names never hold a full IBAN and
    # are cut cleanly (§2.2, RT3-01); bank and third-party texts lose their direction marks (QA-11). The owner's own
    # notes stay as they are. The SQL functions are registered on every connection (Database.conn).
    """
    ALTER TABLE transactions ADD COLUMN cash_credited INTEGER NOT NULL DEFAULT 0;
    UPDATE transactions SET cash_credited = 1;
    ALTER TABLE contracts ADD COLUMN user_interval TEXT;
    ALTER TABLE contracts ADD COLUMN user_amount_cents INTEGER;
    UPDATE accounts SET name = ks_account_label(name) WHERE name <> ks_account_label(name);
    UPDATE transactions SET counterparty = ks_strip_bidi(counterparty), purpose = ks_strip_bidi(purpose),
        booking_text = ks_strip_bidi(booking_text), merchant = ks_strip_bidi(merchant),
        merchant_override = ks_strip_bidi(merchant_override)
        WHERE ks_has_bidi(counterparty) OR ks_has_bidi(purpose) OR ks_has_bidi(booking_text) OR ks_has_bidi(merchant)
           OR ks_has_bidi(merchant_override);
    UPDATE contracts SET name = ks_mask_ibans(ks_strip_bidi(name)) WHERE ks_has_bidi(name) OR name <> ks_mask_ibans(name);
    """,
]

# user_version once the read-only migration has run. Below it the database may still hold the
# credentials of removed connectors, and the server serves no data (blocked mode `migration`).
SECURITY_VERSION = 4
# Seconds a statement on a shared-cache in-memory database (tests) waits for a table lock, like busy_timeout.
MEMORY_LOCK_WAIT = 30
# Connection types that survive the switch to read-only.
KEPT_CONNECTION_TYPES = ("enablebanking", "demo")


def security_migration_is_trivial(con: sqlite3.Connection) -> bool:
    """True when migration 4 can run unattended: no stored secret or state, no removed connector.

    Otherwise the old credentials must first be listed for the owner (with his password) and
    wiped, which only `kassensturz setup` does.
    """
    columns = {row[1] for row in con.execute("PRAGMA table_info(connections)").fetchall()}
    if "secrets" not in columns:
        return True
    for type_, has_blob in con.execute(
        "SELECT type, (secrets IS NOT NULL OR state IS NOT NULL) FROM connections"
    ).fetchall():
        if has_blob or type_ not in KEPT_CONNECTION_TYPES:
            return False
    return True


def _private(path: Path, mode: int) -> None:
    """Only the owner may read the finance data (no effect on Windows)."""
    try:
        if path.exists():
            os.chmod(path, mode)
    except OSError:
        pass


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def split_tags(text: Optional[str]) -> list[str]:
    """The Stichwörter of a booking: comma-separated, trimmed, without empty entries."""
    return [part.strip() for part in str(text or "").split(",") if part.strip()]


def has_tag(tags: Optional[str], tag: Optional[str]) -> int:
    """SQL function ks_has_tag(tags, tag): exact, case-insensitive match against one element."""
    wanted = str(tag or "").strip().casefold()
    return int(bool(wanted) and any(part.casefold() == wanted for part in split_tags(tags)))


def _strip_bidi(text: Optional[str]) -> Optional[str]:
    """SQL function ks_strip_bidi(text): bank text without direction marks (NULL stays NULL)."""
    from .engine.text import strip_bidi

    return strip_bidi(text) if isinstance(text, str) else text


def _has_bidi(text: Optional[str]) -> int:
    from .engine.text import BIDI

    return int(isinstance(text, str) and BIDI.search(text) is not None)


def _account_label(text: Optional[str]) -> str:
    """SQL function ks_account_label(name): an account name as it may be stored (engine.text.account_label)."""
    from .engine.text import account_label

    return account_label(text) or (text if isinstance(text, str) and text else "Konto")


def _fold(text: Optional[str]) -> str:
    """SQL function ks_fold(text): lower case, umlauts transliterated, accents removed (search, SW-07)."""
    from .engine.text import search_fold

    return search_fold(text if isinstance(text, str) else ("" if text is None else str(text)))


def _mask_ibans(text: Optional[str]) -> str:
    """SQL function ks_mask_ibans(text): the text with every IBAN masked, as the app shows it."""
    from .engine.text import mask_ibans_in_text

    return mask_ibans_in_text(text if isinstance(text, str) else ("" if text is None else str(text)))


class Database:
    """Thin wrapper around sqlite3 with one connection per thread."""

    # True on the Mac (set by the app and the Terminal commands): the first real account removes sample data an older
    # version left behind (engine.importer.ensure_account, api-contract §3.13).
    no_sample_data = False

    def __init__(self, path: Path | str):
        self.path = str(path)
        self._local = threading.local()
        self._memory_uri: Optional[str] = None
        self._keepalive: Optional[sqlite3.Connection] = None
        if self.path == ":memory:":
            # A shared in-memory database so that every thread sees the same data (used in tests).
            self._memory_uri = f"file:kassensturz_{id(self)}?mode=memory&cache=shared"
            self._keepalive = sqlite3.connect(self._memory_uri, uri=True, check_same_thread=False)
        else:
            folder = Path(self.path).parent
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            _private(folder, 0o700)
        self.migrate()
        if not self._memory_uri:
            for suffix in ("", "-wal", "-shm"):
                _private(Path(self.path + suffix), 0o600)

    # -- connections -------------------------------------------------------------------------

    def conn(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            if self._memory_uri:
                con = sqlite3.connect(self._memory_uri, uri=True, timeout=30)
            else:
                con = sqlite3.connect(self.path, timeout=30)
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA synchronous=NORMAL")
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA busy_timeout=30000")
            # Deleted content is overwritten with zeros instead of lingering in free pages.
            con.execute("PRAGMA secure_delete=ON")
            # The write-ahead log shrinks back to at most 4 MB after a checkpoint.
            con.execute("PRAGMA journal_size_limit=4194304")
            con.create_function("ks_has_tag", 2, has_tag, deterministic=True)
            # Search sees texts only as every answer shows them: IBANs masked (security-model §3.23).
            con.create_function("ks_mask_ibans", 1, _mask_ibans, deterministic=True)
            con.create_function("ks_fold", 1, _fold, deterministic=True)
            con.create_function("ks_strip_bidi", 1, _strip_bidi, deterministic=True)
            con.create_function("ks_has_bidi", 1, _has_bidi, deterministic=True)
            con.create_function("ks_account_label", 1, _account_label, deterministic=True)
            self._local.con = con
        return con

    def close(self) -> None:
        con = getattr(self._local, "con", None)
        if con is not None:
            con.close()
            self._local.con = None
        if self._keepalive is not None:
            self._keepalive.close()
            self._keepalive = None

    def migrate(self) -> None:
        con = self.conn()
        version = con.execute("PRAGMA user_version").fetchone()[0]
        for index in range(version, len(MIGRATIONS)):
            if index + 1 == SECURITY_VERSION and not security_migration_is_trivial(con):
                break  # old credentials present: waits for `kassensturz setup`
            con.executescript("BEGIN;\n" + MIGRATIONS[index] + f"\nPRAGMA user_version={index + 1};\nCOMMIT;")

    @property
    def version(self) -> int:
        return int(self.conn().execute("PRAGMA user_version").fetchone()[0])

    @property
    def security_migration_pending(self) -> bool:
        """The read-only migration has not run: removed connectors' credentials may still be here."""
        return self.version < SECURITY_VERSION or "secrets" in self.columns("connections")

    def columns(self, table: str) -> set[str]:
        return {row[1] for row in self.conn().execute(f"PRAGMA table_info({table})").fetchall()}

    def checkpoint(self) -> None:
        """Once a day: write the write-ahead log back into the database file and empty it, and let SQLite refresh
        its query statistics (`PRAGMA optimize`)."""
        con = self.conn()
        if getattr(self._local, "in_tx", False):
            return
        if not self._memory_uri:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.execute("PRAGMA optimize")

    def vacuum(self) -> None:
        """Rebuild the file so deleted data is gone from it, then empty the write-ahead log."""
        con = self.conn()
        if getattr(self._local, "in_tx", False):
            raise RuntimeError("VACUUM inside a transaction")
        con.commit()
        con.execute("VACUUM")
        if not self._memory_uri:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # -- queries -----------------------------------------------------------------------------

    def _retry(self, fn):
        """Shared-cache in-memory databases (tests) report a table lock at once instead of waiting
        like busy_timeout does for files; wait there as long as busy_timeout would (30 s). File databases
        are unaffected."""
        if not self._memory_uri:
            return fn()
        deadline = time.monotonic() + MEMORY_LOCK_WAIT
        while True:
            try:
                return fn()
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or time.monotonic() > deadline:
                    raise
                time.sleep(0.005)

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        return self._retry(lambda: [dict(row) for row in self.conn().execute(sql, tuple(params)).fetchall()])

    def one(self, sql: str, params: Iterable[Any] = ()) -> Optional[dict]:
        row = self._retry(lambda: self.conn().execute(sql, tuple(params)).fetchone())
        return dict(row) if row is not None else None

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        row = self._retry(lambda: self.conn().execute(sql, tuple(params)).fetchone())
        return row[0] if row is not None else None

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        """Run a single statement and commit, unless inside a `transaction()` block."""
        con = self.conn()
        cur = self._retry(lambda: con.execute(sql, tuple(params)))
        if not getattr(self._local, "in_tx", False):
            self._retry(con.commit)
        return cur

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        con = self.conn()
        rows = [tuple(row) for row in rows]
        self._retry(lambda: con.executemany(sql, rows))
        if not getattr(self._local, "in_tx", False):
            self._retry(con.commit)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Group statements into one commit. Nested blocks join the outer one.

        Shared-cache in-memory databases (tests) lock per table and never wait; two transactions that each
        hold a lock the other needs would both give up. There a block therefore takes the single write
        transaction up front (BEGIN IMMEDIATE, waiting while another block holds it), so it never waits while
        holding something. File databases keep SQLite's WAL behaviour (busy_timeout)."""
        con = self.conn()
        if getattr(self._local, "in_tx", False):
            yield con
            return
        if self._memory_uri and not con.in_transaction:
            self._retry(lambda: con.execute("BEGIN IMMEDIATE"))
        self._local.in_tx = True
        try:
            yield con
            self._retry(con.commit)
        except BaseException:
            con.rollback()
            raise
        finally:
            self._local.in_tx = False

    # -- settings ----------------------------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        value = self.scalar("SELECT value FROM settings WHERE key=?", (key,))
        return default if value is None else json.loads(value)

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
