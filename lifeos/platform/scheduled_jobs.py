"""Every job that starts on a clock: schedule and last run in Central Time, and a state.

States: on time, late, missing, not due, unknown. Run `GITHUB_REPOSITORY=owner/name python -m
lifeos.platform.scheduled_jobs`. Jobs and tolerances are data (scheduled_jobs.json; a contract test fails when a
workflow schedule or systemd timer has no row). A job that leaves no trace in public run history (Oracle timers,
launchd) is `unknown`.
"""

import datetime as dt
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")
ON_TIME, LATE, MISSING, NOT_DUE, UNKNOWN = "on time", "late", "missing", "not due", "unknown"


def load():
    return json.loads(Path(__file__).with_name("scheduled_jobs.json").read_text())


def _t(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def slot(now, weekday, hhmm):
    hour, minute = map(int, hhmm.split(":"))
    found = now.replace(hour=hour, minute=minute, second=0, microsecond=0) - dt.timedelta(
        days=(now.weekday() - weekday) % 7
    )
    return found if found <= now else found - dt.timedelta(days=7)


def ct_slot(now, weekday, hhmm):
    """The latest weekly Central-time slot at or before `now` (weekday: Monday 0), as UTC; DST-correct."""
    hour, minute = map(int, hhmm.split(":"))
    here = now.astimezone(CT)
    day = here.date() - dt.timedelta(days=(here.weekday() - weekday) % 7)
    found = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=CT)
    if found > here:
        day -= dt.timedelta(days=7)
        found = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=CT)
    return found.astimezone(dt.timezone.utc)


def due_slot(job, now):
    """The latest weekly slot of a job: a Central-time slot when the job names one (`ct`), else its fixed UTC slot."""
    if job.get("ct"):
        return ct_slot(now, job["ct"]["weekday"], job["ct"]["time"])
    return slot(now, job["weekday"], job["utc"])


def _source(job):
    """The key of a workload's run list: its workflow file, or `file#job` when one job of a shared workflow is the workload."""
    return f"{job['source']}#{job['run_job']}" if job.get("run_job") else job.get("source")


def state(job, runs, now):
    """-> (state, last run or None). `runs` maps a workflow file to its run list, or None when unreadable."""
    rule, source = job["rule"], _source(job)
    if rule == "unknown" or runs.get(source) is None or runs.get(job.get("after", source)) is None:
        return UNKNOWN, None
    found = [r for r in runs[source] if all(r.get(k) == v for k, v in job.get("match", {}).items())]
    last = max((_t(r["created_at"]) for r in found), default=None)
    minutes = lambda since: (now - since).total_seconds() / 60  # noqa: E731
    if rule == "gap":
        age = minutes(last) if last else None
        return (MISSING if age is None or age > job["missing"] else LATE if age > job["late"] else ON_TIME), last
    if rule == "weekly":
        due = due_slot(job, now)
        age = minutes(due)
        return (
            ON_TIME
            if last and last >= due
            else NOT_DUE
            if age <= job["late"]
            else LATE
            if age <= job["missing"]
            else MISSING
        ), last
    ticks = [
        r
        for r in runs[job["after"]]
        if r.get("display_title") == "tick" and r.get("status") == "completed" and r.get("conclusion") != "cancelled"
    ]
    if not ticks:
        return UNKNOWN, last
    tick = max(ticks, key=lambda r: r["created_at"])
    if last and last >= _t(tick["created_at"]):
        return ON_TIME, last
    return (NOT_DUE if minutes(_t(tick["updated_at"])) <= job["late"] else LATE), last


def evaluate(now, runs, jobs=None):
    rows = []
    for job in jobs or load()["jobs"]:
        found, last = state(job, runs, now)
        schedule = (
            slot(now, job["weekday"], job["utc"]).astimezone(CT).strftime("%A %-I:%M %p %Z")
            if job["rule"] == "weekly"
            else job["schedule"]
        )
        rows.append({"job": job["job"], "host": job["host"], "schedule": schedule, "last": last, "state": found})
    return rows


def late_names(rows):
    return [r["job"] for r in rows if r["state"] in (LATE, MISSING)]


def render(rows):
    lines = ["job | host | schedule (CT) | last run (CT) | state"]
    lines += [
        " | ".join(
            (
                r["job"],
                r["host"],
                r["schedule"],
                r["last"].astimezone(CT).strftime("%b %-d, %-I:%M %p CT") if r["last"] else "none seen",
                r["state"],
            )
        )
        for r in rows
    ]
    return "\n".join(lines)


