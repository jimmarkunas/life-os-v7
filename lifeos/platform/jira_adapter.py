"""Adapt the Jira REST client to the application port."""

from lifeos.platform import jira as _client
from lifeos.platform.jira_port import JiraPort

MAX_PAGES = _client.MAX_PAGES
PAGE_SIZE = _client.PAGE_SIZE
REQUIRED = _client.REQUIRED
JiraError = _client.JiraError


class JiraAdapter(_client.Jira, JiraPort):
    """Concrete port backed by the existing Jira REST client."""


Jira = JiraAdapter

__all__ = ["Jira", "JiraAdapter", "JiraError", "JiraPort", "MAX_PAGES", "PAGE_SIZE", "REQUIRED"]
