"""The startup order and the Sources line, written once: the gateway returns them with its startup call, and the Sources-line check and
the G-01a count read the same text. AGENTS.md names the rule; this is its machine form."""

START_ORDER = ("buzz_capabilities", "memory_recall", "agent_bootstrap_and_memory_md", "jim_context")
SOURCES_PREFIX = "Sources: LIFE OS — Agent Bootstrap revision="


def sources_line(bootstrap_revision, memory_revision):
    """-> the one exact last line of an answer that used LIFE OS context."""
    return SOURCES_PREFIX + bootstrap_revision + "; MEMORY.md revision=" + memory_revision


def rule(sources):
    """-> the rule for one session from the startup pages the gateway just read ({name: {"revision": ...}})."""
    return {
        "start_order": list(START_ORDER),
        "sources_line": sources_line(sources["agent_bootstrap"]["revision"], sources["memory_md"]["revision"]),
        "sources_rule": "End every answer that used LIFE OS context with exactly this line, on its own line.",
    }
