"""What the Drive reader and the question tool may show of a file: every tab of a workbook as text, without the lines that
look like a password, a key, or a government or card number, and the part that answers a question. Standard library only."""

import contextvars
import csv
import hashlib
import io
import math
import posixpath
import re
import time
import unicodedata
import zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree

from lifeos.platform.graph import graph_workspace_exclude as exclude

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
WORD_MAX = 6_000_000  # bytes of a Word file's text part: a bigger one would hold the one parsing place for seconds
UNPACKED_MAX = 20_000_000  # bytes read from one workbook, all parts together: a small zip can unpack to gigabytes
PARTS_MAX, CELLS_MAX, COLUMNS_MAX = 2_000, 200_000, 500
# Files that are never opened, quoted or named: the sheet that holds credentials in plain text. Only the hash of its
# squashed name is kept here, not the name, and it is looked for in every stretch of that length inside a file name, so
# an extension, "(1)", "copy of" or a "- backup" in front of or behind it changes nothing.
BARRED_LENGTH = 15
BARRED = frozenset({"".join(("05b9172dd212f8a1", "430d31731419dbd3", "da513082626d443f", "5a1e621b6868f451"))})


def barred(name):
    """True for a file name that must never be opened, quoted or named."""
    squashed = re.sub(r"[^a-z0-9]", "", str(name or "").casefold())
    return any(
        hashlib.sha256(squashed[i : i + BARRED_LENGTH].encode()).hexdigest() in BARRED
        for i in range(len(squashed) - BARRED_LENGTH + 1)
    )


LEFT_OUT = "[left out: this line looks like a password, a key or an ID number]"

SECONDS_MAX, ROWS_MAX = 3.0, 5_000  # the work on one file
QUESTION_WORK = 2.0  # what a question gives the work on one file: it ends there, or sooner where the question ends


class _TimeUp(Exception):
    pass


class Limit:
    """What the work on one file may take. The work itself looks at it and stops; `unread` counts the rows it left."""

    def __init__(self, seconds=None, end=None, stop=None):
        now = time.monotonic()
        span = SECONDS_MAX if seconds is None else seconds
        span = span if end is None else max(0.0, min(span, end - now))
        self._by, self._stop = tuple(now + span * part for part in (0.5, 0.85, 1)), stop
        self.rows, self.unread = ROWS_MAX, 0

    def _at(self, n):  # once the question has stopped waiting for the file, every time is already past
        return 0.0 if self._stop is not None and self._stop() else self._by[n]

    parse_by = property(lambda self: self._at(0))
    check_by = property(lambda self: self._at(1))
    due = property(lambda self: self._at(2))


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
# Found inside names too: DB_PASSWORD, userPin, PINCode, Pass-word.
_PASSWORD = re.compile(
    r"(?i:pass[\W_]*(?:word|code|wort|wd)|pwd|log[\W_]*in[\W_]*code)"
    r"|(?<![A-Za-z])(?i:pins?)(?![A-Za-z])|(?<![A-Za-z])(?i:pin[\W_]*codes?)|(?<=[a-z])P(?:in|IN)(?![a-z])"
)
_NOT_TITLE = re.compile(r"[\d@!$%^*=+~?<>\\]")  # a title holds none of these, and a password often does
_WEAK_TITLE = re.compile(r"^\W*(?:pass|codes?|combo|log ?ins?|credentials?)\W*$", re.I)
_WORD_LIST = re.compile(r"\b(?:seed|recovery|backup|secret) (?:phrases?|words?|codes?|keys?)\b", re.I)
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"), "-")
_UNSEEN = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"))


def _plain(line):
    """A line for the patterns only: every kind of space, dash and full-width sign as the ordinary one."""
    if line.isascii():  # none of those signs is ASCII: the line is already as plain as it gets, and is not copied
        return line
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


def private_line(line, by=None):
    """True when a line holds what looks like a password, a key, or a government or card number. A very long line is looked
    at in pieces that overlap, so no text can make the patterns slow. After the time `by` it raises _TimeUp."""
    line = _plain(line)

    def pieces():
        for at in range(0, max(1, len(line)), 500):
            if by is not None and time.monotonic() >= by:
                raise _TimeUp
            yield line[at : at + 800]

    return any(
        _VALUE.search(piece)
        or ("_" in piece and _VALUE.search(piece.replace("_", " ")))
        or _iban(piece)
        or exclude._card(_CLOSE.sub("-", " ".join((plain := _URL.sub(" ", piece)).split())))
        or _BARE.search(plain)
        for piece in pieces()
    )


