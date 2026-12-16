"""Jim, Dec 15 2026 ("Build Buzz listeners for OpenClaw and Muse"): OpenClaw answers Buzz questions in every LIFE OS room through its vendor's own
Buzz channel plugin (@openclaw/buzz, installed by `openclaw plugins install`), signed with OpenClaw's existing Buzz Production key.

  sudo PYTHONPATH=/opt/lifeos-buzz-mcp/current python3 -s -B buzz_channel.py   DRY RUN: what would change. Writes nothing.
  ... buzz_channel.py --apply   the relay owner gives OpenClaw the Bot role in each room; channels.buzz is written into openclaw.json (backup first); OpenClaw restarts.
  ... buzz_channel.py --alias   the gateway's BUZZ_RECIPIENTS gains `openclaw`, so agents can address it (backup first); lifeos-buzz-mcp restarts.

Rooms: the gateway's BUZZ_PRODUCTION_CHANNEL list, every LIFE OS room in buzz-production (Jim, Dec 15 2026: "OpenClaw needs to wake on
all channels, we won't always be using life-os-test"). Who can wake it: a mention required, and only CHAT-CL1 and the agent windows (Jim, Dec 15 2026: "Yes, allow them"). Its key stays in Bitwarden
(`lifeos/edge/BUZZ_SELFHOST_AGENT_OPENCLAW`) and OpenClaw's own resolver reads it: no key is created, copied or printed. Output is counts and short ids only.
Rollback: copy the printed backup over the file, then restart the same unit.
"""

import importlib.machinery
import importlib.util
import json
import os
import pwd
import shutil
import subprocess
import sys
import time

from lifeos.buzz import nip98

CFG = "/etc/lifeos-buzz-mcp"
CLAW = "/home/ubuntu/.openclaw/openclaw.json"
KEY_ID = "lifeos/edge/BUZZ_SELFHOST_AGENT_OPENCLAW"
PROBE = "/opt/lifeos-buzz-mcp/current/bin/selfhost-probe"
BUZZ = "/var/lib/hermeseval/bin/buzz"
STAMP = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def run(*cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, check=False, **kw)


def env_file():
    pairs = (line.strip().partition("=") for line in open(f"{CFG}/config.env"))
    return {k: v.strip("'\"") for k, _, v in pairs if k and not k.startswith("#")}


def pub(cred):
    name = os.path.basename(cred)[: -len(".cred")]
    done = run("systemd-creds", "decrypt", f"--name={name}", cred, "-")
    return nip98.pubkey(nip98.secret_from(done.stdout)) if done.returncode == 0 else sys.exit(f"cannot read {name}")


def senders(env):
    chat = [
        x.split(":")[2] for x in env.get("BUZZ_RECIPIENTS", "").split(",") if x.startswith("CHAT-CL1:buzz-production:")
    ]
    windows = sorted(f for f in os.listdir(CFG) if f.startswith("buzz_key_window_") and f.endswith("_production.cred"))
    keys = chat + [pub(f"{CFG}/{f}") for f in windows]
    return sorted(set(keys)) if chat else sys.exit("no CHAT-CL1 key in the gateway's BUZZ_RECIPIENTS")


def owner_cli(*args):
    loader = importlib.machinery.SourceFileLoader("selfhost_probe", PROBE)
    probe = importlib.util.module_from_spec(importlib.util.spec_from_loader("selfhost_probe", loader))
    loader.exec_module(probe)
    owner = probe.vault_named((probe.OWNER,)).get(probe.OWNER) or sys.exit("relay owner key unavailable")
    return run(BUZZ, *args, env={**os.environ, "BUZZ_PRIVATE_KEY": owner.hex(), "BUZZ_RELAY_URL": probe.RELAY_URL})


def role(pk, room):
    done = owner_cli("channels", "members", "--channel", room)
    rows = json.loads(done.stdout or "null")
    rows = rows.get("members", rows) if isinstance(rows, dict) else rows
    return next((r.get("role") for r in rows or [] if isinstance(r, dict) and r.get("pubkey") == pk), None)


def write(path, text):
    backup = f"{path}.bak-life1336-{STAMP}"
    shutil.copy2(path, backup)
    with open(path + ".new", "w") as f:
        f.write(text)
    st = os.stat(path)
    os.chmod(path + ".new", st.st_mode & 0o777)
    os.chown(path + ".new", st.st_uid, st.st_gid)
    os.replace(path + ".new", path)
    return backup


def main(argv):
    env = env_file()
    rooms = [r for r in env.get("BUZZ_PRODUCTION_CHANNEL", "").split(",") if r] or sys.exit(
        "no BUZZ_PRODUCTION_CHANNEL rooms"
    )
    relay = env.get("RELAY_URL", "").replace("https://", "wss://")
    claw_pk = pub(f"{CFG}/buzz_key_openclaw_production.cred")
    allow = senders(env)
    conf = json.load(open(CLAW))
    has = conf.get("channels", {}).get("buzz")
    want = {
        "name": "OpenClaw",
        "relayUrl": relay,
        "privateKey": {"source": "exec", "provider": "bws", "id": KEY_ID},
        "groupPolicy": "allowlist",
        "groupAllowFrom": allow,
        "groups": {r: {"requireMention": True} for r in rooms},
        "defaultTo": (has or {}).get("defaultTo") if (has or {}).get("defaultTo") in rooms else rooms[0],
    }
    roles = {r: role(claw_pk, r) for r in rooms}
    alias = f"openclaw:buzz-production:{claw_pk}"
    aliased = alias in env.get("BUZZ_RECIPIENTS", "").split(",")
    print(
        f"openclaw {claw_pk[:8]}: bot in {sum(v == 'bot' for v in roles.values())} of {len(rooms)} rooms; channels.buzz {'same' if has == want else 'differs' if has else 'absent'}; "
        f"{len(allow)} senders; relay {relay.split('//')[-1]}; gateway alias {'present' if aliased else 'absent'}"
    )
    if "--apply" in argv:
        for r in (r for r in rooms if roles[r] != "bot"):
            done = owner_cli("channels", "add-member", "--channel", r, "--pubkey", claw_pk, "--role", "bot")
            print(f"bot role in {r[:8]}: exit {done.returncode}, read back {role(claw_pk, r)}")
            if role(claw_pk, r) != "bot":
                sys.exit("the relay did not give OpenClaw the Bot role")
        if has != want:
            conf.setdefault("channels", {})["buzz"] = want
            print("backup", write(CLAW, json.dumps(conf, indent=2) + "\n"))
            uid = pwd.getpwnam("ubuntu").pw_uid
            done = run(
                "sudo",
                "-u",
                "ubuntu",
                f"XDG_RUNTIME_DIR=/run/user/{uid}",
                "systemctl",
                "--user",
                "restart",
                "openclaw-gateway",
            )
            print(f"openclaw-gateway restart exit {done.returncode}")
    if "--alias" in argv and not aliased:
        lines = open(f"{CFG}/config.env").read().splitlines()
        new = [f"{x},{alias}" if x.startswith("BUZZ_RECIPIENTS=") else x for x in lines]
        print("backup", write(f"{CFG}/config.env", "\n".join(new) + "\n"))
        print(f"lifeos-buzz-mcp restart exit {run('systemctl', 'restart', 'lifeos-buzz-mcp').returncode}")


if __name__ == "__main__":
    main(sys.argv[1:])
