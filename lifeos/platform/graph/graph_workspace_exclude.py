"""What gate G2 keeps out of the workspace graph, checked on every row of every source before the row is made.

Gate G2 (Jim, Dec 25 2026) lets the Personal and Bytalos sources on its list in, and keeps out health, money amounts,
TGP and confidential client records, and anything doubtful. `left_out(row)` reads every text value of a reader's row,
whatever the field and however deep, and names the first rule it meets; the caller leaves the row out and counts it under
that code. The words are broad on purpose: a row that only might be one of these is left out too.

Pure: no reads, no clients. Shared by every reader of the workspace graph, so each one keeps the same things out.
"""

import re

_WORD = r"(?<![A-Za-z0-9])(?:{})(?![A-Za-z0-9])"

# Care, conditions, tests and treatment. A bare "health" is not here: an employer's industry may be healthcare.
HEALTH = re.compile(
    _WORD.format(
        r"doctor|dr\.?|physician|nurse|dentist|dental|orthodont\w*|therap\w*|physio\w*|chiropract\w*|clinic|hospital|"
        r"medical|medic\w*|surgery|surgeon|surgical|pharmac\w*|prescri\w*|rx|vaccin\w*|psychiatr\w*|psycholog\w*|"
        r"counsel+ing|dermatolog\w*|optician|optometr\w*|ophthalm\w*|eye exam|check-?up|physical exam|blood (?:test|work|"
        r"pressure|draw)|lab (?:work|results?)|a1c|hba1c|glucose|insulin|diabet\w*|cholesterol|statin\w*|colonoscop\w*|"
        r"endoscop\w*|mammogra\w*|biops\w*|mri|ct scan|pet scan|x-?ray|ultrasound|radiolog\w*|oncolog\w*|cancer|tumou?r|"
        r"chemo\w*|cardiolog\w*|neurolog\w*|urolog\w*|gastro\w*|gyn\w*|obgyn|pediatric\w*|allerg\w*|asthma|migraine|"
        r"diagnos\w*|symptom\w*|illness|disease|injur\w*|sick|covid\w*|flu shot|mental health|health (?:check|screening|"
        r"exam|issue|scare)|anxiety|depress\w*|adhd|sleep apnea|cpap|weight loss|bmi|rehab\w*|hospice|icu|er visit|"
        r"urgent care|telehealth|patient|appointment with dr"
    ),
    re.IGNORECASE,
)

# An amount, or a word that names pay, a bill or a price. The amount needs a currency mark or word. Banking and
# investment are left alone: they are industries and employers too.
MONEY = re.compile(
    r"[$€£¥₹]\s?\d|\d\s?[$€£¥₹]|\b\d[\d,.]*\s?(?:k|m|mm|bn)?\s?(?:usd|eur|gbp|dollars?|euros?|pounds?|bucks)\b|"
    + _WORD.format(
        r"salary|salaries|wage|wages|payroll|paycheck|compensation|comp package|bonus|bonuses|stock options?|rsus?|"
        r"invoice\w*|billing|billed|bill pay|payment\w*|paid|unpaid|refund\w*|reimburs\w*|price\w*|pricing|quote|"
        r"budget\w*|revenue|profit\w*|loan|mortgage|rent|tax|taxes|irs|401k|roth|credit card|debit card|"
        r"wire transfer|venmo|zelle|paypal|fee|fees|retainer|rate card|day rate|hourly rate|net worth|savings|"
        r"equity stake|valuation"
    ),
    re.IGNORECASE,
)

TGP = re.compile(_WORD.format(r"tgp"), re.IGNORECASE)

# Records a client asked to keep closed.
CLIENT = re.compile(
    _WORD.format(
        r"confidential\w*|nda|ndas|non-disclosure|under nda|privileged|proprietary|internal only|do not share|"
        r"do not forward|not for distribution|restricted|secret|trade secret|client records?|client data"
    ),
    re.IGNORECASE,
)

# In this order: the first rule met is the reason counted.
RULES = (
    ("TGP_LEFT_OUT", TGP),
    ("HEALTH_LEFT_OUT", HEALTH),
    ("MONEY_LEFT_OUT", MONEY),
    ("CLIENT_RECORD_LEFT_OUT", CLIENT),
)
CODES = tuple(code for code, _ in RULES)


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


def left_out(row):
    """-> the code of the first G2 rule a row meets, else None. Pass the reader's own row, before anything is copied."""
    found = list(texts(row))
    for code, rule in RULES:
        if any(rule.search(text) for text in found):
            return code
    return None


# A person's or company's name that is really contact data: an email address, a phone number or a street address.
_STREET = re.compile(
    r"\b\d{1,6}\s+(?:[A-Za-z0-9.'-]+\s+){0,4}?(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|court|ct|"
    r"way|place|pl|circle|cir|terrace|ter|highway|hwy|parkway|pkwy|square|sq)\b|\bp\.?\s?o\.?\s?box\b",
    re.IGNORECASE,
)
_PHONE = re.compile(r"^\s*\+?[\d\s().\-/]{7,}\s*$")


def contact_data(text):
    """True when a name is an email address, a phone number or a street address."""
    if not isinstance(text, str):
        return False
    return bool(
        re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", text)
        or (_PHONE.match(text) and sum(c.isdigit() for c in text) >= 7)
        or _STREET.search(text)
    )
