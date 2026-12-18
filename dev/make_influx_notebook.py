"""Generate dev/fabric_influx_test.ipynb: python3 dev/make_influx_notebook.py dev/fabric_influx_test.ipynb

Edit the notebook here, not in the .ipynb, then regenerate. Dry-run it with dev/nbharness (see dev/README.md).
"""
import ast
import json
import sys

cells = []


def md(text):
    cells.append(("markdown", text.strip("\n")))


def code(text):
    src = text.strip("\n")
    ast.parse(src)  # fail early on syntax errors
    cells.append(("code", src))


md(r"""
# owl2 three-node test with InfluxDB on FABRIC

The last Phase 2 test in `.claude/owl2-plan.md`. Three VMs at three PTP-capable sites run `owl daemon` as a systemd
service, set up exactly as in the README's "Running as a service", and write to the self-hosted InfluxDB that the
latency dashboard uses, over the same path production will use (out through the management NIC).

Each VM probes the other two over IPv4 and IPv6, so there are 6 directions × 2 networks = 12 series. Each daemon has
three sinks:

- **a local JSONL file**, the reference copy of everything it recorded;
- **probes and stats** to a raw test bucket;
- **summaries** to a summary test bucket.

The run has three phases of `PHASE_MINUTES`: **normal**, **InfluxDB blocked** (a firewall rule on each VM drops traffic
to it, so the server itself is never touched), and **recovery**. Expected:

- measuring carries on during the outage;
- each daemon logs that delivery is failing, buffers, and logs when it delivers again;
- afterwards InfluxDB holds every record of every VM exactly once, matching the local files, with site names as tags.

Each expectation is checked automatically (PASS/FAIL), plus one row for information: how often the clock check flagged
a clock during the run, which is about the clocks rather than InfluxDB. The results (without tokens) are saved to a JSON
file. It takes
about 45 minutes: slice and PTP, then 15 minutes of test.

**Before you start**, create in InfluxDB:

- two test buckets, e.g. `owl_test_raw` and `owl_test_1m`, with a short retention (e.g. 7 days);
- a **write-only** token for both buckets, which goes to the VMs;
- a **read-only** token for both buckets, which stays in this notebook to check the results.
""")

md(r"""
## Parameters
""")

code(r"""
SLICE_NAME = "owl-influx"
SITES = [None, None, None]        # e.g. ["FIU", "UCSD", "STAR"]; None = a random PTP-capable site
IMAGE = "default_ubuntu_22"
OWL_BRANCH = "owl2"

INFLUX_URL = "https://influx.example.org:8086"   # your InfluxDB: scheme://host:port only, no path
INFLUX_ORG = "fabric"
RAW_BUCKET = "owl_test_raw"        # probes and stats
SUMMARY_BUCKET = "owl_test_1m"     # summaries

INTERVAL = 5.0                     # seconds between probes to each peer, as in production
SUMMARY_INTERVAL = 60.0
STATS_INTERVAL = 60.0
PHASE_MINUTES = 5                  # normal, InfluxDB blocked, recovery
""")

code(r"""
import csv
import datetime
import getpass
import io
import json
import os
import re
import statistics
import tempfile
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import as_completed

import pandas as pd
from fabrictestbed_extensions.fablib.fablib import FablibManager

fablib = FablibManager()
""")

md(r"""
The tokens are typed in here rather than stored in the notebook. The write token is copied to each VM as
`/etc/owl/influx-token` (root only, mode 0600); neither token is printed or saved.
""")

code(r"""
WRITE_TOKEN = getpass.getpass("Write-only token for the test buckets (goes to the VMs): ").strip()
READ_TOKEN = getpass.getpass("Read-only token for the test buckets (stays in this notebook): ").strip()
""")

md("## 1. Create the slice")

