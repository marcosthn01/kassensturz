"""The banks the connect assistant offers, and how each one can be connected (design-spec §7.4).

Read-only by construction (security-model §3.1, §3.21): a bank is reached either through the
Enable Banking account-information consent, which is set up only in the Mac's Terminal with
`kassensturz bank`, or through a CSV export from the bank's online banking. There is no login
form, no PIN and no TAN anywhere. Trade Republic is CSV only.
"""

from __future__ import annotations

from typing import Optional

TERMINAL_COMMAND = "kassensturz bank"
TERMINAL_COMMAND_MORE = "kassensturz bank --weitere"
TEST_INSTANCE_OFF = "In der Testversion aus. Echte Konten verbindest du in Kassensturz auf deinem Mac."

# key, name, monogram, products, popular, csv format hint, Enable Banking available. Enable Banking is set up only
# for the DKB (build-plan §1.7; `kassensturz bank` creates DKB connections only): every other bank is CSV only.
BANKS: tuple[tuple[str, str, str, str, bool, str, bool], ...] = (
    ("dkb", "DKB", "DKB", "Girokonto, Kreditkarte, Tagesgeld", True, "dkb", True),
    ("traderepublic", "Trade Republic", "TR", "Konto und Depot", True, "traderepublic", False),
    ("sparkasse", "Sparkasse", "S", "", False, "generic", False),
    ("ing", "ING", "ING", "", False, "generic", False),
    ("comdirect", "comdirect", "c", "", False, "generic", False),
    ("n26", "N26", "N26", "", False, "generic", False),
    ("volksbank", "Volksbank", "VB", "", False, "generic", False),
    ("commerzbank", "Commerzbank", "CB", "", False, "generic", False),
    ("postbank", "Postbank", "PB", "", False, "generic", False),
    ("deutschebank", "Deutsche Bank", "DB", "", False, "generic", False),
    ("consorsbank", "Consorsbank", "CS", "", False, "generic", False),
)


def bank_list(q: str = "", *, test_instance: bool = False, connections: Optional[list[dict]] = None) -> dict:
    """{items: [...], test_instance}. `connections` are the existing connections (GET /api/connections items)."""
    connections = connections or []
    needle = (q or "").strip().casefold()
    any_eb = any(c.get("type") == "enablebanking" for c in connections)
    items = []
    for key, name, monogram, products, popular, csv_format, eb_possible in BANKS:
        if needle and needle not in name.casefold():
            continue
        connected = [c for c in connections if c.get("type") == "enablebanking" and str(c.get("bank") or "").casefold() == name.casefold()]
        off = TEST_INSTANCE_OFF if test_instance else None
        methods = []
        if eb_possible:
            methods.append({
                "type": "enablebanking",
                "label": "Über die offizielle Bank-Schnittstelle",
                "available": off,
                "recommended": False,
                "setup": "terminal",
                "setup_command": TERMINAL_COMMAND_MORE if any_eb else TERMINAL_COMMAND,
            })
        methods.append({
            "type": "csv",
            "label": "CSV-Datei aus dem Online-Banking",
            "available": off,
            "recommended": False,
            "setup": "import",
            "csv_format": csv_format,
        })
        recommended = next((m for m in methods if m["available"] is None), methods[0])
        recommended["recommended"] = True
        items.append({
            "key": key,
            "name": name,
            "monogram": monogram,
            "products": products,
            "popular": popular,
            "methods": methods,
            "recommended": recommended["type"],
            # A new Enable Banking connection is always created on the Mac; true until one for this bank is set up.
            "needs_setup": eb_possible and not any(c.get("setup_complete") for c in connected),
            "connection_ids": [c["id"] for c in connected],
        })
    return {"items": items, "test_instance": test_instance}


__all__ = ["BANKS", "bank_list"]
