"""Generate dev/fabric_bad_clock_test.ipynb: python3 dev/make_bad_clock_notebook.py dev/fabric_bad_clock_test.ipynb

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
# owl2 bad-clock test on FABRIC

`owl daemon` checks its own clock every few seconds and marks its data `ptp_ok=false` when the clock is wrong. It
also tells its peers, so their probes to it are marked too. On FABRIC this has only been seen with healthy clocks.
This notebook breaks a clock on purpose and checks that the whole chain reacts (Phase 2 of `.claude/owl2-plan.md`).

Two VMs at two PTP-capable sites run `owl daemon` in hw mode, probing each other over IPv4 and IPv6 once a second.
Each part has three phases of `PHASE_SECONDS`: **baseline**, **fault**, **recovery**.

- **Part 1, NIC clock:** owl-1's IPv4 NIC clock is moved 1 ms ahead (after stopping the `phc2sys` service that
  would correct it). Expected: owl-1 logs NOT SYNCHRONIZED; probes from owl-1 *and* owl-0's probes to owl-1 are marked
  `ptp_ok=false`, on both networks; IPv4 latencies shift by +1 ms one way and −1 ms the other, IPv6 doesn't move;
  everything returns to normal once `phc2sys` is restarted.
- **Part 2, system clock:** owl-1's system clock is moved 1 ms ahead instead. hw timestamps don't use the system
  clock, so nothing should be flagged and no latency should change.

Each expectation is checked automatically (PASS/FAIL), and everything is saved to a JSON file to share. It takes about
30 minutes, most of it creating the slice and setting up PTP. The last cell restarts every `phc2sys` service, so no VM
is left with a broken clock.
""")

md(r"""
## Parameters

Leave `SITES` as `[None, None]` to pick two random PTP-capable sites, or name two, e.g. `["FIU", "UCSD"]`.
""")

code(r"""
SLICE_NAME = "owl-badclock"
SITES = [None, None]          # e.g. ["FIU", "UCSD"]; None = a random PTP-capable site
IMAGE = "default_ubuntu_22"
OWL_BRANCH = "owl2"
PHASE_SECONDS = 40            # length of each phase: baseline, fault, recovery
STEP_S = 0.001                # how far the clock is moved (seconds)
""")

