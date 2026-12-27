"""What the Drive reader and the question tool may show of a file: every tab of a workbook as text, without the lines that
look like a password, a key, or a government or card number, and the part that answers a question. Standard library only."""

import csv
import io
import math
import posixpath
import re
import unicodedata
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree

from lifeos.platform.graph import graph_workspace_exclude as exclude

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
UNPACKED_MAX = 20_000_000  # bytes read from one workbook, all parts together: a small zip can unpack to gigabytes
PARTS_MAX, CELLS_MAX, COLUMNS_MAX = 2_000, 200_000, 500
LEFT_OUT = "[left out: this line looks like a password, a key or an ID number]"

# ---------------------------------------------------------------------------------------------------- private lines

_NAMES = (
    r"pass ?words?|passwd|pwd?|pass ?codes?|pass ?phrases?|pin(?: code)?|(?:api|secret|access|private|ssh|licen[sc]e|recovery|"
    r"encryption|product)[ _-]?keys?|(?:api|access|auth|refresh|bearer)[ _-]?tokens?|(?:client |shared )?secrets?|"
    r"(?:recovery|backup|security|2fa|gate|door|alarm|garage|entry|access|safe|locker|lockbox|unlock|building) (?:codes?|pins?)|"
    r"(?:(?:lock|locker|safe|door|gate|padlock|vault)(?:'s)? )?combinations?|security (?:questions?|answers?)|cvv2?|cvc|"
    r"(?:seed|recovery|backup|secret) (?:phrases?|words?)|passwort|kennwort|contrase(?:ñ|n)a|mot de passe|senha|wachtwoord|parola"
)
_IDS = (
    r"passports?|ssn|social security|driver'?s? licen[sc]e|licen[sc]e (?:number|no\b|#)|national id|government id|tax id|itin|"
    r"green card|visa (?:number|no\b|#)|known traveler|ktn|(?:credit |debit )?card (?:number|no\b|#)|account (?:number|no\b|#)|"
    r"routing (?:number|no\b|#)|iban|ein|dl|employer id"
)
_NUMBER = r"(?:number|no\.?|#|num)"
# A cell or a line that is only the name of a secret: what is beside it, below it or in its column is the secret.
_LABEL = re.compile(rf"^\W*(?:[\w&/'-]+ ){{0,3}}(?:{_NAMES}|(?:{_IDS})(?: {_NUMBER})?)\W*(?:\([^)]*\)\W*)?$", re.I)
_VALUE = re.compile(
    exclude.SECRET_VALUE
    + rf"|\b(?:{_NAMES})\s*(?:(?:is|was)\s*[:=]?|[:=|>→]|(?<=\s)[-–—]+>?(?=\s))\s*\S"  # a name of a secret with its value
    rf"|\b(?:{_NAMES})\b[^\n:=]{{1,30}}[:=]\s*\S"  # "password for the made-up site: ..."
    rf"|\b(?!secrets?\b)(?:{_NAMES})\b[^\n:=;,.]{{1,30}}\b(?:is|was)\s+\S"  # "the password to the site is ..."
    rf"|\b(?:{_NAMES})(?:\t+| {{2,}})\S"
    r"|\bwi-?fi\s*[:=]\s*\S"
    rf"|(?<!\S)(?=\S*\d)\S{{3,}}\s+(?:is|was)\s+(?:my|the|your|his|her|our|their)\s+(?:[\w'-]+\s+){{0,2}}(?:{_NAMES}|{_IDS})"
    r"(?=\s+(?:numbers?|codes?|for|to|of)\b|\s*(?:[.,;)]|$))"  # "4471 is my PIN"
    r"|\w://[^\s/:@]*:[^\s/@]+@"  # a login inside an address
    r"|\bauthorization\s*:\s*\S|\bbearer\s+(?=\S*\d|\S{16})\S{8,}"
    r"|(?<![^\s@])[^\s@]{1,64}@[^\s@]{1,100}\.\w+\s*[/:;,]\s*(?![^\s@]+@|https?:)\S{4,}\s*$"  # an address of a person, then a word: a login
    r"|(?<![^\s@])[^\s@]{1,64}@[^\s@]{1,100}\.\w+\s+(?=\S*[A-Za-z])(?=\S*\d)\S{6,}\s*$"
    r"|\b(?:credentials?|log ?ins?)\s*[:=]\s*\S"
    r"|\b(?:pw|pwd|passwd)\s+\S"
    r"|\b(?:pass ?word|pass ?code|pass ?phrase)\s+(?=\S*[\d!@#$%^&*])\S{4,}"
    r"|\b(?:cvv2?|cvc|security code)\D{0,10}\d{3,4}\b"
    rf"|\b(?:{_IDS})\b.{{0,40}}?(?<![\w])(?=[A-Z0-9 -]{{0,12}}\d)[A-Z]{{0,3}}[ -]?\d(?:[ -]?[A-Z0-9]){{4,}}"
    r"|(?-i:(?<![A-Z0-9<])(?=[A-Z0-9<]*<<)[A-Z0-9<]{20,})",  # the machine-readable lines of a passport
    re.I,
)
# A key on its own: 32 or more characters that mix small letters, capitals and digits. An address on the web is not one.
_BARE = re.compile(r"(?<![\w/.-])(?=[\w+=-]*\d)(?=[\w+=-]*[a-z])(?=[\w+=-]*[A-Z])[\w+=-]{32,}(?![\w/])")
_KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY")
_URL = re.compile(r"https?://\S+")
_CLOSE = re.compile(r"(?<=\d) ?[-/] ?(?=\d)")  # the groups of a card number, however wide the gaps between them
# In the header row of a table a title may say more ("Login password / notes"), or less ("Pass", "Code").
_TITLE = re.compile(rf"\b(?:{_NAMES}|{_IDS})\b|^\W*(?:pass|codes?|combo|log ?ins?|credentials?)\W*$", re.I)
_BARE_TITLE = re.compile(rf"^\W*(?:(?:log ?in|site|account|user|admin|e-?mail|wi-?fi) )?(?:{_NAMES}|{_IDS})\W*$", re.I)
# In a row under the first, which can be a line above the real header: a title by its form ("Website password", "Password
# (old)", "Pass"), and not a task ("Order door codes") or a result.
_EARLY_TITLE = re.compile(
    rf"^\W*(?!(?:re)?(?:set|new)\b|(?:add|order|change|update|get|find|buy|check|fix|rotate|remove|replace|create|make|ask|"
    rf"send|move|test|store|delete|review|write|print|book|collect|scan|pay|apply|call|share|save|give|bring|pick|cut)\b)"
    rf"(?:[\w&/'-]+ ){{0,2}}(?:{_NAMES}|{_IDS}|pass|codes?|combo|log ?ins?|credentials?)\W*"
    rf"(?:$|[(/|,;:&+-]|(?:for|used|of|to|and|or|hints?|values?|numbers?|no|notes?)\b)",
    re.I,
)
_BESIDE = re.compile(
    r"^\W*(?:web ?)?(?:sites?|names?|users?(?: ?names?)?|log ?ins?|accounts?|e-?mails?|urls?|links?|notes?|services?|apps?|"
    r"owners?|types?|portals?|systems?|address(?:es)?)\W*$",
    re.I,
)
_RESULT = re.compile(
    r"^\W*(?:pass(?:ed)?|fail(?:ed|s)?|open|done|ok|yes|no|to ?do|skip(?:ped)?|blocked|pending|n/?a)\W*$", re.I
)
_WEAK_TITLE = re.compile(r"^\W*(?:pass|codes?|combo|log ?ins?|credentials?)\W*$", re.I)
_WORD_LIST = re.compile(r"\b(?:seed|recovery|backup|secret) (?:phrases?|words?|codes?|keys?)\b", re.I)
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"), "-")
_UNSEEN = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))


