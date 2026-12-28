"""What gate G2 keeps out of the workspace graph, checked on every row of every source before the row is made.

Gate G2 (Jim, Dec 25 2026; changed Dec 26 2026) lets the Personal and Bytalos sources on its list in. Titles are kept, also
when they speak of health or money: the graph may hold them, GitHub and every place people other than us can reach may not.
It keeps out TGP, email text and subject lines, secrets and confidential client records, and anything doubtful. `left_out(row)` reads every text value of a reader's row,
whatever the field and however deep, and names the first rule it meets; the caller leaves the row out and counts it under
that code. The words are broad on purpose: a row that only might be one of these is left out too.

Pure: no reads, no clients. Shared by every reader of the workspace graph, so each one keeps the same things out.
"""

import re

_WORD = r"(?<![A-Za-z0-9])(?:{})(?![A-Za-z0-9])"

TGP = re.compile(
    r"(?<!cha)tgp|tpg|(?<![a-z0-9])t\.\s?(?:g\.\s?p|p\.\s?g)(?![a-z0-9])", re.IGNORECASE
)  # also written TPG, T.G.P.; not the "tgp" inside ChatGPT (ChatGPT, ChatGPT1), which is a product, not a client

# Records a client asked to keep closed.
CLIENT = re.compile(
    _WORD.format(
        r"confidential\w*|nda|ndas|non-disclosure|under nda|privileged|proprietary|internal only|do not share|"
        r"do not forward|not for distribution|restricted|secret|trade secret|client records?|client data"
    ),
    re.IGNORECASE,
)

# Email text and subject lines (Jim, Dec 26 2026): a row may name no such field, and no text may open like a subject line.
_MAIL_FIELDS = frozenset(
    (
        "subject",
        "subj",
        "body",
        "snippet",
        "preview",
        "email_text",
        "mail_text",
        "message_text",
        "html",
        "headers",
        "raw",
    )
)
_SUBJECT = re.compile(
    r"^\s*(?:\[[^\]:]{1,40}\]\s*)*[\[(<]?\s*(?:subject|reply|forward(?:ed)?|(?:re|fwd?|aw|wg|sv|vs|rv|tr|antw|ref)(?:\s*[\[(]\d+[\])])?)\s*:",
    re.IGNORECASE,
)  # also with a list tag in front, a reply number, or another language's prefix

# Secrets: a word that names one, a key block, a token-like string, a card number, an account or routing number, an
# IBAN or a national id number. The words are broad on purpose; a row that only might hold one is left out.
# The part of the rule that needs a value, not only a word that names a secret (the Drive reader uses it alone).
SECRET_VALUE = (
    # "Pass: 12 of 14" is a test result, not a password
    r"\b(?!pass\s*[:=]\s*\d{1,3}\s*(?:(?:/|of|out of)\s*\d{1,3}(?![^\s,.;|)])|[,;|]?\s*fail(?:ed|s|ures?)?\b))"
    r"(?!(?<=tests )pass\s*:\s*\d{1,3}(?![^\s,.;|)]))"
    r"(?:pwd|pw|pass|pin|passcode)\s*(?:is|[:=#])\s*\S|\bpin\D{0,24}\d{4,8}\b"  # a short label with its value
    r"|\b(?!secretar(?:y|ies|iat)\b)\w*(?:key|token|secret|pwd|password)\w*\s*[:=]\s*\S"
    r"|\b(?:(?:sk|pk|rk)[-_][A-Za-z0-9]|gh[opsu]_|github_pat_|xox[abprs]-|glpat-)[A-Za-z0-9_-]{8,}|(?-i:\b(?:AKIA|ASIA|AIza)[A-Za-z0-9_-]{12,})"
    r"|\b(?:acct|a/c|account|acc|routing|aba|rtn|sort code)\b\D{0,14}\d(?:[ -]?\d){5,}"  # an account number after its label
    r"|(?-i:\b[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,4})?\b)"  # an international account number in groups
    r"|-----BEGIN [A-Z ]*PRIVATE KEY|(?-i:\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b)|\b\d{3}-\d{2}-\d{4}\b"
)
_NAMING = (  # words that name a secret
    r"passwords?|passwd|passcodes?|pass ?phrase|api[ _-]?keys?|secret[ _-]?keys?|access[ _-]?tokens?|auth(?:orization)? "
    r"tokens?|bearer|private[ _-]?keys?|ssh[ _-]?keys?|seed phrase|recovery (?:code|key)s?|2fa codes?|one-time (?:code|"
    r"password)|pin code|credentials?|account (?:number|no\.?|#)|routing (?:number|no\.?)|iban|swift|ssn|social security"
)
# A token-like string: 40 or more characters with a digit and a character that is not hexadecimal. A hash or an id is hex.
_TOKEN = (
    r"(?<![A-Za-z0-9])(?=[A-Za-z0-9_\-+/=]*\d)(?=[A-Za-z0-9_\-+/=]*[g-zG-Z_+/=-])[A-Za-z0-9_\-+/=]{40,}(?![A-Za-z0-9])"
)
SECRET = re.compile("|".join((_WORD.format(_NAMING), SECRET_VALUE, _TOKEN)), re.IGNORECASE)
_CARD = re.compile(r"(?<![\d.-])(?:(?:\d{4}[ .-]){3}\d{1,7}|\d{4}[ .-]\d{6}[ .-]\d{4,5}|\d{13,19})(?![\d-])")


