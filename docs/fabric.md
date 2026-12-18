# Running owl on FABRIC

*Last updated 2026-12-18.* How to measure one-way latency between FABRIC VMs: create the slice, set up PTP on each VM, check the clocks, then run owl. Why each step matters is in [clock-chain.md](clock-chain.md).

**Prefer a notebook?** [examples/fabric_two_node.ipynb](../examples/fabric_two_node.ipynb) runs all of these steps for two VMs in FABRIC's JupyterHub. To get it there, run `git clone -b owl2 https://github.com/fabric-testbed/owl.git` in a JupyterHub terminal and open the notebook from the `owl/examples` folder.

Tested with `default_ubuntu_22` (kernel 5.15) and `NIC_Basic` interfaces (ConnectX VFs) on FABNetv4 and FABNetv6. Other images and NIC types haven't been tried yet.

## What you need

- **Two or more VMs at PTP-capable sites.** One-way latency is only as accurate as the agreement between the two VMs' clocks, and only PTP-capable sites give sub-µs agreement.
- **A dataplane network between them,** for example FABNetv4.
- **About 15 minutes per VM for the PTP setup,** most of it compiling linuxptp. The VMs can be set up in parallel.

## 1. Create the slice

In a FABRIC JupyterHub notebook:

```python
from fabrictestbed_extensions.fablib.fablib import FablibManager

fablib = FablibManager()
sites = ["FIU", "UCSD"]
resources = fablib.get_resources()
for s in sites:
    assert resources.get_ptp_capable(site_name=s), f"{s} is not PTP-capable"

slice = fablib.new_slice(name="owl-test")
for i, site in enumerate(sites):
    node = slice.add_node(name=f"owl-{i}", site=site, image="default_ubuntu_22", cores=2, ram=8, disk=20)
    node.add_fabnet(net_type="IPv4")
    node.add_fabnet(net_type="IPv6")   # optional
slice.submit()
```

Each VM's dataplane interface names and addresses, which the commands below need:

```python
slice = fablib.get_slice(name="owl-test")
for node in slice.get_nodes():
    for af in ("IPv4", "IPv6"):
        iface = node.get_interface(network_name=f"FABNET_{af}_{node.get_site()}")
        print(node.get_name(), node.get_site(), af, iface.get_device_name(), iface.get_ip_addr())
```

## 2. Set up PTP on each VM

Run this on every VM, over SSH or with `node.execute()`:

```bash
# A kernel upgrade without its matching linux-modules-extra package loses ptp_kvm, so stop automatic upgrades
sudo systemctl disable --now unattended-upgrades.service apt-daily.timer apt-daily-upgrade.timer

APT="sudo apt-get -o DPkg::Lock::Timeout=600"   # wait if the first-boot apt run still holds the lock
$APT update
$APT install -y ansible git "linux-modules-extra-$(uname -r)"

git clone https://github.com/fabric-testbed/ptp.git ~/ptp
cd ~/ptp/ansible
ansible-playbook --connection=local --inventory 127.0.0.1, --limit 127.0.0.1 playbook_fabric_experiment_ptp.yml
```

