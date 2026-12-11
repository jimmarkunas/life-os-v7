# lifeos/platform module move map

LIFE-1300 sheet item 52 (preparation). `tools/move_platform_modules.py` reads this table; it is the only list. `.` means the module stays in `lifeos/platform`.
Data files (`*.json`, `.md`, `.html`, `.txt`) stay in `lifeos/platform`. `__init__.py` stays too.

| directory | modules | names |
|---|---|---|
| graph | 13 | graph_aura graph_canonical graph_career_sources graph_cleanup graph_index graph_jfm_sources graph_life_key graph_life_live graph_life_sources graph_notion_sources graph_repo_sources graph_sources graph_tools |
| buzz | 8 | buzz_channel buzz_events buzz_port buzz_production buzz_receipts buzz_wake buzz_watch relay_choice |
| notion | 17 | block_batch full_width manifest_upgrade nest_split notion_adapter notion_client notion_credential_audit notion_files notion_grooming notion_ids notion_pages notion_port notion_text notion_write reconstruction report_region stored_pages |
| jira | 4 | jira jira_adapter jira_port jira_ticket |
| gate | 9 | access_policy authorization_gate boards_window due gate mcp_access phase pipeline_ran testgate |
| inbox | 3 | agent_inbox inbox_error inbox_send |
| . | 104 | agent_directory agent_files agent_start alert_registry alert_settings alert_store alerts api_counts branches budget call_limit capability_catalog chain_clocks chatgpt_trigger clock codes connections credential_list credentials credit_window ct_stamp day_snapshot db docstyle doppler_compare doppler_sync drift drive_week egress fixed_code followup_fetchers followup_readers gcal gdrive gmail gmail_adapter gmail_gate gmail_port google_consent google_consent_readonly google_consent_rw google_read google_write granola_read grooming_report health hidden honcho_status http impersonate isolate jobnames ledger_body ledger_claim limits mail mail_checkpoint mail_seen maintenance_status mcp_modern memory_filter memory_honcho memory_monitor memory_router memory_tools names native_first net_size oracle_drive orchestrator outlook outlook_tokens public_repo_guard read_slots readback redact release_proof rest router runs_today runtime runtime_config scheduled_jobs security_checks settings shared_read snapshot_store socket_exchange source_lookup source_registry stage_contract stage_timing stages store_adapter store_port switches tinyfish tinyfish_search todoist todoist_governed todoist_guard todoist_refresh usage window_assertion |
