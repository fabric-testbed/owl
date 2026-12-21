"""Dry-run dev/fabric_bad_clock_test.ipynb against two network namespaces standing in for FABRIC VMs.

A container has no PTP, ptp_kvm or NIC clocks, so the daemons run in sw mode, breaking and fixing a clock are
no-ops, and offsets can't be measured. The run covers the notebook's flow: daemons in the background, phases,
collecting logs and records, tables, saving. Then the checks run again on the same records, edited to look like
a real fault, to show that they pass when they should and fail when they should.
"""
import copy
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

NB = sys.argv[1]
POOL = ThreadPoolExecutor(4)
DAEMON_PAT = "'^python3 .*owl daemon'"


class FakeIface:
    def __init__(self, dev, ip):
        self.dev, self.ip = dev, ip

    def get_device_name(self):
        return self.dev

    def get_ip_addr(self):
        return self.ip


class FakeNode:
    def __init__(self, name, ns, site, ip4, ip6):
        self.name, self.ns, self.site = name, ns, site
        self.ifaces = {f"FABNET_IPv4_{site}": FakeIface(f"veth-{ns}", ip4),
                       f"FABNET_IPv6_{site}": FakeIface(f"veth-{ns}", ip6)}

    def get_site(self):
        return self.site

    def get_interface(self, network_name):
        return self.ifaces[network_name]

    def _fix(self, cmd):
        # pkill/pgrep see every namespace's processes: only touch this one's daemon.
        mine = (f"$(for p in $(pgrep -f {DAEMON_PAT}); do "
                f"[ \"$(ip netns identify $p)\" = {self.ns} ] && echo $p; done)")
        cmd = cmd.replace(f"sudo pkill -TERM -f {DAEMON_PAT}", f"kill -TERM {mine} 2>/dev/null")
        cmd = cmd.replace(f"pgrep -f {DAEMON_PAT} >/dev/null", f"test -n \"{mine}\"")
        cmd = cmd.replace("/tmp/owl-bc-", f"/tmp/owl-bc-{self.ns}-")
        cmd = cmd.replace('"clock": "hw"', '"clock": "sw"')
        return re.sub(r"sudo (?:systemctl (?:stop|start)|phc_ctl) [^;&\n]*", "true", cmd)

    def execute(self, cmd, quiet=False, **kw):
        p = subprocess.run(["ip", "netns", "exec", self.ns, "bash", "-c", self._fix(cmd)],
                           capture_output=True, text=True, timeout=120)
        if not quiet:
            print(p.stdout, p.stderr)
        return p.stdout, p.stderr

    def execute_thread(self, cmd, **kw):
        return POOL.submit(self.execute, cmd, True)


def display(x):
    print(x.to_string() if hasattr(x, "to_string") else x)


# owl from this checkout, installed the way the notebook installs it
shutil.copytree("/src", "/root/owl", ignore=shutil.ignore_patterns("dist", "__pycache__"))
subprocess.run("cd /root/owl && python3 scripts/build_pyz.py >/dev/null && install -m 755 dist/owl.pyz /usr/local/bin/owl",
               shell=True, check=True)
os.makedirs("/work", exist_ok=True)
os.chdir("/work")

nb = json.load(open(NB))
cells = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
ns = {"display": display}


def run(match, src=None):
    idx = next(i for i, c in enumerate(cells) if match in c)
    print(f"\n######## cell {idx}: {cells[idx].splitlines()[0][:70]}")
    exec(compile(src if src is not None else cells[idx], f"cell{idx}", "exec"), ns)


run("SLICE_NAME =")
ns.update(PHASE_SECONDS=6, SITES=["SITEA", "SITEB"])
run("import pandas", re.sub(r".*FablibManager.*\n?", "", cells[1]))
ns["nodes"] = {"owl-0": FakeNode("owl-0", "nsa", "SITEA", "10.99.0.1", "fd00:99::1"),
               "owl-1": FakeNode("owl-1", "nsb", "SITEB", "10.99.0.2", "fd00:99::2")}
