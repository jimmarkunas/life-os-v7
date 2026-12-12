"""WP5: the versioned skill manifest (skills.json): trigger, input, source, output, guard, owner and test per skill.

Pure validation, no service. A skill with a missing field, a repeated id, a non-integer version or a test file that does
not exist is a fixed-code error.
"""

import json
from pathlib import Path

FIELDS = ("id", "version", "trigger", "input", "source", "output", "guard", "owner", "test")
ROOT = Path(__file__).resolve().parents[2]


class ManifestError(ValueError):
    """A fixed code only: not_json, bad_version, missing_field, duplicate_id, bad_skill_version, test_missing."""


def load(path=None, root=ROOT, check_tests=True):
    path = Path(path or Path(__file__).with_name("skills.json"))
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ManifestError("not_json") from exc
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("skills"), list):
        raise ManifestError("bad_version")
    seen = set()
    for skill in doc["skills"]:
        if not isinstance(skill, dict) or any(not skill.get(f) for f in FIELDS):
            raise ManifestError("missing_field")
        if skill["id"] in seen:
            raise ManifestError("duplicate_id")
        seen.add(skill["id"])
        if not isinstance(skill["version"], int) or isinstance(skill["version"], bool) or skill["version"] < 1:
            raise ManifestError("bad_skill_version")
        if check_tests and not (Path(root) / skill["test"]).is_file():
            raise ManifestError("test_missing")
    return doc["skills"]
