"""Dry-run dev/fabric_influx_test.ipynb against a real InfluxDB and three network namespaces (see run_influx.sh).

Stand-ins: the daemons run in sw mode (veth has no NIC clock), systemd is replaced by a background process per
namespace whose stderr is its "journal", and every VM path (/etc/owl, /var/log/owl, the unit file) gets a
per-namespace copy because the namespaces share one filesystem. The firewall rules, the InfluxDB writes and the
Flux queries are real. Phases are 30 s instead of minutes.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

NB = sys.argv[1]
POOL = ThreadPoolExecutor(6)
DAEMON_PAT = "'^python3 /opt/owl/owl.pyz daemon'"


class FakeIface:
    def __init__(self, dev, ip):
        self.dev, self.ip = dev, ip

    def get_device_name(self):
        return self.dev

    def get_ip_addr(self):
        return self.ip


class FakeNode:
    def __init__(self, name, ns, site, i):
        self.name, self.ns, self.site = name, ns, site
        self.ifaces = {f"FABNET_IPv4_{site}": FakeIface(f"veth-{ns}", f"10.99.0.{i}"),
                       f"FABNET_IPv6_{site}": FakeIface(f"veth-{ns}", f"fd00:99::{i}")}

    def get_site(self):
        return self.site

    def get_interface(self, network_name):
        return self.ifaces[network_name]

    def _path(self, s):
        for p in ("/etc/owl/", "/var/log/owl/"):
            s = s.replace(p, p[:-1] + f"-{self.ns}/")
        return (s.replace("/etc/systemd/system/owl.service", f"/tmp/owl-{self.ns}.service")
                 .replace("/tmp/owl-influx-token", f"/tmp/owl-influx-token-{self.ns}"))

    def _fix(self, cmd):
        mine = (f"$(for p in $(pgrep -f {DAEMON_PAT}); do "
                f"[ \"$(ip netns identify $p)\" = {self.ns} ] && echo $p; done)")
        log = f"/var/log/owl-{self.ns}/journal.log"
        if "OWL_START" in ns:  # defined by the test cell
            cmd = cmd.replace(ns["OWL_START"], f"mkdir -p /var/log/owl-{self.ns} && (setsid nohup python3 "
                              f"/opt/owl/owl.pyz daemon -c /etc/owl-{self.ns}/owl.json > /dev/null 2> {log} < /dev/null &)")
            cmd = cmd.replace(ns["OWL_STOP"], f"kill -TERM {mine} 2>/dev/null; for i in $(seq 60); do "
                                              f"test -n \"{mine}\" || break; sleep 0.25; done")
        cmd = re.sub(r"sudo journalctl -u owl [^;\n]*", f"cat {log} 2>/dev/null", cmd)
        cmd = cmd.replace("sudo systemctl disable -q owl", "true")
        cmd = cmd.replace("if [ -d ~/owl ]; then git -C ~/owl pull -q; else git clone", "if true; then true; else git clone")
        cmd = cmd.replace("python3 scripts/build_pyz.py >/dev/null", "true")
        cmd = cmd.replace('"clock": "hw"', '"clock": "sw"')
        return self._path(cmd)

    def execute(self, cmd, quiet=False, **kw):
        p = subprocess.run(["ip", "netns", "exec", self.ns, "bash", "-c", self._fix(cmd)],
                           capture_output=True, text=True, timeout=300)
        if not quiet:
            print(p.stdout, p.stderr)
        return p.stdout, p.stderr

    def execute_thread(self, cmd, **kw):
        return POOL.submit(self.execute, cmd, True)

    def upload_file(self, local, remote, **kw):
        shutil.copy(local, self._path(remote))


def display(x):
    print(x.to_string() if hasattr(x, "to_string") else x)


# owl from this checkout, built once (the namespaces share the filesystem)
shutil.copytree("/src", "/root/owl", ignore=shutil.ignore_patterns("dist", "__pycache__"))
subprocess.run("cd /root/owl && python3 scripts/build_pyz.py >/dev/null", shell=True, check=True)
os.chdir("/work")

nb = json.load(open(NB))
cells = ["".join(c["source"]) for c in nb["cells"] if c["cell_type"] == "code"]
ns = {"display": display}


def run(match, src=None, edits=()):
    idx = next(i for i, c in enumerate(cells) if match in c)
    src = cells[idx] if src is None else src
    for old, new in edits:
        assert old in src, old
        src = src.replace(old, new)
    print(f"\n######## cell {idx}: {cells[idx].splitlines()[0][:70]}", flush=True)
    exec(compile(src, f"cell{idx}", "exec"), ns)


run("SLICE_NAME =")
ns.update(SITES=["SITEA", "SITEB", "SITEC"], INFLUX_URL="http://influx.test:8086/", INFLUX_ORG="testorg",
          INTERVAL=1.0, SUMMARY_INTERVAL=10.0, STATS_INTERVAL=5.0, PHASE_MINUTES=0.5)
run("import csv", re.sub(r".*FablibManager.*\n?", "", cells[1]))
run("getpass.getpass", "WRITE_TOKEN = open('/work/write-token').read().strip()\n"
                       "READ_TOKEN = open('/work/read-token').read().strip()")
ns["NAMES"] = ["owl-0", "owl-1", "owl-2"]
ns["nodes"] = {n: FakeNode(n, f"ns{x}", f"SITE{x.upper()}", i + 1) for i, (n, x) in enumerate(zip(ns["NAMES"], "abc"))}
run("info = {}")
run("def run_on_all")
ptp = next(c for c in cells if "PTP_SETUP = r" in c)
r = subprocess.run(["bash", "-n"], input=ptp.split("r'''", 1)[1].split("'''", 1)[0], text=True, capture_output=True)
print("PTP_SETUP bash -n:", r.returncode, r.stderr)
run("CHECK =")
run("INSTALL =")
run("def write_url")
run("OWL_START =")
run("probes = [r for r in recs")
run("def rfc3339")
run("class Checks", edits=[("DRAIN_S = 90", "DRAIN_S = 20")])
run("stamp =")
run("UNBLOCK +")