# Set by the question for the thread of one read: a callable (deadline -> bool) that returns True once every better-ranked file
# of the same question has been worked on (or has failed), so the best file takes the one parsing place first.
PARSE_TURN = contextvars.ContextVar("drive_parse_turn", default=None)
# Set by the gateway's own question code only (never by a caller): the search hit of the file about to be read, and the
# monotonic time the answer's Drive work must end by. Public drive_read has no such argument.
READ_FOR = contextvars.ContextVar("drive_read_for", default=None)
TOP_CHARS = 4000  # the start of a file is always checked: a file that answers by its name shows its start


def without_private(text, limit=None, wanted=None, under_headings=False):
    """-> (text, how many lines were left out). After a line that only names a secret, every short line goes too, up to the
    next sentence: a table in a document comes as one cell per line, so the value can be many lines below its title.

    With `wanted` (the casefolded words and ids a question is about) only the lines that can be shown go through the
    expensive check for a private value: a line that holds one of them, the start of the file, and every line that names
    a secret or starts a key (the labels and headings that decide what stands below them). Any other line comes back
    empty, so it can never be shown. Without `wanted` every line is checked."""
    out, count, below, block, seen = [], 0, False, False, 0
    if (
        under_headings
    ):  # the blunt rule for headings and labels (`labelled`): whatever stands under one goes, before any line is judged
        marked = labelled(text)
        count, text = marked.count(LEFT_OUT) - text.count(LEFT_OUT), marked
    lines = text.split("\n")
    for line in lines:
        bare = _plain(line).strip()
        block = block or bool(_KEY_BLOCK.search(line))
        label = bool(bare) and len(bare) <= 60 and "-----" not in bare and bool(_LABEL.match(bare.replace("_", " ")))
        seen += len(line) + 1
        check = (
            wanted is None
            or seen <= TOP_CHARS
            or block
            or label
            or bool(_WORD_LIST.search(bare))
            or (bool(bare) and _wants(bare, wanted))
        )
        try:
            holds = bool(bare) and check and not block and private_line(line, limit and limit.check_by)
        except _TimeUp:
            limit.unread += len(lines) - len(out)
            break
        label = label and not holds  # "4471 is my PIN" holds its value and is no heading
        below = below and not (bare.endswith(".") and bare.count(" ") > 3)  # a long cell of a table does not end it
        hide = bool(bare) and (block or holds or (below and not label and len(bare) <= 60))
        below = below or label or (hide and bool(_WORD_LIST.search(bare)))
        block = block and "-----END" not in line
        count += hide
        out.append(LEFT_OUT if hide else line if check else "")
    return "\n".join(out), count


def _wants(line, wanted):
    """True when a line may hold one of the words a question is about (a word's stem is always the start of the word)."""
    low = line.casefold()
    return any(w in low for w in wanted)


_LABEL_NAME = re.compile(
    rf"^\W*(?:[\w&/'-]+ ){{0,3}}(?:{_NAMES}|{_IDS}|tokens?|cards?)(?: {_NUMBER})?\W*(?:\([^)]*\))?$", re.I
)  # a line that is only the name of a secret, with up to three words before it
# The blunt rule (ours to choose): a heading, a table title or a short line that is no sentence is a label when it holds one
# of these anywhere, in any case, in the plural or with words around it. "credential", "secret", "restricted" alone are none.
_HOLDS = re.compile(
    r"pass(?:words?|wd|codes?|phrases?)|\bpins?\b|(?:api|secret|private|access|ssh)[ _-]?keys?|tokens?|bearer|"
    r"recovery[ _-]?codes?|seed[ _-]?phrases?|(?:account|routing|card)[ _-]?numbers?|\biban|\bssn",
    re.I,
)
_FENCE = re.compile(r"^\s*(?:```|~~~)")
_CELLS = re.compile(r"(?<!\\)\|")
_HEADING = re.compile(r"^\s{0,3}(#+)\s")


