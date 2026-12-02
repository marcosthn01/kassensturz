"""The built-in category tree. Transactions are assigned to leaf categories; groups aggregate.

Kinds: "expense" and "income" count in the analysis, "neutral" (moving money between own
accounts, investing) does not.
"""

from __future__ import annotations

from ..db import Database

# (group key, group name, kind, icon, [(key, name), ...])
TAXONOMY: list[tuple[str, str, str, str, list[tuple[str, str]]]] = [
    ("wohnen", "Wohnen", "expense", "home", [
        ("miete", "Miete"),
        ("nebenkosten", "Nebenkosten"),
        ("strom_gas", "Strom & Gas"),
        ("internet_telefon", "Internet & Mobilfunk"),
        ("rundfunk", "Rundfunkbeitrag"),
    ]),
    ("lebensmittel", "Lebensmittel", "expense", "cart", [
        ("supermarkt", "Supermarkt"),
        ("drogerie", "Drogerie"),
    ]),
    ("essen", "Essen & Trinken", "expense", "utensils", [
        ("restaurant", "Restaurant"),
        ("lieferdienst", "Lieferdienst"),
        ("cafe", "Café & Bäcker"),
        ("bar", "Bar & Ausgehen"),
    ]),
    ("mobilitaet", "Mobilität", "expense", "car", [
        ("oepnv", "Bus & Bahn"),
        ("fernverkehr", "Fernverkehr"),
        ("tanken", "Tanken"),
        ("auto", "Auto & Parken"),
        ("sharing", "Taxi & Sharing"),
    ]),
    ("shopping", "Shopping", "expense", "bag", [
        ("kleidung", "Kleidung & Schuhe"),
        ("elektronik", "Elektronik"),
        ("online", "Online-Shopping"),
        ("einrichtung", "Einrichtung & Baumarkt"),
    ]),
    ("freizeit", "Freizeit", "expense", "ticket", [
        ("abos", "Streaming & Abos"),
        ("sport", "Sport & Fitness"),
        ("kultur", "Kino, Kultur & Events"),
        ("hobby", "Hobby & Spiele"),
        ("medien", "Bücher & Zeitungen"),
    ]),
    ("reisen", "Reisen", "expense", "plane", [
        ("unterkunft", "Unterkunft"),
        ("flug", "Flug"),
        ("urlaub", "Urlaub & Ausflüge"),
    ]),
    ("gesundheit", "Gesundheit", "expense", "heart", [
        ("apotheke", "Apotheke"),
        ("arzt", "Arzt & Behandlung"),
        ("pflege", "Friseur & Pflege"),
    ]),
    ("versicherungen", "Versicherungen", "expense", "shield", [
        ("krankenversicherung", "Krankenversicherung"),
        ("sachversicherung", "Haftpflicht, Hausrat & Co."),
        ("vorsorge", "Vorsorge & Leben"),
    ]),
    ("finanzen", "Finanzen", "expense", "landmark", [
        ("bankgebuehren", "Bankgebühren"),
        ("kredit", "Kredit & Raten"),
        ("steuern", "Steuern"),
    ]),
    ("bildung", "Bildung", "expense", "graduation", [
        ("weiterbildung", "Kurse & Weiterbildung"),
    ]),
    ("familie", "Familie & Haustier", "expense", "users", [
        ("kinder", "Kinder"),
        ("haustier", "Haustier"),
    ]),
    ("geschenke", "Geschenke & Spenden", "expense", "gift", [
        ("geschenk", "Geschenke"),
        ("spende", "Spenden"),
    ]),
    ("bargeld", "Bargeld", "expense", "banknote", [
        ("abhebung", "Bargeldabhebung"),
    ]),
    ("sonstiges", "Sonstiges", "expense", "dots", [
        ("sonstige_ausgaben", "Sonstige Ausgaben"),
    ]),
    ("einnahmen", "Einnahmen", "income", "income", [
        ("gehalt", "Gehalt"),
        ("partner", "Beitrag Partner/in"),
        ("nebeneinkunft", "Nebeneinkünfte"),
        ("staat", "Staatliche Leistungen"),
        ("erstattung", "Erstattungen"),
        ("kapitalertrag", "Zinsen & Dividenden"),
        ("sonstige_einnahmen", "Sonstige Einnahmen"),
    ]),
    ("umbuchungen", "Sparen & eigene Konten", "neutral", "repeat", [
        ("umbuchung", "Eigene Konten"),
        ("kreditkartenabrechnung", "Kreditkartenabrechnung"),
        ("sparen", "Sparen & Investieren"),
    ]),
]