code(r"""
resources = fablib.get_resources()
chosen = [s for s in SITES if s]
for s in chosen:
    if not resources.get_ptp_capable(site_name=s):
        raise ValueError(f"{s} is not PTP-capable")
if len(chosen) < len(SITES):
    chosen += fablib.get_random_sites(count=len(SITES) - len(chosen), avoid=chosen,
                                      filter_function=lambda site: site.get("ptp_capable") is True)
SITES = chosen
print("Sites:", SITES)
""")

code(r"""
NAMES = ["owl-0", "owl-1", "owl-2"]
try:
    slice = fablib.get_slice(name=SLICE_NAME)
    print(f"Reusing slice {SLICE_NAME}")
except Exception:
    slice = fablib.new_slice(name=SLICE_NAME)
    for name, site in zip(NAMES, SITES):
        node = slice.add_node(name=name, site=site, image=IMAGE, cores=2, ram=8, disk=20)
        node.add_fabnet(net_type="IPv4")
        node.add_fabnet(net_type="IPv6")
    slice.submit()
    slice = fablib.get_slice(name=SLICE_NAME)

nodes = {name: slice.get_node(name) for name in NAMES}
""")

code(r"""
info = {}
for name, node in nodes.items():
    site = node.get_site()
    i4 = node.get_interface(network_name=f"FABNET_IPv4_{site}")
    i6 = node.get_interface(network_name=f"FABNET_IPv6_{site}")
    info[name] = {"site": site,
                  "dev4": i4.get_device_name(), "ip4": str(i4.get_ip_addr()),
                  "dev6": i6.get_device_name(), "ip6": str(i6.get_ip_addr())}
pd.DataFrame(info).T
""")

code(r"""
def run_on_all(cmd_for):
    # Run cmd_for(name) on every VM in parallel; return {name: (stdout, stderr)}.
    futures = {nodes[n].execute_thread(cmd_for(n)): n for n in nodes}
    results = {}
    for f in as_completed(futures):
        try:
            results[futures[f]] = f.result()
        except Exception as e:
            results[futures[f]] = ("", f"{type(e).__name__}: {e}")
    return {n: results[n] for n in nodes}


def show_all(results):
    for n, (out, err) in results.items():
        print(f"{n} ({info[n]['site']}):")
        print("\n".join("    " + line for line in (out + err).strip().splitlines()) or "    (no output)")
""")

md(r"""
## 2. Set up PTP

The [`fabric-testbed/ptp`](https://github.com/fabric-testbed/ptp) playbook, as in `docs/fabric.md`. 5–15 minutes.
""")

code(r"""
PTP_SETUP = r'''
sudo systemctl disable --now unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer >/dev/null 2>&1
APT="sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600"
$APT update -q >/dev/null
$APT install -y -q ansible git "linux-modules-extra-$(uname -r)" >/dev/null || echo "!!! apt-get install failed"
test -d ~/ptp || git clone -q https://github.com/fabric-testbed/ptp.git ~/ptp
cd ~/ptp/ansible && ansible-playbook --connection=local --inventory 127.0.0.1, --limit 127.0.0.1 \
    playbook_fabric_experiment_ptp.yml > ~/ptp-playbook.log 2>&1
grep -E '^127\.0\.0\.1 +:' ~/ptp-playbook.log
'''

for name, (out, err) in run_on_all(lambda n: PTP_SETUP).items():
    ok = "failed=0" in out and "!!!" not in out
    print(f"=== {name} ({info[name]['site']}): {'OK' if ok else 'FAILED, see below'}")
    print(out.strip(), err.strip())
    if not ok:
        out, _ = nodes[name].execute("grep -A4 '^fatal' ~/ptp-playbook.log | tail -n 30", quiet=True)
        print(out)
""")

md(r"""
## 3. Check the clocks

Every clock should be **synchronized** before the test. If one shows **settling**, wait half a minute and run this
cell again. (This test is about InfluxDB, but a bad clock would mark probes `ptp_ok=false` and muddy the results.)
""")

