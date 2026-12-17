"""Generate dev/fabric_two_node_test.ipynb: python3 dev/make_two_node_notebook.py dev/fabric_two_node_test.ipynb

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
# owl2 two-node hardware test on FABRIC

This notebook settles the open question from Phase 1 of `.claude/owl2-plan.md` before Phase 2 starts:

> **Can `--clock hw` be trusted on FABRIC VMs, or must the default be `--clock sw`?**

FABRIC VMs keep `CLOCK_REALTIME` PTP-synchronized via `ptp_kvm` + `phc2sys`. Hardware timestamps,
however, come from the dataplane NIC's own PTP hardware clock (PHC). If nothing disciplines that PHC,
hardware one-way latencies between two sites are meaningless, no matter how precise each stamp is.

The notebook:

1. creates a slice with **two VMs at two PTP-capable sites**, each with a FABNetv4 and a FABNetv6 NIC;
2. installs PTP (the `fabric-testbed/ptp` playbook) and owl (branch `owl2`, no pip needed);
3. **checks the clocks directly**: system clock vs `ptp_kvm`, and system clock vs each NIC's PHC,
   measured twice to get drift;
4. runs `owl ping` in **both directions × IPv4/IPv6 × hw/sw** and compares the two one-way
   latencies with the round-trip time;
5. prints a verdict and saves everything to a JSON file you can paste or attach.

Running it end to end takes about 20–30 minutes, most of it slice creation and the PTP playbook.
Re-running is safe: an existing slice with the same name is reused, and setup steps are idempotent.
""")

code(r"""
import datetime
import json
import shlex
import textwrap
from concurrent.futures import as_completed

import pandas as pd
from fabrictestbed_extensions.fablib.fablib import FablibManager as fablib_manager

fablib = fablib_manager()
fablib.show_config();
""")

md(r"""
## Parameters

Leave `SITES` as `[None, None]` to pick two random PTP-capable sites, or name them, e.g. `["STAR", "UTAH"]`.
Sites far apart make the test more informative: clock errors show up as asymmetry between the two directions.
""")

code(r"""
SLICE_NAME = "owl2-two-node-test"
SITES = [None, None]              # e.g. ["STAR", "UTAH"]; None = random PTP-capable site
AVOID = []                         # sites never to pick at random
IMAGE = "default_ubuntu_22"        # Python 3.10; the ptp playbook supports Ubuntu 20/22/24
NODE_NAMES = ["owl-a", "owl-b"]

OWL_REPO = "https://github.com/fabric-testbed/owl.git"
OWL_BRANCH = "owl2"
OWL_DIR = "~/owl"                  # owl runs as `python3 -m owl` from this checkout

PROBES = 50                        # probes per run
INTERVAL = 0.2                     # seconds between probes
""")

md("## Pick two PTP-capable sites")

code(r"""
resources = fablib.get_resources()
chosen = [s for s in SITES if s]
for s in chosen:
    if not resources.get_ptp_capable(site_name=s):
        raise ValueError(f"{s} is not PTP-capable")
missing = len(SITES) - len(chosen)
if missing:
    chosen += fablib.get_random_sites(
        count=missing,
        avoid=AVOID + chosen,
        filter_function=lambda site: site.get("ptp_capable") is True,
    )
SITES = chosen
print("Sites:", dict(zip(NODE_NAMES, SITES)))
""")

md(r"""
## Create (or reuse) the slice

Each VM gets two `NIC_Basic` (ConnectX SR-IOV VF) interfaces, one on FABNetv4 and one on FABNetv6.
`add_fabnet()` also adds the route to the whole FABNet range, so the VMs reach each other across sites.
""")

code(r"""
try:
    slice = fablib.get_slice(name=SLICE_NAME)
    print(f"Reusing existing slice {SLICE_NAME} (state {slice.get_state()})")
    SITES = [slice.get_node(n).get_site() for n in NODE_NAMES]
except Exception:
    slice = fablib.new_slice(name=SLICE_NAME)
    for name, site in zip(NODE_NAMES, SITES):
        node = slice.add_node(name=name, site=site, image=IMAGE, cores=2, ram=8, disk=20)
        node.add_fabnet(net_type="IPv4")
        node.add_fabnet(net_type="IPv6")
    slice.submit()
    slice = fablib.get_slice(name=SLICE_NAME)

nodes = {n: slice.get_node(n) for n in NODE_NAMES}
print("Lease end:", slice.get_lease_end())
""")

