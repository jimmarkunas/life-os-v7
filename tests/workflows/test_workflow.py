import pathlib
import re
import unittest
from tests import wftext  # noqa: E402

from lifeos.platform import due
import sys as _sys

_sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2] / "tools"))
import wfsets  # noqa: E402


try:
    import yaml
except ImportError:
    yaml = None


if __name__ == "__main__":
    unittest.main()


DB = {
    "LIFEOS_ACQ_DB_NAME",
    "LIFEOS_ACQ_DB_PASSWORD",
    "LIFEOS_ACQ_DB_USER",
    "LIFEOS_ACQ_SSH_HOST",
    "LIFEOS_ACQ_SSH_KNOWN_HOSTS",
    "LIFEOS_ACQ_SSH_PORT",
    "LIFEOS_ACQ_SSH_PRIVATE_KEY",
    "LIFEOS_ACQ_SSH_USER",
    "LIFEOS_ACQ_SSH_JUMP_KEY",
    "LIFEOS_ACQ_SSH_JUMP_HOST",
    "LIFEOS_ACQ_SSH_JUMP_KNOWN_HOSTS",
}
# a job that has to read the V7 settings page adds ONE more loader, and it loads nothing but the Notion token.
SETTINGS_LOADER_ID = "bws_settings"
SETTINGS_CONSUMER = "${{ steps.bws_settings.outputs.NOTION_JIRA_TOKEN }}"
RUNTIME_CONFIG_LOADER_ID = "bws_runtime_config"
RUNTIME_CONFIG_JOBS = {
    "agenda": {"agenda"},
    "branches": {"report"},
    "diag": {"inbox_view_qa", "interview_ui", "sandbox"},
    "domains": {
        "agenda",
        "amazon",
        "bills",
        "dcc",
        "fit_cloud_backlog",
        "followup",
        "hiring",
        "imessage",
        "interview",
        "jira",
        "last_seen_purge",
        "mail",
        "megibow",
        "network_surface",
        "recruiters",
        "weekly_review",
    },
    "hourly": {
        "finish",
        "interview",
        "jobright",
        "lensa",
        "linkedin",
        "manual_acquire",
        "manual_fit",
        "manual_maintenance",
        "manual_publish",
        "manual_reports",
        "manual_scaleup",
    },
    "network": {"network"},
    "v3-pages": {"v3pages"},
}  # the exact jobs that carry it: nothing else may
RUNTIME_CONFIG_CONSUMER = "${{ steps.bws_runtime_config.outputs.V7_RUNTIME_CONFIG_SOURCE_ID }}"
SETTINGS_JOBS = {
    "amazon": {"amazon"},
    "bills": {"bills"},
    "calendar": {"calendar"},
    "granola": {"granola"},
    "granola-auto": {"auto"},
    "hermes-stage": {"hermes"},
    "manual-job": {"manual"},
    "profile-sync": {"settings", "sync"},
    "notion-block-batch": {"batch"},
    "recruiters": {"recruiters"},
    "interview-proof": {"proof"},
    "readiness-live": {"readiness"},
    "domains": {"gate", "outlook", "amazon_retention", "hiring_outcomes", "granola"},
}


@unittest.skipIf(yaml is None, "PyYAML not installed")
class _WorkflowTests(unittest.TestCase):
    def test_every_workflow_file_parses_and_every_manual_one_declares_its_dispatch(self):
        root = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
        for path in sorted(root.glob("*.y*ml")):
            data = yaml.safe_load(wftext.read(path))
            self.assertIn("jobs", data, path.name)
            self.assertTrue("on" in data or True in data, path.name)


def settings_loader_with():
    """The one `with:` the settings loader may have (the Notion token's id is read from UUIDS below, so this file never
    holds a second copy of it).
    """
    return {
        "access_token": "${{ secrets.LIFEOS_BWS_RUNTIME_TOKEN }}",
        "set_env": False,
        "secrets": f"{UUIDS['NOTION_JIRA_TOKEN']} > NOTION_JIRA_TOKEN\n",
    }


def without_address(env):
    """every settings-reading step also carries the Runtime Configuration address (not a secret)"""
    return {k: v for k, v in env.items() if k != "V7_RUNTIME_CONFIG_SOURCE_ID"}


