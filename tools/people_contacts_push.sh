#!/bin/sh
# Push Apple Contacts into the people table by hand (the daily push is launchd ai.lifeos.people-contacts, tools/install_people_contacts.sh). The Mac reads Contacts
# directly (tools/apple_contacts_people.swift, read only) and pipes the JSON lines to the Oracle people job, which replaces only the
# Contacts rows and records its last success. An empty push (Contacts permission missing) never replaces held contacts. Prints counts only.
set -eu
cd "$(dirname "$0")/.."
swift tools/apple_contacts_people.swift | ssh opc@lifeos-edge-01 'sudo systemd-run --pipe --wait -q -p User=ubuntu -p PrivateTmp=yes -p ProtectSystem=full -p NoNewPrivileges=yes -p MemoryMax=512M -p EnvironmentFile=/etc/lifeos-graph-refresh/env python3 -I /opt/lifeos-graph-refresh/current/tools/graph_people_job.py contacts'
