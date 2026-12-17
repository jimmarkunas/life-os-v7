"""A Figma file's current revision, read-only: the one fact a canon citation of a Figma file is checked against.

`GET /v1/files/<key>?depth=1` answers the file's `version` (its revision) and `lastModified` without the node tree. The token is
the gateway's existing `FIGMA_READ_TOKEN` credential (a read-only file token); nothing here writes to Figma, and nothing here
creates or asks for a credential. Without it every call is `not_configured`.
"""

import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

API = "https://api.figma.com/v1/files/"
HOSTS = ("figma.com", "www.figma.com")
KINDS = ("design", "file", "board", "make", "slides", "proto", "spec")
KEY = re.compile(r"^[A-Za-z0-9]{10,40}$")


class FigmaError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def file_key(value):
    """A Figma file key, or a figma.com link to one (design, file, board, make, slides, proto; a branch link names the branch's
    own key) -> the bare key. Anything else is FigmaError('bad_file_key')."""
    text = str(value or "").strip()
    if KEY.fullmatch(text):
        return text
    parsed = urlparse(text)
    parts = [p for p in parsed.path.split("/") if p]
    if parsed.hostname in HOSTS and len(parts) >= 2 and parts[0] in KINDS:
        rest = parts[1:]
        key = rest[rest.index("branch") + 1] if "branch" in rest and rest.index("branch") + 1 < len(rest) else rest[0]
        if KEY.fullmatch(key):
            return key
    raise FigmaError("bad_file_key")


def fetch(value, environ, opener=urllib.request.urlopen):
    """-> {"file_key", "revision", "last_modified", "name"} read live from Figma. FigmaError reasons: bad_file_key, not_configured,
    not_found (no such file or no access to it), denied (the token is refused), unavailable, incomplete."""
    key = file_key(value)
    token = ((environ or {}).get("FIGMA_READ_TOKEN") or "").strip()
    if not token:
        raise FigmaError("not_configured")
    request = urllib.request.Request(
        API + key + "?depth=1", headers={"X-Figma-Token": token, "User-Agent": "life-os-figma-revision"}
    )
    try:
        with opener(request, timeout=10) as reply:
            got = json.loads(reply.read(2_000_000))
    except urllib.error.HTTPError as error:
        raise FigmaError({403: "denied", 401: "denied", 404: "not_found"}.get(error.code, "unavailable")) from None
    except (OSError, urllib.error.URLError, ValueError):
        raise FigmaError("unavailable") from None
    revision, modified = (got or {}).get("version"), (got or {}).get("lastModified")
    if not isinstance(revision, str) or not revision or not isinstance(modified, str) or not modified:
        raise FigmaError("incomplete")
    return {
        "file_key": key,
        "revision": revision,
        "last_modified": modified,
        "name": str((got or {}).get("name") or "")[:200],
    }