ns["A"], ns["B"] = "owl-0", "owl-1"
run("info = {}")
run("def run_on_all")
ptp = next(c for c in cells if "PTP_SETUP = r" in c)
r = subprocess.run(["bash", "-n"], input=ptp.split("r'''", 1)[1].split("'''", 1)[0], text=True, capture_output=True)
print("PTP_SETUP bash -n:", r.returncode, r.stderr)
run("CHECK =")
run("INSTALL =", "owl_version = {n: 'installed by the harness' for n in nodes}")  # both namespaces share one filesystem
run("FAULT_VM = B")
ns["SETTLE_S"] = 2
run("PHASES =")
run('nic = run_part("nic"')
run("show(nic, analyze_nic)")
run('system = run_part("system"')
run("show(system, analyze_system)")
run("stamp =")
run("def restore_cmd")


# --- The checks, on records edited to look like a real fault -----------------------------------
A, B, STEP = "owl-0", "owl-1", 1_000_000


def doctored(part, nic_fault):
    p = copy.deepcopy(part)
    f0, f1 = p["events"]["fault_ns"], p["events"]["fix_ns"]
    lag = 1e9  # the clock check notices a second after the change
    for r in p["records"]:
        if r["type"] != "probe":
            continue
        bad = nic_fault and f0 + lag <= r["time_ns"] < f1 + lag
        mine_bad = bad and r["src_label"] == B
        theirs_bad = bad and r["src_label"] == A and r["status"] == "ok"
        r["local_clock_ok"] = not mine_bad
        if r["status"] == "ok":
            r["remote_clock_ok"] = not theirs_bad
        r["ptp_ok"] = not (mine_bad or theirs_bad) if r["status"] == "ok" or mine_bad else None
        if nic_fault and r["af"] == 4 and r["status"] == "ok" and f0 <= r["time_ns"] < f1:
            r["owl_ns"] += STEP if r["src_label"] == A else -STEP
    iface, realtime = "veth-nsb", "CLOCK_REALTIME"
    moved = iface if nic_fault else realtime
    p["offsets"] = {phase: {realtime: 120, iface: -80} for phase in ("baseline", "fault", "recovery")}
    p["offsets"]["fault"][moved] += STEP
    if nic_fault:
        p["logs"][B] += ("\nowl daemon: clock check: NOT SYNCHRONIZED, records marked ptp_ok=false: "
                         "/dev/ptp1 (veth-nsb) is 1.000 ms ahead of /dev/ptp_kvm\nowl daemon: clock check: OK (worst offset 0.2 µs)")
        p["records"].append({"type": "stats", "vm": B, "time_ns": (f0 + f1) // 2 + int(ns["SETTLE_S"] * 1e9) // 2,
                             "clock_ok": False, "clock_offset_ns": -STEP})
        p["records"].append({"type": "summary", "vm": A, "time_ns": f0, "src_label": A, "dst_label": B, "af": 4,
                             "sent": 10, "ok": 10, "ptp_bad": 8, "ptp_ok": False})
    return p


for name, part, analyze, nic_fault in (("nic", ns["nic"], ns["analyze_nic"], True),
                                       ("system", ns["system"], ns["analyze_system"], False)):
    for label, p in (("as recorded (no clock check in a container: expect FAILs)", part),
                     ("edited to look like a real fault: expect all PASS", doctored(part, nic_fault))):
        t = analyze(p)
        print(f"\n== {name}, {label}: {(t.result == 'PASS').sum()}/{len(t)} PASS")
        print(t.to_string(max_colwidth=110))
    if nic_fault:
        broken = doctored(part, True)
        for r in broken["records"]:
            if r["type"] == "probe" and r["src_label"] == A and r["af"] == 6:
                r["remote_clock_ok"], r["ptp_ok"] = True, True  # IPv6 reports from B not flagged
        t = analyze(broken)
        print(f"\n== nic, IPv6 reports not flagged: expect the remote check to FAIL -> "
              f"{t[t.expected.str.contains('remote_clock_ok')].result.tolist()}")