code(r"""
CHECK = "systemctl list-units --all --plain --no-legend 'phc2sys@*'; echo ---; sudo journalctl -u 'phc2sys@*' -n 40 --no-pager -o cat"

rows = []
for name, (out, err) in run_on_all(lambda n: CHECK).items():
    units, _, journal = out.partition("---")
    active = {line.split()[0].split("@", 1)[1].removesuffix(".service")
              for line in units.splitlines() if " active running " in f" {line} "}
    latest = {}  # clock -> (rms_ns, max_ns) from its last summary line
    for m in re.finditer(r"(\S+) rms +(\d+) max +(\d+)", journal):
        latest[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    for clock in ["CLOCK_REALTIME", info[name]["dev4"], info[name]["dev6"]]:
        rms, mx = latest.get(clock, (None, None))
        if clock not in active:
            state = "NOT RUNNING"
        elif mx is None:
            state = "no summary yet"
        elif mx < 10_000:
            state = "synchronized"
        else:
            state = "settling"
        rows.append({"vm": name, "site": info[name]["site"], "clock": clock,
                     "rms offset ns": rms, "max offset ns": mx, "state": state})

clocks = pd.DataFrame(rows)
if (clocks.state != "synchronized").any():
    print("!!! Not every clock is synchronized yet. Don't start the test until they are.")
clocks
""")

md(r"""
## 4. Install owl as a service

As in the README's "Running as a service": the single-file build in `/opt/owl/owl.pyz`, the unit from
`contrib/owl.service`, and the write token in `/etc/owl/influx-token`. The config comes in step 6.

It also makes each VM try IPv4 before IPv6 for servers outside FABRIC (one line in `/etc/gai.conf`; see "Writing to a
server outside FABRIC" in `docs/fabric.md`). At sites with IPv4-only management, the only IPv6 default route comes from
the FABNetv6 router and leads nowhere outside FABRIC, so each POST to InfluxDB would first hang on its IPv6 address for
the sink's whole 10 s timeout.
""")

code(r"""
INSTALL = f'''
sudo sed -i 's|^#\\s*precedence ::ffff:0:0/96\\s\\+100|precedence ::ffff:0:0/96  100|' /etc/gai.conf
grep -q '^precedence ::ffff:0:0/96' /etc/gai.conf || echo "!!! /etc/gai.conf: could not make IPv4 first"
if [ -d ~/owl ]; then git -C ~/owl pull -q; else git clone -q -b {OWL_BRANCH} https://github.com/fabric-testbed/owl.git ~/owl; fi
cd ~/owl && python3 scripts/build_pyz.py >/dev/null
sudo install -D -m 0644 dist/owl.pyz /opt/owl/owl.pyz
sudo install -m 0644 contrib/owl.service /etc/systemd/system/owl.service
python3 /opt/owl/owl.pyz --version
'''

owl_version = {n: (out + err).strip() for n, (out, err) in run_on_all(lambda n: INSTALL).items()}
for n, v in owl_version.items():
    print(f"{n}: {v}")

# The token goes up as a file (mode 0600 here and on the VM), never on a command line.
fd, token_path = tempfile.mkstemp()
try:
    with os.fdopen(fd, "w") as f:
        f.write(WRITE_TOKEN + "\n")
    for node in nodes.values():
        node.upload_file(token_path, "/tmp/owl-influx-token")
finally:
    os.remove(token_path)
show_all(run_on_all(lambda n: "sudo install -D -m 0600 /tmp/owl-influx-token /etc/owl/influx-token && "
                              "rm -f /tmp/owl-influx-token && sudo ls -l /etc/owl/influx-token"))
""")

md(r"""
## 5. Can the VMs reach InfluxDB?

Each VM resolves the InfluxDB host, reads `/health`, and writes one `owl_check` point to the raw bucket with the write
token, using Python's `urllib` just as owl's sink does, so a certificate or proxy problem shows up here. Then this
notebook reads the three points back with the read token. If this cell fails, fix it before going on: the 15-minute
test would only buffer.
""")