def _card(text):
    """True when a run of 13 to 19 digits (spaces or dashes allowed) passes the card checksum. A run of one or two repeated
    digits is a filler, not a card."""
    for found in _CARD.finditer(text):
        digits = [int(c) for c in found.group(0) if c.isdigit()]
        if (
            13 <= len(digits) <= 19
            and len(set(digits)) > 2
            and sum(d if i % 2 == 0 else (d * 2 - 9 if d * 2 > 9 else d * 2) for i, d in enumerate(reversed(digits)))
            % 10
            == 0
        ):
            return True
    return False


def _email_text(row, mail=_SUBJECT.match):
    def walk(value):
        if isinstance(value, dict):
            return any(str(k).lower() in _MAIL_FIELDS or walk(v) for k, v in value.items())
        if isinstance(value, (list, tuple, set, frozenset)):
            return any(walk(v) for v in value)
        return isinstance(value, str) and bool(mail(value))

    return walk(row)


# In this order: the first rule met is the reason counted.
RULES = (
    ("TGP_LEFT_OUT", TGP),
    ("EMAIL_TEXT_LEFT_OUT", _email_text),
    ("SECRET_LEFT_OUT", lambda text: bool(SECRET.search(text)) or _card(text)),
    ("CLIENT_RECORD_LEFT_OUT", CLIENT),
)
CODES = tuple(code for code, _ in RULES)


_BYTALOS = re.compile(_WORD.format("bytalos"), re.IGNORECASE)


def names_bytalos(row):
    """True when any text in a row names Bytalos. Such a row is never Personal: the caller of a Personal source leaves it out."""
    return any(_BYTALOS.search(text) for text in texts(row))


def texts(value):
    """Every text in a row: its string values and its keys' values, through lists and nested dicts."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from texts(item)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            yield from texts(item)


def left_out(row, mail=_SUBJECT.match):
    """-> the code of the first G2 rule a row meets, else None. Pass the reader's own row, before anything is copied."""
    found = list(texts(row))
    for code, rule in RULES:
        if rule is _email_text:
            if _email_text(row, mail):
                return code
        elif callable(rule) and not hasattr(rule, "search"):
            if any(rule(text) for text in found):
                return code
        elif any(rule.search(text) for text in found):
            return code
    return None


# Jim's own career rows and Jira tickets use some of these words about the work itself, so the screen of a whole own row
# differs from `left_out`; every other source keeps the rules above. A career row is split into several stored values, so
# it keeps the whole secret rule and loosens only "proprietary" and "confidential". A ticket stores its title and no
# description: there a word that names a secret counts only with a value after it, and the full title meets `left_out`.
_CAREER_CLIENT = (
    r"nda|ndas|non-disclosure|under nda|privileged|internal only|do not share|do not forward|not for distribution|"
    r"restricted|trade secret|client records?|client data|strictly confidential|"
    r"confidential (?:clients?|customers?|engagements?|projects?)|(?:client|customer) confidential"
)
_MARKED = r"|[\[(]\s*confidential\s*[\])]|^\s*confidential\s*(?::|-|$)"  # a document marked as such
_OWN_CAREER_CLIENT = re.compile(_WORD.format(_CAREER_CLIENT + "|secret") + _MARKED, re.IGNORECASE)
_OWN_TICKET_CLIENT = re.compile(_WORD.format(_CAREER_CLIENT) + _MARKED, re.IGNORECASE)
_TICKET_SECRET = re.compile(
    "|".join((r"(?<![A-Za-z0-9])(?:" + _NAMING + r")\s*(?:(?:is|was)(?![A-Za-z])|[:=#])\s*\S", SECRET_VALUE, _TOKEN)),
    re.IGNORECASE,
)
_PERMISSION = re.compile(r"(?<![A-Za-z0-9])id-token\s*:\s*(?:write|read|none)(?![\w-])", re.IGNORECASE)  # a workflow's
_RE_NAME = re.compile(r"^\s*re:(?=[A-Z])")  # "re:Name" with no space: mail programs write "Re: "


def _own_mail(value):
    """A subject line in an own row: as `_SUBJECT`, but a name after "re:" is one unless a mail prefix follows."""
    name = _RE_NAME.match(value)
    return _SUBJECT.match(value[name.end() :] if name else value)


def record_left_out(row):
    """`left_out` for one record a reader made; a career record keeps the name rule of the row it came from."""
    return left_out(row, _own_mail) if row.get("source") == "notion:career-evidence" else left_out(row)


