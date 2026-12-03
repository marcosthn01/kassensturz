"""Sparziele: save towards something (a holiday, a move, a new bike) with an optional deadline.

The saved amount is either the balance of a linked account ("Auf einem Konto") or a number the
owner keeps up to date himself ("Selbst eintragen"). With a deadline, Kassensturz works out how
much to put aside per month and whether the goal is on track.
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, Optional

from ..db import Database
from .text import account_label, days_in_month, parse_amount, to_date

ICONS = ("plane", "house", "car", "gift", "heart", "target")
MAX_NAME = 60
MAX_CENTS = 100_000_000_00  # 100 Mio. €
ON_TRACK_RATIO = 0.95
MONTH = re.compile(r"(\d{4})-(\d{2})")


def deadline_from_month(value: Any) -> Optional[str]:
    """'2027-06' -> '2027-06-30' (a deadline is stored as the last day of its month). None stays None."""
    if value is None or value == "":
        return None
    match = MONTH.fullmatch(str(value).strip()) if isinstance(value, str) else None
    if not match:
        raise ValueError("Bitte das Zieldatum als Monat angeben (z. B. 2027-06).")
    year, month = int(match.group(1)), int(match.group(2))
    if not (2000 <= year <= 2100 and 1 <= month <= 12):
        raise ValueError("Bitte ein gültiges Zieldatum angeben.")
    return date(year, month, days_in_month(year, month)).isoformat()


def months_left(today: date, deadline: date) -> int:
    """Calendar months from the current one to the deadline's month, both included; at least 1."""
    return max(1, (deadline.year - today.year) * 12 + deadline.month - today.month + 1)


def compute(goal: dict, today: date, account: Optional[dict] = None) -> dict:
    """The goal as the API returns it, with progress, monthly need and status.

    `account` is the linked account ({"balance": cents or None, "name": ...}) when the goal has one.
    """
    target = int(goal["target_cents"])
    linked = goal.get("account_id") is not None and account is not None
    saved = int(account.get("balance") or 0) if linked else int(goal.get("saved_cents") or 0)
    deadline = to_date(goal["deadline"]) if goal.get("deadline") else None
    progress = min(1.0, max(0.0, saved / target)) if target > 0 else 1.0
    out = {
        "id": goal["id"],
        "name": goal["name"],
        "icon": goal.get("icon") or "target",
        "target": target,
        "saved": saved,
        "saved_manual": int(goal.get("saved_cents") or 0),
        "account_id": goal.get("account_id") if linked else None,
        "account_name": account_label(account.get("name")) if linked else None,
        "deadline": deadline.isoformat() if deadline else None,
        "deadline_month": deadline.strftime("%Y-%m") if deadline else None,
        "created_at": goal["created_at"],
        "progress": round(progress, 4),
        "months_left": None,
        "per_month_needed": None,
        "expected_now": None,
        "status": "open",
        "archived": bool(goal.get("archived")),
        "sort": int(goal.get("sort") or 0),
    }
    if deadline:
        left = months_left(today, deadline)
        created = to_date(goal["created_at"])
        total_days = (deadline - created).days
        elapsed = min(max(0, (today - created).days), max(0, total_days))
        expected = target if total_days <= 0 else int(round(target * elapsed / total_days))
        out.update(months_left=left, per_month_needed=int(math.ceil(max(0, target - saved) / left)), expected_now=expected)
    if saved >= target:
        out["status"] = "done"
    elif deadline and (deadline.year, deadline.month) < (today.year, today.month):
        # The deadline month has passed and the goal is not reached (QA-10): no rate any more, „Frist vorbei“.
        out.update(status="overdue", months_left=0, per_month_needed=None)
    elif deadline:
        out["status"] = "on_track" if saved >= ON_TRACK_RATIO * out["expected_now"] else "behind"
    return out


def list_goals(db: Database, today: date, archived: Optional[bool] = False) -> list[dict]:
    """Goals in their order (`sort`, then oldest first). archived=None lists all."""
    where = "" if archived is None else f" WHERE g.archived={1 if archived else 0}"
    rows = db.all(
        f"""SELECT g.*, a.balance_cents AS account_balance, a.name AS account_name
            FROM goals g LEFT JOIN accounts a ON a.id = g.account_id{where} ORDER BY g.sort, g.id"""
    )
    return [compute(row, today, _linked(row)) for row in rows]


def _linked(row: dict) -> Optional[dict]:
    if row["account_id"] is None or row["account_name"] is None:
        return None
    return {"balance": row["account_balance"], "name": row["account_name"]}


def get_goal(db: Database, goal_id: int, today: date) -> Optional[dict]:
    row = db.one(
        """SELECT g.*, a.balance_cents AS account_balance, a.name AS account_name
           FROM goals g LEFT JOIN accounts a ON a.id = g.account_id WHERE g.id=?""", (goal_id,))
    if row is None:
        return None
    return compute(row, today, _linked(row))


