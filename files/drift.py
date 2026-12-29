#!/usr/bin/python3 -I
"""Whether the servers still match their playbook.

  drift                   what the last check found
  drift run               check now, and say what it found; it changes nothing on the servers
  drift log               the last check's whole output, with every difference; it can show secrets
  drift forget <address>  trust a server's new host key at the next check, after it was set up anew
"""

# Root runs this, also at the end of each check, on files the unprivileged user drift wrote. Hence -I, which keeps Python
# from loading anything out of a home directory, and the care in read().

import json
import os
import re
import subprocess
import sys
import tempfile
import time

WORK = "/var/lib/drift/work"
REPORT = "/var/lib/drift/report/report.json"
METRICS = "/var/lib/monitoring/textfile/drift.prom"
LIMIT = 64 * 1024 * 1024


def read(path):
    """A file of the user drift, never through a link it may have put there."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return ""
    with os.fdopen(fd, "rb") as file:
        return file.read(LIMIT).decode("utf-8", "replace")


def clean(text):
    return "".join(c if c.isprintable() else "?" for c in str(text))[:300]


def write(path, text, mode):
    fd, new = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".drift-")
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(text)
        os.fchmod(file.fileno(), mode)
    os.replace(new, path)


def last_report():
    try:
        with open(REPORT, encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        return {}


def wanted():
    """The servers of each play, from ansible-playbook --list-hosts: "play #1", "hosts (2):", then a line for each."""
    plays = []
    listed = False
    for line in read(WORK + "/servers").splitlines():
        if re.match(r"^\s+play #\d+ ", line):
            plays.append(set())
            listed = False
        elif re.match(r"^\s+hosts \(\d+\):\s*$", line):
            listed = True
        elif listed and plays and line.startswith("      "):
            plays[-1].add(line.strip())
        else:
            listed = False
    return plays


def collect(previous):
    """What the check that just ended left. A server counts as checked only if every play that has it got to it."""
    result = {}
    if os.environ.get("SERVICE_RESULT") == "success":
        try:
            result = json.loads(read(WORK + "/result.json"))
        except ValueError:
            pass
    found = result.get("servers", {})
    noted = result.get("plays", [])
    listed = wanted()
    compared = bool(found) and bool(listed) and len(listed) == len(noted)
    # What each play has, and what it got to.
    plays = [(want | set(play["wanted"]), set(play["started"])) for want, play in zip(listed, noted)]
    # One that never began, on servers only it would have told: it could have had any.
    unknown = any(not play["begun"] and not want for want, play in zip(listed, noted))
    names = set(found).union(*listed)
    if not compared:
        # They are still there, and their alerts must not end because nobody looked.
        names |= set(previous.get("servers", {}))
    servers = {}
    for name in sorted(names):
        server = found.get(name, {})
        missed = unknown or any(name in want and name not in got for want, got in plays)
        if server.get("unreachable"):
            state = "did not answer"
        elif server.get("failed"):
            state = "failed"
        elif not compared or not server or missed or server.get("cut"):
            state = "not checked to the end" if compared and server else "not checked"
        else:
            state = "checked"
        servers[clean(name)] = {
            "state": state,
            "differences": [clean(d) for d in server.get("differences", [])],
            "problems": [clean(p) for p in server.get("problems", [])],
        }
    finished = compared and not any(s["state"].startswith("not checked") for s in servers.values())
    started = [play["name"] for play in result.get("plays", []) if play["started"]]
    now = int(time.time())
    return {
        "time": now,
        "compared": compared,
        "finished": finished,
        "last_play": clean(started[-1]) if started else "",
        "last_success": now if finished else previous.get("last_success", 0),
        "servers": servers,
    }


def metrics(report):
    def gauge(name, text, values):
        return [f"# HELP {name} {text}", f"# TYPE {name} gauge"] + [f"{name}{labels} {value}" for labels, value in values]

    def label(value):
        return '{server="' + value.replace("\\", "\\\\").replace('"', '\\"') + '"}'

    servers = report["servers"].items()
    lines = gauge("drift_last_run_timestamp_seconds", "When the last check ended.", [("", report["time"])])
    lines += gauge(
        "drift_last_success_timestamp_seconds",
        "When a check last went through the whole playbook.",
        [("", report["last_success"])],
    )
    lines += gauge(
        "drift_last_run_success",
        "Whether the last check went through the whole playbook.",
        [("", int(report["finished"]))],
    )
    lines += gauge(
        "drift_server_checked",
        "Whether the last check went through everything on this server.",
        [(label(name), int(server["state"] == "checked")) for name, server in servers],
    )
    # No 0 for a server that was not checked: nobody knows.
    lines += gauge(
        "drift_differences",
        "Tasks of the playbook that would change this server.",
        [
            (label(name), len(server["differences"]))
            for name, server in servers
            if server["state"] == "checked" or server["differences"]
        ],
    )
    return "\n".join(lines) + "\n"


def summary(report):
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(report["time"]))
    if not report["compared"]:
        return f"The check of {when} failed before it compared the servers. See why with: sudo drift log"
    if report["finished"]:
        lines = [f"Checked {when}."]
    else:
        lines = [f'Checked {when}, but not to the end: Ansible stopped in the play "{report["last_play"]}".']
    for name, server in report["servers"].items():
        count = len(server["differences"])
        differs = f"{count} difference{'s' if count != 1 else ''}"
        if server["state"] == "checked":
            lines.append(f"{name}: {differs if count else 'matches'}")
        else:
            lines.append(f"{name}: {server['state']}" + (f", {differs} before that" if count else ""))
        lines += [f"  would change: {d}" for d in server["differences"]]
        lines += [f"  failed: {p}" for p in server["problems"]]
    if any(s["differences"] or s["state"] != "checked" for s in report["servers"].values()):
        lines.append("The whole output: sudo drift log")
    return "\n".join(lines)


def show(report):
    if not report:
        print("Nothing was checked yet. Check now with: sudo drift run")
        return 1
    print(summary(report))
    good = report["finished"] and all(
        s["state"] == "checked" and not s["differences"] for s in report["servers"].values()
    )
    return 0 if good else 1


def report_check():
    report = collect(last_report())
    write(REPORT, json.dumps(report), 0o600)
    write(METRICS, metrics(report), 0o644)
    print(summary(report))
    return 0


def run_check():
    before = int(time.time())
    print("Checking. This takes as long as the playbook does.", flush=True)
    subprocess.run(["/usr/bin/systemctl", "start", "drift.service"], check=False, stderr=subprocess.DEVNULL)
    report = last_report()
    if report.get("time", 0) < before:
        print("The check did not report. See why with: journalctl -u drift.service", file=sys.stderr)
        return 1
    return show(report)


def show_log():
    try:
        latest = os.path.basename(os.readlink(WORK + "/logs/latest"))
    except OSError:
        print("drift: there is no log yet", file=sys.stderr)
        return 1
    sys.stdout.write(read(os.path.join(WORK, "logs", latest)))
    return 0


def forget(address):
    if not re.fullmatch(r"[A-Za-z0-9\[][A-Za-z0-9.:\[\]_-]*", address):
        print(f"drift: {address} is not an address", file=sys.stderr)
        return 2

    # As drift, whose file it stays: one it cannot read would make it trust any key.
    def keygen(option, **kwargs):
        command = ["/usr/bin/ssh-keygen", option, address, "-f", WORK + "/known_hosts"]
        return subprocess.run(command, check=False, user="drift", group="drift", extra_groups=[], cwd="/", **kwargs)

    if keygen("-F", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
        print(
            f"drift: no key is kept for {address}. On another port than 22 it is '[address]:port'. "
            "A key given in drift_known_hosts is changed there.",
            file=sys.stderr,
        )
        return 1
    return keygen("-R").returncode


def main(arguments):
    commands = {(): lambda: show(last_report()), ("run",): run_check, ("log",): show_log, ("report",): report_check}
    if len(arguments) == 2 and arguments[0] == "forget":
        command = lambda: forget(arguments[1])
    elif tuple(arguments) in commands:
        command = commands[tuple(arguments)]
    else:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("drift: run it with sudo", file=sys.stderr)
        return 2
    return command()


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