code(r"""
INFLUX_URL = INFLUX_URL.rstrip("/")  # "host:8086//api/v2/write" gets InfluxDB's web page, not its API
u = urllib.parse.urlsplit(INFLUX_URL)
INFLUX_HOST, INFLUX_PORT = u.hostname, u.port or (443 if u.scheme == "https" else 80)


def write_url(bucket):
    q = urllib.parse.urlencode({"org": INFLUX_ORG, "bucket": bucket, "precision": "ns"})
    return f"{INFLUX_URL}/api/v2/write?{q}"


def flux(query):
    # Run a Flux query with the read token; return the rows as dicts.
    body = json.dumps({"query": query, "dialect": {"annotations": [], "header": True}}).encode()
    req = urllib.request.Request(f"{INFLUX_URL}/api/v2/query?{urllib.parse.urlencode({'org': INFLUX_ORG})}", data=body,
                                 headers={"Authorization": f"Token {READ_TOKEN}", "Content-Type": "application/json",
                                          "Accept": "application/csv"}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        kind, text = resp.headers.get("Content-Type", ""), resp.read().decode()
    if "csv" not in kind:
        raise RuntimeError(f"the query got {kind or 'no content type'}, not CSV: is INFLUX_URL InfluxDB's API? "
                           f"It starts: {text[:120]!r}")
    rows, header = [], None
    for line in csv.reader(io.StringIO(text)):
        if not any(line):  # a blank line ends a table; the next line is a new header
            header = None
        elif header is None:
            header = line
        else:
            rows.append(dict(zip(header, line)))
    return rows


def reach_cmd(name):
    return ("getent ahosts " + INFLUX_HOST + " | awk '{print \"ADDR\", $1}' | sort -u; "
            "sudo python3 - <<'EOF'\n"
            "import json, time, urllib.request\n"
            "try:\n"
            f"    text = urllib.request.urlopen({INFLUX_URL + '/health'!r}, timeout=15).read().decode()\n"
            "    try:\n"
            "        h = json.loads(text)\n"
            "        print('HEALTH', h.get('status'), h.get('name'), h.get('version'))\n"
            "    except ValueError:\n"
            "        print('HEALTH not InfluxDB (no JSON):', text[:80])\n"
            "    token = open('/etc/owl/influx-token').read().strip()\n"
            f"    line = 'owl_check,src_label={info[name]['site']} ok=1i %d' % time.time_ns()\n"
            f"    req = urllib.request.Request({write_url(RAW_BUCKET)!r}, data=line.encode(), method='POST',\n"
            "                                 headers={'Authorization': 'Token ' + token})\n"
            "    status = urllib.request.urlopen(req, timeout=15).status\n"
            "    print('WRITE', status, 'stored' if status == 204 else '(InfluxDB answers 204: this is something else)')\n"
            "except Exception as e:\n"
            "    print('ERROR', type(e).__name__, e)\n"
            "EOF")


check_start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)
show_all(run_on_all(reach_cmd))
time.sleep(2)
seen = flux(f'from(bucket: "{RAW_BUCKET}") |> range(start: {check_start.strftime("%Y-%m-%dT%H:%M:%SZ")}) '
            f'|> filter(fn: (r) => r._measurement == "owl_check") |> group(columns: ["src_label"]) |> count()')
found = sorted(r["src_label"] for r in seen)
print(f"\nRead back with the read token: owl_check points from {found}")
if found != sorted(info[n]["site"] for n in NAMES):
    print("!!! Not every VM's point arrived. Check the HEALTH and WRITE lines above, the bucket names and the tokens.")
    print("    HEALTH should say 'pass influxdb <version>' and WRITE should be 204. If not, INFLUX_URL reaches something")
    print("    else: it should be only scheme://host:port, not a URL copied from the UI's address bar.")
""")

md(r"""
## 6. The test

`run_test()` writes each VM's config, starts the service, and then runs the phases, printing progress every minute:

1. **normal** for `PHASE_MINUTES`;
2. **InfluxDB blocked**: on every VM, an `iptables`/`ip6tables` rule drops traffic to the InfluxDB host's addresses
   (as the VM resolves them) and port;
3. **recovery**: the rules are removed. The sink retries with backoff of up to 60 s, so delivery resumes within a
   minute.

Then it stops the services (which writes the final summaries and stats and delivers them) and collects each VM's
journal and JSONL file. If anything fails or you interrupt it, the firewall rules are still removed.
""")