md("### Interfaces and addresses")

code(r"""
info = {}
for name, node in nodes.items():
    site = node.get_site()
    i4 = node.get_interface(network_name=f"FABNET_IPv4_{site}")
    i6 = node.get_interface(network_name=f"FABNET_IPv6_{site}")
    info[name] = {
        "site": site,
        "dev4": i4.get_device_name(), "ip4": str(i4.get_ip_addr()),
        "dev6": i6.get_device_name(), "ip6": str(i6.get_ip_addr()),
        "mgmt": node.get_management_ip(),
    }
pd.DataFrame(info).T
""")

code(r'''
def run_on_all(cmd_for, quiet=True):
    """Run cmd_for(name) on every node in parallel; return {name: (stdout, stderr)}."""
    threads = {nodes[n].execute_thread(cmd_for(n)): n for n in nodes}
    out = {}
    for t in as_completed(threads):
        name = threads[t]
        try:
            out[name] = t.result()
        except Exception as e:
            out[name] = ("", f"{type(e).__name__}: {e}")
    return {n: out[n] for n in nodes}


def tail(text, lines=15):
    return "\n".join((text or "").splitlines()[-lines:])
''')

md(r"""
## Install PTP and owl

Same sequence as FABlib's Crinkle (`fablib/crease/crinkle.py`), minus the kernel upgrade: stop
unattended upgrades (a new kernel without `linux-modules-extra` would lose `ptp_kvm`), install
`linux-modules-extra` for the running kernel, run the `fabric-testbed/ptp` playbook, then clone owl.
owl needs only Python ≥ 3.9 and the standard library, so there is nothing to `pip install`.

This takes 5–15 minutes.
""")

code(r'''
APT = ("sudo DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600"
       " -o Dpkg::Options::=--force-confold")

SETUP_CMD = textwrap.dedent(f"""
    sudo systemctl disable --now apt-daily.timer apt-daily-upgrade.timer unattended-upgrades.service >/dev/null 2>&1
    sudo systemctl stop apt-daily.service apt-daily-upgrade.service >/dev/null 2>&1
    for _ in $(seq 300); do pgrep -f '[u]nattended-upgrade( |$)' >/dev/null || pgrep -f '[a]pt.systemd.daily' >/dev/null || break; sleep 2; done
    sudo dpkg --configure -a >/dev/null 2>&1
    {APT} update -q >/dev/null && {APT} install -y -q ansible git ethtool "linux-modules-extra-$(uname -r)" >/dev/null || echo SETUP_WARN apt
    # The playbook builds linuxptp 4.4 itself, and installs gcc/make only if no ptp4l is present.
    # Ubuntu's linuxptp package would make it skip that and fail, so remove it if an earlier run added it.
    dpkg -s linuxptp >/dev/null 2>&1 && {APT} purge -y -q linuxptp >/dev/null
    sudo modprobe ptp_kvm || echo SETUP_WARN ptp_kvm
    mkdir -p ~/.owltest && cd ~/.owltest && (test -d ptp || git clone -q https://github.com/fabric-testbed/ptp.git)
    cd ~/.owltest/ptp/ansible && ansible-playbook --connection=local --inventory 127.0.0.1, --limit 127.0.0.1 \\
        playbook_fabric_experiment_ptp.yml > ~/.owltest/ptp-playbook.log 2>&1 || echo SETUP_WARN ptp-playbook
    grep -E '^(fatal|127\\.0\\.0\\.1 +:)' ~/.owltest/ptp-playbook.log | tail -n 5
    echo "PTP_VERSION=$(/usr/sbin/ptp4l -v 2>&1)"
    sleep 5; systemctl list-units --all --plain --no-legend 'phc2sys@*' | awk '{{print "UNIT", $1, $3, $4}}'
    if ! systemctl is-active -q phc2sys@CLOCK_REALTIME; then
        echo SETUP_WARN phc2sys@CLOCK_REALTIME not running
        ls -l /dev/ptp* 2>&1 | sed 's/^/PTPDEV /'
        systemctl status --no-pager -n 0 'phc2sys@*' 2>&1 | grep -E '●|Active:|Process:|Main PID' | sed 's/^/STATUS /'
        sudo journalctl --no-pager -n 15 -u 'phc2sys@*' 2>&1 | sed 's/^/JOURNAL /'
        grep -A6 -E '^fatal' ~/.owltest/ptp-playbook.log | cut -c1-400 | tail -n 20 | sed 's/^/PLAYBOOK /'
    fi
    if [ -d {OWL_DIR}/.git ]; then git -C {OWL_DIR} fetch -q origin {OWL_BRANCH} && git -C {OWL_DIR} checkout -q -B {OWL_BRANCH} FETCH_HEAD;
    else git clone -q -b {OWL_BRANCH} {OWL_REPO} {OWL_DIR}; fi
    cd {OWL_DIR} && echo "OWL_COMMIT=$(git rev-parse --short HEAD)" && python3 -m owl --version
    echo SETUP_DONE
""")

setup = run_on_all(lambda n: SETUP_CMD)
for name, (out, err) in setup.items():
    ok = "SETUP_DONE" in out and "SETUP_WARN" not in out
    print(f"=== {name} ({info[name]['site']}): {'OK' if ok else 'CHECK OUTPUT'}")
    print(tail(out, 14 if ok else 60))
    if not ok and err:
        print("stderr:", tail(err))
''')

