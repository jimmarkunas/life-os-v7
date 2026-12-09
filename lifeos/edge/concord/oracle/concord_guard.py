#!/usr/bin/python3 -I
"""Installed on Oracle as `concord-mcp` in front of the real binary (`concord-mcp.real`). It refuses nothing: no id shape, no claim, no registration is checked
(Concord stays warn-only file overlap), so it only hands the connection to the real binary. Stdlib only."""

import os
import sys

REAL = os.environ.get("CONCORD_REAL", "/home/concord/.npm-global/bin/concord-mcp.real")

if __name__ == "__main__":
    os.execv(REAL, [REAL, *sys.argv[1:]])