code(r"""
OWL_START = "sudo systemctl daemon-reload && sudo systemctl enable -q owl && sudo systemctl restart owl"
OWL_STOP = "sudo systemctl stop owl"


def journal_cmd(since_s):
    return f"sudo journalctl -u owl --no-pager -o short-iso --since @{int(since_s)}"


def config(name):
    peers = [{"addr": info[o][k], "label": info[o]["site"]} for o in NAMES if o != name for k in ("ip4", "ip6")]
    http = {"type": "http-lineprotocol", "token_file": "/etc/owl/influx-token"}
    return {"label": info[name]["site"], "peers": peers, "clock": "hw",
            "ifaces": sorted({info[name]["dev4"], info[name]["dev6"]}),
            "interval": INTERVAL, "timeout": 2.0, "summary_interval": SUMMARY_INTERVAL, "stats_interval": STATS_INTERVAL,
            "sinks": [{"type": "jsonl", "path": "/var/log/owl/owl.jsonl"},
                      dict(http, url=write_url(RAW_BUCKET), records=["probe", "stats"]),
                      dict(http, url=write_url(SUMMARY_BUCKET), records=["summary"])]}


def start_cmd(name):
    return (OWL_STOP + "; sudo rm -f /var/log/owl/owl.jsonl; sudo install -d -m 0755 /etc/owl && "
            f"sudo tee /etc/owl/owl.json > /dev/null <<'EOF'\n{json.dumps(config(name), indent=1)}\nEOF\n"
            "sudo chmod 0640 /etc/owl/owl.json && " + OWL_START + "; sleep 3; " + journal_cmd(time.time() - 10))


FIREWALL = ("for a in $(getent ahosts " + INFLUX_HOST + " | awk '{print $1}' | sort -u); do "
            "case $a in *:*) t=ip6tables;; *) t=iptables;; esac; "
            "ACTION; done")
BLOCK = FIREWALL.replace("ACTION", f"sudo $t -I OUTPUT -d $a -p tcp --dport {INFLUX_PORT} -j DROP && echo blocked $a")
UNBLOCK = FIREWALL.replace("ACTION", f"while sudo $t -D OUTPUT -d $a -p tcp --dport {INFLUX_PORT} -j DROP 2>/dev/null; "
                                     "do echo unblocked $a; done")


def wait(minutes, label):
    end = time.time() + minutes * 60
    while time.time() < end:
        time.sleep(min(60, end - time.time()))
        print(f"  {label}: {round((minutes * 60 - max(0, end - time.time())) / 60, 1):g}/{minutes:g} min", flush=True)


def run_test():
    run = {"events": {}, "logs": {}, "records": []}
    ev = run["events"]
    started = time.time()
    print("Starting the services")
    show_all(run_on_all(start_cmd))
    ev["start_ns"] = time.time_ns()
    blocked = False
    try:
        wait(PHASE_MINUTES, "normal")
        print("Blocking InfluxDB on every VM")
        blocked = True
        show_all(run_on_all(lambda n: BLOCK))
        ev["block_ns"] = time.time_ns()
        wait(PHASE_MINUTES, "InfluxDB blocked")
        print("Unblocking")
        show_all(run_on_all(lambda n: UNBLOCK))
        blocked = False
        ev["unblock_ns"] = time.time_ns()
        wait(PHASE_MINUTES, "recovery")
    finally:
        if blocked:
            show_all(run_on_all(lambda n: UNBLOCK))
            print("!!! stopped early; the firewall rules are removed")
        print("Stopping the services and collecting")
        ev["stop_ns"] = time.time_ns()
        collected = run_on_all(lambda n: OWL_STOP + "; echo =====JOURNAL=====; " + journal_cmd(started - 10) +
                                         "; echo =====JSONL=====; sudo cat /var/log/owl/owl.jsonl")
        for n, (out, err) in collected.items():
            journal, _, jsonl = out.partition("=====JOURNAL=====\n")[2].partition("=====JSONL=====\n")
            run["logs"][n] = journal.strip()
            run["records"] += [dict(json.loads(line), vm=n) for line in jsonl.splitlines() if line.startswith("{")]
    print(f"Collected {len(run['records'])} records")
    return run


run = run_test()
""")