md(r"""
## Clock check: are the VM's clocks synchronized?

Inside a FABRIC VM, both clocks owl uses are steered from `/dev/ptp_kvm`, which reads the host's
PTP-synchronized system clock (see `docs/clock-chain.md`):

- the **system clock** (`CLOCK_REALTIME`, used by `--clock sw`) by `phc2sys@CLOCK_REALTIME`;
- each dataplane **NIC clock** (the VF's PHC, used by `--clock hw`) by `phc2sys@<iface>`.

So each clock is judged against `ptp_kvm`, the source both are steered from, not against each other; otherwise
a broken system clock would make a healthy NIC clock look broken. The offset against the system clock is shown
too. Each offset is the tightest of 300 reference/clock/reference `clock_gettime` triples, measured twice
5 s apart for the drift.

| offset (ptp_kvm − clock) | drift | meaning |
|---|---|---|
| ≈ 0, stable to µs | ≈ 0 ppm | synchronized, UTC → usable |
| ≈ −37 s, stable to µs (NIC only) | ≈ 0 ppm | synchronized, TAI → usable, but never mix with UTC |
| anything else, or drifting | > 1 ppm | not synchronized → latencies across sites are wrong |

The cell also lists the `phc2sys@*` units and the tail of `/var/log/phc2sys.log`.
""")

