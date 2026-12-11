"""Compatibility alias: the Agent Inbox writer lives in lifeos.platform.inbox.agent_inbox (shared with the governed MCP)."""

import sys

from lifeos.platform.inbox import agent_inbox

sys.modules[__name__] = agent_inbox
