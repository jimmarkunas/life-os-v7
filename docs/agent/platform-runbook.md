# Agent-start platform runbook

Use this procedure only for the existing, approved remote agent-start installation. It documents revocation and rollback; it does not authorize a deployment or access change. Keep credentials out of commands, logs, the repository, Jira, and chat.

## Revoke the remote-start key

1. On the Mac, create `~/.lifeos/agent-start/DISABLED` to stop new starts while access is revoked.
2. Remove only the restricted agent-start public-key entry from `~/.ssh/authorized_keys`. Leave every unrelated entry intact. This prevents future remote starts; it does not end a window already running.
3. If the gateway key must also be retired, remove its encrypted credential through the existing secrets procedure. Never print or copy its value. Confirm the remote route refuses new starts.

## Revoke a Claude session token

1. Keep new starts disabled while revoking the token.
2. On the Mac, run `chflags nouchg ~/.lifeos/agent-start/secret/oauth-token && rm ~/.lifeos/agent-start/secret/oauth-token`; do not display its contents.
3. Revoke that token in the provider account's security settings. Verify a new session reports that no token is available. Existing sessions may need to be closed separately.

## Roll back an installation

1. Keep `~/.lifeos/agent-start/DISABLED` present throughout rollback.
2. From the approved checkout, run `sh tools/install_agent_start.sh --rollback` to restore the installer backups. Stop if a required backup is missing; do not substitute an unverified copy.
3. Restore the gateway to its previous immutable release using [the Buzz deployment rollback procedure](../buzz-remote-mcp-deploy.md). Keep the switch present because the previous gateway release may not have the current start path.
4. Revert the repository change with a reviewed revert commit; do not reset shared history.
5. Verify the gateway health check and Mac session state. Remove `DISABLED` only after a release under the Gateway release rule (Development Policy section 5) is read back.