code(r'''
PHC_PROBE_PY = r"""
import json, os, sys, time
def offset(dev, n=300):
    fd = os.open(dev, os.O_RDONLY)
    try:
        clk = ((~fd) << 3) | 3          # FD_TO_CLOCKID
        g = time.clock_gettime_ns
        best = min((b - a, (a + b) // 2 - p) for a, p, b in
                   ((g(0), g(clk), g(0)) for _ in range(n)))
        return best[1]
    finally:
        os.close(fd)
devs = sys.argv[1:]
first = {d: offset(d) for d in devs if os.path.exists(d)}
time.sleep(5)
out = {}
for d, o1 in first.items():
    o2 = offset(d)
    out[d] = {"offset_ns": o2, "drift_ppm": (o2 - o1) / 5e3}
print("PHC_JSON=" + json.dumps(out))
"""


def clock_cmd(name):
    devs = " ".join(sorted({info[name]["dev4"], info[name]["dev6"]}))
    shell = textwrap.dedent(f"""\
        echo KERNEL=$(uname -r)
        echo PHC2SYS=$(systemctl is-active phc2sys@CLOCK_REALTIME)
        systemctl list-units --all --plain --no-legend 'phc2sys@*' | awk '{{print "UNIT=" $1 " " $3 "/" $4}}'
        echo "PHC2SYS_LOG<<EOF"; sudo tail -n 12 /var/log/phc2sys.log 2>&1; echo EOF
        phcs=/dev/ptp_kvm
        for d in {devs}; do
            ts=$(ethtool -T $d 2>/dev/null || ethtool -T ${{d%%.*}} 2>/dev/null)
            # "PTP Hardware Clock: N" (older ethtool) or "Hardware timestamp provider index: N" (newer)
            idx=$(echo "$ts" | awk -F': ' '/PTP Hardware Clock|provider index/{{print $2; exit}}')
            echo "ETHTOOL_$d<<EOF"; echo "$ts"; echo EOF
            echo "DRIVER_$d=$(ethtool -i ${{d%%.*}} 2>/dev/null | awk '/^driver/{{print $2}}')"
            echo "PHCIDX_$d=$idx"
            case "$idx" in ''|none) ;; *) phcs="$phcs /dev/ptp$idx";; esac
        done
        """)
    # the heredoc terminator must start at column 0
    return shell + "sudo python3 - $phcs <<'PYEOF'\n" + PHC_PROBE_PY.strip() + "\nPYEOF\n"


def parse_clock(name, out):
    res = {"node": name, "site": info[name]["site"]}
    for line in out.splitlines():
        for key in ("KERNEL", "PHC2SYS"):
            if line.startswith(key + "="):
                res[key.lower()] = line.split("=", 1)[1]
        if line.startswith("PHC_JSON="):
            res["phc"] = json.loads(line.split("=", 1)[1])
        for dev in (info[name]["dev4"], info[name]["dev6"]):
            if line.startswith(f"PHCIDX_{dev}="):
                res.setdefault("phc_index", {})[dev] = line.split("=", 1)[1]
            if line.startswith(f"DRIVER_{dev}="):
                res.setdefault("driver", {})[dev] = line.split("=", 1)[1]
    res["units"] = [l[5:] for l in out.splitlines() if l.startswith("UNIT=")]
    res["phc2sys_log"] = out.split("PHC2SYS_LOG<<EOF\n", 1)[-1].split("\nEOF", 1)[0] if "PHC2SYS_LOG" in out else ""
    res["ethtool_T"] = {}
    blocks = out.split("ETHTOOL_")[1:]
    for b in blocks:
        dev, rest = b.split("<<EOF", 1)
        res["ethtool_T"][dev] = rest.split("\nEOF", 1)[0].strip()
    return res


def classify(offset_ns, drift_ppm, nic=True):
    """offset_ns = reference - clock; drift in ppm against the same reference.

    Each offset reading is good to roughly 0.5 µs, so a drift measured over 5 s is noise below about
    0.2 ppm. Unsteered clocks seen on FABRIC drift 1.7-10.5 ppm, hence the 1 ppm threshold.
    """
    if abs(drift_ppm) > 1.0:
        return "NOT synced (drifting)"
    if abs(offset_ns) < 10_000:
        return "synced, UTC" if nic else "synced"
    if nic and abs(offset_ns + 37_000_000_000) < 100_000:
        return "synced, TAI"
    return f"NOT synced (offset {offset_ns / 1e9:+.6f} s)"


clock_raw = run_on_all(clock_cmd)
clock = {n: parse_clock(n, out) for n, (out, err) in clock_raw.items()}

rows = []
for n, c in clock.items():
    print(f"=== {n} ({c['site']}) phc2sys units: {', '.join(c['units']) or 'none'}")
    print(textwrap.indent(c["phc2sys_log"] or "(no /var/log/phc2sys.log)", "    "))
    for dev, idx in c.get("phc_index", {}).items():
        print(f"--- {n} {dev} (driver {c.get('driver', {}).get(dev)}, PHC index {idx or 'none'}): ethtool -T")
        print(c["ethtool_T"].get(dev, "(no output)"))
    phc = c.get("phc", {})
    # PHC_PROBE_PY measures every clock against the system clock: offset = sys - clock.
    kvm = next((v for d, v in phc.items() if d.endswith("ptp_kvm")), None)
    base = {"node": n, "site": c["site"], "phc2sys": c.get("phc2sys")}
    if kvm:
        # ptp_kvm - sys = -(sys - ptp_kvm)
        rows.append({**base, "clock": "system", "offset_s vs ptp_kvm": round(-kvm["offset_ns"] / 1e9, 9),
                     "offset_s vs system": None, "drift_ppm": round(-kvm["drift_ppm"], 4),
                     "verdict": classify(-kvm["offset_ns"], -kvm["drift_ppm"], nic=False)})
    else:
        print(f"!!! {n}: no /dev/ptp_kvm, so NIC clocks are judged against the system clock only")
    for dev_path, v in phc.items():
        if dev_path.endswith("ptp_kvm"):
            continue
        # ptp_kvm - phc = (sys - phc) - (sys - ptp_kvm)
        off = v["offset_ns"] - kvm["offset_ns"] if kvm else v["offset_ns"]
        drift = v["drift_ppm"] - kvm["drift_ppm"] if kvm else v["drift_ppm"]
        rows.append({**base, "clock": dev_path,
                     "offset_s vs ptp_kvm": round(off / 1e9, 9) if kvm else None,
                     "offset_s vs system": round(v["offset_ns"] / 1e9, 9),
                     "drift_ppm": round(drift, 4), "verdict": classify(off, drift)})
    if not phc:
        print(f"!!! {n}: no clock data\n{tail(clock_raw[n][0], 30)}\n{tail(clock_raw[n][1])}")
clock_table = pd.DataFrame(rows)

unsynced = sorted({r["node"] for r in rows if not r["verdict"].startswith("synced")}
                  | {n for n, c in clock.items() if not c.get("phc")})
if unsynced:
    print(f"\n!!! PTP is NOT working on {', '.join(unsynced)}. "
          "--clock hw and --clock sw results between these VMs will be wrong (the notebook still runs them,\n"
          "    and the verdict should say BROKEN). Look at the setup cell's output for that node, then either rerun\n"
          "    the setup cell (the playbook is safe to rerun) or delete the slice and put the site in AVOID.")
clock_table
''')