def _names(text):
    plain = re.sub(r"[*_`]", " ", text).strip()
    return bool(_HOLDS.search(plain) or _LABEL_NAME.match(plain))


_NOT_VALUE = re.compile(
    r"\b[A-Z][A-Z0-9]*-\d+\b|#\d+|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}:\d{2}(?::\d{2})?\s?(?:[AP]M)?\b|\b(?:19|20)\d{2}\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}\b|`[^`\n]*(?:[/.()])[^`\n]*`",
    re.I,
)  # a ticket key, a PR number, a date, a time, a file path or a function name
_VALUE_LIKE = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{6,}(?![A-Za-z0-9])|\d{4,}"
    r"|(?:\b(?:is|was|equals?)\b|[:=])\s*[\"'`\u201c\u2018][^\"'`\u201d\u2019\n]+[\"'`\u201d\u2019]",
    re.I,
)  # a word with letters and digits of 6 or more, 4 digits in a row, or something in quotes after is, was, equals, ':' or '='


def _valued(line):
    """True when a line holds the name of a secret and something that looks like its value."""
    plain = re.sub(r"[*_]", " ", line)
    return bool(_HOLDS.search(plain)) and bool(_VALUE_LIKE.search(_NOT_VALUE.sub(" ", plain)))


def _label(line):
    """A heading, or a line of at most 80 characters that ends with ':' or has no end point, that holds the name of a secret."""
    bare = line.strip()
    if not bare or bare.startswith("|"):
        return False
    if _HEADING.match(line):
        return _names(re.sub(r"^#+", " ", bare))
    plain = re.sub(r"[#>*`]", " ", bare).strip()
    return len(bare) <= 80 and (bare.endswith(":") or not bare.endswith((".", "!", "?"))) and _names(plain)


def _table(rows):
    """One table of '|' rows: a column whose title holds the name of a secret is left out under that title."""
    cells = [[c.strip() for c in _CELLS.split(r.strip())[1:-1]] or [r] for r in rows]
    secret = {n for n, c in enumerate(cells[0]) if _names(c)}
    out = [rows[0]]
    for row, parts in zip(rows[1:], cells[1:]):
        if all(re.fullmatch(r":?-{2,}:?", c) for c in parts if c):
            out.append(row)
            continue
        out.append("| " + " | ".join("[left out]" if n in secret else c for n, c in enumerate(parts)) + " |")
    return out


def _block(lines, start, hidden):
    """Hide the code block that begins at `start` (its fence); -> the line after it."""
    end = start + 1
    while end < len(lines) and not _FENCE.match(lines[end]):
        end += 1
    hidden.update(range(start, min(end + 1, len(lines))))
    return end + 1


def labelled(text):
    """The text with every value that stands under its label left out with it. A label is a heading, a table title, or a short
    line that is no sentence, that holds the name of a secret (password, PIN, API key, token, card number...). Left out: the
    table column; for a heading, everything up to the next heading of its level or above (sentences too); for a line,
    the lines up to the next blank line; and any code block. Anywhere, a line with a name and a value on it. A sentence that only uses the word (credential,
    secret, restricted) is no label and stays."""
    lines, rows, i = text.split("\n"), [], 0
    while i < len(lines):  # tables first: the column under a title that names a secret
        if lines[i].lstrip().startswith("|"):
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            rows += _table(lines[i:j])
            i = j
        else:
            rows.append(lines[i])
            i += 1
    lines, i = rows, 0
    hidden = {n for n, line in enumerate(lines) if _valued(line)}  # a name with a value on one line, sentence or not
    while i < len(lines):
        line = lines[i]
        i += 1
        if i - 1 in hidden or not _label(line):
            continue
        level = _HEADING.match(line)
        j = i
        if level:
            while j < len(lines):
                head = _HEADING.match(lines[j])
                if head and len(head[1]) <= len(level[1]):
                    break
                if _FENCE.match(lines[j]):
                    j = _block(lines, j, hidden)
                    continue
                if lines[j].strip() and not head:
                    hidden.add(j)
                j += 1
            continue
        while j < len(lines) and not lines[j].strip() and j - i < 1:
            j += 1
        if j < len(lines) and _FENCE.match(lines[j]):
            _block(lines, j, hidden)
            continue
        while j < len(lines) and lines[j].strip() and not _HEADING.match(lines[j]):
            hidden.add(j)
            j += 1
    return "\n".join(LEFT_OUT if n in hidden else line for n, line in enumerate(lines))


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


