"""The hashed node key of the personal graph: kind plus a normalized name or id, never the name itself."""

import hashlib
import re

_SUFFIX = re.compile(
    r"\s+(?:incorporated|inc|limited|ltd|corporation|corp|company|co|gmbh|l\s*l\s*c|l\s*l\s*p|l\s*p|p\s*l\s*c|p\s*l\s*l\s*c)$"
)
_ARTICLE = re.compile(r"^the\s+")


def norm(text):
    """Lower-case words; punctuation, spacing, and a trailing legal ending do not change identity."""
    words = re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())
    words = _ARTICLE.sub("", " ".join(words.split()))
    while True:
        stripped = _SUFFIX.sub("", words).strip()
        if stripped == words:
            return words
        words = stripped


def key(kind, text):
    """The 16-character hash a node is keyed by. `kind` keeps a company and a person with the same words apart."""
    return hashlib.sha256(f"life-os-graph|{kind}|{norm(text)}".encode()).hexdigest()[:16]


def id_key(kind, ident):
    """The same hash for a Notion page id or a calendar event id (dashes and case do not matter)."""
    return hashlib.sha256(f"life-os-graph|{kind}|{str(ident).replace('-', '').lower()}".encode()).hexdigest()[:16]


def term(text):
    """A skill or industry name with `+` and `#` spelled out, so that norm() keeps C, C++ and C# apart."""
    return str(text or "").replace("+", " plus ").replace("#", " sharp ")


def resolve(text, known, kinds=("person", "company")):
    """WP2 identity: one asked name to one opaque graph key, or None.

    `known` is the set of keys the graph holds. Matching is exact on the normalized name (see norm), so a nickname or a
    partial name never matches. A name that matches under more than one kind is ambiguous and returns None, never a guess."""
    if not norm(text):
        return None
    found = sorted({key(kind, text) for kind in kinds} & set(known))
    return found[0] if len(found) == 1 else None
