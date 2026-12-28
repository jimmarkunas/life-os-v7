"""Notion text for the assistants: every line, row and column stays; only a secret value itself is hidden.

Notion holds LIFE OS as tables. The Drive reader's rule (a row or a column that may hold a password goes, see drive_text) took
whole tables away because one cell spoke of a password. Here a word such as password, token or key hides nothing. Hidden is a
key by its form, a card, identity or account number, and what stands behind a name of a secret when it looks like a value."""

import re

from lifeos.platform import drive_text
from lifeos.platform.graph import graph_workspace_exclude as exclude

HIDDEN = "[hidden]"
_WORDS = (  # secrets that people choose: any word can be one
    r"pass ?words?|passwd|pwd|pw|pass ?codes?|pass ?phrases?|pins?(?: codes?)?|(?:gate|door|alarm|garage|safe|locker|lockbox|"
    r"recovery|backup|security) (?:codes?|pins?)|combinations?|(?:seed|recovery) phrases?"
)
_MADE = r"(?:api|secret|access|private|ssh|licen[sc]e|client)[ _-]?(?:keys?|tokens?|secrets?)|keys?|tokens?|secrets?"  # made by a machine
_NOTE = r"(?:\s*[(\[][^)\]\n|]{0,40}[)\]])?"  # "Password (work): ..."
_FORM = re.compile(  # a key by its form
    r"\b(?:(?:sk|pk|rk)[-_][A-Za-z0-9]|gh[opsu]_|npm_|github_pat_|xox[abprs]-|glpat-|nsec1)[A-Za-z0-9_-]{8,}"
    r"|\b(?:AKIA|ASIA|AIza)[A-Za-z0-9_-]{12,}|\beyJ[\w-]{8,}\.[\w-]{8,}(?:\.[\w-]+)?"
    r"|(?<=://)[^\s/:@]*:[^\s/@]+(?=@)"  # a login inside an address
    r"|\b\d{3}-\d{2}-\d{4}\b"
    r"|(?<=[Bb]earer )[\w.~+/=-]{16,}"
)
_NUMBER = re.compile(
    r"(\b(?:acct|account|acc|routing|iban|passport|ssn|tax id)\b(?: (?:number|no\.?|#))?\s*(?:is|[:=#|])?\s*)"
    r"((?=[A-Z0-9 -]*\d)[A-Z]{0,3}\d(?:[ -]?[A-Z0-9]){2,})",
    re.I,
)
_CVC = re.compile(r"(\b(?:cvv2?|cvc)\b\s*(?:is|[:=#])?\s*)\d{3,4}\b", re.I)
_LONG = re.compile(r"(?<![\w/.=&?%+-])(?=[\w+=-]*\d)(?=[\w+=-]*[a-z])(?=[\w+=-]*[A-Z])[\w+=-]{32,}(?![\w/])")
_CHOSEN = re.compile(
    rf"(\b(?:{_WORDS})\b(?: (?:for|to|of|on)\b[^\n:=|.]{{1,40}}?)?{_NOTE}\s*(?:\bis\b|\bwas\b|[:=])\s*|\bpass{_NOTE}\s*[:=]\s*"
    r"|\b(?:pass ?words?|pass ?codes?|pins?|pwd?)\s+[-\u2013\u2014]\s+(?=[^\s|]*\d))([^|\n]+?)(?=\s*(?:\||$))",
    re.I,
)
_GIVEN = re.compile(rf"(\b(?:{_MADE}){_NOTE}\s*(?:\bis\b|\bwas\b|[:=])\s*)([^\s|,;]+)", re.I)
_TITLE = re.compile(rf"^\W*(?:[\w'-]+ ){{0,2}}(?:{_WORDS}|pass)\W*(?:\([^)]*\))?\W*$", re.I)
_LABEL = re.compile(
    rf"^\W*(?:[\w'-]+ ){{0,2}}(?:{_WORDS}|pass){_NOTE}\s*:?\W*$", re.I
)  # alone on its line: the value may be on the next
_COUNT = re.compile(r"\d{1,3} ?(?:of|/) ?\d{1,3}\W*", re.I)
_KNOWN = re.compile(  # what stands there when it is no secret: a state, or the place where the secret is kept
    r"^(?:[-\u2013\u2014]|[\"'(\[]*(?:in|the|a|an|at|by|not|no|none|yes|n/?a|tbd|unknown|set|unset|reset|new|old|changed|rotated|kept|stored|held|needed|"
    r"required|missing|done|ok|pass(?:ed)?|fail(?:ed)?|doppler|bitwarden|keychain|1password|vault|google|github|oracle|"
    r"never|only|hidden|optional|handled|managed|asked|typed|entered|read|written|shown)[\"')\].,;:!]*)$",
    re.I,
)
_ORDINARY = re.compile(  # a ticket, day, time, version, count or address
    r"^\W*(?:[A-Z][A-Z0-9]+-\d+|\d{4}-\d{2}-\d{2}\S*|v?\d+(?:\.\d+)+|\d{1,3}|\d+(?:days?|h|min|s|%|x)|https?://\S+|\S+\.\w{2,4})\W*$",
    re.I,
)