def _judge(rows, tab, limit):
    """What the titles of one table say, cheaply, for all its rows: -> [(start of the line, cells, hidden by its column)].
    When the time is up nothing of the table is shown: which of its columns are private is then not known."""
    size = len(rows)
    try:
        return _titled(rows, tab, limit.check_by)
    except _TimeUp:
        limit.unread += size
        return []


def _spaced(cell):
    """A cell on one line with single spaces; the same object when it already is."""
    cell = str(cell)
    clean = " ".join(cell.split())
    return cell if clean == cell else clean


def _may_name_a_secret(cell):
    """False when a cell cannot match _PASSWORD (every way it matches holds "pass", "pwd", "pin" or "log" in some case)."""
    low = cell.lower()
    return "pass" in low or "pwd" in low or "pin" in low or "log" in low


def _titled(rows, tab, by):
    def in_time(items):
        for item in items:
            if time.monotonic() >= by:
                raise _TimeUp
            yield item

    out, private, secret, header, seen = [], set(), set(), False, 0
    tab = "[left out]" if private_line(tab[:200]) else re.sub(r"[\[\]\s]+", " ", tab).strip()
    source = rows
    rows = [(number, [_spaced(c) for c in cells]) for number, cells in in_time(rows)]
    source.clear()  # the cells as read are not kept beside the cleaned ones
    plains = [[_plain(c) if c and len(c) <= 200 else c for c in cells] for _, cells in in_time(rows)]
    # One rule, on any row: a short cell that says password, passcode, PIN or login code makes its whole column private
    named = [
        {n for n, c in enumerate(plain) if _may_name_a_secret(c) and _PASSWORD.search(c) and c.count(" ") < 6}
        for plain in in_time(plains)
    ]
    private.update(*named)

    def early(at, plain):
        """The columns that a row near the top names as secret, when the row can be the header."""
        found = set()
        for n, cell in enumerate(plain):
            if len(cell) > 200 or not _EARLY_TITLE.match(cell):
                continue
            others = [c for m, c in enumerate(plain) if m != n and c]
            bare = _BARE_TITLE.match(cell) or _WEAK_TITLE.match(cell)  # unsure: taken as a title
            if not others or (not bare and any(re.search(r"\d", c) for c in others)):
                continue
            below = (cells[n] for _, cells in rows[at + 1 :] if n < len(cells) and cells[n])
            result = _RESULT.match(cell) and any(map(_RESULT.match, below))
            if not result and (n or bare or any(map(_BESIDE.match, others))):
                found.add(n)
        return found

    for at, (number, cells) in in_time(enumerate(rows)):
        filled = [c for c in cells if c]
        if not filled:
            continue
        first, plain = not header and len(filled) > 1, plains[at]
        # In the header row a title may say more; anywhere else a cell may be the name of a task ("Order door codes")
        titles = early(at, plain) if header and seen < 5 else set()
        seen += 1
        short = [(n, c) for n, c in enumerate(plain) if c and len(c) <= 200]
        labels = titles | {
            n for n, c in short if (len(c) <= 60 and _LABEL.match(c.replace("_", " "))) or (first and _TITLE.search(c))
        }
        if (first or titles) and any(re.fullmatch(r"\W*fail(?:ed|s)?\W*", c, re.I) for _, c in short):
            labels = {n for n in labels if not re.fullmatch(r"\W*pass\W*", plain[n], re.I)}  # results: Pass beside Fail
        labels |= named[at]
        # what stands in a private column is shown only when it is the title itself, and "Password@123" is not one
        shown = {
            n
            for n in labels
            if not _NOT_TITLE.search(plain[n])
            and (first or n in titles or _BARE_TITLE.match(plain[n].replace("_", " ")))
        }
        hide = any(n < len(cells) and cells[n] and n not in shown for n in secret | private | labels) or bool(
            labels and any(c and n > min(labels) and n not in shown for n, c in enumerate(cells))
        )
        # below the header only a bare name ("Passport") is the title of a new table, and not when its value is beside it
        lone = len(filled) == 1
        secret |= {n for n in labels if first or n in titles or (_BARE_TITLE.match(plain[n]) and (n or lone))}
        header = header or first
        while not cells[-1]:
            cells.pop()
        out.append((f"[{tab}, {'header' if first else f'row {number}'}] ", cells, hide))
    return out


