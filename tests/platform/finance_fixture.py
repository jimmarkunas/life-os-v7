"""Made-up finance records, their made-up live values, ten questions and the answer key. Written before the code.

A record is named here by a short word only; the graph gets a hash of it. Every label and number lives in VALUES, which
stands for the live source and is never loaded."""

import hashlib

from lifeos.platform.graph.graph_life_key import key

# word -> (workspace, kind, label, amount, met, due). None means the source does not give it.
RECORDS = {
    "move": ("Personal", "FinancialGoal", "Move to London", None, False, None),
    "runway": ("Personal", "Milestone", "Six months of runway", 30000, False, None),
    "visa": ("Personal", "Milestone", "Visa approved", None, True, None),
    "deposit": ("Personal", "Milestone", "Flat deposit saved", 5000, None, None),
    "lease": ("Personal", "Obligation", "Chicago lease ends", 2000, False, "2027-02-01"),
    "consulting": ("Personal", "IncomeStream", "Consulting income", 12000, None, None),
    "rental": ("Personal", "IncomeStream", "Rental income", None, None, None),
    "savings": ("Personal", "Asset", "Savings", 3000, None, None),
    "points": ("Personal", "Asset", "Travel points", 0, None, None),
    "hire": ("Bytalos", "FinancialGoal", "Hire a contractor", None, False, None),
    "cash": ("Bytalos", "Milestone", "Six months of runway", 90000, False, None),
    "retainer": ("Bytalos", "IncomeStream", "Client retainer", 8000, None, None),
    "invoice": ("Bytalos", "Obligation", "Contractor invoice", 4000, False, "2027-01-15"),
}
LINKS = (
    ("REQUIRES", "move", "runway"),
    ("REQUIRES", "move", "visa"),
    ("REQUIRES", "move", "deposit"),
    ("DUE_BEFORE", "lease", "move"),
    ("DEPENDS_ON", "runway", "consulting"),
    ("FUNDS", "consulting", "runway"),
    ("FUNDS", "rental", "deposit"),
    ("FUNDS", "savings", "deposit"),
    ("FUNDS", "points", "lease"),
    ("REQUIRES", "hire", "cash"),
    ("DUE_BEFORE", "invoice", "hire"),
    ("FUNDS", "retainer", "cash"),
)


def ident(word):
    """A made-up source id in the form a real one has: 32 hex characters."""
    return hashlib.sha256(f"made up {word}".encode()).hexdigest()[:32]


def rid(word):
    ws, kind = RECORDS[word][:2]
    return f"{ws}/{kind}:{key(kind.lower(), ident(word))}"


def graph():
    nodes = [
        {"kind": kind, "ws": ws, "id": ident(word), "source": "fixture:finance", "source_version": "v1"}
        for word, (ws, kind, *_) in RECORDS.items()
    ]
    links = [
        {
            "type": kind,
            "src": rid(a),
            "dst": rid(b),
            "ws": RECORDS[a][0],
            "true_from": "unknown",
            "true_until": "unknown",
            "seen_on": "2026-12-25",
            "source": "fixture:finance",
            "source_version": "v1",
            "basis": "confirmed",
            "confidence": "high",
        }
        for kind, a, b in LINKS
    ]
    return nodes, links


class Provider:
    """The made-up live source."""

    name = "made-up"

    def __init__(self):
        self.asked = []

    def values(self, ws, ids):
        self.asked.append(ws)
        rows = {rid(word): row for word, row in RECORDS.items() if row[0] == ws}
        return {
            i: {"ws": ws, "label": rows[i][2], "amount": rows[i][3], "met": rows[i][4], "due": rows[i][5]}
            for i in ids
            if i in rows
        }


M = "missing"
BOTH = ("personal", "bytalos")
# (question in words, the reader's grants, ask, subject, the field checked, the locked answer)
QUESTIONS = (
    (
        "Which milestone blocks the move?",
        BOTH,
        "blockers",
        "Move to London",
        "met",
        {"Personal": {"Six months of runway": False, "Flat deposit saved": M, "Chicago lease ends": False}},
    ),
    (
        "What is due before the move?",
        BOTH,
        "due_before",
        "Move to London",
        "due",
        {"Personal": {"Chicago lease ends": "2027-02-01"}},
    ),
    (
        "What funds my runway?",
        ("personal",),
        "funders",
        "Six months of runway",
        "amount",
        {"Personal": {"Consulting income": 12000}},
    ),
    (
        "What funds each runway?",
        BOTH,
        "funders",
        "Six months of runway",
        "amount",
        {"Personal": {"Consulting income": 12000}, "Bytalos": {"Client retainer": 8000}},
    ),
    (
        "What funds the flat deposit?",
        BOTH,
        "funders",
        "Flat deposit saved",
        "amount",
        {"Personal": {"Rental income": M, "Savings": 3000}},
    ),
    ("How much funds the flat deposit?", BOTH, "total", "Flat deposit saved", "total", {"Personal": M}),
    ("How much funds the end of the lease?", BOTH, "total", "Chicago lease ends", "total", {"Personal": 0}),
    (
        "What blocks the contractor hire?",
        BOTH,
        "blockers",
        "Hire a contractor",
        "met",
        {"Bytalos": {"Six months of runway": False, "Contractor invoice": False}},
    ),
    ("A business-only reader asks about the move.", ("bytalos",), "blockers", "Move to London", "met", {}),
    ("A person without permission asks about the move.", (), "blockers", "Move to London", "met", "NOT_ALLOWED"),
)
