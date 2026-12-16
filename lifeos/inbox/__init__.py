"""Agent Inbox and Followup lane: records, the ledger, sources and the Notion binding."""

from importlib import import_module
import sys

__all__ = ["adapters", "inbox", "model", "policy"]

_FOLLOWUP_ALIASES = {
    "followup_classify": "followup",
    "followup_wiring": "followup_stage",
}


def __getattr__(name):
    target = _FOLLOWUP_ALIASES.get(name)
    if target is None:
        raise AttributeError(name)
    module = import_module(f".{target}", __name__)
    sys.modules[f"{__name__}.{name}"] = module
    globals()[name] = module
    return module