def _holds(cells, wanted):
    if not wanted:
        return False
    line = " ".join(cells).casefold()
    return any(w in line for w in wanted)


def _checked(tables, limit, wanted):
    """-> (text, lines left out) of judged tables: every cell is looked at for a private value, the first rows of a table
    and the rows that hold a `wanted` word or id first, until the limit is reached. A row not looked at is not shown."""
    rows = [(at < 5, row) for table_rows in tables for at, row in enumerate(table_rows)]
    tables.clear()
    # a row holds a wanted word or not: found one row at a time, so no second copy of the whole text is kept
    first = [n for n, (top, (_, cells, _)) in enumerate(rows) if top or _holds(cells, wanted)]
    held = set(first)
    # with words to look for only the first rows and the rows that hold one of them are checked, and so can be shown; the
    # others are not rows that were left unread, they are rows that cannot answer. Without words every row is checked.
    order = first if wanted else first + [n for n in range(len(rows)) if n not in held]
    lines, count = {}, 0
    try:
        for n in order[: limit.rows]:
            start, cells, hide = rows[n][1]
            hide = (
                hide
                or any(private_line(c, limit.check_by) for c in cells)
                or private_line(" ".join(c for c in cells if c), limit.check_by)
            )
            count += hide
            lines[n] = start + (LEFT_OUT if hide else " | ".join(cells))
    except _TimeUp:
        pass
    limit.unread += len(order) - len(lines)
    limit.rows -= len(lines)
    return "\n".join(lines[n] for n in sorted(lines)), count


def table(rows, tab, limit=None, wanted=()):
    """-> (text, lines left out): one line per row that names its tab, `[Tab, header] Id | Status`, `[Tab, row 7] A-1 | Done`.
    A row with a private value goes, and so does one with anything in a column whose title names a secret."""
    limit = limit or Limit()
    return _checked([_judge(rows, tab, limit)], limit, wanted)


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


def _each(data, name):
    """The elements called `name` of an XML part, one at a time: each is dropped from the tree after it was used, so the
    part is never held whole beside what was taken out of it."""
    stack = []
    for event, node in ElementTree.iterparse(io.BytesIO(data), events=("start", "end")):
        if event == "start":
            stack.append(node)
            continue
        stack.pop()
        if _tag(node) == name:
            yield node
            node.clear()
            if stack:
                del stack[-1][-1]


def document(data, size=2_000_000):
    """The text of a Word file: a line per paragraph. A table goes through `table`, so a column that names a secret is judged
    as in a workbook, and a row stays one line. It ends at `size` characters, as a Google Doc does."""
    out, parts = [], _Parts(data)
    parts.left, left = WORD_MAX, [size]

    def add(lines):
        out.extend(lines)
        left[0] -= sum(map(len, lines)) + len(lines)

    def said(node):
        return "".join(n.text or "" if _tag(n) == "t" else " " for n in node.iter() if _tag(n) in ("t", "tab", "br"))

    def walk(node):
        for child in node:
            if left[0] <= 0:
                return
            if _tag(child) == "p":
                add([said(child)])
            elif _tag(child) == "tbl":
                rows = [
                    [" ".join(said(p) for p in cell.iter() if _tag(p) == "p") for cell in row if _tag(cell) == "tc"]
                    for row in child
                    if _tag(row) == "tr"
                ]
                add(table(list(enumerate(rows, 1)), "table")[0].split("\n"))
            else:
                walk(child)

    walk(ElementTree.fromstring(parts.read("word/document.xml")))  # noqa: S314  no DOCTYPE or ENTITY passes _Parts
    return "\n".join(x for x in out if x.strip())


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