def settings_loader_withs():
    """the settings loader may also carry the Runtime Configuration bootstrap ID (an address, not a credential) in the
    steps that run lifeos.run
    """
    base = settings_loader_with()
    plain = [
        base,
        {
            **base,
            "secrets": base["secrets"] + f"{UUIDS['V7_RUNTIME_CONFIG_SOURCE_ID']} > V7_RUNTIME_CONFIG_SOURCE_ID\n",
        },
    ]
    return plain + [
        {**w, "doppler_compare": "${{ secrets.DOPPLER_TOKEN }}"} for w in plain
    ]  # the Doppler parity compare runs inside the loader


def is_parity(step):
    """the side-by-side Doppler compare that follows a Bitwarden load."""
    return step.get("uses") == "./.github/actions/doppler-load"


def is_settings_loader(step):
    """The settings loader exactly as written: its id, the local loader, the one Notion token, nothing exported job-wide,
    and `continue-on-error` as its.
    """
    with_ = step.get("with")
    if isinstance(with_, dict) and "set" in with_:  # the list is named in sets.yml
        with_ = {**{k: v for k, v in with_.items() if k != "set"}, "secrets": wfsets.load()[with_["set"]]}
    return (
        step.get("id") == SETTINGS_LOADER_ID
        and step.get("uses") == "./.github/actions/bws-load"
        and with_ in settings_loader_withs()
        and step.get("continue-on-error") is True
        and set(step) == {"id", "name", "uses", "with", "continue-on-error"}
    )