def _plain(line):
    """A line for the patterns only: every kind of space, dash and full-width sign as the ordinary one."""
    return unicodedata.normalize("NFKC", line.translate(_DASHES)).translate(_DASHES).translate(_UNSEEN)


_IBAN = re.compile(r"\b[a-z]{2}\d{2}(?:[a-z0-9]{11,30}|(?:[ -][a-z0-9]{4}){2,7}(?:[ -][a-z0-9]{1,4})?)\b", re.I)


def _iban(text):
    """True for an international account number in small letters, or with dashes or wide gaps. One in a single piece must
    pass its checksum, because an ordinary id can look the same."""
    for found in _IBAN.finditer(re.sub(r" ?- ?", "-", " ".join(text.split()))):
        code = re.sub(r"[ -]", "", found[0])
        if code != found[0] and sum(c.isdigit() for c in code) >= 10:
            return True
        if int("".join(str(int(c, 36)) for c in code[4:] + code[:4])) % 97 == 1:
            return True
    return False


def private_line(line):
    """True when a line holds what looks like a password, a key, or a government or card number. A very long line is looked
    at in pieces that overlap, so no text can make the patterns slow."""
    line = _plain(line)
    return any(
        _VALUE.search(piece)
        or _iban(piece)
        or exclude._card(_CLOSE.sub("-", " ".join((plain := _URL.sub(" ", piece)).split())))
        or _BARE.search(plain)
        for piece in (line[at : at + 800] for at in range(0, max(1, len(line)), 500))
    )