md(r"""
## Start a reflector on each VM

`owl reflect` runs in the background on both VMs, with hardware timestamping enabled on both FABNet NICs,
so each VM can be pinged over IPv4 and IPv6 with either clock. Its log is `/tmp/owl-reflect.log`.
""")

code(r'''
def reflect_cmd(name, hw=True):
    i = info[name]
    opts = " ".join(f"-I {d}" for d in sorted({i["dev4"], i["dev6"]})) if hw else "--no-hw"
    return (f"sudo pkill -f '^python3 -m owl reflect'; sleep 0.5; cd {OWL_DIR} && "
            f"(sudo setsid nohup python3 -m owl reflect {opts} -v > /tmp/owl-reflect.log 2>&1 < /dev/null &); "
            f"sleep 2; head -n 3 /tmp/owl-reflect.log; pgrep -f '^python3 -m owl reflect' >/dev/null && echo REFLECT_UP")

for n, (out, err) in run_on_all(reflect_cmd).items():
    if "REFLECT_UP" not in out:
        print(f"!!! {n}: reflector with hardware timestamps failed:\n{out.strip()} {err.strip()}")
        print(f"    restarting with --no-hw so the sw runs still work (hw runs will report no_rx_ts)")
        out, err = nodes[n].execute(reflect_cmd(n, hw=False), quiet=True)
    print(f"=== {n}: {'running' if 'REFLECT_UP' in out else 'NOT RUNNING'}")
    print(out.strip(), err.strip())
''')

md(r"""
## Run `owl ping`: both directions × IPv4/IPv6 × hw/sw

Every run sends `PROBES` probes. `--json` output is parsed into the table below.
`--clock hw` runs with `sudo` because owl has to enable NIC timestamping.
""")