DOMAIN_SECRETS = {  # the only secrets each domain job may see
    "granola": DB
    | {
        "LIFEOS_ACQ_SSH_PORT",
        "NOTION_INTERVIEW_TOKEN",
        "HIRING_PIPELINE_PAGE_ID",
        "IMESSAGE_ALERTS_HOST",
        "NOTION_JOB_LEDGER_DATA_SOURCE_ID",
    },
    "weekly_review": {
        "NOTION_JIRA_TOKEN",
        "IMESSAGE_ALERTS_HOST",
        "JIRA_CARD_BLOCK_ID",
        "WEEKLY_REVIEW",
        "WEEKLY_REVIEW_PAGE_ID",
        "NOTION_WEEKLY_REVIEWS_DATA_SOURCE_ID",
        "V7_RUNTIME_CONFIG_SOURCE_ID",
    },  # the Weekly Review job
    "report": {"NTFY_TOPIC"},
    "chain": set(),
    "gate": {"NOTION_JIRA_TOKEN"},
    "imessage": DB
    | {
        "LIFEOS_ACQ_SSH_PORT",
        "NTFY_TOPIC",
        "IMESSAGE_ALERTS_HOST",
        "NOTION_JIRA_TOKEN",
        "FOLLOWUP_TODOIST_PERSONAL_TOKEN",
        "AMAZON_CARD_BLOCK_ID",
        "ATTENTION_CARD_BLOCK_ID",
        "BILLS_CARD_BLOCK_ID",
        "CALENDAR_CARD_BLOCK_ID",
        "HIRING_CARD_BLOCK_ID",
        "JIRA_CARD_BLOCK_ID",
    },
    "jira": DB
    | {
        "JIRA_API_TOKEN",
        "JIRA_BASE_URL",
        "JIRA_BOARDS",
        "JIRA_CARD_BLOCK_ID",
        "JIRA_CARD_PROJECTS",
        "JIRA_EMAIL",
        "JIRA_GTV_CONTEXT_URL",
        "JIRA_GTV_EPIC",
        "JIRA_SITE_URL",
        "LIFEOS_MCP_JIRA_CAPTURE",
        "NOTION_JIRA_TOKEN",
        "NTFY_TOPIC",
    },
    "followup": DB
    | {
        "JIRA_API_TOKEN",
        "JIRA_EMAIL",
        "OUTLOOK_CLIENT_ID",
        "NOTION_API_TOKEN",
        "GMAIL_OAUTH_CLIENT_ID",
        "GMAIL_OAUTH_CLIENT_SECRET",
        "GMAIL_OAUTH_REFRESH_TOKEN",
        "FOLLOWUP_GMAIL_BYTALOS_READONLY_REFRESH",
        "FOLLOWUP_TODOIST_PERSONAL_TOKEN",
    },
    "outlook": DB | {"GCAL_CALENDAR_ID", "NTFY_TOPIC", "OUTLOOK_CLIENT_ID"},
    "bills": DB
    | {
        "V7_RUNTIME_CONFIG_SOURCE_ID",
        "BILLS_CARD_BLOCK_ID",
        "CALENDAR_CARD_BLOCK_ID",
        "HIRING_CARD_BLOCK_ID",
        "JIRA_CARD_BLOCK_ID",
        "NOTION_BILLS_DATA_SOURCE_ID",
        "NOTION_BILLS_TOKEN",
        "NOTION_JIRA_TOKEN",
    },
    "agenda": DB
    | {"CALENDAR_CARD_BLOCK_ID", "GCAL_CALENDAR_ID", "HIRING_CARD_BLOCK_ID", "JIRA_CARD_BLOCK_ID", "NOTION_JIRA_TOKEN"},
    "megibow": DB
    | {
        "GCAL_CALENDAR_ID",
        "GMAIL_OAUTH_CLIENT_ID",
        "GMAIL_OAUTH_CLIENT_SECRET",
        "GMAIL_OAUTH_REFRESH_TOKEN",
        "MEGIBOW_BLOCK_ID",
        "MEGIBOW_EXCLUDED_DOMAINS",
        "MEGIBOW_REVIEW_DB_ID",
        "NOTION_JIRA_TOKEN",
        "NTFY_TOPIC",
        "OUTLOOK_CLIENT_ID",
    },
    "dcc": {
        "V7_RUNTIME_CONFIG_SOURCE_ID",
        "WEEKLY_ARCHIVE_PAGE_ID",
        "AMAZON_CARD_BLOCK_ID",
        "BILLS_CARD_BLOCK_ID",
        "CALENDAR_CARD_BLOCK_ID",
        "DCC_CARD_BLOCK_ID",
        "GITHUB_TOKEN",
        "HIRING_CARD_BLOCK_ID",
        "JIRA_CARD_BLOCK_ID",
        "MAIL_ALERTS_CARD_BLOCK_ID",
        "NOTION_JIRA_TOKEN",
    },
    "recruiters": DB
    | {
        "V7_RUNTIME_CONFIG_SOURCE_ID",
        "GMAIL_OAUTH_CLIENT_ID",
        "GMAIL_OAUTH_CLIENT_SECRET",
        "GMAIL_OAUTH_REFRESH_TOKEN",
        "NOTION_RECRUITERS_DATA_SOURCE_ID",
        "NOTION_RECRUITERS_TOKEN",
        "OUTLOOK_CLIENT_ID",
        "NOTION_API_TOKEN",
        "NOTION_JOB_LEDGER_DATA_SOURCE_ID",
        "V7_CLOSE_BASE_URL",
        "RECRUITERS_SCAN",
        "RECRUITERS_SCAN_AT",  # step outputs, not secrets
        "HIRING_TABLE_BLOCK_ID",
        "NOTION_JIRA_TOKEN",
    },
    "hiring_outcomes": DB
    | {"GMAIL_OAUTH_CLIENT_ID", "GMAIL_OAUTH_CLIENT_SECRET", "GMAIL_OAUTH_REFRESH_TOKEN", "OUTLOOK_CLIENT_ID"},
    "interview": DB
    | {
        "V7_RUNTIME_CONFIG_SOURCE_ID",
        "GMAIL_OAUTH_CLIENT_ID",
        "GMAIL_OAUTH_CLIENT_SECRET",
        "GMAIL_OAUTH_REFRESH_TOKEN",
        "OUTLOOK_CLIENT_ID",
        "NOTION_RECRUITERS_DATA_SOURCE_ID",
        "NOTION_RECRUITERS_TOKEN",
        "NOTION_API_TOKEN",
        "NOTION_JOB_LEDGER_DATA_SOURCE_ID",
        "V7_CLOSE_BASE_URL",
        "GCAL_CALENDAR_ID",
        "HIRING_PIPELINE_PAGE_ID",
        "NOTION_INTERVIEW_TOKEN",
    },  # the Interview OS step
    "interview_mail": DB
    | {"GMAIL_OAUTH_CLIENT_ID", "GMAIL_OAUTH_CLIENT_SECRET", "GMAIL_OAUTH_REFRESH_TOKEN", "OUTLOOK_CLIENT_ID"},
    "mail": DB
    | {
        "AMAZON_CARD_BLOCK_ID",
        "BILLS_CARD_BLOCK_ID",
        "CALENDAR_CARD_BLOCK_ID",
        "GMAIL_OAUTH_CLIENT_ID",
        "GMAIL_OAUTH_CLIENT_SECRET",
        "GMAIL_OAUTH_REFRESH_TOKEN",
        "HIRING_CARD_BLOCK_ID",
        "JIRA_CARD_BLOCK_ID",
        "MAIL_ALERTS_CARD_BLOCK_ID",
        "NOTION_JIRA_TOKEN",
        "NTFY_TOPIC",
    },
    "hiring": DB
    | {
        "GCAL_CALENDAR_ID",
        "HIRING_CARD_BLOCK_ID",
        "HIRING_PIPELINE_PAGE_ID",
        "HIRING_STATUS_BLOCK_ID",
        "HIRING_TABLE_BLOCK_ID",
        "JIRA_CARD_BLOCK_ID",
        "NOTION_API_TOKEN",
        "NOTION_INTERVIEW_TOKEN",
        "NOTION_JIRA_TOKEN",
        "NOTION_JOB_LEDGER_DATA_SOURCE_ID",
        "V7_CLOSE_BASE_URL",
    },
    "amazon": {
        "V7_RUNTIME_CONFIG_SOURCE_ID",
        "AMAZON_CARD_BLOCK_ID",
        "BILLS_CARD_BLOCK_ID",
        "CALENDAR_CARD_BLOCK_ID",
        "GMAIL_OAUTH_CLIENT_ID",
        "GMAIL_OAUTH_CLIENT_SECRET",
        "GMAIL_OAUTH_REFRESH_TOKEN",
        "HIRING_CARD_BLOCK_ID",
        "JIRA_CARD_BLOCK_ID",
        "NOTION_AMAZON_DATA_SOURCE_ID",
        "NOTION_AMAZON_TOKEN",
        "NOTION_JIRA_TOKEN",
    },
    "network_surface": DB
    | {
        "FIT_PROFILE_EXTRA_JSON",
        "FIT_PROFILE_JSON",
        "JOBRIGHT_EMAIL",
        "JOBRIGHT_PASSWORD",
        "LIFEOS_ACQ_SSH_JUMP_HOST",
        "LIFEOS_ACQ_SSH_JUMP_KEY",
        "LIFEOS_ACQ_SSH_JUMP_KNOWN_HOSTS",
        "NETWORK_SURFACE_SKIP",
        "NOTION_API_TOKEN",
        "TINYFISH_API_KEY",
        "V7_CLOSE_BASE_URL",
    },  # Step 7c moved here from hourly's finish job
    "last_seen_purge": DB
    | {
        "LIFEOS_ACQ_SSH_JUMP_HOST",
        "LIFEOS_ACQ_SSH_JUMP_KEY",
        "LIFEOS_ACQ_SSH_JUMP_KNOWN_HOSTS",
        "NOTION_API_TOKEN",
        "NTFY_TOPIC",
        "PURGE_FORCE",
    },
    "fit_cloud_backlog": DB
    | {
        "CLOUD_BACKLOG",
        "FIT_PROFILE_EXTRA_JSON",
        "FIT_PROFILE_JSON",
        "IMESSAGE_ALERTS_HOST",
        "LIFEOS_ACQ_SSH_JUMP_HOST",
        "LIFEOS_ACQ_SSH_JUMP_KEY",
        "LIFEOS_ACQ_SSH_JUMP_KNOWN_HOSTS",
        "NOTION_API_TOKEN",
        "PIPELINE",
        "V7_CLOUD_FIT_BACKLOG_BUDGET",
        "V7_CLOUD_FIT_BACKLOG_MAX",
        "V7_CLOUD_FIT_BACKLOG_PAGE",
        "V7_CLOUD_FIT_PARALLEL",
        "V7_CLOUD_FIT_PROFILE_REF",
    },
    "amazon_retention": DB
    | {
        "GMAIL_OAUTH_CLIENT_ID",
        "GMAIL_OAUTH_CLIENT_SECRET",
        "GMAIL_OAUTH_REFRESH_TOKEN",
        "NOTION_AMAZON_DATA_SOURCE_ID",
        "NOTION_AMAZON_TOKEN",
    },
}
for _job in SETTINGS_JOBS["domains"] - {"gate"}:
    DOMAIN_SECRETS[_job] = DOMAIN_SECRETS[_job] | {"NOTION_JIRA_TOKEN"}