md(r"""
## 7. Results

What the daemons recorded (their local files), what their logs say about delivery, and what InfluxDB holds.
""")

code(r"""
ev = run["events"]
recs = run["records"]
probes = [r for r in recs if r["type"] == "probe"]
stats = sorted((r for r in recs if r["type"] == "stats"), key=lambda r: r["time_ns"])


def phase(t_ns):
    if t_ns < ev.get("block_ns", float("inf")):
        return "1 normal"
    if t_ns < ev.get("unblock_ns", float("inf")):
        return "2 InfluxDB blocked"
    return "3 recovery"


def series(r):
    return f"{r['src_label']}→{r['dst_label']} IPv{r['af']}"


rows = []
for s in sorted({series(r) for r in probes}):
    row = {"series": s}
    for p in ("1 normal", "2 InfluxDB blocked", "3 recovery"):
        rs = [r for r in probes if series(r) == s and phase(r["time_ns"]) == p]
        row[p] = f"{sum(r['status'] == 'ok' for r in rs)}/{len(rs)} ok"
    ok = [r["owl_ns"] / 1e6 for r in probes if series(r) == s and r["status"] == "ok"]
    row["owl median ms"] = round(statistics.median(ok), 3) if ok else None
    row["ptp_ok false"] = sum(r.get("ptp_ok") is False for r in probes if series(r) == s)
    rows.append(row)
display(pd.DataFrame(rows))

t0 = ev["start_ns"]
display(pd.DataFrame([{"vm": r["vm"], "site": r["src_label"], "min": round((r["time_ns"] - t0) / 6e10, 1),
                       "phase": phase(r["time_ns"]), "sent": r["sent"], "ok": r["ok"],
                       "sink_buffered": r.get("sink_buffered"), "sink_failed_posts": r.get("sink_failed_posts"),
                       "sink_dropped": r.get("sink_dropped")} for r in stats]))

for n, log in run["logs"].items():
    print(f"{n} ({info[n]['site']}) journal, http sink and clock check lines:")
    print("\n".join("    " + line for line in log.splitlines() if "http sink" in line or "clock check" in line
                    or "started" in line or "stopped" in line) or "    (none)")
""")

code(r"""
def rfc3339(ns):
    return datetime.datetime.fromtimestamp(ns / 1e9, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


times = [r["time_ns"] for r in recs]
RANGE = f"range(start: {rfc3339(min(times) - 120 * 10**9)}, stop: {rfc3339(max(times) + 120 * 10**9)})"


def influx_counts(bucket, measurement, field, by):
    cols = ", ".join(f'"{c}"' for c in by)
    rows = flux(f'from(bucket: "{bucket}") |> {RANGE} '
                f'|> filter(fn: (r) => r._measurement == "{measurement}" and r._field == "{field}") '
                f'|> group(columns: [{cols}]) |> count()')
    return Counter({tuple(r[c] for c in by): int(r["_value"]) for r in rows})


def local_counts(kind, by):
    return Counter(tuple(str(r[c]) for c in by) for r in recs if r["type"] == kind)


COMPARE = [  # what, bucket, measurement, a field every record of that kind has, grouped by
    ("probe", RAW_BUCKET, "owl", "seq", ["src_label", "dst_label", "af", "status"], "probe"),
    ("summary", SUMMARY_BUCKET, "owl_summary", "sent", ["src_label", "dst_label", "af"], "summary"),
    ("stats", RAW_BUCKET, "owl_stats", "uptime_s", ["src_label"], "stats"),
]
compare_rows, compared = [], {}
for what, bucket, meas, field, by, kind in COMPARE:
    mine, theirs = local_counts(kind, by), influx_counts(bucket, meas, field, by)
    compared[what] = (mine, theirs)
    for key in sorted(set(mine) | set(theirs)):
        compare_rows.append({"what": what, "series": " ".join(key), "local files": mine.get(key, 0),
                             "InfluxDB": theirs.get(key, 0), "match": mine.get(key, 0) == theirs.get(key, 0)})
misrouted = {f"{meas} in {bucket}": sum(influx_counts(bucket, meas, field, by).values())
             for bucket, meas, field, by in ((RAW_BUCKET, "owl_summary", "sent", ["src_label"]),
                                             (SUMMARY_BUCKET, "owl", "seq", ["src_label"]),
                                             (SUMMARY_BUCKET, "owl_stats", "uptime_s", ["src_label"]))}
print("Records in the wrong bucket (expected 0):", misrouted)
pd.DataFrame(compare_rows)
""")