code(r'''
def ping(src, dst, af, clk):
    dst_ip = info[dst][f"ip{af}"]
    sudo = "sudo " if clk == "hw" else ""
    cmd = (f"cd {OWL_DIR} && {sudo}python3 -m owl ping --json -{af} --clock {clk} "
           f"-c {PROBES} -i {INTERVAL} {dst_ip}")
    # no execute(timeout=...): FABlib turns it into `sudo timeout N <cmd>`, which cannot run `cd`.
    # owl ping stops by itself after -c probes.
    out, err = nodes[src].execute(cmd, quiet=True)
    start, summary, probes = {}, {}, []
    for line in out.splitlines():
        if not line.startswith("{"):
            continue
        obj = json.loads(line)
        if obj.get("type") == "start":
            start = obj
        elif obj.get("type") == "summary":
            summary = obj
        elif obj.get("type") == "probe":
            probes.append(obj)
    statuses = {}
    for p in probes:
        statuses[p["status"]] = statuses.get(p["status"], 0) + 1
    row = {"src": src, "dst": dst, "af": f"IPv{af}", "clock": clk,
           "iface": start.get("iface"), "sent": summary.get("sent"), "ok": summary.get("ok"),
           "statuses": statuses, "error": tail(err, 3).strip()}
    for k in ("owl", "rtt"):
        s = summary.get(k) or {}
        for stat in ("min", "avg", "max", "mdev"):
            v = s.get(f"{stat}_ns")
            row[f"{k}_{stat}_ms"] = None if v is None else v / 1e6
    return row, probes


runs, raw_probes = [], {}
for src, dst in [(NODE_NAMES[0], NODE_NAMES[1]), (NODE_NAMES[1], NODE_NAMES[0])]:
    for af in (4, 6):
        for clk in ("hw", "sw"):
            row, probes = ping(src, dst, af, clk)
            runs.append(row)
            raw_probes[f"{src}->{dst} IPv{af} {clk}"] = probes
            print(f"{src}->{dst} IPv{af} {clk}: ok {row['ok']}/{row['sent']} {row['statuses']}"
                  f" owl avg {row['owl_avg_ms']} ms  rtt avg {row['rtt_avg_ms']} ms {row['error']}")

runs_table = pd.DataFrame(runs)
cols = ["src", "dst", "af", "clock", "iface", "ok", "sent", "owl_min_ms", "owl_avg_ms",
        "owl_mdev_ms", "rtt_min_ms", "rtt_avg_ms", "statuses", "error"]
runs_table[cols]
''')

md(r"""
## Verdict

For each address family and clock, the two directions are combined:

- **sum** = min owl(A→B) + min owl(B→A). Clock offset cancels in the sum, so it should be just under
  **min rtt**; the gap is the reflector's turnaround time (typically tens to a few hundred µs).
- **apparent offset** = (min owl(A→B) − min owl(B→A)) / 2. This is the clock offset between the two
  VMs plus half the path asymmetry. With working PTP it should be small (µs, or at most a fraction of a ms
  if the paths differ). Seconds, or anything near ±37 s, means the clocks are in different timebases.
- **owl vs rtt/2** for each direction: on a symmetric path these are close.
""")

code(r'''
def pick(src, dst, af, clk):
    for r in runs:
        if (r["src"], r["dst"], r["af"], r["clock"]) == (src, dst, af, clk):
            return r


A, B = NODE_NAMES
verdict_rows = []
for af in ("IPv4", "IPv6"):
    for clk in ("hw", "sw"):
        ab, ba = pick(A, B, af, clk), pick(B, A, af, clk)
        row = {"af": af, "clock": clk}
        if not (ab and ba and ab["ok"] and ba["ok"]):
            row["verdict"] = "NO DATA — see statuses/errors above"
            verdict_rows.append(row)
            continue
        rtt_min = min(ab["rtt_min_ms"], ba["rtt_min_ms"])
        total = ab["owl_min_ms"] + ba["owl_min_ms"]
        offset = (ab["owl_min_ms"] - ba["owl_min_ms"]) / 2
        gap = rtt_min - total
        row.update({
            f"owl {A}->{B} min ms": round(ab["owl_min_ms"], 4),
            f"owl {B}->{A} min ms": round(ba["owl_min_ms"], 4),
            "rtt min ms": round(rtt_min, 4),
            "sum ms": round(total, 4),
            "rtt - sum (turnaround) ms": round(gap, 4),
            "apparent offset ms": round(offset, 4),
        })
        problems = []
        if min(ab["owl_min_ms"], ba["owl_min_ms"]) < 0:
            problems.append("negative owl")
        if not (-0.05 <= gap <= 5):
            problems.append("sum inconsistent with rtt")
        if abs(offset) > 0.5 * rtt_min:
            problems.append("offset larger than path asymmetry can explain")
        if abs(abs(offset) - 37_000) < 1:
            problems.append("≈37 s: TAI vs UTC mix")
        row["verdict"] = "PLAUSIBLE" if not problems else "BROKEN: " + "; ".join(problems)
        verdict_rows.append(row)

verdict_table = pd.DataFrame(verdict_rows)
verdict_table
''')

