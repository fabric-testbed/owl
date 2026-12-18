# OWL Clock Chain

*Last updated 2026-12-17.* Which clocks a one-way latency number on a FABRIC VM depends on, who keeps each one right, what can go wrong, and what owl2 does about it.

**Contents**
1. [Why one-way latency needs synchronized clocks](#1-why-one-way-latency-needs-synchronized-clocks)
2. [The six clocks behind one FABRIC timestamp](#2-the-six-clocks-behind-one-fabric-timestamp)
3. [The VF clock](#3-the-part-the-ptp-capable-site-story-leaves-out-the-vf-clock)
4. [Where along the packet's path each timestamp is taken](#4-where-along-the-packets-path-each-timestamp-is-taken)
5. [UTC or TAI](#5-utc-or-tai)
6. [What can still go wrong, and what catches it](#6-what-can-still-go-wrong-and-what-catches-it)
7. [What owl2 has chosen, and what is still open](#7-what-owl2-has-chosen-and-what-is-still-open)
8. [What this means for data collected with v1](#8-what-this-means-for-data-collected-with-v1)

## 1. Why one-way latency needs synchronized clocks

A ping's round-trip time uses one clock: the sender stamps the departure and the return. A one-way latency uses two, one on each machine:

```
owl(A→B) = t_rx on B's clock − t_tx on A's clock
if B's clock is ahead of A's by δ:  measured = true latency + δ
```

Any offset between the two clocks goes straight into the result, with nothing in the measurement itself to reveal it. A latency of 30 ms with clocks 1 ms apart is simply reported as 31 ms.

Running both directions gives two useful combinations, which the notebook's verdict uses:

```
owl(A→B) + owl(B→A)       = sum of true latencies   (δ cancels → should be just under the RTT)
[owl(A→B) − owl(B→A)] / 2 = δ + (path asymmetry) / 2
```

The sum checks that the *timestamps* are sane. The difference mixes clock offset with route asymmetry, and no measurement can pull those two apart. If it is near zero, both are probably small. If it is large, either the clocks disagree or the two directions take different routes.

> **Consequence:** clock synchronization has to be checked separately, by looking at the clocks themselves. The latency data can expose gross clock errors but can never prove the clocks are right.

## 2. The six clocks behind one FABRIC timestamp

"The VM has PTP" really means a chain of six clocks, each steered from the one before. The first three are on the physical host and FABRIC runs them. The last three are inside your VM and only stay right if the [`fabric-testbed/ptp`](https://github.com/fabric-testbed/ptp) playbook's services are running there.

```mermaid
flowchart LR
  subgraph host["Physical host · run by FABRIC"]
    GM["Site grandmaster<br/>GPS-referenced"] -->|"PTP (ptp4l)"| PF["Host NIC clock<br/>ConnectX PF hardware clock"]
    PF -->|phc2sys| HS["Host system clock<br/>CLOCK_REALTIME · UTC"]
  end
  subgraph vm["Your VM · kept right by the PTP playbook's services"]
    KVM["/dev/ptp_kvm<br/>reads the host system clock"]
    VS["VM system clock<br/>CLOCK_REALTIME"]
    VF["VF NIC clock /dev/ptp0<br/>its own clock, not the host's"]
    SW["software stamps<br/>--clock sw"]
    HW["hardware stamps<br/>--clock hw"]
    KVM -->|"phc2sys@CLOCK_REALTIME"| VS --> SW
    KVM -->|"phc2sys@iface"| VF --> HW
  end
  HS -->|KVM hypercall| KVM
```

Both VM clocks are steered from `/dev/ptp_kvm` by two separate `phc2sys` services: `phc2sys@CLOCK_REALTIME` and `phc2sys@<iface>`, one per dataplane interface.

| Clock | Steered by | Used for | If nothing steers it |
|---|---|---|---|
| **Site grandmaster** | GPS (FABRIC) | reference for the site | — |
| **Host NIC clock** (PF PHC on the hypervisor) | `ptp4l` on the host (FABRIC) | the host's PTP | not visible from a VM |
| **Host system clock** | `phc2sys` on the host (FABRIC) | what `ptp_kvm` returns | not visible from a VM |
| **`/dev/ptp_kvm`** | nothing; it only reads | source for both VM services | needs the `ptp_kvm` module (in `linux-modules-extra`) |
| **VM system clock** | `phc2sys@CLOCK_REALTIME` | sw timestamps, `time.time()` | drifts by ppm. CLEM: 0.9 ms off, 6.6 ppm |
| **VF NIC clock** | `phc2sys@<iface>` | hw timestamps | 0.3–0.9 s off, 2–10 ppm |

### `ptp_kvm` is not a hardware clock

It is a paravirtual device. Reading it makes a hypercall that returns the host's system time together with the CPU's timestamp counter at that instant. That lets the VM correct for how long the call itself took, so the result is the host's `CLOCK_REALTIME`, seen from inside the VM to well under a microsecond. Since the host's system clock is UTC, so is `ptp_kvm`. It cannot timestamp packets. It is only the way the host's PTP time gets into the VM.

## 3. The part the "PTP-capable site" story leaves out: the VF clock

When FABRIC marks a site `ptp_capable`, the first three clocks are synchronized. A VM's dataplane NIC is an SR-IOV *virtual function* (VF) of the same ConnectX card as the host's, and it shows up in the VM as its own PTP hardware clock, `/dev/ptp0`. That clock is **not** the host's synchronized clock. It starts from whatever time the VM had when its driver loaded and then runs freely on the card's oscillator, until a service inside the VM steers it.

Evidence from the FABRIC test runs on 2026-11-24 and 25:

- **Unsteered VF clocks were far off.** At UCSD and TOKY before the playbook was fixed: 0.3–0.7 s off and drifting 1.7–5.8 ppm. At CLEM, where the services weren't running: 0.88 s off and drifting 10.5 ppm. The host's clock was fine in both cases.
- **The VF accepts adjustments.** `phc2sys@<iface>` pulled it to within 0.65 µs. If the VF clock were the card's shared clock, one tenant's VM could move every other tenant's clock, so it must be the VF's own.
- **One oscillator, separate clocks.** The two VFs in the CLEM VM drifted almost identically (10.5476 and 10.5454 ppm) but were 5.5 µs apart.

> **Likely mechanism (inferred, not confirmed in NVIDIA's docs):** the mlx5 driver reads a free-running counter on the card, and each PCI function (the host's PF and every VF) builds its own adjustable clock on top of it, starting from the system time when the driver loads. A VM's system clock at boot comes from an emulated real-time clock with 1-second resolution, before anything corrects it. That would explain why unsteered VF clocks were off by a fraction of a second rather than by microseconds. This fits every measurement so far.

Consequences:

- `--clock hw` on a FABRIC VM is only valid while `phc2sys@<iface>` runs inside that VM. A synchronized host is not enough.
- The earlier worry that two `phc2sys` services (one for `ptp0`, one for `ptp1`) might fight over one card clock is probably unfounded: they are separate clocks.

## 4. Where along the packet's path each timestamp is taken

owl uses two timestamps per probe: one when it leaves the sender (TX) and one when it arrives at the receiver (RX). `--clock` selects which pair:

| | TX timestamp on A | RX timestamp on B | Clock on each VM |
|---|---|---|---|
| **`--clock hw`** | `TX_HARDWARE`: taken by the NIC as the packet goes onto the wire | taken by the NIC as the packet comes off the wire | VF NIC clock |
| **`--clock sw`** | `TX_SCHED`: taken by the kernel as the packet enters the queueing layer | taken by the kernel when it picks the packet up from the driver | VM system clock |

In the order they happen:

```
Sending (A)                                  Receiving (B)
1. owl calls sendto()                        1. NIC takes it off the wire    ← hw RX
2. UDP / IP                                  2. DMA, interrupt, NAPI poll
3. queueing layer (qdisc)     ← sw TX        3. kernel picks it up           ← sw RX
4. NIC driver                                4. UDP → socket
5. NIC puts it on the wire    ← hw TX        5. owl's recvmsg()
```

### Why `--clock sw` uses `TX_SCHED`, not `TX_SOFTWARE`

Linux's usual software send timestamp is `TX_SOFTWARE`, which the NIC driver takes at step 4. **Between two FABRIC VMs it is never recorded**, because the driver for their ConnectX VFs (`mlx5_core`) doesn't take it. It appears only when a VM sends to itself over loopback, which doesn't go through the NIC. With `TX_SOFTWARE`, every `--clock sw` probe between two VMs would have no send time.

`TX_SCHED` is taken by the kernel itself, before the packet reaches any driver, so it is always recorded. **`--clock sw` therefore uses `TX_SCHED`.**

Is a send timestamp recorded? (Tested on FABRIC VMs, same result for IPv4 and IPv6.)

| Send timestamp | Between two VMs | Loopback (a VM to itself) | Used by owl2 |
|---|---|---|---|
| `TX_HARDWARE` | yes | no (no NIC involved) | `--clock hw` |
| `TX_SCHED` | yes | yes | `--clock sw` |
| `TX_SOFTWARE` | **no** | yes | not used |

### What this means for accuracy

Apart from any clock error:

- **`--clock hw`:** both timestamps are taken within nanoseconds of the wire, so practically all the error is clock error.
- **`--clock sw`:** the TX timestamp is taken a few µs *before* the packet reaches the wire (queueing, driver, DMA), and the RX timestamp µs to tens of µs *after* it leaves the wire (interrupt and softirq, with virtualization overhead). sw latencies therefore read high, by roughly tens of µs, and are noisier.

## 5. UTC or TAI

PTP's native timescale is TAI, currently 37 s ahead of UTC. A common Linux setup keeps the NIC clock on TAI and converts to UTC only for the system clock. FABRIC VMs don't: `phc2sys -O +0` copies `ptp_kvm`, which is UTC, into the VF clock. So on FABRIC, **hardware timestamps are UTC**.

The danger is mixing the two timescales, which shows up as an error of about 37 s. owl never compares a hardware stamp with a software one, and the reflector returns "no timestamp" rather than a stamp of the other kind. The notebook's clock check recognizes both a UTC and a TAI NIC clock.

## 6. What can still go wrong, and what catches it

| Failure | Effect | Caught by the notebook | Caught by owl daemon |
|---|---|---|---|
| `phc2sys@<iface>` not running | hw off by up to ~1 s, drifting | yes (clock check) | yes: the daemon's clock check |
| `phc2sys@CLOCK_REALTIME` not running | sw off by ms, drifting | yes (each clock is judged against `ptp_kvm`, so a healthy VF clock isn't blamed) | yes, in sw mode; in hw mode it doesn't matter and isn't flagged |
| `ptp_kvm` module missing (kernel upgraded without `linux-modules-extra`) | neither service can run | yes | yes |
| **The host itself loses PTP** (grandmaster outage, host `ptp4l` unlocked) | `ptp_kvm` is wrong, and every clock in the VM agrees with it | **no** | **no**: needs a check from outside the VM (see below) |
| Route asymmetry | indistinguishable from clock offset in the latency data | not an error, but limits what the apparent offset can prove | — |
| TAI/UTC mix | ≈ 37 s | yes | yes; owl never mixes kinds |

> **The blind spot: the host.** Everything a VM can check is relative to `ptp_kvm`. If the host's own PTP fails, the VM's clocks follow it faithfully, and every check inside the VM still says "synced". Two ways to catch it from outside:
>
> - **Mesh consistency:** with all-to-all probing, one site's bad clock shifts every pair involving that site by the same amount, in opposite directions. The dashboard could flag that pattern.
> - **Coarse NTP check:** owl could compare its clock with public NTP occasionally (a few lines of standard-library Python). That only catches millisecond-scale errors, but those are the ones that ruin the data.

## 7. What owl2 has chosen, and what is still open

- **Decided: `--clock hw` is the default and the FABRIC mode.** It needs `phc2sys@<iface>` running in the VM, and its timebase on FABRIC is UTC.
- **Decided (2026-11-25): `--clock sw` uses `TX_SCHED` on every machine.** It works on every driver, including FABRIC's VFs. Expect sw latencies tens of µs higher and noisier than hw. Use it on hosts without a usable NIC clock.
- **Built (2026-11-25): owl checks clocks but doesn't manage them.** `owl daemon` measures the clock its timestamps come from (the VF clock in hw mode, the system clock in sw mode) against `ptp_kvm` every 10 s, using the same tightest-of-N method as the notebook. It flags records instead of dropping them.
  - Because a probe needs *both* clocks right, each daemon also sends its verdict to its peers as two flag bits in every report.
  - So each probe record carries `local_clock_ok`, `remote_clock_ok` and the combined `ptp_ok`, and summaries count the bad probes in `ptp_bad`.
  - Seen working on FABRIC with healthy clocks (2026-12-16); not yet with a bad one.
  - A daemon can only check its own VM's chain. A host-level PTP failure (the blind spot above) still shows as "ok".
- **Decided (2026-11-25): judge both VM clocks against `ptp_kvm`** when it exists, rather than against each other, so a broken system clock isn't reported as a broken NIC clock. The notebook's clock check and the daemon's both do this.
- **Decided: the Phase 3 slice manager verifies every VM itself**: services active and offsets small, and it treats a failing site as down. CLEM shows that the `ptp_capable` flag alone isn't enough.
- **Open: host-level PTP failures.** Mesh consistency in the dashboard, a coarse NTP check in owl, both, or neither.

## 8. What this means for data collected with v1

From the `v1-final` code:

- **Sender** (`owl_sender.py`): it finds the device that `phc2sys … -c CLOCK_REALTIME` uses as its source, which is `ptp_kvm`, the host's clock. It reads that device from Python just before `sendto()` and puts the time in the payload. If no such `phc2sys` is running, it exits. Only `--sys-clock` uses `time.time_ns()`, the VM system clock, rounded to a few hundred ns by the conversion to a float.
  - **Possibly the system clock without saying so (not confirmed).** `find_ptp_device_name` searches the whole `ps -ef` output and takes the *last* `-s` in it as the start of the device name. If the `phc2sys@<iface>` process, which also has `-s`, is listed after the `CLOCK_REALTIME` one (usually meaning it has the higher PID), the name comes out empty. v1 then uses `time.time_ns()`, after printing "Using PTP device". Whether this happened on a given VM depends on the order its services started.
- **Receiver** (`owl_capturer.py`): `tcpdump -j adapter_unsynced` records the raw *hardware* RX timestamp, which comes from the receiver's VF clock.

```
v1 latency = VF clock on B − host clock (via ptp_kvm) on A
```

- **The receiver side was only right while `phc2sys@<iface>` ran on the receiving VM.** Without it, values would be off by up to about a second and drift by about 0.4 s per day at 5 ppm. That kind of error is obvious, so periods where v1's dashboard showed plausible latencies most likely had steered VF clocks.
- **The sender side reads high.** The send time is taken in Python before the packet enters the kernel, so v1 includes the Python-to-kernel-to-wire time: tens of µs, with occasional larger spikes from timer scheduling or garbage collection. owl2 removes this by using the kernel's or NIC's own TX timestamp.