def workbook(data, limit=None, wanted=()):
    """An .xlsx file -> (text, lines left out, tabs that were not read). Raises ValueError or zipfile.BadZipFile when it is
    not a workbook that can be read within the limits."""
    limit = limit or Limit()
    parts = _Parts(data.pop() if isinstance(data, list) else data)  # a list holds the only reference: the bytes can go
    del data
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
        shared = [_said(si) for si in _each(parts.read("xl/sharedStrings.xml"), "si")]
    styles = _styles(parts) if "xl/styles.xml" in names else []
    since_1904 = any(_tag(n) == "workbookPr" and n.get("date1904") in ("1", "true") for n in book)
    base = datetime(1904, 1, 1) if since_1904 else datetime(1899, 12, 30)
    tables, unread, cells_left = [], [], CELLS_MAX
    for sheet in (n for n in book.iter() if _tag(n) == "sheet"):
        tab, rows, page = sheet.get("name") or "", [], b""
        try:
            page = parts.read(links[_attribute(sheet, "id")])
            for node in _each(page, "row"):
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
                if time.monotonic() >= limit.parse_by:
                    limit.unread += max(0, len(re.findall(rb"<(?:\w+:)?row[\s>/]", page)) - len(rows))
                    break
        except (ValueError, KeyError, IndexError, ElementTree.ParseError):  # the other tabs are still read
            unread.append("[left out]" if private_line(tab) else tab)
            continue
        del page
        tables.append(_judge(rows, tab, limit))
    del parts  # the file's bytes are let go as soon as every tab is read
    if unread and not any(tables):
        raise ValueError("too_large")
    return (*_checked(tables, limit, wanted), unread)


# ---------------------------------------------------------------------------------------------- the part that answers

_ASKING = frozenset(
    "does did say said state stat tell show document doc file sheet spreadsheet driv exact phras row tab".split()
)
_ROW = re.compile(r"^\[(.+), (header|row \d+)\] ")


def wanted(question, ident=None):
    """What a row must hold to be read first: the question's words, or the id it names."""
    named = re.findall(r"(?=\S*\d)[\w-]{3,}", question)
    return tuple({w.casefold() for w in (*asked_words(question), *named, *([ident] if ident else ()))})


# They only phrase a question; no record has to hold them. Phrases, so "end" or "one" alone still count. Words of
# time ("currently", "yet") stay: without them an old record passes for the current one.
_PHRASING = re.compile(r"\b(?:according\s+to|which\s+one|end(?:s|ed)?\s+up|c[ao]me\s+of)\b", re.I)


def unphrased(question):
    """The question without the words that only phrase it."""
    return _PHRASING.sub(" ", question)


def asked_words(question):
    """The words and times a question is about, without the ones that only ask."""
    from lifeos.platform.memory_honcho import _words  # noqa: PLC0415  (it reads its own settings on import)

    question = unphrased(question)
    times = re.findall(r"\d{1,2}:\d{2}", question)
    return (_words(question) - _ASKING) | set(times)


# For a search made again with fewer words. Only words that change nothing about what is asked: matched exactly as written,
# never by stem ("time" is not the name Tim). "new", "old", "one", "left" or "week" change the meaning and are not here.
FILLER = frozenset(
    "many much should shall must need needs will would can could might there here any some very just happen happens "
    "also each every get gets got make made see says find found ticket tickets covers".split()
)
_CALENDAR = frozenset(  # "may" is not here: lower case it is often a verb
    "january february march april june july august september october november december monday tuesday wednesday "
    "thursday friday saturday sunday".split()
)
_STAMP = re.compile(r"\[(?:comment [\d-]+|[^\]\n]*, (?:header|row \d+))\]")  # our own marks, not the record's words


def _tokens(text):
    text = re.sub(r"(\d) ?([ap])(?:m\b|\.m\.)", r"\1\2m", text, flags=re.I)  # "3 a.m." and "3AM" are "3am"
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)  # "1,200" is the number 1200
    return re.findall(r"\d{1,2}:\d{2}(?:[ap]m)?|\d+(?:[.,]\d+)+|[A-Za-z0-9]+", text, flags=re.I)


def cased(question):
    """The question's words, casefolded but for a capitalised one after the first: a name, which is never filler."""
    return [t if n and t[0].isupper() else t.casefold() for n, t in enumerate(_tokens(question))]


def telling(words):
    return [w for w in words if w not in FILLER]


_RETRY_NUMBERS = {
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
}


_NUMBER_WORD = re.compile(r"\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", re.I)
_KEEP = frozenset({"new", "old", "not", "no", "jim"})


def spelled(text):
    """The number words "two" to "twelve" as digits, so "three weeks" and "3 weeks" are the same."""
    return _NUMBER_WORD.sub(lambda match: _RETRY_NUMBERS[match.group(0).casefold()], text)