md(r"""
## Run `owl daemon` on both VMs

Each VM runs the daemon for `DAEMON_SECONDS`, probing the other over IPv4 and IPv6. This checks what the ping runs
can't:

- **Summaries:** one record per peer and address family every `summary_interval` (10 s here).
- **Clock check:** each daemon measures its NIC's hardware clock against `/dev/ptp_kvm` and logs the verdict.
  Every probe record carries `local_clock_ok`, `remote_clock_ok` (the other VM's verdict, sent back in its
  reports) and `ptp_ok`. On a VM whose PTP isn't working (like CLEM on 2026-11-25), these should be `false`
  in both directions.

The daemons use port 49006, so the `owl reflect` instances started above keep running.
""")

code(r"""
DAEMON_SECONDS = 60
DAEMON_CLOCK = "hw"
DAEMON_PORT = 49006


def daemon_cmd(name):
    peer = B if name == A else A
    cfg = {
        "label": info[name]["site"],
        "peers": [{"addr": info[peer]["ip4"], "label": info[peer]["site"]},
                  {"addr": info[peer]["ip6"], "label": info[peer]["site"]}],
        "clock": DAEMON_CLOCK, "port": DAEMON_PORT, "interval": 1.0, "timeout": 2.0,
        "summary_interval": 10.0, "stats_interval": 20.0, "clock_check_interval": 5.0,
        "sinks": [{"type": "jsonl", "path": "/tmp/owl-daemon.jsonl"}],
    }
    sudo = "sudo " if DAEMON_CLOCK == "hw" else ""
    return (
        "rm -f /tmp/owl-daemon.jsonl; cat > /tmp/owl-daemon.json <<'EOF'\n" + json.dumps(cfg, indent=1) + "\nEOF\n"
        f"cd {OWL_DIR} && python3 -m owl daemon -c /tmp/owl-daemon.json --check && "
        f"{sudo}timeout -s TERM {DAEMON_SECONDS} python3 -m owl daemon -c /tmp/owl-daemon.json 2> /tmp/owl-daemon.log; "
        "rc=$?; [ $rc = 124 ] && rc=0; echo DAEMON_EXIT=$rc; "  # 124: stopped by timeout, as intended
        "echo 'LOG<<EOF'; cat /tmp/owl-daemon.log; echo EOF; "
        "grep -E '\"type\":\"(summary|stats)\"' /tmp/owl-daemon.jsonl; "
        "echo PROBE_LINES=$(grep -c '\"type\":\"probe\"' /tmp/owl-daemon.jsonl)"
    )


daemon_raw = run_on_all(daemon_cmd)
daemon_log, daemon_summaries, daemon_stats = {}, [], {}
for n, (out, err) in daemon_raw.items():
    daemon_log[n] = out.split("LOG<<EOF\n", 1)[-1].split("\nEOF", 1)[0] if "LOG<<EOF" in out else ""
    for line in out.splitlines():
        if line.startswith("{"):
            rec = json.loads(line)
            if rec["type"] == "summary":
                daemon_summaries.append(rec)
            else:
                daemon_stats[n] = rec  # keep the last (final) stats record
    exit_line = next((l for l in out.splitlines() if l.startswith("DAEMON_EXIT=")), "DAEMON_EXIT=?")
    probe_line = next((l for l in out.splitlines() if l.startswith("PROBE_LINES=")), "")
    print(f"=== {n} ({info[n]['site']}): {exit_line}, {probe_line}")
    print(textwrap.indent(daemon_log[n].strip() or "(no log)", "    "))
    if err.strip():
        print("stderr:", tail(err, 5))

daemon_table = pd.DataFrame([{
    "src": r["src_label"], "dst": r["dst_label"], "af": f"IPv{r['af']}",
    "window_utc": datetime.datetime.fromtimestamp(r["time_ns"] / 1e9, datetime.timezone.utc).strftime("%H:%M:%S"),
    "sent": r["sent"], "ok": r["ok"], "lost": r["lost"], "invalid": r["invalid"],
    "owl_min_ms": r.get("owl_min_ns", float("nan")) / 1e6, "owl_p50_ms": r.get("owl_p50_ns", float("nan")) / 1e6,
    "owl_stddev_us": r.get("owl_stddev_ns", float("nan")) / 1e3,
    "ptp_bad": r["ptp_bad"], "ptp_ok": r.get("ptp_ok"),
} for r in daemon_summaries])
if len(daemon_table):
    daemon_table = daemon_table.sort_values(["src", "af", "window_utc"])
daemon_table
""")

