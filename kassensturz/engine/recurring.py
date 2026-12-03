"""Find contracts, subscriptions and regular income in the booking history.

Bookings of one merchant are split into chains of similar amounts (a chain follows the latest
amount, so a price increase stays in the same chain). A chain whose gaps match one rhythm
(weekly ... yearly) becomes a contract. Results are merged into the contracts table so that
the user's own settings (ignored, cancelled, renamed, notice period) survive re-detection.
"""

from __future__ import annotations

import bisect
import json
import re
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from ..db import Database, utcnow
from .merchants import payment_processor
from .taxonomy import HABIT_CATEGORIES, Categories
from .text import (account_label, add_months, days_in_month, is_business_day, next_business_day,
                   previous_business_day, to_date)


@dataclass(frozen=True)
class Interval:
    key: str
    label: str
    days: float
    tolerance: float
    months: Optional[int]
    per_year: float


INTERVALS = [
    Interval("weekly", "wöchentlich", 7, 2, None, 52.18),
    Interval("biweekly", "alle 2 Wochen", 14, 3, None, 26.09),
    Interval("monthly", "monatlich", 30.44, 6, 1, 12),
    Interval("bimonthly", "alle 2 Monate", 60.88, 9, 2, 6),
    Interval("quarterly", "vierteljährlich", 91.31, 13, 3, 4),
    Interval("fourmonthly", "alle 4 Monate", 121.75, 14, 4, 3),
    Interval("halfyearly", "halbjährlich", 182.62, 21, 6, 2),
    Interval("yearly", "jährlich", 365.25, 28, 12, 1),
]
BY_KEY = {interval.key: interval for interval in INTERVALS}
SKIP_CATEGORIES = {"abhebung", "umbuchung", "kreditkartenabrechnung", "kapitalertrag"}
# Contracts that do not come every month: the "Rücklage für Jahresverträge" saves for them monthly.
RESERVE_INTERVALS = ("bimonthly", "quarterly", "fourmonthly", "halfyearly", "yearly")
# Kündigungsfrist presets (design-spec §7.11): 'monthly', 'term_end' (1 or 3 calendar months before the end of
# the term), 'min_term' (Mindestlaufzeit, 1 month before its end, afterwards monthly, § 309 Nr. 9 BGB) and
# 'custom' (own number of days, optional term end).
NOTICE_KINDS = ("monthly", "term_end", "min_term", "custom")
TERM_END_NOTICE_DAYS = (30, 90)
MONTHLY_NOTICE_DAYS = 30
MONTHLY_NOTICE_TEXT = "jederzeit, mit 1 Monat Frist"
MAX_NOTICE_DAYS = 730


@dataclass
class Detected:
    direction: str
    merchant_key: str
    name: str
    interval: Interval
    tx_ids: list[int]
    dates: list[date]
    amounts: list[int]
    category_id: Optional[int]
    account_id: int
    has_mandate: bool
    is_salary: bool = False
    price_history: list[dict] = field(default_factory=list)
    # The salary's amount without bonus months (Weihnachtsgeld in the November booking), when there were any.
    fixed_amount: Optional[int] = None
    # A regular payment of the salary payer besides the salary (a second part, a Sachbezug): never the salary.
    extra: bool = False

    @property
    def amount(self) -> int:
        """Per payment: the median of the last three (the salary: of the last three normal months). After a price increase of an outgoing contract (the latest
        `price_history` entry costs more) the newest price counts at once, from the payments since the change,
        so the monthly and yearly sums and the forecast do not lag behind the bank."""
        if self.fixed_amount is not None:
            return self.fixed_amount
        recent = self.amounts[-3:]
        if self.direction == "out" and self.price_history:
            change = self.price_history[-1]
            try:
                increased = abs(int(change["new"])) > abs(int(change["old"]))
                since = to_date(str(change["date"]))
            except (KeyError, TypeError, ValueError):
                increased = False
            if increased:
                segment = [a for d, a in zip(self.dates, self.amounts) if d >= since]
                if segment:
                    recent = segment[-3:]
        return int(statistics.median(recent))

    @property
    def variable(self) -> bool:
        """The amount changes often (phone bill), as opposed to a single price change."""
        return _varies(self.amounts)