The [`fabric-testbed/ptp`](https://github.com/fabric-testbed/ptp) playbook:
- builds linuxptp 4.4;
- loads `ptp_kvm`, which gives the VM the host's PTP-synchronized time;
- disables chrony;
- starts one `phc2sys` service for the system clock (`phc2sys@CLOCK_REALTIME`) and one for each NIC clock (`phc2sys@<iface>`).

The services stay enabled across reboots.

**Two things that look wrong but aren't:**
- On the first run, the output includes `fatal: ... /usr/sbin/ptp4l: not found ... ignoring`. That's the playbook checking whether linuxptp is already installed.
- The summary line at the end says `ignored=1`. That's the same check.

**Don't install Ubuntu's `linuxptp` package yourself.** If any `ptp4l` is already present, the playbook skips installing the compilers it needs, its build fails, and no `phc2sys` services are created. If you did install it, run `sudo apt-get purge -y linuxptp` and rerun the playbook.

## 3. Check the clocks

Check this on every VM before trusting any numbers. FABRIC marking a site PTP-capable doesn't guarantee PTP works on a particular VM.

```bash
systemctl list-units --all 'phc2sys@*'
```

You should see `phc2sys@CLOCK_REALTIME` plus one `phc2sys@<iface>` for each dataplane interface, all `active running`. The NIC services matter most for owl's default `--clock hw`. Without them, the NIC clock can be off by up to a second.

Each service logs a summary every 8 seconds:

```bash
sudo journalctl -u 'phc2sys@*' -n 6 --no-pager
```

In lines like `enp7s0 rms 312 max 590 freq ...`, `rms` and `max` are the clock's recent offset from `ptp_kvm` in nanoseconds. The first summary after a service starts is huge (hundreds of ms), because it includes the initial correction. Later ones should settle to well under 10 µs.

If a service is missing or inactive, rerun the playbook and look for `fatal` lines in its output (other than the `ptp4l -v` check above). If it still fails, use a VM at another site; see [Troubleshooting](#troubleshooting).

## 4. Install owl

owl needs only Python 3.9+ and its standard library. On each VM, build it into a single file and install that as the `owl` command:

```bash
git clone -b owl2 https://github.com/fabric-testbed/owl.git ~/owl   # until owl2 is released, use the owl2 branch
cd ~/owl && python3 scripts/build_pyz.py                              # writes dist/owl.pyz
sudo install -m 755 dist/owl.pyz /usr/local/bin/owl
owl --version
```

`/usr/local/bin` is on the path `sudo` uses, so `sudo owl ...` works too. To update later, run `git pull` in `~/owl` and repeat the last two commands.

**Without installing:** run owl from the checkout as `python3 -m owl` in place of `owl`, and `sudo python3 -m owl` in place of `sudo owl`. This works only from inside `~/owl`, where Python finds the `owl` package.

## 5. Use the owl CLI

Measuring takes two commands: `owl reflect` on the VM you measure *to*, and `owl ping` on the VM you measure *from*. In the examples, owl-0 at FIU pings owl-1 at UCSD. owl-1's addresses are `10.134.130.2` (FABNetv4, on `enp7s0`) and `2602:fcfb:d:16::2` (FABNetv6, on `enp8s0`). Interface names differ between VMs, so use the ones step 1 printed.

### Start a reflector: `owl reflect`

On owl-1, name the dataplane interfaces the probes will arrive on, so the NIC timestamps them. One reflector answers both IPv4 and IPv6:

```bash
$ sudo owl reflect --iface enp7s0 --iface enp8s0
owl reflect listening on [0.0.0.0]:49005, [::]:49005 (hardware timestamps on enp7s0, enp8s0)
```

It answers probes until you press Ctrl-C, then prints how many it answered. To start it in the background from a notebook instead:

```python
node.execute("(sudo setsid nohup owl reflect --iface enp7s0 --iface enp8s0 "
             "> /tmp/owl-reflect.log 2>&1 < /dev/null &)")
```

Stop it with `sudo pkill -f '^python3 .*owl reflect'`. The pattern matches only the owl process itself, not a shell whose command line happens to mention `owl reflect`.

| Option | Meaning |
|---|---|
| `--iface IFACE` (`-I`) | enable NIC hardware timestamps on IFACE; repeat for each dataplane interface. Without it, the reflector can only answer `--clock sw` probes. |
| `-v` | print each probe as it is answered |
| `-p PORT` | listen on another UDP port (default 49005) |

`sudo` is needed for `--iface`.

### Measure: `owl ping`

On owl-0, over IPv4:

```bash
$ sudo owl ping -c 5 10.134.130.2
OWL PING 10.134.130.2 (10.134.130.2) port 49005 from 10.135.131.2: clock hw, iface enp8s0
seq=0 owl=34.381 ms rtt=67.968 ms
seq=1 owl=33.472 ms rtt=67.044 ms
seq=2 owl=33.472 ms rtt=66.990 ms
seq=3 owl=33.472 ms rtt=66.989 ms
seq=4 owl=33.472 ms rtt=67.006 ms

--- owl ping 10.134.130.2 statistics ---
5 probes sent, 5 measured, 0.0% loss
owl min/avg/max/mdev = 33.472/33.654/34.381/0.364 ms
rtt min/avg/max/mdev = 66.989/67.199/67.968/0.385 ms
```

(Real output from FIU to UCSD on 2026-12-16.)

- **The first line** shows which address it sends from, which clock it uses, and which NIC timestamps the probes. owl finds the interface from the route to the peer.
- **`owl`** is the one-way latency: when the probe reached owl-1, by owl-1's clock, minus when it left owl-0, by owl-0's clock.
- **`rtt`** is the round trip, including the reflector's turnaround time. It is only a sanity check: on a symmetric path, `owl` ≈ `rtt / 2`.
- **The summary** works like `ping`'s. Here the first probe took 0.9 ms longer than the rest, which pulls `avg` and `mdev` up; `min` is the better figure for a short run.

**Over IPv6,** ping the reflector's FABNetv6 address. The output is the same, with IPv6 addresses and the FABNetv6 interface:

```bash
$ sudo owl ping -c 5 2602:fcfb:d:16::2
OWL PING 2602:fcfb:d:16::2 (2602:fcfb:d:16::2) port 49005 from 2602:fcfb:f:1:48d:b4ff:fe9b:91af: clock hw, iface enp7s0
...
```

FABNetv4 and FABNetv6 are separate networks, possibly with different routes, so their latencies can differ.

| Option | Meaning |
|---|---|
| `-c COUNT` | stop after COUNT probes (default: run until Ctrl-C, then print the summary) |
| `-i SEC` | seconds between probes (default 1) |
| `-4` / `-6` | use IPv4 or IPv6, when the peer is a hostname (with an address, the address decides) |
| `--clock hw` | NIC hardware timestamps: the default, the accurate one, and the reason for `sudo` |
| `--clock sw` | kernel software timestamps: no `sudo`, tens of µs higher and noisier. A fallback and a cross-check. |
| `-q` | print only the summary |
| `--json` | one JSON object per probe and one for the summary, for scripts and notebooks |

All options, and those of `owl reflect`, are in the README under [`owl ping` options](../README.md#owl-ping-options).

**Messages instead of numbers:**
- `reflector returned no hw RX timestamp`: the reflector wasn't started with `--iface` for the interface the probes arrive on.
- `lost (no report within 2 s)`: no answer. Check the address and that the reflector is running.
- `[negative: are both clocks PTP-synchronized?]` after a latency: a clock is wrong. Go back to step 3.

### Both directions

For the reverse direction, start a reflector on owl-0 and ping it from owl-1. Comparing the two directions is the best check you have from owl's output alone:
- With working PTP and a symmetric route, the two directions agree within a few µs.
- Half their difference is the clock offset between the VMs plus half of any route asymmetry; the two can't be told apart from latencies alone. A real asymmetry of several ms between FABRIC sites has been seen, and a broken clock shows up as hundreds of ms, or as a negative latency.

### From a notebook

`--json` makes the output easy to use in Python:

```python
import json
out, err = node0.execute("sudo owl ping --json -c 20 10.134.130.2", quiet=True)
records = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
probes = [r for r in records if r["type"] == "probe"]
summary = records[-1]
print(summary["owl"]["min_ns"] / 1e6, "ms")
```

Each probe record has `seq`, `status` (`ok`, `lost`, `no_tx_ts`, `no_rx_ts` or `send_failed`), `owl_ns`, `rtt_ns`, and the raw timestamps `tx_ns` and `rx_ns`.

## Measuring continuously

`owl daemon` probes a list of peers at a fixed interval, reflects their probes, and writes records to a JSON Lines file or to InfluxDB. See [Running as a daemon](../README.md#running-as-a-daemon) in the README. On FABRIC it also checks its own clock against `ptp_kvm` every 10 seconds, logs `clock check: OK` or a warning, and marks every record with `ptp_ok`.

### Writing to a server outside FABRIC

A VM reaches servers outside FABRIC, such as InfluxDB, through its management interface. At sites where that
interface is IPv4-only, the VM's only IPv6 default route comes from the FABNetv6 router and doesn't lead outside
FABRIC. A server with an IPv6 address is then tried on IPv6 first, and every connection hangs until it times out
before trying IPv4: 10 s per POST for owl's InfluxDB sink. Data still arrives, but late, and the last batch can be
lost when the daemon stops. Make the VM try IPv4 first by enabling a line Ubuntu ships commented out:

```bash
sudo sed -i 's|^#\s*precedence ::ffff:0:0/96\s\+100|precedence ::ffff:0:0/96  100|' /etc/gai.conf
```

This is safe at every site: where management is IPv6-only, IPv4 fails at once ("Network is unreachable") and the
connection moves straight on to IPv6. It doesn't change any route, so probes over FABNetv6 are unaffected. To see
whether a VM is affected, `ip -6 route get <server's IPv6 address>` names a FABNetv6 interface (`proto ra`), and
`curl -6 https://<server>/` fails.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| One direction hundreds of ms, the other negative | a VM's NIC clock isn't synchronized | check step 3 on both VMs |
| Both directions plausible but differ by ms | a clock is slightly off, or the two directions take different routes | check step 3; if the clocks are fine, the asymmetry is real |
| Every hw probe `no_rx_ts` | the reflector wasn't told which interfaces to timestamp | restart it with `sudo` and `--iface` for the interface the probes arrive on |
| `needs root or CAP_NET_ADMIN` | `--clock hw` without `sudo` | use `sudo`, or `--clock sw` |
| `owl: command not found` | owl isn't installed as a command | install it (step 4), or use `python3 -m owl` from `~/owl` |
| Every probe `lost` | wrong address, no route between the VMs, or no reflector running | ping the address with the ordinary `ping`; check the reflector is running |
| InfluxDB sink slow, `lines not delivered at shutdown` | the VM tries the server's IPv6 address through FABNetv6 first | make it try IPv4 first, see [Writing to a server outside FABRIC](#writing-to-a-server-outside-fabric) |
| `phc2sys@*` units missing after the playbook | Ubuntu's `linuxptp` package was installed first, or the build failed | purge `linuxptp`, rerun the playbook, read its `fatal` lines |
| `phc2sys@*` stopped after a reboot | the kernel was upgraded and `ptp_kvm` is gone | install `linux-modules-extra-$(uname -r)`, then rerun the playbook |

**FABlib tip:** don't pass `timeout=` to `node.execute()` for these commands. FABlib turns it into `sudo timeout N <command>`, which breaks commands that start with `cd`.