FALLBACK_EXPENSE = "sonstige_ausgaben"
FALLBACK_INCOME = "sonstige_einnahmen"

# Categories whose payments are habits, not contracts: a regular rhythm alone does not make
# them a subscription (see engine.recurring).
HABIT_CATEGORIES = {
    "supermarkt", "drogerie", "restaurant", "lieferdienst", "cafe", "bar", "tanken", "sharing",
    "kleidung", "elektronik", "online", "einrichtung", "kultur", "hobby", "apotheke", "pflege",
    "abhebung", "geschenk", "unterkunft", "flug", "urlaub", "auto", "fernverkehr",
}


def seed_categories(db: Database) -> None:
    """Insert built-in categories that are missing. Safe to call on every start."""
    # Design-spec §1.4 never says „Umbuchung“: the built-in names of older versions are renamed; a name the owner
    # chose himself stays.
    db.execute("UPDATE categories SET name='Sparen & eigene Konten' WHERE key='umbuchungen' "
               "AND name IN ('Umbuchungen', 'Sparen & Umbuchungen')")
    existing = {row["key"]: row["id"] for row in db.all("SELECT id, key FROM categories")}
    with db.transaction():
        for group_index, (group_key, group_name, kind, icon, children) in enumerate(TAXONOMY):
            group_id = existing.get(group_key)
            if group_id is None:
                group_id = db.execute(
                    "INSERT INTO categories(key, parent_id, name, kind, icon, sort, builtin) VALUES(?, NULL, ?, ?, ?, ?, 1)",
                    (group_key, group_name, kind, icon, group_index * 100),
                ).lastrowid
                existing[group_key] = group_id
            for child_index, (key, name) in enumerate(children):
                if key in existing:
                    continue
                existing[key] = db.execute(
                    "INSERT INTO categories(key, parent_id, name, kind, icon, sort, builtin) VALUES(?, ?, ?, ?, ?, ?, 1)",
                    (key, group_id, name, kind, icon, group_index * 100 + child_index + 1),
                ).lastrowid


class Categories:
    """In-memory view of the category table with lookups in both directions."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.by_id = {row["id"]: row for row in rows}
        self.by_key = {row["key"]: row for row in rows}

    @classmethod
    def load(cls, db: Database) -> "Categories":
        return cls(db.all("SELECT * FROM categories ORDER BY sort, id"))

    def id(self, key: str) -> int:
        return self.by_key[key]["id"]

    def key(self, category_id: int | None) -> str | None:
        row = self.by_id.get(category_id) if category_id is not None else None
        return row["key"] if row else None

    def kind(self, category_id: int | None) -> str:
        row = self.by_id.get(category_id) if category_id is not None else None
        return row["kind"] if row else "expense"

    def group(self, category_id: int | None) -> dict | None:
        """The top-level group a category belongs to (a group is its own group)."""
        row = self.by_id.get(category_id) if category_id is not None else None
        if row is None:
            return None
        parent = self.by_id.get(row["parent_id"]) if row["parent_id"] else None
        return parent or row

    def name(self, category_id: int | None) -> str:
        row = self.by_id.get(category_id) if category_id is not None else None
        return row["name"] if row else "Ohne Kategorie"