def _own_left_out(row, secret, client):
    found = list(texts(row))
    if any(TGP.search(text) for text in found):
        return "TGP_LEFT_OUT"
    if _email_text(row, _own_mail):
        return "EMAIL_TEXT_LEFT_OUT"
    if any(secret.search(_PERMISSION.sub(" ", text)) or _card(text) for text in found):
        return "SECRET_LEFT_OUT"
    if any(client.search(text) for text in found):
        return "CLIENT_RECORD_LEFT_OUT"
    return None


def career_left_out(row):
    """`left_out` for a whole row of Jim's career evidence."""
    return _own_left_out(row, SECRET, _OWN_CAREER_CLIENT)


def ticket_left_out(issue):
    """`left_out` for a whole Jira issue of Jim's, then the unchanged `left_out` for its full, uncut title."""
    title = " ".join(str((issue.get("fields") or {}).get("summary") or "").split())
    return _own_left_out(issue, _TICKET_SECRET, _OWN_TICKET_CLIENT) or left_out({"title": title})


def jira_without_link_addresses(value):
    """Drop Jira's non-content self/icon URLs while preserving every other field for G2."""
    if isinstance(value, dict):
        return {
            name: jira_without_link_addresses(item)
            for name, item in value.items()
            if str(name).casefold() not in {"self", "iconurl"}
        }
    if isinstance(value, list):
        return [jira_without_link_addresses(item) for item in value]
    if isinstance(value, str):
        return address_words(value)
    return value


_ADDRESS = re.compile(r"(?i)(?:https?://|www\.)[^\s<>\"']+|(?<![\w@])(?:[a-z0-9-]+\.)+[a-z]{2,}/[^\s<>\"']+")


def address_words(text):
    """Replace each address with its words so G2 screens URL text without treating its joined form as a secret."""
    return _ADDRESS.sub(lambda match: " ".join(word for word in re.split(r"[^A-Za-z]+", match.group(0)) if word), text)


# A person's or company's name that is really contact data: an email address, a phone number or a street address.
_STREET = re.compile(
    r"\b\d{1,6}\s+(?:[A-Za-z0-9.'-]+\s+){0,4}?(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|court|ct|"
    r"way|place|pl|circle|cir|terrace|ter|highway|hwy|parkway|pkwy|square|sq)\b|\bp\.?\s?o\.?\s?box\b",
    re.IGNORECASE,
)
_PHONE = re.compile(r"\+?\(?\d[\d\s().\-/\u2010-\u2015]{5,}\d")  # anywhere in a name, not only the whole of it
_YEARS = re.compile(r"\b(?:19|20)\d\d\s*[-/\u2010-\u2015]\s*(?:19|20)\d\d\b")  # a span of years is not a number to call


# A support group kept as a company (a contact's "works at"): the membership is health, so the name makes no record. Only a
# company's name is screened, so a title that speaks of health is still kept (Jim, Dec 26 2026).
# A vendor's support desk ("Software Support Group") is an ordinary company.
_SUPPORT_GROUP = re.compile(_WORD.format(r"anon|anonymous|support group|(?:12|twelve)[ -]step"), re.IGNORECASE)
_VENDOR_SUPPORT = re.compile(
    r"\b(?:software|tech|technical|technology|customer|it|product|business|sales|network|systems|data|cloud)\s+support group\b",
    re.IGNORECASE,
)


def support_group(text):
    """True when a company's name is that of a support or recovery group."""
    return isinstance(text, str) and bool(_SUPPORT_GROUP.search(_VENDOR_SUPPORT.sub(" ", text)))


def contact_data(text):
    """True when a name is an email address or a street address, or holds a phone number."""
    if not isinstance(text, str):
        return False
    return bool(
        re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", text)
        or any(sum(c.isdigit() for c in found) >= 7 for found in _PHONE.findall(_YEARS.sub(" ", text)))
        or _STREET.search(text)
    )


_SECRET_VALUE = re.compile(SECRET_VALUE, re.IGNORECASE)
_MAIL_HEAD = re.compile(r"^\s*(?:from|sent|to|cc)\s*:.*@", re.IGNORECASE)


def shown_left_out(title, passage):
    """-> the code of the first G2 rule that a ticket's shown words (its title and the passage shown of it) meet, else None.
    For our own tickets (Jira), where the graph's broad words (credential, secret, restricted) only talk about work: out are
    only TGP or TPG, email text, and a line that holds a secret value, a card number or an account number."""
    if TGP.search(title) or TGP.search(passage):
        return "TGP_LEFT_OUT"
    lines = [title, *passage.split("\n")]
    if any(_SUBJECT.match(line) or _MAIL_HEAD.match(line) for line in lines):
        return "EMAIL_TEXT_LEFT_OUT"
    if any(_SECRET_VALUE.search(line) or _card(line) for line in lines):
        return "SECRET_LEFT_OUT"
    return None