def fetch(api, jobs=None, now=None):
    """-> {workflow file: run list, or None when unreadable}; a job of a shared workflow is read under `file#job`."""
    runs = {}
    for name in {j[k] for j in jobs or load()["jobs"] for k in ("source", "after") if j.get(k)}:
        try:
            runs[name] = api(f"actions/workflows/{name}/runs?per_page=60")["workflow_runs"]
        except Exception:  # noqa: BLE001
            runs[name] = None
    for job in jobs or ():
        if job.get("run_job"):
            runs[_source(job)] = job_runs(api, job, now or dt.datetime.now(dt.timezone.utc))
    return runs


CONCLUSIVE = ("success", "failure", "timed_out", "cancelled")
JOB_RUN_CALLS = 6  # the most job reads one workload may cost per refresh


def job_runs(api, job, now):
    """-> the completed attempts of ONE job inside a shared workflow, as run-shaped records, or None when unreadable.
    The weekly slot's window and the one before are read; the earliest runs in a window are asked for the job's own
    conclusion (a skipped job is not an attempt)."""
    out, calls = [], 0
    due = due_slot(job, now)
    for start in (due, due_slot(job, due - dt.timedelta(hours=1))):
        end = start + dt.timedelta(hours=30)
        window = f"{start.astimezone(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}..{end.astimezone(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}"
        try:
            listing = api(
                f"actions/workflows/{job['source']}/runs?event=workflow_run&status=completed&per_page=40&created={window}"
            )["workflow_runs"]
        except Exception:  # noqa: BLE001
            return None
        for run in sorted(listing, key=lambda r: r["created_at"])[:4]:
            if calls >= JOB_RUN_CALLS:
                break
            calls += 1
            try:
                found = api(f"actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
            except Exception:  # noqa: BLE001
                return None
            mine = [
                j
                for j in found
                if str(j.get("name", "")).startswith(job["run_job"]) and j.get("conclusion") in CONCLUSIVE
            ]
            if mine:
                j = max(mine, key=lambda x: x.get("completed_at") or "")
                out.append(
                    {
                        "id": run["id"],
                        "event": "workflow_run",
                        "status": "completed",
                        "conclusion": j["conclusion"],
                        "created_at": j.get("started_at") or run["created_at"],
                        "updated_at": j.get("completed_at") or run["updated_at"],
                        "display_title": run.get("display_title"),
                        "html_url": j.get("html_url") or run.get("html_url"),
                    }
                )
                break
        if out and out[-1]["conclusion"] == "success":
            break  # the current window already has a good run; the older one adds nothing
    return out


# ---- maintenance status: the evidence behind one row per workload ------------------------------------------------
# An attempt is one execution seen in a receipt: {when, outcome, event, mode, url}. outcome: success, failed, skipped,
# running. event: schedule (the clock or its chain) or on-demand. mode: Live, Read-only, Dry run or Unknown. Cadence
# (late, missing) and outcome (what the latest relevant attempt did) are kept apart; a workload is never Success from
# a missing, failed, skipped, dry-run or unreadable receipt.

SUCCESS, FAILED, DEGRADED, RUNNING, NOT_VERIFIED, NOT_DUE_STATUS, STALE = (
    "Success",
    "Failed",
    "Degraded",
    "Running",
    "Not verified",
    "Not due",
    "Stale",
)
COUNTED = ("Live", "Read-only")  # modes whose success is evidence the work happened


def all_jobs():
    doc = load()
    return doc["jobs"] + doc.get("supplemental", [])


def github_attempts(runs, job):
    """-> attempts of one workload from its workflow's run list (None when that list was unreadable)."""
    if runs.get(_source(job)) is None:
        return None
    out = []
    for r in runs[_source(job)]:
        if r.get("event") in ("push", "pull_request", "pull_request_target"):
            continue  # a code change that ran the workflow's checks is not an execution of the job
        if any(r.get(k) != v for k, v in job.get("match", {}).items()):
            continue
        if any(r.get(k) == v for k, v in job.get("exclude", {}).items()):
            continue  # another job of the same workflow (the maintenance status writer is not branch hygiene)
        status, conclusion = r.get("status"), r.get("conclusion")
        if status != "completed":
            outcome = "running"
        elif conclusion == "success":
            outcome = "success"
        elif conclusion == "cancelled" and job.get("cancel_ok"):
            continue  # the gate cancels a duplicate tick on purpose; it is not an attempt
        elif conclusion in ("failure", "timed_out", "startup_failure", "action_required"):
            outcome = "failed"
        else:
            outcome = "skipped"  # cancelled, skipped, neutral, stale: the work did not complete
        clock = job.get("events") == "any" or r.get("event") in ("schedule", "workflow_run")
        if clock:
            mode = "Live" if job["mode"] == "Mixed" else job["mode"]  # a clock start runs the live path
        else:
            mode = "Unknown" if job.get("dispatch") == "unknown" else job["mode"]  # a hand start may be a dry run
        if "dry" in str(r.get("display_title", "")).lower():
            mode = "Dry run"
        out.append(
            {
                "when": _t(r["updated_at"] if outcome != "running" and r.get("updated_at") else r["created_at"]),
                "outcome": outcome,
                "event": "schedule" if clock else "on-demand",
                "mode": mode,
                "url": r.get("html_url"),
            }
        )
    return out


def systemd_attempts(props, job):
    """-> attempts from `systemctl show <unit>.service -p Result,ExecMainStatus,ExecMainExitTimestamp,ActiveState` (a dict), or None when unread."""
    if not props:
        return None
    stamp = (props.get("ExecMainExitTimestamp") or "").strip()
    if props.get("ActiveState") in ("activating", "active"):
        return [{"when": None, "outcome": "running", "event": "schedule", "mode": job["mode"], "url": None}]  # noqa: E501
    if not stamp or stamp in ("n/a", "0"):
        return []  # the unit has never run: no receipt, not a failure
    when = _systemd_time(stamp)
    if when is None:
        return []
    ok = props.get("Result") == "success" and str(props.get("ExecMainStatus", "0")) == "0"
    mode = "Live" if job["mode"] == "Unknown" else job["mode"]
    return [{"when": when, "outcome": "success" if ok else "failed", "event": "schedule", "mode": mode, "url": None}]


def launchd_attempts(info, job):
    """-> attempts from {"exit": int or None, "when": datetime or None} (the last exit status and the log's last write), or None when unread."""
    if not info:
        return None
    if info.get("when") is None or info.get("exit") is None:
        return []
    return [
        {
            "when": info["when"],
            "outcome": "success" if info["exit"] == 0 else "failed",
            "event": "schedule",
            "mode": "Live" if job["mode"] == "Unknown" else job["mode"],
            "url": None,
        }
    ]


def cron_next(crons, now):
    """-> the next UTC time any of the `m h * * dow` crons (numbers or *) fires after `now`, or None."""
    best = None
    for text in crons or ():
        m, h, _dom, _mon, dow = text.split()
        probe = now.astimezone(dt.timezone.utc).replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
        for _ in range(8 * 24 * 60):
            if (
                (m == "*" or probe.minute == int(m))
                and (h == "*" or probe.hour == int(h))
                and (dow == "*" or (probe.weekday() + 1) % 7 == int(dow) % 7)
            ):
                best = probe if best is None or probe < best else best
                break
            probe += dt.timedelta(minutes=1)
    return best


def local_next(spec, now):
    """-> the next time a Central-time calendar slot {weekday?, hour, minute} comes, DST-correct."""
    here = now.astimezone(CT)
    for add in range(0, 9):
        day = (here + dt.timedelta(days=add)).date()
        if "weekday" in spec and (day.weekday() + 1) % 7 != spec["weekday"]:  # launchd counts Sunday as 0
            continue
        cand = dt.datetime(day.year, day.month, day.day, spec["hour"], spec["minute"], tzinfo=CT)
        if cand > here:
            return cand.astimezone(dt.timezone.utc)
    return None


def derive(job, attempts, now, cadence=None, next_expected=None):
    """-> one status row for one workload. `attempts` is None when its receipt source could not be read.
    `cadence` is the existing rule's state for a GitHub job (on time, late, missing, not due, unknown)."""
    row = {
        "key": job["key"],
        "job": job["job"],
        "runtime": job["runtime"],
        "run_status": NOT_VERIFIED,
        "mode": job["mode"],
        "last_verified": None,
        "next_expected": next_expected,
        "evidence": None,
        "result": "",
        "unread": attempts is None
        and not job.get("on_demand"),  # no receipt could be read: the writer keeps the last valid one
    }
    if job.get("on_demand") and not attempts:
        row["run_status"], row["result"] = NOT_DUE_STATUS, "On demand; no scheduled run expected."
        return row
    if attempts is None:
        row["result"] = "Receipt source unreadable; not verified."
        return row
    counted = [a for a in attempts if a["outcome"] == "success" and a["mode"] in COUNTED and a["when"]]
    if counted:
        best = max(counted, key=lambda a: a["when"])
        row["last_verified"], row["evidence"] = best["when"], best["url"]
    if job.get("on_demand"):
        row["run_status"], row["result"] = NOT_DUE_STATUS, "On demand; no scheduled run expected."
        if attempts:
            last = max(attempts, key=lambda a: a["when"] or now)
            if last["outcome"] == "failed":
                row["run_status"], row["result"] = FAILED, "Latest attempt failed."
        return row
    clock = [a for a in attempts if a["event"] == "schedule"] or attempts
    latest = max(clock, key=lambda a: a["when"] or now) if clock else None
    if latest is None and job.get("partial"):
        row["result"] = "Run history holds no clock-started run; the run path is not fully mapped, so not verified."
        return row
    if latest is None:
        row["result"] = "No receipt found yet." if cadence != MISSING else "No receipt found; expected by now."
        row["run_status"] = STALE if cadence == MISSING else (NOT_DUE_STATUS if cadence == NOT_DUE else NOT_VERIFIED)
        return row
    row["mode"] = latest["mode"] if latest["mode"] != "Unknown" else row["mode"]
    if latest["outcome"] == "running":
        row["run_status"], row["result"] = RUNNING, "Run in progress."
    elif latest["outcome"] == "failed":
        row["run_status"], row["result"] = FAILED, "Latest attempt failed."
    elif latest["outcome"] == "skipped":
        row["run_status"], row["result"] = DEGRADED, "Latest attempt was skipped or cancelled; no completion."
    elif latest["mode"] == "Dry run":
        row["run_status"], row["result"] = DEGRADED, "Latest attempt was a dry run; no live evidence."
    elif latest["mode"] not in COUNTED:
        row["run_status"], row["result"] = NOT_VERIFIED, "Latest attempt completed; mode not established."
    elif job.get("max_age") is not None and (now - latest["when"]).total_seconds() / 60 > job["max_age"]:
        row["run_status"], row["result"] = STALE, "Latest successful receipt is older than expected."
    elif cadence in (LATE, MISSING):
        row["run_status"], row["result"] = STALE, f"Latest success but the schedule reads {cadence}."
    else:
        row["run_status"], row["result"] = SUCCESS, "Latest scheduled attempt succeeded."
    return row


def summary(rows, now):
    """-> the one line the Weekly Review callout carries, from the same rows the table holds."""
    counts = {}
    for r in rows:
        counts[r["run_status"]] = counts.get(r["run_status"], 0) + 1
    order = [s for s in (SUCCESS, FAILED, DEGRADED, STALE, RUNNING, NOT_VERIFIED, NOT_DUE_STATUS) if s in counts]
    return (
        f"{len(rows)} workloads: "
        + ", ".join(f"{counts[s]} {s.lower()}" for s in order)
        + f" (as of {now.astimezone(CT).strftime('%b %-d, %-I:%M %p CT')})"
    )


def status_rows(now, runs, oracle=None, mac=None):
    """-> every maintenance row. `runs` is fetch()'s map; `oracle` maps a unit to its `systemctl show` dict (and 'next'); `mac` a label to its info."""
    oracle, mac = oracle or {}, mac or {}
    rows = []
    for job in all_jobs():
        host = job["host"].split(",")[0].strip()
        nxt = None
        if job.get("source") and job["rule"] != "unknown":
            attempts = github_attempts(runs, job)
            clock_only = {
                k: None
                if v is None
                else [r for r in v if r.get("event") not in ("push", "pull_request", "pull_request_target")]
                for k, v in runs.items()
            }
            if job.get("events") != "any" and job.get("dispatch") == "unknown":
                clock_only = {
                    k: None if v is None else [r for r in v if r.get("event") in ("schedule", "workflow_run")]
                    for k, v in clock_only.items()
                }
            cadence = state(job, clock_only, now)[0]
            if job.get("cron"):
                nxt = cron_next(job["cron"], now)
            elif job["rule"] == "weekly":
                nxt = due_slot(job, due_slot(job, now) + dt.timedelta(days=8))
        elif host == "oracle":
            props = oracle.get(job["unit"])
            attempts, cadence = systemd_attempts(props, job), None
            raw = (props or {}).get("NextElapseUSecRealtime", "")
            nxt = _systemd_time(raw)
        else:
            attempts, cadence = launchd_attempts(mac.get(job["unit"]), job), None
            nxt = local_next(job["local"], now) if job.get("local") else None
        rows.append(derive(job, attempts, now, cadence, nxt))
    return rows


def _systemd_time(text):
    """`Fri 2026-12-04 08:38:25 UTC` -> an aware datetime; anything else -> None."""
    try:
        day, clock, zone = text.split()[1:4]
        return dt.datetime.fromisoformat(f"{day}T{clock}+00:00") if zone == "UTC" else None
    except (ValueError, IndexError):
        return None


def oracle_receipts(run, jobs=None):
    """-> {unit: `systemctl show` properties} read through `run(command) -> text` (the existing ssh path); a unit it cannot read is left out."""
    out = {}
    for job in jobs or all_jobs():
        if job.get("unit", "").endswith(".timer"):
            name = job["unit"][: -len(".timer")]
            try:
                service = run(
                    f"systemctl show {name}.service -p Result -p ExecMainStatus -p ExecMainExitTimestamp -p ActiveState"
                )
                timer = run(f"systemctl show {name}.timer -p NextElapseUSecRealtime")
            except Exception:  # noqa: BLE001
                continue
            props = dict(line.split("=", 1) for line in (service + "\n" + timer).splitlines() if "=" in line)
            if props:
                out[job["unit"]] = props
    return out


def mac_receipts(run, log_time, jobs=None):
    """-> {launchd label: {"exit", "when"}}: the last exit status `launchctl list` reports and the time `log_time(label)` gives (the log's last write, or None)."""
    out = {}
    for job in jobs or all_jobs():
        label = job.get("unit", "")
        if job["host"] != "mac" or not label or job.get("on_demand"):
            continue
        try:
            listing = run("launchctl list")
        except Exception:  # noqa: BLE001
            return out
        for line in listing.splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[2] == label:
                out[label] = {
                    "exit": int(parts[1]) if parts[1].lstrip("-").isdigit() else None,
                    "when": log_time(label),
                }
    return out


def main():
    repo = os.environ.get("GITHUB_REPOSITORY") or subprocess.run(
        ["git", "remote", "get-url", "origin"], capture_output=True, text=True
    ).stdout.strip().removesuffix(".git").split("github.com")[-1].strip(":/")
    token = os.environ.get("GITHUB_TOKEN")

    def api(path):
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                **({"Authorization": f"Bearer {token}"} if token else {}),
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    now = dt.datetime.now(dt.timezone.utc)
    if (
        "--status" in sys.argv
    ):  # read-only: print each maintenance row as it would be written; nothing is sent to Notion
        host = next(
            (a.split("=", 1)[1] for a in sys.argv if a.startswith("--oracle=")), ""
        )  # the ssh target, named on the command line

        def over_ssh(command):
            done = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", host, command], capture_output=True, text=True, timeout=60
            )
            if done.returncode:
                raise OSError("unreadable")
            return done.stdout

        def log_time(label):
            plist = Path.home() / "Library/LaunchAgents" / f"{label}.plist"
            try:
                import plistlib

                logs = plistlib.loads(plist.read_bytes()).get("StandardOutPath")
                return dt.datetime.fromtimestamp(Path(logs).stat().st_mtime, dt.timezone.utc)
            except (OSError, ValueError, TypeError):
                return None

        def local(command):
            return subprocess.run(command.split(), capture_output=True, text=True, timeout=30).stdout

        rows = status_rows(
            now,
            fetch(api, all_jobs()),
            oracle_receipts(over_ssh) if host else {},
            mac_receipts(local, log_time),
        )
        for r in rows:
            print(
                " | ".join(
                    (
                        r["key"],
                        r["run_status"],
                        r["mode"],
                        r["last_verified"].astimezone(CT).strftime("%b %-d %-I:%M %p CT")
                        if r["last_verified"]
                        else "-",
                        r["next_expected"].astimezone(CT).strftime("%b %-d %-I:%M %p CT")
                        if r["next_expected"]
                        else "-",
                        r["result"],
                    )
                )
            )
        print(summary(rows, now))
        return 0
    rows = evaluate(now, fetch(api))
    print(render(rows))
    print(f"{len(rows)} jobs; late or missing: {len(late_names(rows))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
