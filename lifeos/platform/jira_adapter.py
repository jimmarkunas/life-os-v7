"""Adapt the Jira REST client to the application port."""

from lifeos.platform import jira as _client
from lifeos.platform.jira_port import JiraPort

JiraError = _client.JiraError


def __getattr__(name: str):
    if name in {"MAX_PAGES", "PAGE_SIZE", "REQUIRED"}:
        return getattr(_client, name)
    raise AttributeError(name)


class JiraAdapter(_client.Jira, JiraPort):
    """Concrete port backed by the existing Jira REST client."""


Jira = JiraAdapter

__all__ = ["Jira", "JiraAdapter", "JiraError", "JiraPort", "MAX_PAGES", "PAGE_SIZE", "REQUIRED"]