def without_private(text):
    """-> (text, how many lines were left out). After a line that only names a secret, every short line goes too, up to the
    next sentence: a table in a document comes as one cell per line, so the value can be many lines below its title."""
    out, count, below, block = [], 0, False, False
    for line in text.split("\n"):
        bare = _plain(line).strip()
        block = block or bool(_KEY_BLOCK.search(line))
        label = bool(bare) and len(bare) <= 60 and "-----" not in bare and bool(_LABEL.match(bare))
        holds = bool(bare) and private_line(line)
        label = label and not holds  # "4471 is my PIN" holds its value and is no heading
        below = below and not (bare.endswith(".") and bare.count(" ") > 3)  # a long cell of a table does not end it
        hide = bool(bare) and (block or holds or (below and not label and len(bare) <= 60))
        below = below or label or (hide and bool(_WORD_LIST.search(bare)))
        block = block and "-----END" not in line
        count += hide
        out.append(LEFT_OUT if hide else line)
    return "\n".join(out), count


def safe(value):
    """Any answer with the private lines of every text in it left out."""
    if isinstance(value, str):
        return without_private(value)[0]
    if isinstance(value, dict):
        return {k: safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [safe(v) for v in value]
    return value


# ------------------------------------------------------------------------------------------------------------ tables


def table(rows, tab):
    """-> (text, lines left out): one line per row that names its tab, `[Tab, header] Id | Status`, `[Tab, row 7] A-1 | Done`.
    A row with a private value goes, and so does one with anything in a column whose title names a secret."""
    out, count, secret, header = [], 0, set(), False
    tab = "[left out]" if private_line(tab) else re.sub(r"[\[\]\s]+", " ", tab).strip()
    rows = [(number, [" ".join(str(c).split()) for c in cells]) for number, cells in rows]
    seen = 0

    def early(at, plain):
        """The columns that a row near the top names as secret, when the row can be the header."""
        found = set()
        for n, cell in enumerate(plain):
            others = [c for m, c in enumerate(plain) if m != n and c]
            bare = _BARE_TITLE.match(cell) or _WEAK_TITLE.match(cell)  # unsure: taken as a title
            if not _EARLY_TITLE.match(cell) or not others or (not bare and any(re.search(r"\d", c) for c in others)):
                continue
            below = [cells[n] for _, cells in rows[at + 1 :] if n < len(cells) and cells[n]]
            result = _RESULT.match(cell) and any(map(_RESULT.match, below))
            if not result and (n or bare or any(map(_BESIDE.match, others))):
                found.add(n)
        return found

    for at, (number, cells) in enumerate(rows):
        cells = list(cells)
        while cells and not cells[-1]:
            cells.pop()
        if not cells:
            continue
        filled = [c for c in cells if c]
        first = not header and len(filled) > 1
        plain = [_plain(c) for c in cells]
        # In the header row a title may say more; anywhere else a cell may be the name of a task ("Reset the Wi-Fi password")
        titles = early(at, plain) if header and seen < 5 else set()
        seen += 1
        labels = titles | {
            n for n, c in enumerate(plain) if (len(c) <= 60 and _LABEL.match(c)) or (first and _TITLE.search(c))
        }
        if (first or titles) and any(
            re.fullmatch(r"\W*fail(?:ed|s)?\W*", c, re.I) for c in cells
        ):  # results: Pass beside Fail
            labels = {n for n in labels if not re.fullmatch(r"\W*pass\W*", _plain(cells[n]), re.I)}
        hide = (
            any(n < len(cells) and cells[n] and n not in labels for n in secret)
            or (labels and any(c and n > min(labels) and n not in labels for n, c in enumerate(cells)))
            or any(private_line(c) for c in cells)
            or private_line(" ".join(filled))
        )
        # below the header only a bare name ("Password") is the title of a new table, and not when its value is beside it
        lone = len(filled) == 1
        secret |= {n for n in labels if first or n in titles or (_BARE_TITLE.match(plain[n]) and (n or lone))}
        header = header or first
        count += hide
        out.append(f"[{tab}, {'header' if first else f'row {number}'}] " + (LEFT_OUT if hide else " | ".join(cells)))
    return "\n".join(out), count


def csv_rows(text, delimiter=","):
    return list(enumerate(csv.reader(text.splitlines(keepends=True), delimiter=delimiter), 1))


class _Parts:
    """The parts of one workbook, read under one limit for all of them: what a zip says about its own size is not trusted."""

    def __init__(self, data):
        self.zip, self.left = zipfile.ZipFile(io.BytesIO(data)), UNPACKED_MAX
        if len(self.zip.infolist()) > PARTS_MAX:
            raise ValueError("too_large")

    def read(self, name):
        with self.zip.open(name) as part:
            data = part.read(self.left + 1)
        if len(data) > self.left:
            raise ValueError("too_large")
        self.left -= len(data)
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data or b"\0" in data:  # no entity that grows when it is read
            raise ValueError("bad_file")
        return data


def _tag(node):
    return node.tag.rsplit("}", 1)[-1]


def _said(node):
    """The text of a cell or shared text, without its phonetic hints."""
    if _tag(node) == "rPh":
        return ""
    return (node.text or "" if _tag(node) == "t" else "") + "".join(_said(child) for child in node)


def _attribute(node, name):
    return next((v for k, v in node.attrib.items() if k.rsplit("}", 1)[-1] == name), None)


def _styles(parts):
    """-> for each cell style, "date", "percent" or None."""
    root = ElementTree.fromstring(parts.read("xl/styles.xml"))
    codes = {n.get("numFmtId"): n.get("formatCode") or "" for n in root.iter() if _tag(n) == "numFmt"}
    kinds = []
    for xf in (x for group in root if _tag(group) == "cellXfs" for x in group):
        ident = xf.get("numFmtId") or "0"
        code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", codes.get(ident, "")).lower()
        date = int(ident) in (*range(14, 23), *range(45, 48)) or bool(
            re.search(r"[ymdhs]", code.replace("general", ""))
        )
        kinds.append("date" if date else "percent" if ident in ("9", "10") or "%" in code else None)
    return kinds


def _number(text, kind, base):
    """A stored number as a person reads it: a day, a time or a percentage by its style, and never 4.1E15 for a long one."""
    try:
        value = float(text)
        if kind == "date":
            when = base + timedelta(seconds=round(value * 86400))
            clock = f"{when.hour % 12 or 12}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"
            return clock if 0 <= value < 1 else f"{when:%Y-%m-%d}" + ("" if value == int(value) else f" {clock}")
        if kind == "percent":
            return f"{value * 100:g}%"
        return str(int(value)) if value == int(value) else text
    except (ValueError, OverflowError):
        return text


def _cell(cell, shared, styles, base):
    kind = cell.get("t")
    if kind == "inlineStr":
        return _said(cell)
    value = next((n.text or "" for n in cell if _tag(n) == "v"), "")
    if kind == "s":
        return shared[int(value)] if value else ""
    if kind == "b":
        return "TRUE" if value == "1" else "FALSE"
    if kind in ("str", "e", "d") or not value:
        return value
    style = int(cell.get("s") or 0)
    return _number(value, styles[style] if style < len(styles) else None, base)


def _column(ref):
    number = 0
    for letter in re.match(r"[A-Z]*", ref or "")[0]:
        number = number * 26 + ord(letter) - 64
    return number - 1


def workbook(data):
    """An .xlsx file -> (text, lines left out, tabs that were not read). Raises ValueError or zipfile.BadZipFile when it is
    not a workbook that can be read within the limits."""
    parts = _Parts(data)
    names = set(parts.zip.namelist())
    book = ElementTree.fromstring(parts.read("xl/workbook.xml"))
    links = {
        r.get("Id"): posixpath.normpath(posixpath.join("xl", r.get("Target") or "")).lstrip("/")
        if not (r.get("Target") or "").startswith("/")
        else r.get("Target").lstrip("/")
        for r in ElementTree.fromstring(parts.read("xl/_rels/workbook.xml.rels"))
    }
    shared = []
    if "xl/sharedStrings.xml" in names:
        shared = [_said(si) for si in ElementTree.fromstring(parts.read("xl/sharedStrings.xml"))]
    styles = _styles(parts) if "xl/styles.xml" in names else []
    since_1904 = any(_tag(n) == "workbookPr" and n.get("date1904") in ("1", "true") for n in book)
    base = datetime(1904, 1, 1) if since_1904 else datetime(1899, 12, 30)
    texts, left_out, unread, cells_left = [], 0, [], CELLS_MAX
    for sheet in (n for n in book.iter() if _tag(n) == "sheet"):
        tab, rows = sheet.get("name") or "", []
        try:
            page = parts.read(links[_attribute(sheet, "id")])
            for _, node in ElementTree.iterparse(io.BytesIO(page)):
                if _tag(node) != "row":
                    continue
                cells = {}
                for at, cell in enumerate(c for c in node if _tag(c) == "c"):
                    column = _column(cell.get("r")) if cell.get("r") else at
                    if 0 <= column < COLUMNS_MAX:
                        cells[column] = _cell(cell, shared, styles, base)
                cells_left -= len(cells)
                if cells_left < 0:
                    raise ValueError("too_large")
                rows.append(
                    (node.get("r") or len(rows) + 1, [cells.get(n, "") for n in range(max(cells, default=-1) + 1)])
                )
                node.clear()
        except (ValueError, KeyError, IndexError, ElementTree.ParseError):  # the other tabs are still read
            unread.append("[left out]" if private_line(tab) else tab)
            continue
        text, count = table(rows, tab)
        left_out += count
        texts += [text] if text else []
    if unread and not texts:
        raise ValueError("too_large")
    return "\n".join(texts), left_out, unread


# ---------------------------------------------------------------------------------------------- the part that answers

_ASKING = frozenset(
    "does did say said state stat tell show document doc file sheet spreadsheet driv exact phras row tab".split()
)
_ROW = re.compile(r"^\[(.+), (header|row \d+)\] ")


def asked_words(question):
    """The words and times a question is about, without the ones that only ask."""
    from lifeos.platform.memory_honcho import _words  # noqa: PLC0415  (it reads its own settings on import)

    times = re.findall(r"\d{1,2}:\d{2}", question)
    return (_words(question) - _ASKING) | set(times)


def _held(text, asked):
    from lifeos.platform.memory_honcho import _words  # noqa: PLC0415

    return {w for w in asked if ":" in w and w in text} | (_words(text) & asked)


def answers(text, question):
    """True when a text holds two of the question's words, or its only one."""
    asked = asked_words(question)
    return bool(asked) and len(_held(text, asked)) >= min(2, len(asked))


def _window(line, asked, most):
    """The `most` characters of one long line that hold most of the asked words."""
    if len(line) <= most:
        return line
    low = line.casefold()
    starts = [0, *sorted(max(0, m.start() - 100) for w in asked for m in re.finditer(re.escape(w), low))]
    best = max(starts, key=lambda s: sum(w in low[s : s + most - 50] for w in asked))
    return line[best : best + most]


def passage(text, question, ident=None, most=600):
    """The part of a file that answers a question, at most `most` characters: of a table the header row and the best rows, of
    a document the best lines. With `ident`, the row or line that holds that id comes first. "" when nothing matches."""
    lines = [line for line in text.split("\n") if line.strip() and LEFT_OUT not in line]
    asked = asked_words(question.replace(ident, " ") if ident else question)
    held = [_held(line, asked) for line in lines]
    seen = {w: sum(w in h for h in held) for w in asked}
    weight = lambda words: sum(math.log(1 + len(lines) / seen[w]) for w in words if seen[w])
    named = re.compile(rf"(?<![\w-]){re.escape(ident)}(?![\w-])") if ident else None
    is_table = bool(lines) and bool(_ROW.match(lines[0]))

    def rank(n):
        exact = ident in _ROW.sub("", lines[n]).split(" | ") if ident else False
        return (exact, bool(named and named.search(lines[n])), weight(held[n]))

    if ident and not any(named.search(line) for line in lines):
        return ""
    if is_table:
        order = sorted(
            (n for n in range(len(lines)) if rank(n) > (False, False, 0)), key=lambda n: (*map(_minus, rank(n)), n)
        )
        if not order:
            return ""
        best = order[0]
        tab = _ROW.match(lines[best])[1]
        top = next((x for x in lines if x.startswith(f"[{tab}, header] ")), None)
        out = [top[:150]] if top and top != lines[best] else []
        for n in order:
            room = most - sum(len(x) + 1 for x in out)
            if n != best and (room < len(lines[n]) or rank(n)[1:] < (rank(best)[1], rank(best)[2] / 2)):
                continue
            if lines[n] not in out:
                out.append(_cut_row(lines[n], ident, asked, room))
        return "\n".join(out)[:most]
    best, top = None, (False, 0)
    for n in range(len(lines)):
        if not held[n] and not (named and named.search(lines[n])):
            continue
        words, size = set(), 0
        for m in range(n, len(lines)):
            words |= held[m]
            size += len(lines[m]) + 1
            if size > most:
                break
        score = (bool(named and named.search(lines[n])), weight(words))
        if score > top:
            best, top = n, score
    if best is None:
        return ""
    if len(lines[best]) > most:
        return _cut_row(lines[best], ident, asked, most)
    heading = [lines[best - 1]] if best and len(lines[best - 1]) <= 80 else []
    return "\n".join([*heading, *lines[best:]])[:most]


def _minus(value):
    return -float(value)


def _cut_row(line, ident, asked, most):
    """One long row or line cut to the part that holds the asked words, still saying which row and id it is."""
    if len(line) <= most:
        return line
    start = _ROW.match(line)
    front = (start[0] if start else "") + (f"{ident} … " if ident else "… " if start else "")
    whole = line[len(start[0]) :] if start else line
    if ident and not asked:
        asked = {ident.casefold()}
    part = _window(whole, asked, max(100, most - len(front)))
    return (
        (start[0] if start else "") + part if whole.startswith(part) and (not ident or ident in part) else front + part
    )