def _chosen(value):
    """Is what stands behind a password's name to be hidden? Yes, whatever its form: a password may look like a word, a
    day, a ticket or an address, so nothing is guessed. It stays only when every word is a known one for a state or a
    place ("in Bitwarden", "rotated"), or it is a count ("12 of 14")."""
    known = lambda words: all(_KNOWN.match(w) for w in words)  # noqa: E731
    first = re.split(r"(?<=[.!?;]) ", value.strip())[0].split()  # "kept in Doppler. Pat has it"
    return not (_COUNT.fullmatch(value.strip()) or known(value.split()) or len(first) > 2 and known(first))


def _given(value):
    return bool(re.search(r"\d", value)) and len(value) >= 8 and not _ORDINARY.match(value)


def _numbered(value):
    """An account or identity number: six digits or more, and no day or ticket."""
    return sum(c.isdigit() for c in value) >= 6 and not re.match(r"\s*(?:\d{4}-\d{2}-\d{2}|[A-Z]{2,5}\d?-\d+\b)", value)


def line(text):
    """One line with its secret values hidden and all else as it was."""
    if not text or HIDDEN in text and len(text) < 12:
        return text
    text = _FORM.sub(HIDDEN, text)
    text = _LONG.sub(HIDDEN, text)
    text = _CVC.sub(rf"\1{HIDDEN}", text)
    text = _NUMBER.sub(lambda m: m[1] + (HIDDEN if _numbered(m[2]) else m[2]), text)
    if exclude._card(drive_text._URL.sub(" ", text)):
        text = exclude._CARD.sub(HIDDEN, text)
    text = _CHOSEN.sub(lambda m: m[1] + (HIDDEN if _chosen(m[2]) else m[2]), text)
    return _GIVEN.sub(lambda m: m[1] + (HIDDEN if _given(m[2]) else m[2]), text)


def text(value):
    """A text line by line; a private key block is hidden from its first line to its last."""
    out, block, label = [], False, False
    for one in value.split("\n"):
        if label and one.strip() and _chosen(one):
            one = HIDDEN
        label = bool(_LABEL.match(one)) and one.rstrip().endswith(":")
        block = block or bool(drive_text._KEY_BLOCK.search(one))
        out.append(HIDDEN if block else line(one))
        block = block and "-----END" not in one
    return "\n".join(out)


def every(value):
    """`text` for every text in an answer."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict):
        return {k: every(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [every(v) for v in value]
    return value


def table(rows):
    """The lines of one table: its header, then each row with the column's title before each value ("Status: Done | Owner:
    Pat"). In a column titled Password or PIN the value is hidden, never the row."""
    head, out = None, []
    for cells in ([" ".join(str(c).split()) for c in row] for row in rows):
        if not any(cells):
            continue
        if head is None and sum(map(bool, cells)) > 1:
            head = cells
            out.append(line(" | ".join(cells)))
        elif head and len(cells) <= len(head):
            hide = {n for n, title in enumerate(head) if _TITLE.match(title)}
            shown = [HIDDEN if n in hide and c and _chosen(c) else line(c) for n, c in enumerate(cells)]
            out.append(" | ".join(line(f"{h}: {c}") if h else c for h, c in zip(head, shown, strict=False) if c))
        else:
            out.append(line(" | ".join(cells)))
    return out
