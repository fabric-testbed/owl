"""Dry-run the notebook's cells against two network namespaces standing in for FABRIC VMs."""
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

NB = sys.argv[1]
os.chdir("/work")
POOL = ThreadPoolExecutor(4)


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

    def get_management_ip(self):
        return "2001:db8::1"

    def _fix(self, cmd):
        mine = (f"$(for p in $(pgrep -f '^python3 -m owl reflect'); do "
                f"[ \"$(ip netns identify $p)\" = {self.ns} ] && echo $p; done)")
        cmd = cmd.replace("sudo pkill -f '^python3 -m owl reflect'", f"kill {mine} 2>/dev/null")
        cmd = cmd.replace("pgrep -f '^python3 -m owl reflect' >/dev/null", f"test -n \"{mine}\"")
        return cmd.replace("/tmp/owl-reflect.log", f"/tmp/owl-reflect-{self.ns}.log").replace("/tmp/owl-daemon.", f"/tmp/owl-daemon-{self.ns}.")

    def execute(self, cmd, quiet=False, timeout=None, **kw):
        p = subprocess.run(["ip", "netns", "exec", self.ns, "bash", "-c", self._fix(cmd)],
                           capture_output=True, text=True, timeout=timeout or 120)
        if not quiet:
            print(p.stdout, p.stderr)
        return p.stdout, p.stderr

    def execute_thread(self, cmd, **kw):
        return POOL.submit(self.execute, cmd, True)


nb = json.load(open(NB))
code_cells = [("".join(c["source"])) for c in nb["cells"] if c["cell_type"] == "code"]
for i, c in enumerate(code_cells):
    print(f"[{i}] {c.splitlines()[0][:70]}")

ns = {}
# cells: 0 imports/fablib, 1 params, 2 sites, 3 slice, 4 info, 5 helpers, 6 setup, 7 clock,
#        8 reflect, 9 ping, 10 verdict, 11 save, 12 logs, 13 cleanup
src0 = code_cells[0].replace(
    "from fabrictestbed_extensions.fablib.fablib import FablibManager as fablib_manager", ""
).replace("fablib = fablib_manager()\nfablib.show_config();", "")
exec(src0, ns)
exec(code_cells[1], ns)
ns["OWL_DIR"] = "/src"
ns["PROBES"] = 10
ns["INTERVAL"] = 0.05
ns["SITES"] = ["SITEA", "SITEB"]
ns["nodes"] = {"owl-a": FakeNode("owl-a", "nsa", "SITEA", "10.99.0.1", "fd00:99::1"),
               "owl-b": FakeNode("owl-b", "nsb", "SITEB", "10.99.0.2", "fd00:99::2")}
for idx in (4, 5):
    exec(code_cells[idx], ns)
print(ns["pd"].DataFrame(ns["info"]).T)

# setup cell: only check that the shell parses, don't run apt/ansible
exec(code_cells[6].split("setup = run_on_all")[0], ns)
r = subprocess.run(["bash", "-n"], input=ns["SETUP_CMD"], text=True, capture_output=True)
print("SETUP_CMD bash -n:", r.returncode, r.stderr)
ns["setup"] = {n: ("OWL_COMMIT=test\nSETUP_DONE\n", "") for n in ns["nodes"]}

for idx in range(7, len(code_cells)):
    print(f"\n######## cell {idx}")
    src = code_cells[idx].replace('DAEMON_CLOCK = "hw"', 'DAEMON_CLOCK = "sw"').replace("DAEMON_SECONDS = 60", "DAEMON_SECONDS = 8")
    v = exec(compile(src, f"cell{idx}", "exec"), ns)
for name in ("clock_table", "runs_table", "verdict_table", "daemon_table"):
    print(f"\n== {name}\n", ns[name].to_string())
print("\nclock raw nsa:\n", ns["clock_raw"]["owl-a"][0][-1500:], ns["clock_raw"]["owl-a"][1][-500:])