md(r"""
## Save and share the results

Writes everything (slice info, clock check, per-run summaries, verdicts, every probe) to a JSON file next to
this notebook, and prints a short text summary to paste back into the owl2 discussion.
""")

code(r'''
stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
fname = f"owl2_two_node_{SITES[0]}_{SITES[1]}_{stamp}.json"
with open(fname, "w") as f:
    json.dump({
        "created_utc": stamp, "slice": SLICE_NAME, "image": IMAGE, "owl_branch": OWL_BRANCH,
        "nodes": info, "clock": clock, "runs": runs, "verdicts": verdict_rows, "probes": raw_probes,
        "setup": {n: out for n, (out, err) in setup.items()},
        "daemon": {"log": globals().get("daemon_log"), "summaries": globals().get("daemon_summaries"),
                   "stats": globals().get("daemon_stats")},
    }, f, indent=1, default=str)
print("Saved", fname, "\n")

commit = {n: next((l.split("=", 1)[1] for l in setup[n][0].splitlines() if l.startswith("OWL_COMMIT=")), "?")
          for n in nodes}
print(f"owl2 two-node test {stamp}: {A}@{info[A]['site']} <-> {B}@{info[B]['site']}, "
      f"image {IMAGE}, owl {commit}")
print("\nClock check:")
print(clock_table.to_string(index=False))
print("\nPer-direction runs:")
print(runs_table[["src", "dst", "af", "clock", "ok", "sent", "owl_min_ms", "owl_avg_ms",
                  "rtt_min_ms", "statuses"]].to_string(index=False))
print("\nVerdict:")
print(verdict_table.to_string(index=False))
if globals().get("daemon_log"):
    print("\nowl daemon:")
    for n, log in daemon_log.items():
        print(f"=== {n} ({info[n]['site']})")
        print(textwrap.indent("\n".join(l for l in log.splitlines() if "stats:" not in l) or "(no log)", "  "))
        st = daemon_stats.get(n)
        if st:
            print("  final stats:", {k: v for k, v in st.items() if k not in ("type", "time_ns", "src_label")})
    if len(daemon_table):
        print(daemon_table.to_string(index=False))
for n in unsynced:
    c = clock.get(n, {})
    print(f"\n=== PTP not working on {n} ({info[n]['site']}): phc2sys units {', '.join(c.get('units', [])) or 'none'}")
    print(textwrap.indent(c.get("phc2sys_log") or "(no /var/log/phc2sys.log)", "  log: "))
    print("--- setup output:")
    print(tail(setup[n][0], 60))
''')

md(r"""
## Optional: look at the reflector logs / interactive checks

Use these to dig into anything odd, e.g. run a longer `owl ping` by hand to watch for jumps.
""")

code(r'''
for n, node in nodes.items():
    print(f"=== {n}")
    node.execute("tail -n 5 /tmp/owl-reflect.log", quiet=False)

# Example: a longer hand-run ping, human-readable output
# nodes[A].execute(f"cd {OWL_DIR} && sudo python3 -m owl ping -c 20 {info[B]['ip4']}")
''')

md("## Clean up")

code(r'''
# Stop the reflectors
run_on_all(lambda n: "sudo pkill -f '^python3 -m owl reflect'; echo stopped")

DELETE_SLICE = False  # set True when you are done with the VMs
if DELETE_SLICE:
    slice.delete()
    print("Slice deleted")
''')


def to_nb(cells):
    nb_cells = []
    for kind, src in cells:
        lines = src.splitlines(keepends=True)
        cell = {"cell_type": kind, "metadata": {}, "source": lines}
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
        "nbformat_minor": 4,
    }


with open(sys.argv[1], "w") as f:
    json.dump(to_nb(cells), f, indent=1, ensure_ascii=False)
    f.write("\n")
print(f"wrote {sys.argv[1]} ({len(cells)} cells)")
