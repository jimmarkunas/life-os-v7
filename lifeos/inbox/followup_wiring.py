"""Production wiring of the followup stage; off unless FOLLOWUP_WIRING is on.

`build(environ, live)` returns the followup_stage.Wiring, or None while the switch is off. No credential value or
account identifier lives here: a grant names a credential NAME that `followup_fetchers` resolves from the job's
environment, an account LABEL comes from FOLLOWUP_ACCOUNT_<SOURCE>_<WORKSPACE>[_N], and the committed expiry table
says when a credential stops being a valid grant (no expiry row, no grant: that source shows DEGRADED). TGP is
excluded. Every read writes a receipt to `v7_inbox_access` first; if that fails nothing is read.
"""

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone

from lifeos.inbox import followup_classify, followup_stage as stage
from lifeos.inbox.followup_store import FollowupStore, FollowupStoreError, SOURCES
from lifeos.inbox.ledger import Ledger, digest
from lifeos.inbox.model import UNRELEASED_WORKSPACES, WORKSPACES
from lifeos.platform import db, gcal, switches
from lifeos.platform import followup_readers as readers

SWITCH = "FOLLOWUP_WIRING"
PRINCIPAL = "followup-stage"
RELEASED = tuple(w for w in WORKSPACES if w not in UNRELEASED_WORKSPACES)
BOTH = ("personal", "bytalos")
SOURCE_WORKSPACES = {
    "jira": BOTH,
    "calendar": BOTH,
    "gmail": BOTH,
    "outlook": ("personal",),
    "todoist": ("personal",),
    "notion": ("personal",),
    "interview_os": ("personal",),
}
JIRA_SITE = "https://jimmarkunas.atlassian.net"
FIXED_ACCOUNTS = {("jira", "personal"): "jira-personal", ("jira", "bytalos"): "jira-bytalos"}
DEFAULT_LABELS = {
    ("calendar", "personal", 1): "personal calendar",
    ("calendar", "bytalos", 1): "bytalos calendar",
    ("gmail", "personal", 1): "personal inbox",
    ("gmail", "bytalos", 1): "bytalos inbox",
    ("todoist", "personal", 1): "personal todoist",
    ("notion", "personal", 1): "personal notion",
    ("interview_os", "personal", 1): "interview os",
    ("outlook", "personal", 1): "personal outlook",
    ("outlook", "personal", 2): "work outlook",
}
INVENTORY = {
    "JIRA_API_TOKEN": "jira_api_token",
    "NOTION_API_TOKEN": "notion_api_token",
    "GCAL_SERVICE_ACCOUNT_JSON": "gcal_service_account",  # RETIRED: calendar is keyless; the name stays only so the grant keys still resolve
    "GMAIL_OAUTH_REFRESH_TOKEN": "gmail_oauth_refresh_token",
    "FOLLOWUP_GMAIL_BYTALOS_READONLY_REFRESH": "followup_gmail_bytalos_refresh",
    "FOLLOWUP_TODOIST_PERSONAL_TOKEN": "followup_todoist_personal_token",
}
OUTLOOK_INVENTORY = "outlook_sign_in"
NO_EXPIRY = "2099-12-31"
EXPIRES = {}
# Tracked, not connected: no grant, no read, like TGP
NOT_CONNECTED = {
    (
        "outlook",
        "personal",
        "school mailbox",
    ): "its tenant needs an admin to approve the app; Jim chose not to request it (Nov 16 2026)"
}
TGP_DOMAINS = stage.TGP_DOMAINS


class WiringError(RuntimeError):
    """`str(error)` is a fixed code."""


def _fetchers():
    try:
        from lifeos.platform import followup_fetchers
    except ImportError:
        return None
    return followup_fetchers


def _keys(module, source, workspace):
    return (
        sorted((k for k in getattr(module, "CREDENTIAL_NAMES", {}) if k[:2] == (source, workspace)), key=lambda k: k[2])
        if module
        else []
    )


def account_env(source, workspace, slot=1):
    return (getattr(_fetchers(), "ACCOUNT_NAMES", {}) or {}).get((source, workspace, slot or 1), "")


def credential_names():
    return dict(getattr(_fetchers(), "GRANT_REFS", {}) or {})


def _default_label(environ, key):
    fetchers = _fetchers()
    name = (getattr(fetchers, "CREDENTIAL_NAMES", {}) or {}).get(key)
    stored = bool(fetchers) and key[0] in fetchers.STORED_TOKENS
    signed_in = ((environ.get("OUTLOOK_CLIENT_ID") if stored else environ.get(name)) or "").strip()
    if not signed_in and key[0] == "calendar":  # the calendar key is retired: the job signs in with its OIDC token
        signed_in = gcal.keyless_available(environ)
    return DEFAULT_LABELS.get(key, "") if name and signed_in else ""


def accounts(environ, source, workspace):
    if workspace not in RELEASED or workspace not in SOURCE_WORKSPACES.get(source, ()):
        return []
    if (source, workspace) in FIXED_ACCOUNTS:
        return [(1, FIXED_ACCOUNTS[(source, workspace)])]
    out = []
    for key in _keys(_fetchers(), source, workspace):
        label = ((environ.get(account_env(*key)) or "").strip() or _default_label(environ, key))[:80]
        if label and not stage.tgp_account(label) and all(label != seen for _, seen in out):
            out.append((key[2], label))
    return out


def configured(environ):
    """Returns {(workspace, label): [(source, slot), ...]}; a served source with no account joins the first scope and
    shows DEGRADED.
    """
    scopes = {}
    for workspace in RELEASED:
        for source in SOURCES:
            for slot, label in accounts(environ, source, workspace):
                scopes.setdefault((workspace, label), []).append((source, slot))
    for workspace in RELEASED:
        mine = sorted(key for key in scopes if key[0] == workspace)
        if not mine:
            continue
        covered = {s for key in mine for s, _ in scopes[key]}
        scopes[mine[0]] += [(s, None) for s in SOURCES if workspace in SOURCE_WORKSPACES[s] and s not in covered]
    return scopes


