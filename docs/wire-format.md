# OWL Wire Format

*Last updated 2026-12-17.* The UDP payloads owl sends between a sender and a reflector. You only need this to read packet captures, write another implementation, or change the format. The code is [`owl/packets.py`](../owl/packets.py).

## Two packet types

- **Probe:** sender → reflector, sent to UDP port 49005 by default.
- **Report:** reflector → sender, sent back to whatever address and port the probe came from.

Both start with the same 16-byte header. All integers are unsigned and big-endian (network byte order).

```
 byte  0      1      2      3      4           8                  16                 24
       ┌──────┬──────┬──────┬──────┬───────────┬──────────────────┬──────────────────┐
probe  │ ver  │ type │flags │ rsvd │  session  │       seq        │ (zero padding)   │
       ├──────┼──────┼──────┼──────┼───────────┼──────────────────┼──────────────────┤
report │ ver  │ type │flags │ rsvd │  session  │       seq        │      rx_ns       │
       └──────┴──────┴──────┴──────┴───────────┴──────────────────┴──────────────────┘
```

| Bytes | Field | Size | Meaning |
|---|---|---|---|
| 0 | `ver` | 1 | Format version, currently 1 |
| 1 | `type` | 1 | 1 = probe, 2 = report |
| 2 | `flags` | 1 | Bit flags (see below) |
| 3 | reserved | 1 | Sent as 0, ignored on receipt |
| 4–7 | `session` | 4 | Random number chosen by each sender run. The report echoes it. |
| 8–15 | `seq` | 8 | Probe sequence number, counting from 0 in each sender run. The report echoes it. |
| 16–23 | `rx_ns` | 8 | **Report only:** when the probe arrived at the reflector, in nanoseconds since the Unix epoch. 0 means the reflector had no timestamp of the kind the probe asked for. |

In Python's `struct` notation the header is `"!BBBxIQ"`, and a report adds `"!Q"`.

**Sizes:** a probe is 16 bytes, or larger if padded with zeros (`owl ping -s`, or `size` in the daemon config; 16 to 65507 bytes). A report is always 24 bytes. On the wire, add 28 bytes of IPv4 and UDP headers or 48 bytes of IPv6 and UDP headers.

## Flags

| Bit | Name | In a probe | In a report |
|---|---|---|---|
| `0x01` | `FLAG_HW` | "Send me your *hardware* (NIC) arrival time." If clear: the kernel's software arrival time. | Copied from the probe, so it says which kind of timestamp `rx_ns` is. |
| `0x02` | `FLAG_CLOCK_CHECKED` | not used | The reflector checks its own clock (`owl daemon` does). |
| `0x04` | `FLAG_CLOCK_BAD` | not used | At the reflector's last check, its clock was not synchronized, so this probe's latency is suspect. Only meaningful with `FLAG_CLOCK_CHECKED`. |

The reflector never substitutes one kind of timestamp for the other: if the requested kind is missing, it sends `rx_ns = 0`. `owl reflect` doesn't check its clock, so it sets neither clock flag, and the sender records the remote clock state as unknown.

## Example

A `--clock hw` probe with session `0x1A2B3C4D` and seq 5:

```
01 01 01 00  1a 2b 3c 4d  00 00 00 00 00 00 00 05
│  │  │  │   └ session    └ seq
│  │  │  └ reserved
│  │  └ flags: FLAG_HW
│  └ type: probe
└ version
```

The report from an `owl daemon` whose clock check is OK:

```
01 02 03 00  1a 2b 3c 4d  00 00 00 00 00 00 00 05  18 f1 db 8a 2b 3f 4d 50
   │  │                                            └ rx_ns = 1797459112775077200
   │  └ flags: FLAG_HW | FLAG_CLOCK_CHECKED              (2026-12-16 22:11:52.775077200 UTC)
   └ type: report
```

## What is not in the packet: the send time

The probe does not carry its own send time. The NIC (`--clock hw`) or the kernel (`--clock sw`) takes that timestamp after the payload is built, and gives it back to the sender on its socket's error queue. The sender keeps it locally, and when the report arrives, matches the two by `session` and `seq`:

```
one-way latency = rx_ns (from the report) − tx_ns (kept by the sender)
```

The report's own trip back plays no part in the one-way latency. It is only used for `rtt`, a sanity check.

## Rules for receivers

owl ignores, without error:
- a packet shorter than 16 bytes, or a report shorter than 24 bytes;
- a version other than 1, or an unknown type;
- a report whose `session` isn't the sender's own (a leftover from an earlier run, or another sender on the same port), or whose `seq` is already resolved (late or duplicate);
- bytes after the end of the fields above, and unknown flag bits.

## Changing the format

Flags can be added without a new version, because readers ignore bits they don't know. That is how the two clock flags were added. Any change to the layout needs a new `ver`; owl ignores packets of other versions, so mixing versions shows up as lost probes rather than wrong numbers.