def _firm(token):
    """A word of an attribution phrase that is never dropped: a number, a month or weekday, a name, new, old, not, no."""
    low = token.casefold()
    return (
        any(c.isdigit() for c in token)
        or low in _CALENDAR
        or low in _KEEP
        or (token[0].isupper() and (len(token) > 1 or token not in "IA"))
    )


def retry_question(question):
    """Question text used for the second search: an opening attribution ("Going by my ..., ") and "which one", "ever",
    "already" and "currently" are left out, and number words are digits. What the attribution names stays: a number, a
    month, a name, new, old, not and no are never framing. When the rest only asks, the opening is the subject and stays."""
    opening = re.match(r"\s*(?:going\s+by\s+my|according\s+to|in\s+my)\b([^,?!]*),\s*", question, flags=re.I)
    if opening:
        rest = question[opening.end() :]
        about = bool(asked_words(" ".join(telling(cased(unphrased(rest))))))
        kept = [t for t in _tokens(opening.group(1)) if not about or _firm(t)]
        question = f" {' '.join(kept)} {rest}"
    return spelled(re.sub(r"\bwhich\s+one\b|\b(?:ever|already|currently)\b", " ", question, flags=re.I))


def fit_words(question, asked):
    """`asked` without words that only frame a second search, with number words normalized."""
    question = retry_question(question)
    asked = {_RETRY_NUMBERS.get(word.casefold(), word) for word in asked}
    asked &= asked_words(question)
    for n, token in enumerate(_tokens(question)):
        low = token.casefold()
        if any(char.isdigit() for char in token):
            asked.add(low)  # a number is looked for as it is written: a short one is no "word" of the search
        elif (
            low in _CALENDAR
            or low in {"new", "old"}
            or (n and token[0].isupper() and len(token) > 1 and low not in {"jira", "drive", "google"})
        ):
            asked |= asked_words(token)
    kept, dull = set(), set()
    for word in cased(question):
        if word in {"ever", "already", "currently", "which", "one"}:
            continue
        (dull if word in FILLER else kept).update(asked_words(word))
    left = set(asked) - (dull - kept)
    return left if len(left) >= 2 else set(asked)


def holds_named(text, question, retried=True):
    """True when a text holds, as whole words, every name, month, weekday, number, time and id the question has, and its
    "not" or "no": what is found by fewer words may be a neighbour that says the opposite, or speaks of someone else."""
    if retried:
        question, text = retry_question(question), spelled(text)
    need = set()
    for n, token in enumerate(_tokens(question)):
        low = token.casefold()
        if retried and low in {"ever", "already", "currently", "which", "one"}:
            continue
        if any(c.isdigit() for c in token) or low in _CALENDAR or low in ("not", "no", "jim"):
            need.add(low)
        elif len(token) == 1 and token.isupper() and token not in "IA":  # "crate B" is not crate C
            need.add(token)
        elif token[0].isupper() and len(token) > 1 and low not in ("jira", "drive", "google"):
            if n:  # "May" or "Will" as a name must be capitalised in the text too
                need.add(token if low in FILLER or low == "may" else low)
            elif low not in FILLER and asked_words(low):  # the first word, unless it only asks
                need.add(low)
    have = {form for t in _tokens(_STAMP.sub(" ", text)) for form in (t, t.casefold())}
    return need <= have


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
    starts = [0, *sorted(max(0, m.start() - 100) for w in asked for m in re.finditer(re.escape(w), low))][:500]
    best = max(starts, key=lambda s: sum(w in low[s : s + most - 50] for w in asked))
    return line[best : best + most]


def passage(text, question, ident=None, most=600, due=None):
    """The part of a file that answers a question, at most `most` characters: of a table the header row and the best rows, of
    a document the best lines. With `ident`, the row or line that holds that id comes first. "" when nothing matches."""
    lines = [line for line in text.split("\n") if line.strip() and LEFT_OUT not in line]
    asked = asked_words(question.replace(ident, " ") if ident else question)
    late = lambda: due is not None and time.monotonic() >= due
    held = []
    for line in lines:
        if late():
            break
        held.append(_held(line, asked))
    lines = lines[: len(held)]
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
        if late():
            break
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