def _varies(amounts: list[int]) -> bool:
    recent = [abs(a) for a in amounts[-7:]]
    if len(recent) < 3:
        return False
    changes = sum(1 for a, b in zip(recent, recent[1:]) if abs(b - a) > max(a * 0.01, 5))
    return changes >= max(2, (len(recent) - 1) // 2)


def grace_days(interval: Interval) -> float:
    return max(5.0, interval.days * 0.25)


def month_date(year: int, month: int, due_day: int) -> date:
    """The due day in a month, clamped to the month's length (31 -> 30 in November)."""
    while month > 12:
        year, month = year + 1, month - 12
    while month < 1:
        year, month = year - 1, month + 12
    return date(year, month, max(1, min(due_day, days_in_month(year, month))))


def roll(day: date, direction: str) -> date:
    """Weekend and holiday bookings: money comes in on the business day before, goes out on the one after."""
    if direction == "in":
        return previous_business_day(day)
    return next_business_day(day)


def nominal_date(actual: date, due_day: int) -> date:
    """The due date an actual booking belongs to (a salary due on the 1st paid on 30 October belongs to 1 November)."""
    candidates = [month_date(actual.year, actual.month + offset, due_day) for offset in (-1, 0, 1)]
    return min(candidates, key=lambda c: abs((c - actual).days))


def next_due(last: date, interval: Interval, due_day: Optional[int] = None, direction: str = "out") -> date:
    """Expected date of the next booking after `last`."""
    if interval.months:
        day = due_day or last.day
        anchor = nominal_date(last, day)
        return roll(month_date(anchor.year, anchor.month + interval.months, day), direction)
    return roll(last + timedelta(days=round(interval.days)), direction)


def status_for(last: date, interval: Interval, today: date) -> str:
    gap = (today - last).days
    if gap <= interval.days + grace_days(interval):
        return "active"
    if gap <= 2 * interval.days + grace_days(interval):
        return "overdue"
    return "ended"


# Bookings closer than this belong to one occurrence (a correction, a split payment); never across two mandates.
SAME_OCCURRENCE_DAYS = 3
# Bookings of one amount: ±1 %, at least 5 cents.
AMOUNT_CLUSTER_SHARE = 0.01
# The salary: the same salary from the same payer. It comes around the same day every month, at its level (what its
# normal months bring). An amount far from that level is a one-off until it repeats; then it is the new level:
# - smaller than SALARY_MIN_SHARE of the level: a bonus or an Erstattung beside the salary, never the salary itself.
#   It is the salary only as a lower phase of at least SALARY_PHASE_MIN_SHARE of the level that repeats: the salary
#   dropped for good (Elternteilzeit: two months in a row instead of the salary, `_salary_dropped`) or began lower
#   (Azubi months before the Übernahme, `_trim_salary_start`).
# - more than SALARY_BONUS_FACTOR above the level: a bonus month (Weihnachtsgeld in it, also split over two months);
#   the contract amount ignores it. SALARY_RAISE_MONTHS such months in a row are a raise (Teilzeit to Vollzeit,
#   Übernahme): the amount follows it (`_salary_normal`).
# A booking this close to the expected day is the salary however much larger it is (Weihnachtsgeld in it) …
SALARY_WINDOW_DAYS = 7
# … but never when it brings less than this share of the salary before it (a bonus, an Erstattung): it is one of the
# payer's other bookings, and the salary is still expected. Bookings at the start of the salary below this share of
# its median are not part of it either (an Erstattung a month before the first salary).
SALARY_MIN_SHARE = 0.5
# A lower phase of the salary (a drop, the Azubi months) brings at least this share of the level: never an Erstattung.
SALARY_PHASE_MIN_SHARE = 0.2
# Salary: a month without a booking in that window takes one up to this many days from the expected day when its
# amount is within ±25 % of the salary before it (a salary that came late).
SALARY_LATE_DAYS = 14
# The salary is followed month by month when the payer's booking days lie more than this many days apart (median);
# a payer that pays more often (weekly wages) keeps the plain chains.
SALARY_MONTHLY_MIN_GAP = 20
# More bookings than this from one payer: the plain chains (the walk tries the bookings as starts).
SALARY_WALK_LIMIT = 600
# A regular payment of the salary payer besides the salary (a second part, a Sachbezug) needs this many occurrences.
SALARY_EXTRA_MIN = 3
# Salary months more than this factor above the median are bonus months; the contract amount ignores them …
SALARY_BONUS_FACTOR = 1.25
# … unless this many months in a row are: the salary rose for good. One or two stay bonus months.
SALARY_RAISE_MONTHS = 3
# A card payment by Lastschrift ("ELV") carries a fresh mandate reference: no evidence of a contract.
_ELV = re.compile(r"(?i)kartenzahlung|\belv(?=\b|\d)")


def _day(tx: dict) -> date:
    day = tx.get("_day")
    if day is None:
        day = tx["_day"] = to_date(tx["booking_date"])
    return day


def _mandate_identity(tx: dict) -> Optional[tuple[str, str]]:
    """(creditor id, mandate reference) of a SEPA debit; None without a mandate reference."""
    ref = str(tx.get("mandate_ref") or "").strip()
    if not ref:
        return None
    return str(tx.get("creditor_id") or "").strip().upper(), ref.upper()


def _loose_match(amount: int, reference: int) -> bool:
    """Similar amounts without any other evidence: ±25 %, at least 3 €."""
    amount, reference = abs(amount), abs(reference)
    return abs(amount - reference) <= max(0.25 * reference, 300)


def _rhythm(dates: list[date]) -> Optional[float]:
    """Median gap in days between the occurrences (bookings a few days apart count once)."""
    gaps = [(b - a).days for a, b in zip(dates, dates[1:]) if (b - a).days > SAME_OCCURRENCE_DAYS]
    return float(statistics.median(gaps)) if gaps else None


def _month_day_distance(a: int, b: int) -> int:
    diff = abs(a - b)
    return min(diff, 31 - diff)


class _Chain:
    """Bookings that are one contract: at most one mandate, sorted by date."""

    def __init__(self, txs: list[dict], mandate: Optional[tuple[str, str]] = None):
        self.mandate = mandate
        self._set(txs)

    def _set(self, txs: list[dict]) -> None:
        self.txs = sorted(txs, key=lambda tx: (_day(tx), tx["id"]))
        self.dates = [_day(tx) for tx in self.txs]
        self.first, self.last = self.dates[0], self.dates[-1]
        self.rhythm = _rhythm(self.dates)

    def absorb(self, other: "_Chain") -> None:
        self.mandate = self.mandate or other.mandate
        self._set(self.txs + other.txs)


def _amount_clusters(txs: list[dict]) -> list[_Chain]:
    """Bookings without a mandate, grouped by amount (±1 %)."""
    clusters: list[list[dict]] = []
    reference = 0
    for tx in sorted(txs, key=lambda t: (abs(t["amount_cents"]), _day(t), t["id"])):
        amount = abs(tx["amount_cents"])
        if clusters and amount - reference <= max(reference * AMOUNT_CLUSTER_SHARE, 5):
            clusters[-1].append(tx)
        else:
            clusters.append([tx])
            reference = amount
    return [_Chain(cluster) for cluster in clusters]


def _follows(chain: _Chain, cluster: _Chain, salary: bool) -> Optional[float]:
    """`cluster` starts after `chain` ends: is it the same contract with a new amount? Lower is a better fit."""
    gap = (cluster.first - chain.last).days
    old, new = abs(chain.txs[-1]["amount_cents"]), abs(cluster.txs[0]["amount_cents"])
    rhythm = chain.rhythm
    if rhythm:
        window = SALARY_WINDOW_DAYS if salary and 25 <= rhythm <= 35 else max(5.0, rhythm * 0.25)
        for step in (1, 2):
            off = abs(gap - step * rhythm)
            if off <= window:
                # Same identity at the expected date: a changed amount is the next occurrence (a price change).
                # Without a mandate one lone booking must stay within half to double the amount.
                if cluster.mandate or salary or len(cluster.txs) >= 2 or (old and 0.5 <= new / old <= 2):
                    return off
                break
    if _loose_match(new, old):
        return 1000.0 + abs(new - old)
    return None


def _fills(chain: _Chain, cluster: _Chain, salary: bool) -> Optional[float]:
    """`cluster` lies inside the time span of `chain`: does it fill gaps in its rhythm (a bill whose amount varies),
    or does it run in parallel (a second subscription of the same merchant on another day)?"""
    rhythm = chain.rhythm
    if rhythm is None:
        return None
    if not salary and not _loose_match(cluster.txs[0]["amount_cents"], chain.txs[-1]["amount_cents"]):
        return None
    dates = chain.dates
    distance = None
    for day in cluster.dates:
        index = bisect.bisect_left(dates, day)
        near = [abs((dates[i] - day).days) for i in (index - 1, index) if 0 <= i < len(dates)]
        nearest = min(near) if near else 0
        distance = nearest if distance is None else min(distance, nearest)
    if distance is None:
        return None
    if distance >= 0.6 * rhythm:
        return float(-distance)
    if rhythm >= 50 and distance >= 25:
        # Every second month in one amount, the months between in another: one bill on the same day.
        typical = _typical_day(dates, "out")
        if all(_month_day_distance(day.day, typical) <= 5 for day in cluster.dates):
            return float(-distance)
    return None


def _chains(txs: list[dict], salary: bool = False) -> list[list[dict]]:
    """Split one merchant's bookings (one direction) into contracts: identity first, amount second.

    Bookings with a mandate reference form one chain per mandate, whatever their amounts; two mandates never
    share a chain. Bookings without one are grouped by amount; two groups become one chain only when they follow
    each other in time (a price change at the expected date) or when one fills the other's gaps on the same day
    of the month (a bill whose amount varies), never when they run side by side (two subscriptions). For the
    salary (`salary`) a booking at the expected date belongs to it whatever its amount."""
    by_mandate: dict[tuple[str, str], list[dict]] = {}
    plain: list[dict] = []
    for tx in txs:
        identity = _mandate_identity(tx)
        if identity:
            by_mandate.setdefault(identity, []).append(tx)
        else:
            plain.append(tx)
    pieces = [_Chain(group, identity) for identity, group in by_mandate.items()] + _amount_clusters(plain)
    pieces.sort(key=lambda piece: (piece.first, piece.txs[0]["id"]))
    chains: list[_Chain] = []
    for piece in pieces:
        best, best_fit = None, None
        for chain in chains:
            if piece.mandate and chain.mandate:
                continue
            if piece.first > chain.last:
                fit = _follows(chain, piece, salary)
            elif piece.mandate:
                fit = None  # a mandate is a contract of its own, not the gaps of another
            else:
                fit = _fills(chain, piece, salary)
            if fit is not None and (best_fit is None or fit < best_fit):
                best, best_fit = chain, fit
        if best is None:
            chains.append(piece)
        else:
            best.absorb(piece)
    return [chain.txs for chain in chains]


def _salary_walk(txs: list[dict], days: list[date], start: int, today: date) -> list[int]:
    """The salary occurrences (indices into `txs`, sorted by date) when the salary starts with `txs[start]`.

    The next occurrence is expected one month after the last one (from its booking day). Of the bookings within
    ±SALARY_WINDOW_DAYS of that day that bring at least SALARY_MIN_SHARE of the salary's level (the smaller of the
    previous occurrence and the median of the last three, leaving out the bookings at the start that are not part of
    the salary, `_trim_salary_start`: one bonus month does not raise the bar, an Erstattung before the first salary
    does not lower it) the one whose amount is closest to the previous occurrence is the salary, however much larger it
    is (Weihnachtsgeld in it); of two equally close ones (±1 %, at least 5 cents) the one nearer the expected day, then
    the earlier one, then the lower id. The other bookings in that window are not the salary, and a smaller one (a
    bonus, an Erstattung) is not either, not even alone. A month without such a booking takes one up to
    SALARY_LATE_DAYS away whose amount is within ±25 % (a late salary; the month after is expected from the expected
    day, not from the late one); a month without either takes the smaller booking that the month after confirms as the
    salary's new level (`_salary_dropped`), and is skipped without one."""
    taken = [start]
    anchor, months = days[start], 1
    index, count = start + 1, len(txs)
    while index < count:
        expected = month_date(anchor.year, anchor.month + months, anchor.day)
        while index < count and (expected - days[index]).days > SALARY_LATE_DAYS:
            index += 1  # between two months: never the salary
        end = index
        while end < count and (days[end] - expected).days <= SALARY_LATE_DAYS:
            end += 1
        previous = abs(txs[taken[-1]]["amount_cents"])
        # The trim never passes the walk's median booking: from five occurrences on it keeps the last three.
        recent = (taken if len(taken) >= 5 else _trim_salary_start(txs, taken))[-3:]
        level = min(previous, statistics.median(abs(txs[i]["amount_cents"]) for i in recent))
        floor = SALARY_MIN_SHARE * level
        window = [i for i in range(index, end) if abs((days[i] - expected).days) <= SALARY_WINDOW_DAYS]
        near = [i for i in window if abs(txs[i]["amount_cents"]) >= floor]
        late = [i for i in range(index, end) if i not in window and _loose_match(txs[i]["amount_cents"], previous)]
        candidates, on_its_day = near or late, bool(near)
        if not candidates:
            dropped = _salary_dropped(txs, days, window, expected, level, today)
            candidates, on_its_day = ([dropped], True) if dropped is not None else ([], False)
        if not candidates:
            months += 1
            continue

        def off(i: int) -> int:
            return abs(abs(txs[i]["amount_cents"]) - previous)

        closest = min(off(i) for i in candidates)
        tie = max(previous * AMOUNT_CLUSTER_SHARE, 5)
        pick = min((i for i in candidates if off(i) - closest <= tie),
                   key=lambda i: (abs((days[i] - expected).days), days[i], txs[i]["id"]))
        taken.append(pick)
        anchor, months = (days[pick] if on_its_day else expected), 1
        index = end
    return taken


def _salary_dropped(txs: list[dict], days: list[date], window: list[int], expected: date, level: float,
                    today: date) -> Optional[int]:
    """The booking of this month's window that is the salary after it dropped for good below SALARY_MIN_SHARE of its
    level (Elternteilzeit), or None. Called only when the window holds no booking at the level and no late salary came.

    It brings at least SALARY_PHASE_MIN_SHARE of the level (never an Erstattung or Reisekosten); of several, the one
    nearest the expected day, then the earlier one, then the lower id. The month after must confirm it once its
    expected day has come (`today`): within ±SALARY_WINDOW_DAYS of that day a booking within ±25 % of it, and within
    ±SALARY_LATE_DAYS of that day none at the level (at least SALARY_MIN_SHARE of it). So the first reduced month alone
    still reads as a missing salary beside a bonus, and so does a bonus a week before the next salary day while that
    salary has not come yet; from the second reduced month on, both are the salary."""
    smaller = [i for i in window if abs(txs[i]["amount_cents"]) >= SALARY_PHASE_MIN_SHARE * level]
    if not smaller:
        return None
    pick = min(smaller, key=lambda i: (abs((days[i] - expected).days), days[i], txs[i]["id"]))
    following = month_date(expected.year, expected.month + 1, expected.day)
    if following > today:
        return None  # whether the salary comes again that month is not known yet
    span = range(bisect.bisect_left(days, following - timedelta(days=SALARY_LATE_DAYS)),
                 bisect.bisect_right(days, following + timedelta(days=SALARY_LATE_DAYS)))
    if any(abs(txs[j]["amount_cents"]) >= SALARY_MIN_SHARE * level for j in span):
        return None  # the salary came again: the smaller booking was one of the payer's other payments
    confirmed = any(abs((days[j] - following).days) <= SALARY_WINDOW_DAYS
                    and _loose_match(txs[j]["amount_cents"], txs[pick]["amount_cents"]) for j in span)
    return pick if confirmed else None


def _trim_salary_start(txs: list[dict], walk: list[int]) -> list[int]:
    """The walk without the bookings at its start that are not part of the salary: those below SALARY_MIN_SHARE of
    its median (an Erstattung a month before the first salary, a first partial month of less than half) – unless the
    next occurrence repeats it (±25 %) and it brings at least SALARY_PHASE_MIN_SHARE of the median: then the salary
    began with a lower phase (Azubi months before the Übernahme), and that phase is part of it. A first partial month
    of half the salary or more stays as well."""
    amounts = [abs(txs[i]["amount_cents"]) for i in walk]
    middle = statistics.median(amounts)
    first = 0
    while amounts[first] < SALARY_MIN_SHARE * middle and not (
            amounts[first] >= SALARY_PHASE_MIN_SHARE * middle and _loose_match(amounts[first + 1], amounts[first])):
        first += 1  # never past the median booking itself
    return walk[first:]


def _salary_chains(txs: list[dict], today: date) -> Optional[tuple[list[dict], list[dict]]]:
    """The salary payer's incoming bookings as (salary, other bookings): chained by rhythm before any amount.

    Every booking that is not yet part of a walk starts one (`_salary_walk`), without the bookings at its start that
    are not part of the salary (`_trim_salary_start`); the salary is the walk with at least two occurrences that brought
    the most money (then: more occurrences, the earlier start). Extra payments, a bonus, an Erstattung, a second
    account's booking or a second part never join or start the salary: they are the other bookings (a smaller amount
    joins it only as a lasting lower phase, see SALARY_PHASE_MIN_SHARE). None when the payer does not pay monthly
    (median gap between its booking days up to SALARY_MONTHLY_MIN_GAP days) or no walk has two occurrences: then the
    plain chains (`_chains`) apply."""
    ordered = sorted(txs, key=lambda tx: (_day(tx), tx["id"]))
    if not 2 <= len(ordered) <= SALARY_WALK_LIMIT:
        return None
    days = [_day(tx) for tx in ordered]
    distinct = [days[0]]
    for day in days[1:]:
        if (day - distinct[-1]).days > SAME_OCCURRENCE_DAYS:
            distinct.append(day)
    gaps = [(b - a).days for a, b in zip(distinct, distinct[1:])]
    if not gaps or statistics.median(gaps) <= SALARY_MONTHLY_MIN_GAP:
        return None
    best: Optional[list[int]] = None
    best_key: Optional[tuple] = None
    covered: set[int] = set()
    for start in range(len(ordered)):
        if start in covered:
            continue  # a walk from here follows the one that already holds this booking
        walk = _salary_walk(ordered, days, start, today)
        covered.update(walk)
        walk = _trim_salary_start(ordered, walk)  # what it dropped becomes one of the other bookings
        if len(walk) < 2:
            continue
        key = (sum(abs(ordered[i]["amount_cents"]) for i in walk), len(walk), -walk[0])
        if best_key is None or key > best_key:
            best, best_key = walk, key
    if best is None:
        return None
    chosen = set(best)
    return [ordered[i] for i in best], [tx for i, tx in enumerate(ordered) if i not in chosen]


def _dedupe_same_period(chain: list[dict]) -> list[dict]:
    """Two bookings within 3 days (a correction, a split payment) count as one occurrence."""
    out: list[dict] = []
    for tx in chain:
        if out and (_day(tx) - _day(out[-1])).days <= SAME_OCCURRENCE_DAYS:
            continue
        out.append(tx)
    return out


def _match_interval(gaps: list[int]) -> Optional[tuple[Interval, float]]:
    if not gaps:
        return None
    middle = statistics.median(gaps)
    for interval in INTERVALS:
        if abs(middle - interval.days) <= interval.tolerance:
            regular = sum(1 for g in gaps if abs(g - interval.days) <= interval.tolerance) / len(gaps)
            return interval, regular
    return None


def _price_history(dates: list[date], amounts: list[int]) -> list[dict]:
    """Lasting amount changes: the new amount repeats, or it is the latest booking."""
    history = []
    stable = amounts[0]
    for index in range(1, len(amounts)):
        current = amounts[index]
        if abs(current - stable) <= max(abs(stable) * 0.01, 5):
            continue
        lasting = index == len(amounts) - 1 or abs(amounts[index + 1] - current) <= max(abs(current) * 0.01, 5)
        if lasting:
            history.append({"date": dates[index].isoformat(), "old": stable, "new": current})
            stable = current
    return history


def _salary_normal(amounts: list[int]) -> list[bool]:
    """Which salary bookings are normal months: not more than SALARY_BONUS_FACTOR above the median of the last twelve
    (no Weihnachtsgeld in it). One or two such months in a row are bonus months (Weihnachtsgeld in November, or split
    over November and December); SALARY_RAISE_MONTHS or more in a row are a raise (Teilzeit to Vollzeit, Übernahme
    after the Ausbildung), and among them the same rule picks the bonus months against their own median."""
    values = [abs(a) for a in amounts]
    bar = statistics.median(values[-12:]) * SALARY_BONUS_FACTOR
    normal = [value <= bar for value in values]
    start = 0
    while start < len(values):
        end = start
        while end < len(values) and not normal[end]:
            end += 1
        if end - start >= SALARY_RAISE_MONTHS:
            own = statistics.median(values[start:end]) * SALARY_BONUS_FACTOR
            normal[start:end] = [value <= own for value in values[start:end]]
        start = end + 1
    return normal


def _is_mandate_evidence(tx: dict, categories: Categories, processor_creditors: set[str]) -> bool:
    """A mandate or creditor id that speaks for a contract: not a payment processor (PayPal, Klarna …: one mandate
    for every purchase) and not a card payment by Lastschrift (ELV, a new mandate reference every time)."""
    if not (tx.get("mandate_ref") or tx.get("creditor_id")):
        return False
    if payment_processor(tx.get("counterparty") or "") or (tx.get("creditor_id") or "").strip().upper() in processor_creditors:
        return False
    if _ELV.search(f"{tx.get('booking_text') or ''} {tx.get('purpose') or ''}"):
        return False
    return categories.key(tx.get("category_id")) not in HABIT_CATEGORIES


# A chain without mandate evidence must be most of its merchant's bookings in its time span, and its bookings must not
# crowd (QA-12): a bookshop visited now and then is no contract, however monthly some of its visits look.
CHAIN_MIN_SHARE = 0.6
CHAIN_MIN_GAP = 0.6  # × the rhythm's days


def _crowded(chain: list[dict], dates: list[date], interval: Interval, group: list[dict]) -> bool:
    """QA-12: the chain holds less than 60 % of the merchant's bookings (same direction) between its first and last
    day, or two of its bookings lie closer than 0.6 × the rhythm."""
    first, last = dates[0], dates[-1]
    within = sum(1 for tx in group if first <= _day(tx) <= last)
    if within and len(chain) / within < CHAIN_MIN_SHARE:
        return True
    return any((b - a).days < CHAIN_MIN_GAP * interval.days for a, b in zip(dates, dates[1:]))


def _analyze(chain: list[dict], categories: Categories, today: date, *, salary: bool = False,
             processor_creditors: Optional[set[str]] = None, group: Optional[list[dict]] = None) -> Optional[Detected]:
    chain = _dedupe_same_period(chain)
    if len(chain) < 2:
        return None
    dates = [_day(tx) for tx in chain]
    amounts = [tx["amount_cents"] for tx in chain]
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    match = _match_interval(gaps)
    if match is None:
        return None
    interval, regular = match
    has_mandate = any(_is_mandate_evidence(tx, categories, processor_creditors or set()) for tx in chain)
    if not has_mandate and not salary and group is not None and _crowded(chain, dates, interval, group):
        return None  # (detect passes the group without the bookings of the merchant's other regular chains)
    mandate_like = any(tx.get("mandate_ref") or tx.get("creditor_id") for tx in chain)
    normal = _salary_normal(amounts) if salary else [True] * len(amounts)
    usual = [a for a, keep in zip(amounts, normal) if keep] or amounts
    usual_dates = [d for d, keep in zip(dates, normal) if keep] or dates
    history = [] if salary and len(usual) < 2 else _price_history(usual_dates, usual)
    segment = [abs(a) for a in usual]
    if history and not _varies(usual):
        # One lasting price change: the spread of the amounts since then.
        since = to_date(history[-1]["date"])
        recent = [abs(a) for d, a in zip(usual_dates, usual) if d >= since]
        segment = recent if len(recent) >= 2 else segment
    spread = (max(segment) - min(segment)) / max(1, statistics.median(segment))
    category_ids = [tx["category_id"] for tx in chain if tx["category_id"]]
    category_id = statistics.mode(category_ids) if category_ids else None
    category_key = categories.key(category_id)

    if category_key in SKIP_CATEGORIES:
        return None
    if category_key in HABIT_CATEGORIES and not has_mandate:
        return None
    if has_mandate:
        if regular < 0.6:
            return None
    elif mandate_like:
        # PayPal, Klarna or a card payment by Lastschrift: like a card payment, it has to show the contract itself.
        if len(chain) < 3 or regular < 0.7 or spread > 0.3:
            return None
    elif interval.days >= 90:
        # Rare rhythms: two bookings are enough when the amount is exactly the same.
        if regular < 0.7 or (len(chain) < 3 and spread > 0.01):
            return None
    elif len(chain) < 3 or regular < 0.7:
        return None
    if interval.days < 28 and spread > 0.3:
        return None
    if (today - dates[-1]).days > max(400, 3 * interval.days):
        return None
    direction = "in" if statistics.median(amounts) > 0 else "out"
    detected = Detected(
        direction=direction,
        merchant_key=chain[-1]["merchant_key"],
        name=chain[-1]["merchant"] or chain[-1]["merchant_key"],
        interval=interval,
        tx_ids=[tx["id"] for tx in chain],
        dates=dates,
        amounts=amounts,
        category_id=category_id,
        account_id=chain[-1]["account_id"],
        has_mandate=has_mandate,
    )
    if salary and len(usual) < len(amounts):
        detected.fixed_amount = int(statistics.median(usual[-3:]))
    if not detected.variable:
        detected.price_history = history
    return detected


def detect(db: Database, today: Optional[date] = None) -> list[Detected]:
    """Run detection over the whole history (no database writes)."""
    today = today or date.today()
    categories = Categories.load(db)
    rows = db.all(
        """SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.merchant, t.merchant_key, t.category_id,
                  t.creditor_id, t.mandate_ref, t.counterparty, t.counterparty_iban, t.booking_text, t.purpose
           FROM transactions t JOIN accounts a ON a.id = t.account_id
           WHERE t.status='booked' AND t.is_transfer=0 AND t.excluded=0 AND a.hidden=0
             AND t.merchant_key IS NOT NULL AND t.amount_cents<>0 AND t.booking_date<=?
           ORDER BY t.booking_date, t.id""", (today.isoformat(),)
    )
    salary_id = categories.id("gehalt")
    processor_creditors = {str(tx["creditor_id"]).strip().upper() for tx in rows
                           if tx["creditor_id"] and payment_processor(tx["counterparty"] or "")}
    # The salary payer: bookings in the salary category, or the payer of a contract that is (or was) the salary.
    salary_keys = {tx["merchant_key"] for tx in rows if tx["amount_cents"] > 0 and salary_id and tx["category_id"] == salary_id}
    salary_keys |= {row["merchant_key"] for row in db.all(
        f"SELECT merchant_key FROM contracts WHERE direction='in' AND {EFFECTIVE_SALARY_SQL} AND merchant_key IS NOT NULL")}
    payer_of_iban: dict[str, str] = {}
    for tx in rows:
        if tx["amount_cents"] > 0 and tx["merchant_key"] in salary_keys and tx["counterparty_iban"]:
            payer_of_iban.setdefault(tx["counterparty_iban"], tx["merchant_key"])

    groups: dict[tuple[str, str], list[dict]] = {}
    for tx in rows:
        direction = "in" if tx["amount_cents"] > 0 else "out"
        key = tx["merchant_key"]
        if direction == "in" and tx["counterparty_iban"] in payer_of_iban:
            key = payer_of_iban[tx["counterparty_iban"]]  # the same payer under another name
        groups.setdefault((direction, key), []).append(tx)

    # Regular transfers from everyday accounts into savings accounts or depots ("Sparrate").
    sparen_id = categories.id("sparen")
    savings_keys: set[tuple[str, str]] = set()
    for tx in db.all(
        """SELECT t.id, t.account_id, t.booking_date, t.amount_cents, t.transfer_account_id, t.creditor_id, t.mandate_ref,
                  p.name AS peer_name
           FROM transactions t JOIN accounts a ON a.id = t.account_id JOIN accounts p ON p.id = t.transfer_account_id
           WHERE t.status='booked' AND t.is_transfer=1 AND t.excluded=0 AND a.hidden=0 AND a.include_liquid=1
             AND p.include_liquid=0 AND t.amount_cents<0 AND t.booking_date<=?
           ORDER BY t.booking_date, t.id""", (today.isoformat(),)
    ):
        tx.update(merchant=f"Sparen: {account_label(tx['peer_name'])}", merchant_key=f"sparen{tx['transfer_account_id']}",
                  category_id=sparen_id)
        groups.setdefault(("out", tx["merchant_key"]), []).append(tx)
        savings_keys.add(("out", tx["merchant_key"]))

    found: list[Detected] = []
    for (direction, key), txs in groups.items():
        if all(categories.key(tx["category_id"]) in HABIT_CATEGORIES for tx in txs) and not any(
                _is_mandate_evidence(tx, categories, processor_creditors) for tx in txs):
            continue  # shopping habits: never a contract (the same rule as in _analyze, for the whole merchant)
        salary = direction == "in" and key in salary_keys
        split = _salary_chains(txs, today) if salary else None
        if split is None:
            chains = [(chain, salary) for chain in _chains(txs, salary)]
        else:
            # The salary followed month by month; the payer's other bookings are ordinary chains of their own.
            chains = [(split[0], True)] + [(chain, False) for chain in _chains(split[1])]
        # The share check (QA-12) never applies to the salary walk or the Sparen transfers. Bookings of the merchant's
        # other regular chains do not count against a chain (two subscriptions of one shop are two contracts).
        regular: set[int] = set()
        if not (salary or (direction, key) in savings_keys):
            for chain, as_salary in chains:
                if _analyze(chain, categories, today, salary=as_salary, processor_creditors=processor_creditors):
                    regular.update(tx["id"] for tx in chain)
        for chain, as_salary in chains:
            context = None
            if not (salary or (direction, key) in savings_keys):
                own = {tx["id"] for tx in chain}
                context = [tx for tx in txs if tx["id"] in own or tx["id"] not in regular]
            detected = _analyze(chain, categories, today, salary=as_salary, processor_creditors=processor_creditors,
                                group=context)
            if detected is None:
                continue
            if salary and not as_salary:
                if len(detected.dates) < SALARY_EXTRA_MIN:
                    continue
                detected.extra = True
            found.append(detected)

    # Salary: regular income in the salary category, otherwise the largest regular monthly income.
    incomes = [d for d in found if d.direction == "in" and not d.extra and d.interval.key in ("monthly", "biweekly", "weekly")]
    salaries = [d for d in incomes if d.category_id == salary_id]
    if not salaries:
        salaries = sorted((d for d in incomes if d.amount >= 50000), key=lambda d: d.amount, reverse=True)[:1]
    for d in salaries:
        d.is_salary = True
    return found


def _is_last_business_day(day: date) -> bool:
    return day == previous_business_day(date(day.year, day.month, days_in_month(day.year, day.month)))


def _typical_day(dates: list[date], direction: str = "out") -> int:
    """Nominal day of month, robust against payments that move across the month end.

    Bank holidays and weekends move incoming money earlier and outgoing money later, so the nominal day is the
    latest (incoming) or earliest (outgoing) of the recent days. Incoming money that always came on the last
    business day of the month is due on the 31st (the month's last day)."""
    if direction == "in" and len(dates) >= 2 and all(_is_last_business_day(d) for d in dates[-6:]):
        return 31
    recent = dates[-3:]
    pick = max if direction == "in" else min
    plain = [d.day for d in recent]
    # Late-month days as offsets from the next month's start: 30 Oct -> -1, 1 Nov -> 1.
    shifted = [d.day - days_in_month(d.year, d.month) if d.day >= 25 else d.day for d in recent]
    spread_shifted, spread_plain = max(shifted) - min(shifted), max(plain) - min(plain)
    if spread_shifted < spread_plain or (min(plain) >= 28 and spread_shifted <= spread_plain):
        middle = pick(shifted)
        return middle if middle >= 1 else 31 + middle
    return pick(plain)


MANUAL_TOLERANCE = 0.2  # „Als Vertrag markieren“: later bookings within ±20 % of the contract amount belong to it


def _manual_merchant_contracts(db: Database) -> list[dict]:
    return db.all("SELECT * FROM contracts WHERE manual=1 AND merchant_key IS NOT NULL AND merchant_key<>'' "
                  "AND user_state<>'ignored' ORDER BY id")


def link_manual_contracts(db: Database, today: date) -> int:
    """Contracts the owner made from a booking („Als Vertrag markieren“, api-contract §3.7) collect the later
    bookings of the same account with the same merchant whose amount lies within ±20 % of the contract amount,
    and then carry dates, payments and a price history like a detected contract. Returns the links made."""
    linked = 0
    for c in _manual_merchant_contracts(db):
        interval = BY_KEY.get(c["interval"])
        base = abs(c["amount_cents"])
        where, params = "merchant_key=? AND status='booked' AND is_transfer=0 AND excluded=0", [c["merchant_key"]]
        if c["account_id"]:
            where += " AND account_id=?"
            params.append(c["account_id"])
        rows = db.all(f"SELECT id, booking_date, amount_cents, contract_id FROM transactions WHERE {where} "
                      "ORDER BY booking_date, id", params)
        for tx in rows:
            same_way = (tx["amount_cents"] > 0) == (c["direction"] == "in")
            if tx["contract_id"] is None and same_way and abs(abs(tx["amount_cents"]) - base) <= base * MANUAL_TOLERANCE:
                db.execute("UPDATE transactions SET contract_id=? WHERE id=?", (c["id"], tx["id"]))
                linked += 1
        own = db.all("SELECT booking_date, amount_cents FROM transactions WHERE contract_id=? ORDER BY booking_date, id",
                     (c["id"],))
        if not own or interval is None:
            continue
        dates = [to_date(r["booking_date"]) for r in own]
        amounts = [r["amount_cents"] for r in own]
        history = _price_history(dates, amounts) if len(amounts) >= 2 else []
        recent = sorted(amounts[-3:], key=abs)
        due_day = c["due_day"] if interval.months else None
        values = {"first_date": dates[0].isoformat(), "last_date": dates[-1].isoformat(), "occurrences": len(dates),
                  "amount_cents": recent[len(recent) // 2], "price_history": json.dumps(history),
                  "next_date": next_due(dates[-1], interval, due_day, c["direction"]).isoformat(),
                  "status": status_for(dates[-1], interval, today)}
        changed = {key: value for key, value in values.items() if c.get(key) != value}
        if changed:
            db.execute(f"UPDATE contracts SET {', '.join(f'{key}=?' for key in changed)} WHERE id=?",
                       (*changed.values(), c["id"]))
    return linked


def salary_overdue_from(expected: date) -> date:
    """The salary counts as late from the 2nd business day after the day it was expected."""
    day, found = expected, 0
    while found < 2:
        day += timedelta(days=1)
        if is_business_day(day):
            found += 1
    return day


def salary_status(last: date, upcoming: date, interval: Interval, today: date) -> str:
    """Status of the salary: by date (late from the 2nd business day after the expected date), not by the gap."""
    status = status_for(last, interval, today)
    if status == "ended":
        return status
    return "overdue" if today >= salary_overdue_from(upcoming) else "active"


def _write_changes(db: Database, contract: dict, values: dict, now: str) -> bool:
    """Update only the columns whose value changed (and then `updated_at`). True when something changed."""
    changed = {key: value for key, value in values.items() if contract.get(key) != value}
    if not changed:
        return False
    changed["updated_at"] = now
    assignments = ", ".join(f"{key}=?" for key in changed)
    db.execute(f"UPDATE contracts SET {assignments} WHERE id=?", (*changed.values(), contract["id"]))
    return True


def owner_settings(row: dict, categories: Categories) -> bool:
    """The owner set something on this contract: confirmed, ignored or cancelled it, named it, wrote a note, chose a
    category, answered „Ist das dein Gehalt?", entered a Kündigungsfrist, a term end or the provider's address."""
    if row.get("user_state") or row.get("user_name") or row.get("note") or row.get("user_category_id") \
            or row.get("user_salary") is not None or row.get("cancelled_at") or row.get("provider_email") \
            or row.get("provider_address") or row.get("term_end"):
        return True
    kind, days = row.get("notice_kind"), row.get("cancel_notice_days")
    if kind is None and days is None:
        return False
    # Detection itself starts a subscription as monthly cancellable: that alone is no setting of the owner's.
    automatic = kind == "monthly" and days == MONTHLY_NOTICE_DAYS and categories.key(row.get("category_id")) == "abos"
    return not automatic


def detect_contracts(db: Database, today: Optional[date] = None) -> dict:
    """Detect and merge into the contracts table, link bookings. Returns counts.

    Only differences are written: a contract row changes when one of its values changed, a booking's link when
    it points elsewhere now, so a refresh with nothing new writes nothing."""
    today = today or date.today()
    # A merchant the owner marked as a contract himself is his: detection does not make a second one of it.
    owned = {(c["direction"], c["merchant_key"]) for c in _manual_merchant_contracts(db)}
    detected = [d for d in detect(db, today) if (d.direction, d.merchant_key) not in owned]
    # Contracts of a hidden account stay as they are (detection does not see its bookings) until it is shown again.
    hidden = {row["id"] for row in db.all("SELECT id FROM accounts WHERE hidden=1")}
    existing, kept = [], set()
    for row in db.all("SELECT * FROM contracts WHERE manual=0"):
        if row["account_id"] in hidden:
            kept.add(row["id"])
        else:
            existing.append(row)
    by_identity: dict[tuple[str, str, str], list[dict]] = {}
    for row in existing:
        by_identity.setdefault((row["direction"], row["merchant_key"] or "", row["interval"]), []).append(row)
    manual_ids = {row["id"] for row in db.all("SELECT id FROM contracts WHERE manual=1")}
    # Current links of the detected contracts (and links to contracts that no longer exist).
    current: dict[int, int] = {row["id"]: row["contract_id"] for row in db.all(
        "SELECT id, contract_id FROM transactions WHERE contract_id IS NOT NULL")
        if row["contract_id"] not in manual_ids and row["contract_id"] not in kept}
    linked: dict[int, set[int]] = {}
    for tx_id, contract_id in current.items():
        linked.setdefault(contract_id, set()).add(tx_id)
    keys = {row["key"] for row in db.all("SELECT key FROM contracts")}

    now = utcnow()
    seen_ids: set[int] = set()
    new_count = 0
    wanted: dict[int, int] = {}
    categories = Categories.load(db)
    with db.transaction():
        for d in detected:
            candidates = [c for c in by_identity.get((d.direction, d.merchant_key, d.interval.key), []) if c["id"] not in seen_ids]
            ids = set(d.tx_ids)
            # The contract that already holds most of these bookings (two Kita mandates of the same amount keep
            # their own contract and the owner's settings), else the one with the closest amount.
            match = min(candidates, key=lambda c: (-len(ids & linked.get(c["id"], set())),
                                                   abs(abs(c["amount_cents"]) - abs(d.amount)), c["id"]), default=None)
            typical = _typical_day(d.dates, d.direction) if d.interval.months else None
            upcoming = next_due(d.dates[-1], d.interval, typical, d.direction)
            salary = bool(match["user_salary"]) if match and match["user_salary"] is not None else d.is_salary
            # The owner's rhythm (SW-04) decides when a payment counts as missing; detection never overwrites it.
            own = BY_KEY.get((match or {}).get("user_interval") or "") or d.interval
            if salary and d.direction == "in":
                status = salary_status(d.dates[-1], next_due(d.dates[-1], own, typical, d.direction), own, today)
            else:
                status = status_for(d.dates[-1], own, today)
            values = {
                "name": d.name,
                "merchant_key": d.merchant_key,
                "category_id": d.category_id,
                "account_id": d.account_id,
                "direction": d.direction,
                "interval": d.interval.key,
                "amount_cents": d.amount,
                "variable": int(d.variable),
                "first_date": d.dates[0].isoformat(),
                "last_date": d.dates[-1].isoformat(),
                "next_date": upcoming.isoformat(),
                "due_day": typical,
                "occurrences": len(d.dates),
                "status": status,
                "is_salary": int(d.is_salary),
                "price_history": json.dumps(d.price_history),
            }
            if match:
                contract_id = match["id"]
                _write_changes(db, match, values, now)
            else:
                key = f"{d.direction}:{d.merchant_key}:{d.interval.key}:{d.dates[0].isoformat()}:{abs(d.amount)}"
                suffix = 2
                while key in keys:  # two contracts of one merchant that started on the same day (two mandates)
                    key = f"{d.direction}:{d.merchant_key}:{d.interval.key}:{d.dates[0].isoformat()}:{abs(d.amount)}:{suffix}"
                    suffix += 1
                keys.add(key)
                values["updated_at"] = now
                if d.direction == "out" and categories.key(d.category_id) == "abos":
                    # Streaming and other subscriptions can almost always be cancelled monthly.
                    values["notice_kind"] = "monthly"
                    values["cancel_notice_days"] = MONTHLY_NOTICE_DAYS
                columns = ", ".join(values)
                contract_id = db.execute(
                    f"INSERT INTO contracts(key, {columns}, created_at) VALUES(?, {', '.join('?' for _ in values)}, ?)",
                    (key, *values.values(), now),
                ).lastrowid
                new_count += 1
            seen_ids.add(contract_id)
            if not (match and match["user_state"] == "ignored"):
                # Bookings of an ignored contract count as ordinary spending again.
                for tx_id in d.tx_ids:
                    wanted[tx_id] = contract_id

        for row in existing:
            if row["id"] in seen_ids:
                continue
            if owner_settings(row, categories):
                # The owner's name, note, category, Kündigungsfrist … never get lost: the contract ends instead, and
                # a later detection of the same merchant and rhythm takes this row up again.
                if row["status"] != "ended":
                    db.execute("UPDATE contracts SET status='ended', updated_at=? WHERE id=?", (now, row["id"]))
            else:
                db.execute("DELETE FROM contracts WHERE id=?", (row["id"],))

        db.executemany("UPDATE transactions SET contract_id=NULL WHERE id=? AND contract_id IS NOT NULL",
                       [(tx_id,) for tx_id in current if tx_id not in wanted])
        db.executemany("UPDATE transactions SET contract_id=? WHERE id=? AND contract_id IS NOT ?",
                       [(contract_id, tx_id, contract_id) for tx_id, contract_id in wanted.items()
                        if current.get(tx_id) != contract_id])
        link_manual_contracts(db, today)
        roll_manual_contracts(db, today)
    return {"contracts": len(detected), "new": new_count}


def yearly_cost(contract: dict) -> int:
    interval = BY_KEY.get(contract["interval"])
    return int(round(abs(contract["amount_cents"]) * (interval.per_year if interval else 12)))


def monthly_cost(contract: dict) -> int:
    return int(round(yearly_cost(contract) / 12))


def effective(contract: dict) -> dict:
    """Contract values with the user's overrides applied.

    `is_salary` is the owner's answer to "Ist das dein Gehalt?" when there is one (`user_salary`),
    else what the detection found. Every salary question in the engine uses this value.
    The owner's rhythm (`user_interval`) and amount (`user_amount_cents`, SW-04) replace the detected ones; with a
    rhythm of his own the next date is the last booking plus that rhythm. `interval_auto` / `amount_auto` keep the
    detected values. Every consumer (forecast, budgets, Rücklage, monthly sums, letter) reads this.
    """
    out = dict(contract)
    out["interval_auto"] = contract.get("interval")
    out["amount_auto"] = contract.get("amount_cents")
    if contract.get("user_name"):
        out["name"] = contract["user_name"]
    if contract.get("user_category_id"):
        out["category_id"] = contract["user_category_id"]
    if contract.get("user_salary") is not None:
        out["is_salary"] = int(bool(contract["user_salary"]))
    out["is_salary"] = int(bool(out.get("is_salary")))
    amount = contract.get("user_amount_cents")
    if isinstance(amount, int) and amount:
        out["amount_cents"] = abs(amount) if contract.get("direction") == "in" else -abs(amount)
    interval = BY_KEY.get(contract.get("user_interval") or "")
    if interval is not None and interval.key != contract.get("interval"):
        out["interval"] = interval.key
        if contract.get("last_date"):
            try:
                last = to_date(str(contract["last_date"]))
            except (TypeError, ValueError):
                last = None
            if last is not None:
                due_day = contract.get("due_day") if interval.months else None
                if interval.months and not due_day:
                    due_day = last.day
                out["due_day"] = due_day
                out["next_date"] = next_due(last, interval, due_day, contract.get("direction") or "out").isoformat()
    return out


def monthly_totals(db: Database, categories: Optional[Categories] = None) -> dict:
    """The monthly sums of the active shown contracts, as `GET /api/contracts` reports them and „Auf Dauer“
    (`forecast.monthly_net`) uses them (ST-01): every contract counted with its rhythm (a monthly one 12 times a
    year), effective values. Savings (category kind neutral) are `monthly_savings`, not costs."""
    categories = categories or Categories.load(db)
    out = {"monthly_in": 0, "monthly_out": 0, "yearly_out": 0, "monthly_savings": 0, "subscriptions_yearly": 0}
    for row in db.all(f"SELECT * FROM contracts WHERE {SHOWN_CONTRACT_SQL}"):
        c = effective(row)
        if not is_active(c):
            continue
        monthly, yearly = monthly_cost(c), yearly_cost(c)
        category = categories.by_id.get(c["category_id"]) if c["category_id"] else None
        group = categories.group(c["category_id"])
        if c["direction"] == "in":
            out["monthly_in"] += monthly
        elif category is not None and category["kind"] == "neutral":
            out["monthly_savings"] += monthly
        else:
            out["monthly_out"] += monthly
            out["yearly_out"] += yearly
            if group is not None and group["key"] == "freizeit":
                out["subscriptions_yearly"] += yearly
    return out


# SQL for the same rule, for queries that pick the salary contract directly.
EFFECTIVE_SALARY_SQL = "COALESCE(user_salary, is_salary)=1"
# The contracts that take part (api-contract §2.9): the detected contracts of a hidden account („Ausgeblendet": counts
# nowhere) are kept with the owner's settings but left out until it is shown again; contracts added by hand stay.
SHOWN_CONTRACT_SQL = "(manual=1 OR account_id IS NULL OR account_id NOT IN (SELECT id FROM accounts WHERE hidden=1))"


def cancel_deadline(term_end: date, kind: Optional[str], days: int) -> date:
    """The last day to cancel for a term that ends on `term_end`.

    'term_end' and 'min_term' count calendar months: 30 days mean 1 month, 90 days 3 months. The last day is the
    latest day X with add_months(X, n) ≤ term_end (add_months clamps to the month's last day, § 188 (3) BGB): 31 Dec
    with 3 months → 30 Sep, 31 Mar with 1 month → 28 Feb, 30 Mar 2027 → 28 Feb 2027, 30 Apr → 31 Mar (ST-18).
    'custom' counts plain days."""
    if kind in ("term_end", "min_term") and days in TERM_END_NOTICE_DAYS:
        months = days // 30
        day = add_months(term_end, -months)
        while add_months(day + timedelta(days=1), months) <= term_end:
            day += timedelta(days=1)
        return day
    return term_end - timedelta(days=days)


def _reference_day(contract: dict, today: date) -> date:
    """The day that decides which term end counts: the cancellation day of a cancelled contract, else today."""
    if contract.get("user_state") == "cancelled" and contract.get("cancelled_at"):
        try:
            return to_date(str(contract["cancelled_at"])[:10])
        except (TypeError, ValueError):
            return today
    return today


def notice(contract: dict, today: date) -> dict:
    """The Kündigungsfrist of a contract: preset, the last day to cancel and the effective term end.

    With a term end, the term rolls forward in 12-month steps (from the original term end, so 29 Feb stays
    29 Feb in leap years) while it lies in the past, and once more when the last day to cancel has passed (the
    contract then usually renews for 12 months). 'monthly' has no deadline, only the sentence "jederzeit, mit
    1 Monat Frist". 'min_term' has the end of its minimum term until the deadline before it has passed, then it
    is monthly (no 12-month roll).
    """
    kind = contract.get("notice_kind")
    days = contract.get("cancel_notice_days")
    term_end = contract.get("term_end")
    cancelled = contract.get("user_state") == "cancelled"
    out = {"notice_kind": kind, "cancel_by": None, "cancel_text": None, "effective_term_end": None}
    if kind == "monthly":
        out["cancel_text"] = MONTHLY_NOTICE_TEXT
        return out
    reference = _reference_day(contract, today)
    if kind == "min_term":
        try:
            end = to_date(str(term_end)) if term_end else None
        except (TypeError, ValueError):
            end = None
        if end is not None:
            deadline = cancel_deadline(end, kind, MONTHLY_NOTICE_DAYS)
            if reference <= deadline:
                out.update(cancel_by=deadline.isoformat(), effective_term_end=end.isoformat())
                return out
        out["cancel_text"] = MONTHLY_NOTICE_TEXT
        return out
    if kind == "custom" and not term_end and days:
        # „Eigene Frist“ without a term end: cancellable any time with that notice (ST-19); no deadline.
        try:
            count = int(days)
        except (TypeError, ValueError):
            return out
        out["cancel_text"] = f"jederzeit, mit {count} {'Tag' if count == 1 else 'Tagen'} Frist"
        return out
    if not term_end or (days is None and not cancelled):
        return out
    try:
        original = to_date(str(term_end))
        notice_days = int(days) if days is not None else 0
    except (TypeError, ValueError):
        return out
    # A running contract renews: the next term end whose deadline has not passed. A cancelled one does not: it
    # ends at the first term end its cancellation was in time for (`cancelled_at`; unknown for contracts marked
    # before that date was kept: then today), and that end stays, also once it has passed.
    end = original
    for step in range(200):
        end = add_months(original, 12 * step)
        if cancel_deadline(end, kind, notice_days) >= reference:
            break
    out["effective_term_end"] = end.isoformat()
    out["cancel_by"] = cancel_deadline(end, kind, notice_days).isoformat() if days is not None else None
    return out


def end_of_contract(contract: dict, today: date) -> tuple[bool, Optional[date]]:
    """(cancelled, last day). A contract marked as cancelled runs until its effective term end; without one, a
    monthly cancellable contract one month after the cancellation (a custom one: its notice days after it), and
    any other has no further payments. A contract that is not cancelled has no end here (it renews)."""
    if contract.get("user_state") != "cancelled":
        return False, None
    info = notice(contract, today)
    if info["effective_term_end"]:
        return True, to_date(info["effective_term_end"])
    if not contract.get("cancelled_at"):
        return True, None
    cancelled_at = _reference_day(contract, today)
    kind = contract.get("notice_kind")
    if kind in ("monthly", "min_term"):
        return True, add_months(cancelled_at, 1)
    if kind == "custom" and contract.get("cancel_notice_days"):
        try:
            return True, cancelled_at + timedelta(days=int(contract["cancel_notice_days"]))
        except (TypeError, ValueError):
            return True, None
    return True, None


def _scheduled(first: date, anchor: date, interval: Interval, due_day: int, direction: str, step: int) -> date:
    if step == 0:
        return first
    if interval.months:
        # Step from the nominal due date, then shift for weekends, so no month is skipped.
        return roll(month_date(anchor.year, anchor.month + interval.months * step, due_day), direction)
    return roll(first + timedelta(days=round(interval.days * step)), direction)


def next_on_or_after(contract: dict, today: date) -> Optional[str]:
    """The contract's next date in its rhythm that is not in the past (today counts), starting from `next_date`.
    For contracts added by hand: without bookings nothing moves their date forward otherwise."""
    interval = BY_KEY.get(contract.get("interval") or "")
    if interval is None or not contract.get("next_date"):
        return contract.get("next_date")
    try:
        first = to_date(str(contract["next_date"]))
    except (TypeError, ValueError):
        return contract.get("next_date")
    if first >= today:
        return first.isoformat()
    direction = contract.get("direction") or "out"
    due_day = contract.get("due_day") or first.day
    anchor = nominal_date(first, due_day) if interval.months else first
    for step in range(1, 5000):
        scheduled = _scheduled(first, anchor, interval, due_day, direction, step)
        if scheduled >= today:
            return scheduled.isoformat()
    return first.isoformat()


def roll_manual_contracts(db: Database, today: date) -> int:
    """Contracts added by hand that have no bookings keep the date the owner entered. Once it has passed, the
    next date in their rhythm becomes `next_date` (instead of „Erwartet am …“ forever). Returns how many moved."""
    moved = 0
    for row in db.all("""SELECT * FROM contracts c WHERE manual=1 AND next_date IS NOT NULL AND next_date<?
                         AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.contract_id=c.id)""", (today.isoformat(),)):
        new = next_on_or_after(row, today)
        if new and new != row["next_date"]:
            db.execute("UPDATE contracts SET next_date=? WHERE id=?", (new, row["id"]))
            moved += 1
    return moved


def price_increase(contract: dict, today: date) -> Optional[dict]:
    """The latest price change of an outgoing contract, when it was an increase within 365 days."""
    if contract.get("direction") != "out":
        return None
    try:
        history = json.loads(contract.get("price_history") or "[]")
    except ValueError:
        return None
    if not history or not isinstance(history[-1], dict):
        return None
    change = history[-1]
    try:
        old, new, changed = abs(int(change["old"])), abs(int(change["new"])), to_date(str(change["date"]))
    except (KeyError, TypeError, ValueError):
        return None
    if new <= old or (today - changed).days > 365 or changed > today:
        return None
    interval = BY_KEY.get(contract.get("interval") or "")
    per_year = int(round((new - old) * (interval.per_year if interval else 12)))
    return {"old": old, "new": new, "date": changed.isoformat(), "diff": new - old,
            "per_month": int(round(per_year / 12)), "per_year": per_year}


def is_active(contract: dict) -> bool:
    return contract.get("user_state") not in ("ignored", "cancelled") and contract.get("status") != "ended"


def reserve(db: Database, categories: Optional[Categories] = None) -> dict:
    """Rücklage für Jahresverträge: what to put aside each month for contracts that are not monthly.

    Active outgoing contracts (not ignored, cancelled or ended), not savings (category kind
    'neutral'), with a rhythm of two months or more. `monthly_share = round(yearly / 12)`.
    """
    categories = categories or Categories.load(db)
    items = []
    for row in db.all(f"SELECT * FROM contracts WHERE direction='out' AND {SHOWN_CONTRACT_SQL} ORDER BY next_date, id"):
        c = effective(row)
        if not is_active(c) or c["interval"] not in RESERVE_INTERVALS or categories.kind(c["category_id"]) == "neutral":
            continue
        yearly = yearly_cost(c)
        group = categories.group(c["category_id"])
        items.append({
            "id": c["id"],
            "name": c["name"],
            "interval": c["interval"],
            "interval_label": BY_KEY[c["interval"]].label,
            "amount": abs(int(c["amount_cents"])),
            "yearly": yearly,
            "monthly_share": int(round(yearly / 12)),
            "next_date": c["next_date"],
            "category_id": c["category_id"],
            "group_key": group["key"] if group else "ohne",
            "icon": group["icon"] if group else "dots",
        })
    return {"monthly": sum(i["monthly_share"] for i in items), "items": items}


def occurrences(contract: dict, start: date, end: date, today: date) -> list[date]:
    """Expected booking dates of a contract in [start, end] (for the forecast)."""
    if contract["user_state"] == "ignored" or contract["status"] == "ended":
        return []
    interval = BY_KEY.get(contract["interval"])
    if interval is None or not contract.get("next_date"):
        return []
    # A cancelled contract: nothing after its effective term end, nothing at all without one or once it has passed.
    cancelled, term_end = end_of_contract(contract, today)
    if cancelled and (term_end is None or term_end < today):
        return []
    first = to_date(contract["next_date"])
    direction = contract.get("direction") or "out"
    due_day = contract.get("due_day") or first.day
    anchor = nominal_date(first, due_day) if interval.months else first
    out: list[date] = []
    overdue_counted = False
    step = 0
    while step < 600:
        scheduled = _scheduled(first, anchor, interval, due_day, direction, step)
        # The date the payment is due for (before weekend shifts): a fee due 1 Jan and booked 4 Jan still belongs
        # to a contract that ends on 2 Jan.
        nominal = month_date(anchor.year, anchor.month + interval.months * step, due_day) if interval.months and step else (
            anchor if interval.months else scheduled)
        step += 1
        if scheduled > end:
            break
        if term_end and min(scheduled, nominal) > term_end:
            break
        effective_day = scheduled
        if scheduled <= today:
            # Overdue: it will most likely arrive in the next days. Count a missed booking once.
            if overdue_counted:
                continue
            overdue_counted = True
            effective_day = today + timedelta(days=1)
        if start <= effective_day <= end:
            out.append(effective_day)
    return out