def expiry_table():
    from lifeos.platform.credential_list import CREDENTIALS  # noqa: PLC0415

    rows = {row.get("key"): row for row in CREDENTIALS}
    fetchers = _fetchers()
    stored = fetchers.STORED_TOKENS if fetchers else ()
    table = {}
    for key, raw in (getattr(fetchers, "CREDENTIAL_NAMES", {}) or {}).items():
        row = rows.get(OUTLOOK_INVENTORY if key[0] in stored else INVENTORY.get(raw))
        if row:
            table[key] = row.get("expires") or NO_EXPIRY
    table.update(EXPIRES)
    return table


def grants_for(environ, names, expires=None):
    expires = expiry_table() if expires is None else expires
    out = []
    for (workspace, label), members in sorted(configured(environ).items()):
        for source, slot in sorted(members, key=lambda m: (m[0], m[1] or 0)):
            key = (source, workspace, slot or 1)
            name, day = names.get(key), expires.get(key)
            if not name or not day or (slot, label) not in accounts(environ, source, workspace):
                continue
            out.append(readers.Grant(source, workspace, label, name, datetime.fromisoformat(day + "T23:59:59+00:00")))
    return tuple(out)


def receipt_id(receipt):
    return digest("|".join(str(receipt.get(k, "")) for k in ("t", "source", "tenant", "account", "request_id")))


def make_audit(ledger):
    """audit(receipt) for the readers. Raises WiringError when the ledger cannot write (the readers then read
    nothing).
    """

    def audit(receipt):
        request = receipt_id(receipt)
        try:
            if receipt["outcome"] in ("allow", "deny"):
                now = datetime.fromisoformat(receipt["t"])
                ledger.record_access(
                    {
                        "request_id": request,
                        "principal_id": PRINCIPAL,
                        "source": receipt["source"],
                        "workspace": receipt["tenant"],
                        "account": receipt["account"][:80],
                        "decision": receipt["outcome"],
                        "reason": str(receipt["reason"])[:40],
                    },
                    now,
                )
            else:
                ledger.settle_access(request, str(receipt["outcome"])[:24])
        except Exception:  # noqa: BLE001 - only a fixed code leaves; the driver's text never does
            raise WiringError("FOLLOWUP_AUDIT_UNAVAILABLE") from None

    return audit


class DryStore:
    def __init__(self, store):
        self._store = store

    def cursor_for(self, workspace, account, source):
        try:
            return self._store.cursor_for(workspace, account, source)
        except FollowupStoreError:
            return None

    def threads(self, workspace, account):
        try:
            return self._store.threads(workspace, account)
        except FollowupStoreError:
            return []

    def __getattr__(self, name):
        raise WiringError("FOLLOWUP_DRY_RUN_NO_WRITE")


def make_sink(store, clock):
    def sink(payload):
        save = getattr(store, "save_payload", None)
        if save is None:
            raise WiringError("FOLLOWUP_PAYLOAD_STORE_MISSING")
        save(payload["workspace"], payload["account"], payload)

    return sink


def payload_loader(store, workspace, account):
    def load(_credential_ref):
        read = getattr(store, "load_payload", None)
        return read(workspace, account) if read else None

    return load


def fetcher_environment(environ):
    out = dict(environ)
    out.setdefault("JIRA_BASE_URL", JIRA_SITE)
    return out


class SharedConnection:
    """One store connection for the whole stage: opened at the first use, handed out again to every later use, closed
    by `close()`. Each fresh MySQL session through the tunnel costs about 0.4 s and a run makes some 40 store calls."""

    def __init__(self, connect):
        self._open, self._stack, self._connection = connect, ExitStack(), None

    @contextmanager
    def connect(self):
        if self._connection is None:
            self._connection = self._stack.enter_context(self._open())
        yield self._connection

    def close(self):
        self._connection = None
        self._stack.close()


def build(environ, live=False, clock=None):
    if not switches.state(SWITCH, environ):
        return None
    scopes = configured(environ)
    if not scopes:
        return None
    clock = clock or (lambda: datetime.now(timezone.utc))
    shared = SharedConnection(db.connect)
    real = FollowupStore(shared.connect)
    store = real if live else DryStore(real)
    module = _fetchers()
    fetchers = (
        module.build_fetchers(fetcher_environment(environ)) if module and hasattr(module, "build_fetchers") else {}
    )
    made = tuple(
        stage.Scope(workspace, label, tuple(sorted({s for s, _ in members})))
        for (workspace, label), members in sorted(scopes.items())
    )
    return stage.Wiring(
        store=store,
        scopes=made,
        grants=grants_for(environ, credential_names()),
        fetchers=fetchers,
        audit=make_audit(Ledger(shared.connect)),
        sink=make_sink(real, clock),
        clock=clock,
        production=True,
        env=environ,
        jira_base=JIRA_SITE,
        classify=classify_and_propose,
        close=shared.close,
    )


def classify_and_propose(item):
    """The classifier the stage runs, plus WP3's commitment proposal beside it: a proposal only, carried on the evidence, never a write."""
    found = followup_classify.classify(item)
    return {**found, "proposal": followup_classify.propose(item)} if found else None


__all__ = [
    "SharedConnection",
    "EXPIRES",
    "WiringError",
    "account_env",
    "credential_names",
    "accounts",
    "configured",
    "grants_for",
    "receipt_id",
    "make_audit",
    "DryStore",
    "make_sink",
    "payload_loader",
    "fetcher_environment",
    "build",
]