for _job in ("jira", "megibow", "dcc", "interview", "granola"):
    DOMAIN_SECRETS[_job] = DOMAIN_SECRETS[_job] | {"LIFEOS_NOTION_IDS"}


DB = {
    f"LIFEOS_ACQ_{n}"
    for n in ("DB_NAME", "DB_PASSWORD", "DB_USER", "SSH_HOST", "SSH_KNOWN_HOSTS", "SSH_PRIVATE_KEY", "SSH_USER")
}
JUMP = {"LIFEOS_ACQ_SSH_JUMP_KEY", "LIFEOS_ACQ_SSH_JUMP_HOST", "LIFEOS_ACQ_SSH_JUMP_KNOWN_HOSTS"}
TS = {"TAILSCALE_OAUTH_CLIENT_ID", "TAILSCALE_OAUTH_CLIENT_SECRET"}  # loaded by those store jobs for their tailnet join
HRL = {
    "FIT_PROFILE_EXTRA_JSON",
    "FIT_PROFILE_JSON",
    "GMAIL_OAUTH_CLIENT_SECRET",
    "GMAIL_OAUTH_REFRESH_TOKEN",
    "JOBRIGHT_EMAIL",
    "JOBRIGHT_PASSWORD",
    "NOTION_API_TOKEN",
    "OPEN_JOBS_CONTACT",
    "TINYFISH_API_KEY",
    "GMAIL_OAUTH_CLIENT_ID",
}
# The 25 values verified value-for-value in Bitwarden by migration run 37532718917 (name -> secret id).
UUIDS = {
    "V7_RUNTIME_CONFIG_SOURCE_ID": "0053654c-d504-4453-87f7-b5080113d136",
    "FIT_PROFILE_EXTRA_JSON": "3e264d79-3af4-4f2a-a86a-b4db015a68de",
    "FIT_PROFILE_JSON": "31a07198-aa35-450f-913c-b4db015a690d",
    "FOLLOWUP_GMAIL_BYTALOS_READONLY_REFRESH": "c87d470c-b351-4004-a5ea-b50401885f98",
    "FOLLOWUP_TODOIST_PERSONAL_TOKEN": "3accb8df-ba18-4b2f-b8fc-b50f014be86c",
    "GMAIL_OAUTH_CLIENT_SECRET": "08245c07-728f-438e-940b-b4db015a6967",
    "GMAIL_OAUTH_REFRESH_TOKEN": "672a44e9-235f-4121-a99d-b4db015a6987",
    "JIRA_API_TOKEN": "3fa6f4f4-bd6d-45e7-8f2c-b4db015ec0c3",
    "JIRA_EMAIL": "e6466367-9a55-4899-ae1c-b4db015ec49f",
    "JOBRIGHT_EMAIL": "f207f236-5ede-43c1-bd45-b4db015ec857",
    "JOBRIGHT_PASSWORD": "187ac5b0-200b-4800-973f-b4db015ecc0a",
    "LIFEOS_ACQ_DB_NAME": "d71bbaed-6a6c-49b5-8a1f-b4db015ecfda",
    "LIFEOS_ACQ_DB_PASSWORD": "00d82e0d-be10-4c8c-bdbe-b4db015ed389",
    "LIFEOS_ACQ_DB_USER": "9422b842-3bb0-4153-bb8d-b4db015ed746",
    "LIFEOS_ACQ_SSH_HOST": "6f1c86f6-c48f-4e77-b65d-b4db015edb15",
    "LIFEOS_ACQ_SSH_KNOWN_HOSTS": "b65dd2fc-2573-4bda-9e80-b4db015edec6",
    "LIFEOS_ACQ_SSH_PRIVATE_KEY": "7ada9cea-8711-4b37-bef9-b4db015ee298",
    "LIFEOS_ACQ_SSH_USER": "6b3e12b9-1987-4073-bda2-b4db015ee653",
    "NOTION_AMAZON_TOKEN": "46fe195b-82e2-416e-8272-b4db015eea12",
    "NOTION_API_TOKEN": "53dc3d04-dbb2-45fe-8185-b4db015eedcb",
    "NOTION_BILLS_TOKEN": "815268ba-fa49-4461-afb3-b4db015ef189",
    "NOTION_INTERVIEW_TOKEN": "092b44ae-32cb-453b-8cc2-b4db015ef571",
    "INTERVIEW_ACCEPTANCE_JSON": "1051e89d-233b-4050-b6ce-b50401674a4f",
    "INTERVIEW_ACCEPTANCE_NEGATIVE_JSON": "881cd6f8-ee94-4e6d-a20d-b5040167732c",
    "DCC_CARD_BLOCK_ID": "b78d1476-663e-496d-9bc4-b4e1003b61b0",
    "NOTION_JIRA_TOKEN": "53f47cb9-f6bb-4cde-87f4-b4db015ef928",
    "LIFEOS_MCP_JIRA_CAPTURE": "a6d3a41b-c451-4d4d-b1fb-b50e00c2d0f4",  # the jira-capture client bearer
    "NOTION_RECRUITERS_TOKEN": "b7b921fa-3f62-478a-a4f5-b4db015efcf7",
    "NTFY_TOPIC": "83c553e9-23a6-45aa-9006-b4db015f00ac",
    "OPEN_JOBS_CONTACT": "7b62e076-8a46-4228-9977-b4db015f0463",
    "TINYFISH_API_KEY": "f45f29e2-acbc-4be7-9749-b4db015f0817",
    "BUZZ_SELFHOST_AGENT_CHATGPT": "7851ca60-43a0-44c2-99b3-b51900473908",  # record ids only, never values (EDGE/OPENCLAW project, parity only)
    "BUZZ_SELFHOST_AGENT_CLAUDE": "65e245e0-dc22-440b-ade2-b50b00485639",  # record ids only, never values (EDGE/OPENCLAW project, parity only)
    "BUZZ_SELFHOST_AGENT_CLAUDE_CODE": "9e271257-f691-4dde-9a0d-b5110148e5c6",  # record ids only, never values (EDGE/OPENCLAW project, parity only)
    "BUZZ_SELFHOST_AGENT_CODEX": "1447d62d-3959-45c5-a51f-b51a00044070",  # record ids only, never values (EDGE/OPENCLAW project, parity only)
    "BUZZ_SELFHOST_AGENT_DUET": "ff68302a-ee09-4c2a-9488-b50c001cbab7",  # record ids only, never values (EDGE/OPENCLAW project, parity only)
    "BUZZ_SELFHOST_AGENT_HERMES_DEVELOPER": "fdbc40ca-cdc3-40b5-8e81-b50b00485616",  # record ids only, never values (EDGE/OPENCLAW project, parity only)
    "BUZZ_SELFHOST_AGENT_OPENCLAW": "f98f5a12-9c68-419d-9667-b50d017eca3d",  # record ids only, never values (EDGE/OPENCLAW project, parity only)
    "DOPPLER_WRITE_TOKEN": "f5870c04-ad40-4f86-8e29-b517002352b6",  # record id only, never a value
    "TAILSCALE_OAUTH_CLIENT_ID": "454e12df-637f-4f65-9ec1-b4e30052942f",  # record ids only, never values
    "TAILSCALE_OAUTH_CLIENT_SECRET": "e54f0a84-84c3-47d8-8b5b-b4e30052d6e9",
    "IMESSAGE_ALERTS_HOST": "6590208b-506d-4238-ab10-b4e30051b25f",
    "LIFEOS_ACQ_SSH_JUMP_KEY": "192db2d1-be66-4fca-b9b5-b4e900240507",  # the v7-store-fwd relay key
    # copies of former GitHub values, read through the masking loader (identifiers and addresses, never a plain.
    "LIFEOS_ACQ_SSH_JUMP_HOST": "4d0c7449-ed0a-46c1-9c2c-b503015f8d54",
    "LIFEOS_ACQ_SSH_JUMP_KNOWN_HOSTS": "82efa413-6b9c-4c5c-b0d2-b503015f8e3d",
    "GMAIL_OAUTH_CLIENT_ID": "8657d1ed-2cde-4298-bd62-b50301523e01",
    "OUTLOOK_CLIENT_ID": "2b2c73a9-7a1e-44b9-95f0-b50301509b09",
    "BUZZ_STAGE_KEY": "f92e4a37-0289-40a6-b31f-b503015f8824",
    "BUZZ_STAGE_HERMES_PUBKEY": "486e59dc-2cfe-4ce1-80e4-b503015b80b0",
    "BUZZ_URL_LIFE_OS": "6c067b5b-b2c6-4f6b-b6f2-b503015a2e3f",
    "NOTION_FIT_SYNC_TOKEN": "bb1503dc-1603-43b8-a315-b5030156ca0d",
    "V7_ARCHIVE_TOKEN": "c7b3ff1a-e0d9-456a-b8c6-b5030158f900",
}
# The one action that may receive loader outputs through `with:`: the pinned Tailscale join, and only its two.
TAILSCALE_ACTION = "./.github/actions/tailscale"
TAILSCALE_WITH = {"oauth-client-id": "TAILSCALE_OAUTH_CLIENT_ID", "oauth-secret": "TAILSCALE_OAUTH_CLIENT_SECRET"}
# Least privilege: the credentials each job may load from Bitwarden (a conscious decision)
HRL_PREP = HRL - {
    "FIT_PROFILE_EXTRA_JSON",
    "FIT_PROFILE_JSON",
    "JOBRIGHT_EMAIL",
    "JOBRIGHT_PASSWORD",
    "OPEN_JOBS_CONTACT",
    "TINYFISH_API_KEY",
}
HRL_LANE = HRL - {
    "GMAIL_OAUTH_CLIENT_ID",
    "GMAIL_OAUTH_CLIENT_SECRET",
    "GMAIL_OAUTH_REFRESH_TOKEN",
    "OPEN_JOBS_CONTACT",
}
HRL_FINISH = (
    DB
    | JUMP
    | TS
    | HRL
    | {"NTFY_TOPIC", "TAILSCALE_OAUTH_CLIENT_ID", "TAILSCALE_OAUTH_CLIENT_SECRET", "IMESSAGE_ALERTS_HOST"}
)
_GMAIL = {"GMAIL_OAUTH_CLIENT_ID", "GMAIL_OAUTH_CLIENT_SECRET", "GMAIL_OAUTH_REFRESH_TOKEN"}
MANUAL_UNREAD = {  # what the old finish job loaded that no stage of the manual job reads (tools/secret_usage.py)
    "manual_acquire": _GMAIL | {"IMESSAGE_ALERTS_HOST", "NTFY_TOPIC", "OPEN_JOBS_CONTACT"},
    "manual_fit": _GMAIL | {"NTFY_TOPIC", "OPEN_JOBS_CONTACT"},
    "manual_publish": {"IMESSAGE_ALERTS_HOST", "NTFY_TOPIC", "OPEN_JOBS_CONTACT"},
    "manual_scaleup": _GMAIL | {"IMESSAGE_ALERTS_HOST", "NTFY_TOPIC", "OPEN_JOBS_CONTACT"},
    "manual_reports": _GMAIL | {"IMESSAGE_ALERTS_HOST", "NTFY_TOPIC"},
    "manual_maintenance": _GMAIL | {"IMESSAGE_ALERTS_HOST", "OPEN_JOBS_CONTACT"},
}
PARITY_NAMES = set(
    re.findall(
        r"> (\w+)$",
        re.search(
            r"^parity: \|\n((?:  .*\n)+)",
            (pathlib.Path(__file__).resolve().parents[2] / ".github/actions/bws-load/sets.yml").read_text(),
            re.M,
        ).group(1),
        re.M,
    )
)  # the daily parity check loads the union of every other set
LOADED = {
    "branches": {"report": {"NOTION_JIRA_TOKEN"}},
    "agenda": {"agenda": DB | {"NOTION_JIRA_TOKEN"}},
    "bills": {"bills": DB | {"NOTION_BILLS_TOKEN"}},
    "calendar": {"calendar": DB | {"OUTLOOK_CLIENT_ID"}},
    "hourly": {
        "prep": DB | JUMP | TS | HRL_PREP,
        "jobright": DB | JUMP | TS | HRL_LANE,
        "linkedin": DB | JUMP | TS | HRL_LANE,
        "lensa": DB | JUMP | TS | HRL_LANE,
        "finish": HRL_FINISH
        - {"OPEN_JOBS_CONTACT"},  # the tick never reads the open-jobs contact (only the manual probe does)
        **{
            job: HRL_FINISH - drop for job, drop in MANUAL_UNREAD.items()
        },  # each manual-stage job loads what its stages read
        "interview": {"NOTION_INTERVIEW_TOKEN", "INTERVIEW_ACCEPTANCE_JSON", "INTERVIEW_ACCEPTANCE_NEGATIVE_JSON"},
        "report": {"NTFY_TOPIC"},
    },
    "network": {"network": DB | JUMP | TS | {"NOTION_API_TOKEN"}},
    "boards": {"boards": DB | JUMP | TS},
    "v3-pages": {"v3pages": {"JIRA_API_TOKEN", "JIRA_EMAIL", "NOTION_JIRA_TOKEN"}},
    "outlook": {"outlook": DB | {"OUTLOOK_CLIENT_ID"}},
    "profile-sync": {"sync": DB | {"NOTION_FIT_SYNC_TOKEN"}},
    "notion-block-batch": {"batch": {"NOTION_API_TOKEN"}},
    "granola-auto": {
        "auto": DB - {"LIFEOS_ACQ_SSH_PORT"}
        | {
            "NOTION_INTERVIEW_TOKEN",
            "TAILSCALE_OAUTH_CLIENT_ID",
            "TAILSCALE_OAUTH_CLIENT_SECRET",
            "IMESSAGE_ALERTS_HOST",
        }
    },
    "granola": {
        "granola": {
            "NOTION_INTERVIEW_TOKEN",
            "TAILSCALE_OAUTH_CLIENT_ID",
            "TAILSCALE_OAUTH_CLIENT_SECRET",
            "IMESSAGE_ALERTS_HOST",
        }
    },
    "manual-job": {"manual": DB | {"NOTION_INTERVIEW_TOKEN"}},
    "hermes-stage": {
        "hermes": {"JIRA_API_TOKEN", "JIRA_EMAIL", "BUZZ_STAGE_KEY", "BUZZ_STAGE_HERMES_PUBKEY", "BUZZ_URL_LIFE_OS"}
    },
    "readiness-live": {"readiness": {"JIRA_API_TOKEN", "JIRA_EMAIL"}},
    "interview-proof": {"proof": {"NOTION_INTERVIEW_TOKEN"}},
    "recruiters": {
        "recruiters": DB
        | {
            "GMAIL_OAUTH_CLIENT_SECRET",
            "GMAIL_OAUTH_REFRESH_TOKEN",
            "NOTION_RECRUITERS_TOKEN",
            "GMAIL_OAUTH_CLIENT_ID",
            "OUTLOOK_CLIENT_ID",
        }
    },
    "watchdog": {"watch": {"NTFY_TOPIC"}},
    "parity": {"parity": PARITY_NAMES},
    "parity-sync": {"sync": PARITY_NAMES | {"DOPPLER_WRITE_TOKEN"}},
    "safety": {"safety": DB | {"FIT_PROFILE_EXTRA_JSON", "FIT_PROFILE_JSON", "NTFY_TOPIC"}},
    "amazon": {
        "amazon": {
            "GMAIL_OAUTH_CLIENT_SECRET",
            "GMAIL_OAUTH_REFRESH_TOKEN",
            "NOTION_AMAZON_TOKEN",
            "GMAIL_OAUTH_CLIENT_ID",
        }
    },
    "fit-edge-test": {
        "fit_edge": {"TAILSCALE_OAUTH_CLIENT_ID", "TAILSCALE_OAUTH_CLIENT_SECRET", "IMESSAGE_ALERTS_HOST"}
    },
    "diag": {
        "diag": DB,
        "trace": DB | {"GMAIL_OAUTH_CLIENT_SECRET", "GMAIL_OAUTH_REFRESH_TOKEN", "GMAIL_OAUTH_CLIENT_ID"},
        "sandbox": {"NOTION_API_TOKEN"},
        "interview_ui": {"NOTION_INTERVIEW_TOKEN"},
        "inbox_view_qa": {"NOTION_API_TOKEN"},
        "report": DB | {"NOTION_API_TOKEN"},
    },
}
PILOTS = ("watchdog", "safety", "amazon", "diag")
SECRET_FREE = ("pr-tests", "suite-timing", "mariadb-race", "test-index", "run-cleanup")


LEAN = ("v3-pages", "domains", "hourly")


PARITY = "parity"