code(r"""
class Checks:
    def __init__(self):
        self.rows = []

    def add(self, expected, passed, detail=""):
        # passed=None: a row for information, not a check
        result = "INFO" if passed is None else "PASS" if passed else "FAIL"
        self.rows.append({"expected": expected, "result": result, "detail": detail})

    def summary(self):
        tested = [r for r in self.rows if r["result"] != "INFO"]
        return f"{sum(r['result'] == 'PASS' for r in tested)} of {len(tested)} checks passed"


c = Checks()
sites = sorted(info[n]["site"] for n in NAMES)
want = {f"{a}→{b} IPv{af}" for a in sites for b in sites if a != b for af in (4, 6)}
got = {series(r) for r in probes}
c.add("all 6 directions × IPv4/IPv6 measured", got == want, f"{len(got & want)} of {len(want)} series"
      + (f"; missing {sorted(want - got)}" if want - got else ""))

by_phase = {p: [r for r in probes if phase(r["time_ns"]) == p] for p in ("1 normal", "2 InfluxDB blocked", "3 recovery")}
frac = {p: sum(r["status"] == "ok" for r in rs) / len(rs) if rs else 0 for p, rs in by_phase.items()}
c.add("measuring unaffected by the outage (≥ 98% ok in every phase)", all(v >= 0.98 for v in frac.values()),
      ", ".join(f"{p}: {v:.1%} of {len(by_phase[p])}" for p, v in frac.items()))
# For information: brief excursions past the clock check's limit happen and are flagged as designed. The verdict is
# per VM, so every probe to or from that VM is flagged while it lasts. (A lost probe has no clock verdict.)
answered = [r for r in probes if r["status"] == "ok"]
flagged = sum(r.get("ptp_ok") is False for r in answered)
unchecked = sum(r.get("ptp_ok") is None for r in answered)
excursions = {n: run["logs"].get(n, "").count("NOT SYNCHRONIZED") for n in NAMES}
c.add("clock check during the run (for information)", None,
      f"{flagged} of {len(answered)} answered probes marked ptp_ok=false"
      + (f", {unchecked} without a clock verdict" if unchecked else "")
      + f"; NOT SYNCHRONIZED logged {excursions}")

for n in NAMES:
    log = run["logs"].get(n, "")
    failing, again = log.find("delivery failing"), log.find("delivering again")
    line = next((x for x in log.splitlines() if "delivering again" in x), "")
    c.add(f"{n}: log shows delivery failing, then delivering again", 0 <= failing < again,
          line.split("owl daemon: ", 1)[-1] or "no 'delivering again' line")

DRAIN_S = 90  # after unblocking: a retry within 60 s (the longest backoff), plus a 10 s request timeout and slack
for n in NAMES:
    mine = [r for r in stats if r["vm"] == n]
    normal = [r.get("sink_buffered", 0) for r in mine if phase(r["time_ns"]) == "1 normal"]
    during = [r.get("sink_buffered", 0) for r in mine if phase(r["time_ns"]) == "2 InfluxDB blocked"]
    late = [r for r in mine if ev.get("unblock_ns", 0) + DRAIN_S * 10**9 <= r["time_ns"] < ev["stop_ns"]]
    c.add(f"{n}: backlog grew while blocked, drained after, nothing dropped",
          bool(during) and max(during) > max(normal, default=0) and bool(late)
          and late[-1].get("sink_buffered", 1) <= max(normal, default=0) + 10
          and all(r.get("sink_dropped", 1) == 0 for r in mine),
          f"buffered: normal {normal}, blocked {during}, after {[r.get('sink_buffered') for r in late]}; "
          f"failed posts {mine[-1].get('sink_failed_posts') if mine else None}; "
          f"dropped {max((r.get('sink_dropped', 0) for r in mine), default=None)}")

for what, (mine, theirs) in compared.items():
    bad = sorted(k for k in set(mine) | set(theirs) if mine.get(k, 0) != theirs.get(k, 0))
    c.add(f"every {what} record in InfluxDB exactly once (counts match the local files)",
          bool(mine) and not bad, f"{sum(theirs.values())} in InfluxDB, {sum(mine.values())} local"
          + (f"; differ: {[' '.join(k) for k in bad[:4]]}" if bad else ""))
c.add("each kind of record only in its own bucket", not any(misrouted.values()), str(misrouted))
labels = sorted({k[0] for k in compared["probe"][1]})
c.add("site names as src_label tags in InfluxDB", labels == sites, str(labels))

checks = pd.DataFrame(c.rows)
print(c.summary())
with pd.option_context("display.max_colwidth", 200):
    display(checks)
""")

