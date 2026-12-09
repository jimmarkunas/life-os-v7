#!/usr/bin/python3 -I
"""Mac stdio wrapper for the Concord server on Oracle.

  python3 -I ~/.lifeos/bin/lifeos_concord_stdio.py

Runs the ssh command every window ran before (opc@lifeos-edge-01, sudo -u concord, concord-mcp) and passes every JSON-RPC line through unchanged in both
directions: no id forcing, no refusal of an unregistered window (LIFE-1294). Stdlib only."""

import subprocess
import sys
import threading

SSH = "/usr/bin/ssh"
REMOTE = [
    "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
    "opc@lifeos-edge-01", "sudo", "-u", "concord", "env", "HOME=/home/concord", "CONCORD_REPO_ROOT=/home/concord/life-os-v7",
    "CONCORD_TELEMETRY_DISABLED=1", "DO_NOT_TRACK=1", "/home/concord/.npm-global/bin/concord-mcp",
]  # fmt: skip


def main():
    child = subprocess.Popen([SSH, *REMOTE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)

    def pump():
        for line in child.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()

    pumper = threading.Thread(target=pump, daemon=True)
    pumper.start()
    try:
        for raw in sys.stdin.buffer:
            child.stdin.write(raw)
    except (BrokenPipeError, OSError):
        pass
    finally:
        try:
            child.stdin.close()
        except OSError:
            pass
    code = child.wait()
    pumper.join(5)
    return code


if __name__ == "__main__":
    sys.exit(main())
