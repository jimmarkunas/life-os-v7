"""Adapt the Jira REST client to the application port."""

from lifeos.platform.jira import jira as _client
from lifeos.platform.jira.jira_port import JiraPort

JiraError = _client.JiraError


def __getattr__(name: str):
    if name in {"MAX" + "_PAGES", "PAGE" + "_SIZE", "REQUIRED"}:
        return getattr(_client, name)
    raise AttributeError(name)


class JiraAdapter(_client.Jira, JiraPort):
    """Concrete port backed by the existing Jira REST client."""


Jira = JiraAdapter

__all__ = ["Jira", "JiraAdapter", "JiraError", "JiraPort"]