md("## 8. Save")

code(r"""
stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
fname = f"owl2_influx_{'_'.join(sites)}_{stamp}.json"
saved = {"info": info, "owl_version": owl_version,
         "params": {"INFLUX_URL": INFLUX_URL, "INFLUX_ORG": INFLUX_ORG, "RAW_BUCKET": RAW_BUCKET,
                    "SUMMARY_BUCKET": SUMMARY_BUCKET, "INTERVAL": INTERVAL, "SUMMARY_INTERVAL": SUMMARY_INTERVAL,
                    "STATS_INTERVAL": STATS_INTERVAL, "PHASE_MINUTES": PHASE_MINUTES},
         "events": run["events"], "logs": run["logs"], "records": run["records"],
         "comparison": compare_rows, "misrouted": misrouted, "checks": c.rows}
with open(fname, "w") as f:
    json.dump(saved, f)
print(f"Saved {fname} ({os.path.getsize(fname) // 1024} KB, no tokens). {c.summary()}.")
""")

md(r"""
## Clean up

Stops and disables the service, removes any leftover firewall rule and the token file. The test data stays in the
test buckets until their retention removes it. To run the test again on the same slice afterwards, rerun step 4 first:
it puts the token back. Set `DELETE_SLICE = True` to delete the VMs.
""")

code(r"""
show_all(run_on_all(lambda n: OWL_STOP + "; sudo systemctl disable -q owl; " + UNBLOCK +
                              "; sudo rm -f /etc/owl/influx-token; echo cleaned up"))

DELETE_SLICE = False
if DELETE_SLICE:
    slice.delete()
    print("Slice deleted")
""")


def to_nb(cells):
    nb_cells = []
    for i, (kind, src) in enumerate(cells):
        lines = src.splitlines(keepends=True)
        cell = {"cell_type": kind, "id": f"cell-{i}", "metadata": {}, "source": lines}
        if kind == "code":
            cell.update({"execution_count": None, "outputs": []})
        nb_cells.append(cell)
    return {
        "cells": nb_cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3 (ipykernel)", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


with open(sys.argv[1], "w") as f:
    json.dump(to_nb(cells), f, indent=1, ensure_ascii=False)
    f.write("\n")
print(f"wrote {sys.argv[1]} ({len(cells)} cells)")