code(r"""
import datetime
import json
import os
import re
import statistics
import time
from concurrent.futures import as_completed

import pandas as pd
from fabrictestbed_extensions.fablib.fablib import FablibManager

fablib = FablibManager()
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
NAMES = ["owl-0", "owl-1"]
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
A, B = NAMES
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

Every clock must be **synchronized** before the test, or the baseline is already bad. If one shows **settling**, wait
half a minute and run this cell again.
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

md("## 4. Install owl")

code(r"""
INSTALL = f'''
if [ -d ~/owl ]; then git -C ~/owl pull -q; else git clone -q -b {OWL_BRANCH} https://github.com/fabric-testbed/owl.git ~/owl; fi
cd ~/owl && python3 scripts/build_pyz.py >/dev/null && sudo install -m 755 dist/owl.pyz /usr/local/bin/owl
owl --version
'''

owl_version = {}
for name, (out, err) in run_on_all(lambda n: INSTALL).items():
    owl_version[name] = out.strip()
    print(f"{name}: {out.strip()} {err.strip()}")
""")

md(r"""
## 5. The test

`owl-1` is the VM whose clock gets broken. The helpers below:

- **`offsets(vm)`** measures each of the VM's clocks against `/dev/ptp_kvm`, the same way the daemon's clock check does.
  This is the independent proof that a fault was really there. Shown as clock − `ptp_kvm`, so a clock that is ahead is
  positive.
- **`run_part(...)`** starts both daemons (port 49005, one probe per second to each address, clock check every 5 s,
  summaries every 10 s), runs the three phases, then stops the daemons (which flushes the final summaries) and
  collects their logs and records. If anything fails or you interrupt it, it still restores the clock.
- **`analyze(...)`** sorts the probes into phases by send time and checks the expectations. Probes sent within
  `SETTLE_S` of a change are shown separately and not checked: the clock check runs every 5 s, `phc2sys` needs a moment
  after a restart, and a probe's result can arrive up to 2 s after it was sent.
""")

code(r"""
FAULT_VM = B
FAULT_IFACE = info[B]["dev4"]   # part 1 breaks this NIC's clock
SETTLE_S = 15                   # probes this soon after a change aren't checked
TOL_US = 50                     # a latency or clock counts as unchanged within this
DAEMON = {"interval": 1.0, "timeout": 2.0, "clock_check_interval": 5.0,
          "summary_interval": 10.0, "stats_interval": 20.0}
STOP_DAEMON = ("sudo pkill -TERM -f '^python3 .*owl daemon'; "
               "for i in $(seq 40); do pgrep -f '^python3 .*owl daemon' >/dev/null || break; sleep 0.25; done; ")


def offsets_cmd(name):
    ifaces = sorted({info[name]["dev4"], info[name]["dev6"]})
    return ("cd ~/owl && sudo python3 - <<'EOF'\n"
            "import os\n"
            "from owl.clockcheck import CLOCK_REALTIME, _fd_clock_id, measure_offset\n"
            "from owl.sockets import phc_index\n"
            "ref = _fd_clock_id(os.open('/dev/ptp_kvm', os.O_RDONLY))\n"
            "clocks = [('CLOCK_REALTIME', CLOCK_REALTIME)]\n"
            f"for i in {ifaces!r}:\n"
            "    clocks.append((i, _fd_clock_id(os.open('/dev/ptp%d' % phc_index(i), os.O_RDONLY))))\n"
            "for name, clk in clocks:\n"
            "    print('OFFSET', name, -measure_offset(ref, clk))\n"
            "EOF")


def offsets(name):
    # Each clock minus ptp_kvm, in ns, measured now.
    out, err = nodes[name].execute(offsets_cmd(name), quiet=True)
    found = {m.group(1): int(m.group(2)) for m in re.finditer(r"^OFFSET (\S+) (-?\d+)$", out, re.M)}
    if not found:
        print(f"  !!! could not measure {name}'s clocks: {err.strip()[-300:]}")
    return found


def daemon_cmd(name, tag):
    other = B if name == A else A
    cfg = {"label": name,
           "peers": [{"addr": info[other]["ip4"], "label": other}, {"addr": info[other]["ip6"], "label": other}],
           "clock": "hw", "ifaces": sorted({info[name]["dev4"], info[name]["dev6"]}), **DAEMON,
           "sinks": [{"type": "jsonl", "path": f"/tmp/owl-bc-{tag}.jsonl"}]}
    return (STOP_DAEMON + f"sudo rm -f /tmp/owl-bc-{tag}.*; "
            f"cat > /tmp/owl-bc-{tag}.json <<'EOF'\n{json.dumps(cfg, indent=1)}\nEOF\n"
            f"owl daemon -c /tmp/owl-bc-{tag}.json --check && "
            f"(sudo setsid nohup owl daemon -c /tmp/owl-bc-{tag}.json > /dev/null 2> /tmp/owl-bc-{tag}.log < /dev/null &); "
            f"sleep 2; cat /tmp/owl-bc-{tag}.log")


def collect_cmd(tag):
    return STOP_DAEMON + f"echo =====LOG=====; cat /tmp/owl-bc-{tag}.log; echo =====JSONL=====; cat /tmp/owl-bc-{tag}.jsonl"


def run_part(tag, break_cmd, fix_cmd):
    part = {"tag": tag, "break": break_cmd, "fix": fix_cmd, "offsets": {}, "events": {}}
    print(f"{tag}: starting the daemons")
    for n, (out, err) in run_on_all(lambda n: daemon_cmd(n, tag)).items():
        print(f"  {n}: " + "\n      ".join((out + err).strip().splitlines()))
    fixed = False
    try:
        print(f"  baseline, {PHASE_SECONDS} s")
        time.sleep(PHASE_SECONDS)
        part["offsets"]["baseline"] = offsets(FAULT_VM)
        out, err = nodes[FAULT_VM].execute(f"date +%s%N; {break_cmd}", quiet=True)
        part["events"]["fault_ns"] = int(out.split()[0])
        print(f"  fault on {FAULT_VM}: {break_cmd}\n    {' '.join(out.split()[1:])} {err.strip()}")
        time.sleep(PHASE_SECONDS / 2)
        part["offsets"]["fault"] = offsets(FAULT_VM)
        time.sleep(PHASE_SECONDS / 2)
        out, err = nodes[FAULT_VM].execute(f"date +%s%N; {fix_cmd}", quiet=True)
        fixed = True
        part["events"]["fix_ns"] = int(out.split()[0])
        print(f"  fixed: {fix_cmd} {err.strip()}\n  recovery, {PHASE_SECONDS} s")
        time.sleep(PHASE_SECONDS)
        part["offsets"]["recovery"] = offsets(FAULT_VM)
    finally:
        if not fixed:
            nodes[FAULT_VM].execute(fix_cmd, quiet=True)
            print(f"  !!! stopped early; ran: {fix_cmd}")
        part["logs"], part["records"] = {}, []
        for n, (out, err) in run_on_all(lambda n: collect_cmd(tag)).items():
            log, _, jsonl = out.partition("=====LOG=====\n")[2].partition("=====JSONL=====\n")
            part["logs"][n] = log.strip()
            part["records"] += [dict(json.loads(line), vm=n) for line in jsonl.splitlines() if line.startswith("{")]
    print(f"  collected {len(part['records'])} records")
    return part
""")

code(r"""
PHASES = ["1 baseline", "2 fault, settling", "3 fault", "4 recovery, settling", "5 recovered"]


def phase_of(t_ns, ev):
    settle = SETTLE_S * 1e9
    if t_ns < ev["fault_ns"]:
        return PHASES[0]
    if t_ns < ev["fault_ns"] + settle:
        return PHASES[1]
    if t_ns < ev["fix_ns"]:
        return PHASES[2]
    if t_ns < ev["fix_ns"] + settle:
        return PHASES[3]
    return PHASES[4]


def direction(r):
    return f"{r['src_label']}→{r['dst_label']} IPv{r['af']}"


def probes_by_phase(part):
    out = {p: [] for p in PHASES}
    for r in part["records"]:
        if r["type"] == "probe":
            out[phase_of(r["time_ns"], part["events"])].append(r)
    return out


def median_owl_us(records):
    v = [r["owl_ns"] / 1000 for r in records if r["status"] == "ok"]
    return statistics.median(v) if v else None


def shifts_us(by_phase):
    # Median one-way latency during the fault minus during the baseline, per direction.
    out = {}
    for d in sorted({direction(r) for r in by_phase[PHASES[0]]}):
        before = median_owl_us([r for r in by_phase[PHASES[0]] if direction(r) == d])
        during = median_owl_us([r for r in by_phase[PHASES[2]] if direction(r) == d])
        out[d] = None if before is None or during is None else during - before
    return out


def phase_table(by_phase):
    rows = []
    for p in PHASES:
        for d in sorted({direction(r) for r in by_phase[p]}):
            rs = [r for r in by_phase[p] if direction(r) == d]
            rows.append({"phase": p, "direction": d, "probes": len(rs),
                         "ok": sum(r["status"] == "ok" for r in rs),
                         "ptp_ok true": sum(r.get("ptp_ok") is True for r in rs),
                         "ptp_ok false": sum(r.get("ptp_ok") is False for r in rs),
                         "unknown": sum(r.get("ptp_ok") is None for r in rs),
                         "local false": sum(r.get("local_clock_ok") is False for r in rs),
                         "remote false": sum(r.get("remote_clock_ok") is False for r in rs),
                         "owl median ms": None if median_owl_us(rs) is None else round(median_owl_us(rs) / 1000, 4)})
    return pd.DataFrame(rows)


def offsets_table(part):
    rows = {phase: {clock: round(ns / 1000, 2) for clock, ns in o.items()} for phase, o in part["offsets"].items()}
    return pd.DataFrame(rows).rename_axis(f"{FAULT_VM}: clock − ptp_kvm, µs")


def offset_change_ns(part, clock):
    o = part["offsets"]
    if clock in o.get("baseline", {}) and clock in o.get("fault", {}):
        return o["fault"][clock] - o["baseline"][clock]
    return None


def timing(part):
    # When the first probe was marked bad after the fault, and the last one after the fix.
    ev = part["events"]
    bad = sorted(r["time_ns"] for r in part["records"] if r["type"] == "probe" and r.get("ptp_ok") is False)
    after_fault = [t for t in bad if t >= ev["fault_ns"]]
    first = f"{(after_fault[0] - ev['fault_ns']) / 1e9:.1f} s after the fault" if after_fault else "none"
    last = f"{(bad[-1] - ev['fix_ns']) / 1e9:+.1f} s from the fix" if bad else "none"
    return f"first probe marked bad: {first}; last: {last}"


def summary_table(part):
    rows = [{"vm": r["vm"], "window": datetime.datetime.fromtimestamp(r["time_ns"] / 1e9, datetime.timezone.utc).strftime("%H:%M:%S"),
             "direction": direction(r), "sent": r["sent"], "ok": r["ok"], "ptp_bad": r["ptp_bad"], "ptp_ok": r.get("ptp_ok")}
            for r in part["records"] if r["type"] == "summary"]
    return pd.DataFrame(rows)


class Checks:
    def __init__(self):
        self.rows = []

    def add(self, expected, passed, detail=""):
        self.rows.append({"expected": expected, "result": "PASS" if passed else "FAIL", "detail": detail})

    def table(self):
        return pd.DataFrame(self.rows)


def count_ptp(rs):
    return (f"{len(rs)} probes: {sum(r.get('ptp_ok') is True for r in rs)} true, "
            f"{sum(r.get('ptp_ok') is False for r in rs)} false, {sum(r.get('ptp_ok') is None for r in rs)} unknown")


def check_shift(c, shifts, d, expected_us, why):
    s = shifts.get(d)
    c.add(f"{d}: latency {why}", s is not None and abs(s - expected_us) <= TOL_US,
          "no data" if s is None else f"moved {s:+.1f} µs, expected {expected_us:+.1f} µs ± {TOL_US}")


def analyze_nic(part):
    c, by_phase, logs = Checks(), probes_by_phase(part), part["logs"]
    log_b = logs.get(B, "")
    bad_at = log_b.find("NOT SYNCHRONIZED")
    c.add(f"{B}'s log: NOT SYNCHRONIZED, then OK again", bad_at >= 0 and log_b.find("clock check: OK", bad_at) > 0,
          next((line for line in log_b.splitlines() if "NOT SYNCHRONIZED" in line), "no NOT SYNCHRONIZED line"))
    c.add(f"{A}'s log: never NOT SYNCHRONIZED", "NOT SYNCHRONIZED" not in logs.get(A, ""))

    base, fault, rec = by_phase[PHASES[0]], by_phase[PHASES[2]], by_phase[PHASES[4]]
    c.add("baseline: every probe ptp_ok=true", bool(base) and all(r.get("ptp_ok") is True for r in base), count_ptp(base))
    own = [r for r in fault if r["src_label"] == B]
    c.add(f"fault: {B}'s own probes local_clock_ok=false and ptp_ok=false, IPv4 and IPv6",
          {r["af"] for r in own} == {4, 6} and all(r.get("local_clock_ok") is False and r.get("ptp_ok") is False for r in own),
          count_ptp(own))
    to_b = [r for r in fault if r["src_label"] == A and r["status"] == "ok"]
    c.add(f"fault: {A}'s probes to {B} remote_clock_ok=false and ptp_ok=false, IPv4 and IPv6",
          {r["af"] for r in to_b} == {4, 6} and all(r.get("remote_clock_ok") is False and r.get("ptp_ok") is False for r in to_b),
          count_ptp(to_b))
    c.add("recovered: every probe ptp_ok=true", bool(rec) and all(r.get("ptp_ok") is True for r in rec), count_ptp(rec))

    stats_b = [r for r in part["records"] if r["type"] == "stats" and r["vm"] == B
               and part["events"]["fault_ns"] + SETTLE_S * 1e9 <= r["time_ns"] < part["events"]["fix_ns"]]
    c.add(f"{B}'s stats during the fault: clock_ok=false, clock_offset_ns about −{STEP_S * 1e6:g} µs (ptp_kvm − clock)",
          any(r.get("clock_ok") is False and abs(r.get("clock_offset_ns", 0) + STEP_S * 1e9) <= TOL_US * 1000 for r in stats_b),
          "; ".join(f"clock_ok={r.get('clock_ok')} clock_offset_ns={r.get('clock_offset_ns')}" for r in stats_b) or "no stats record in the fault phase")
    sums = [r for r in part["records"] if r["type"] == "summary"]
    c.add("some summaries: ptp_ok=false with ptp_bad > 0", any(r.get("ptp_ok") is False and r["ptp_bad"] > 0 for r in sums),
          f"{sum(r.get('ptp_ok') is False for r in sums)} of {len(sums)} summaries")

    moved = offset_change_ns(part, FAULT_IFACE)
    c.add(f"{B}'s {FAULT_IFACE} clock really moved by {STEP_S * 1e6:g} µs",
          moved is not None and abs(moved - STEP_S * 1e9) <= TOL_US * 1000,
          "no offset measurement" if moved is None else f"moved {moved / 1000:+.1f} µs")
    step_us = (moved if moved is not None else STEP_S * 1e9) / 1000
    shifts = shifts_us(by_phase)
    check_shift(c, shifts, f"{A}→{B} IPv4", +step_us, f"up by the step ({B} receives on the moved clock)")
    check_shift(c, shifts, f"{B}→{A} IPv4", -step_us, f"down by the step ({B} sends on the moved clock)")
    check_shift(c, shifts, f"{A}→{B} IPv6", 0, "unchanged (other NIC)")
    check_shift(c, shifts, f"{B}→{A} IPv6", 0, "unchanged (other NIC)")
    return c.table()


def analyze_system(part):
    c, by_phase, logs = Checks(), probes_by_phase(part), part["logs"]
    moved = offset_change_ns(part, "CLOCK_REALTIME")
    c.add(f"{B}'s system clock really moved by {STEP_S * 1e6:g} µs",
          moved is not None and abs(moved - STEP_S * 1e9) <= TOL_US * 1000,
          "no offset measurement" if moved is None else f"moved {moved / 1000:+.1f} µs")
    for iface in sorted({info[B]["dev4"], info[B]["dev6"]}):
        m = offset_change_ns(part, iface)
        c.add(f"{B}'s {iface} clock unchanged", m is not None and abs(m) <= TOL_US * 1000,
              "no offset measurement" if m is None else f"moved {m / 1000:+.1f} µs")
    c.add("neither log says NOT SYNCHRONIZED", not any("NOT SYNCHRONIZED" in log for log in logs.values()))
    every = [r for p in PHASES for r in by_phase[p]]
    c.add("every probe ptp_ok=true, in every phase", bool(every) and all(r.get("ptp_ok") is True for r in every), count_ptp(every))
    for d, s in shifts_us(by_phase).items():
        check_shift(c, {d: s}, d, 0, "unchanged")
    return c.table()


def show(part, analyze):
    print(f"Fault at +{PHASE_SECONDS} s, fixed at +{2 * PHASE_SECONDS} s. {timing(part)}")
    for n, log in part["logs"].items():
        print(f"\n{n} log:")
        print("\n".join("    " + line for line in log.splitlines() if "clock check" in line or "stats" not in line))
    display(offsets_table(part))
    display(phase_table(probes_by_phase(part)))
    checks = analyze(part)
    part["checks"] = checks.to_dict("records")
    with pd.option_context("display.max_colwidth", 200):
        display(checks)
""")

md(r"""
### Part 1: the NIC clock

Stops `phc2sys@<owl-1's IPv4 NIC>`, moves that NIC's clock `STEP_S` ahead with `phc_ctl`, and later starts `phc2sys`
again (which steps the clock back on its first update). Takes `3 × PHASE_SECONDS` plus about 20 s.
""")

code(r"""
nic = run_part("nic",
               f"sudo systemctl stop phc2sys@{FAULT_IFACE} && sudo phc_ctl {FAULT_IFACE} adj {STEP_S}",
               f"sudo systemctl start phc2sys@{FAULT_IFACE}")
""")

md(r"""
In the tables below, the IPv6 probes are marked bad too, even though their NIC clock is fine: the clock check's
verdict covers the whole VM. Look at the `fault` rows: every probe to or from owl-1 should have `ptp_ok false`, and the
IPv4 medians should be about 1 ms off in opposite directions.
""")

code(r"""
show(nic, analyze_nic)
display(summary_table(nic))
""")

md(r"""
### Part 2: the system clock

The same, with `phc2sys@CLOCK_REALTIME` and the system clock. hw timestamps don't use the system clock, so nothing
should change. The offset table shows whether the system clock really was 1 ms off during the fault.
""")

code(r"""
system = run_part("system",
                  f"sudo systemctl stop phc2sys@CLOCK_REALTIME && sudo phc_ctl CLOCK_REALTIME adj {STEP_S}",
                  "sudo systemctl start phc2sys@CLOCK_REALTIME")
""")

code(r"""
show(system, analyze_system)
""")

md("## 6. Save")

code(r"""
stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
fname = f"owl2_bad_clock_{info[A]['site']}_{info[B]['site']}_{stamp}.json"
saved = {"info": info, "owl_version": owl_version,
         "params": {"PHASE_SECONDS": PHASE_SECONDS, "STEP_S": STEP_S, "SETTLE_S": SETTLE_S, "TOL_US": TOL_US,
                    "DAEMON": DAEMON, "FAULT_VM": FAULT_VM, "FAULT_IFACE": FAULT_IFACE},
         "parts": {p["tag"]: p for p in (globals().get("nic"), globals().get("system")) if p}}
with open(fname, "w") as f:
    json.dump(saved, f)
results = [(tag, c["result"]) for tag, p in saved["parts"].items() for c in p.get("checks", [])]
print(f"Saved {fname} ({os.path.getsize(fname) // 1024} KB). "
      f"{sum(r == 'PASS' for _, r in results)} of {len(results)} checks passed.")
""")

md(r"""
## Clean up

Always run this: it restarts every `phc2sys` service and stops the daemons. Set `DELETE_SLICE = True` to delete the VMs.
""")

code(r"""
def restore_cmd(name):
    units = " ".join(f"phc2sys@{c}" for c in ["CLOCK_REALTIME", info[name]["dev4"], info[name]["dev6"]])
    return STOP_DAEMON + f"sudo systemctl start {units}; systemctl is-active {units} | tr '\\n' ' '"

for name, (out, err) in run_on_all(restore_cmd).items():
    print(f"{name}: phc2sys {out.strip()} {err.strip()}")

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