def top_goal(db: Database, today: date) -> Optional[dict]:
    """The one Sparziel for the Übersicht: not archived, not done; the earliest deadline, else the
    highest progress."""
    open_goals = [g for g in list_goals(db, today) if g["status"] != "done"]
    if not open_goals:
        return None
    dated = [g for g in open_goals if g["deadline"]]
    if dated:
        return min(dated, key=lambda g: (g["deadline"], g["id"]))
    return max(open_goals, key=lambda g: (g["progress"], -g["id"]))


# -- input --------------------------------------------------------------------------------------


def _cents(data: dict, text_key: str, cents_key: str, *, required: bool, label: str) -> Optional[int]:
    if cents_key in data and data[cents_key] is not None:
        value = data[cents_key]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{label}: bitte einen Betrag in Cent angeben.")
    elif text_key in data and data[text_key] not in (None, ""):
        value = parse_amount(data[text_key] if isinstance(data[text_key], (str, int, float)) else None)
        if value is None:
            raise ValueError(f"{label}: bitte einen Betrag angeben.")
    elif required:
        raise ValueError(f"{label}: bitte einen Betrag angeben.")
    else:
        return None
    if value < 0 or value > MAX_CENTS:
        raise ValueError(f"{label}: der Betrag ist nicht möglich.")
    return int(value)


def _account(db: Database, value: Any) -> Optional[int]:
    if value in (None, "", 0):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isdigit():
        raise ValueError("Konto nicht gefunden.")
    account_id = int(value)
    if not db.scalar("SELECT 1 FROM accounts WHERE id=? AND hidden=0", (account_id,)):
        raise ValueError("Konto nicht gefunden.")
    return account_id


def _name(value: Any) -> str:
    name = " ".join(str(value or "").split()) if isinstance(value, str) else ""
    if not name:
        raise ValueError("Bitte einen Namen angeben.")
    if len(name) > MAX_NAME:
        raise ValueError(f"Der Name darf höchstens {MAX_NAME} Zeichen lang sein.")
    return name


def _icon(value: Any) -> str:
    if value not in ICONS:
        raise ValueError("Unbekanntes Symbol.")
    return value


def _deadline(value: Any, today: date) -> Optional[str]:
    deadline = deadline_from_month(value)
    if deadline and deadline[:7] < today.strftime("%Y-%m"):
        raise ValueError("Das Zieldatum liegt in der Vergangenheit.")
    return deadline


def create_goal(db: Database, data: dict, today: date) -> int:
    name = _name(data.get("name"))
    target = _cents(data, "target", "target_cents", required=True, label="Ziel")
    if not target:
        raise ValueError("Ziel: bitte einen Betrag über 0 € angeben.")
    icon = _icon(data.get("icon") or "target")
    deadline = _deadline(data.get("deadline"), today)
    account_id = _account(db, data.get("account_id"))
    saved = _cents(data, "saved", "saved_cents", required=False, label="Schon gespart") or 0
    sort = (db.scalar("SELECT MAX(sort) FROM goals") or 0) + 1
    return db.execute(
        "INSERT INTO goals(name, target_cents, saved_cents, account_id, deadline, created_at, icon, archived, sort) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, 0, ?)",
        (name, target, saved, account_id, deadline, today.isoformat(), icon, sort),
    ).lastrowid


def update_goal(db: Database, goal_id: int, data: dict, today: date) -> None:
    row = db.one("SELECT * FROM goals WHERE id=?", (goal_id,))
    if row is None:
        raise LookupError("Sparziel nicht gefunden.")
    sets: dict[str, Any] = {}
    if "name" in data:
        sets["name"] = _name(data["name"])
    if "target" in data or "target_cents" in data:
        target = _cents(data, "target", "target_cents", required=True, label="Ziel")
        if not target:
            raise ValueError("Ziel: bitte einen Betrag über 0 € angeben.")
        sets["target_cents"] = target
    if "saved" in data or "saved_cents" in data:
        sets["saved_cents"] = _cents(data, "saved", "saved_cents", required=False, label="Schon gespart") or 0
    if "icon" in data:
        sets["icon"] = _icon(data["icon"])
    if "deadline" in data:
        deadline = deadline_from_month(data["deadline"])
        if deadline != row["deadline"]:
            deadline = _deadline(data["deadline"], today)
        sets["deadline"] = deadline
    if "account_id" in data:
        sets["account_id"] = _account(db, data["account_id"])
    if "archived" in data:
        if not isinstance(data["archived"], bool):
            raise ValueError("„Archiviert“ ist entweder an oder aus.")
        sets["archived"] = int(data["archived"])
    if "sort" in data:
        if isinstance(data["sort"], bool) or not isinstance(data["sort"], int) or not 0 <= data["sort"] <= 1_000_000:
            raise ValueError("Ungültige Reihenfolge.")
        sets["sort"] = data["sort"]
    if sets:
        db.execute(f"UPDATE goals SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), goal_id))


def delete_goal(db: Database, goal_id: int) -> bool:
    return db.execute("DELETE FROM goals WHERE id=?", (goal_id,)).rowcount > 0


__all__ = ["ICONS", "compute", "list_goals", "get_goal", "top_goal", "create_goal", "update_goal", "delete_goal",
           "months_left", "deadline_from_month"]
