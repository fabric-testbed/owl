# dev/: FABRIC validation tooling (not part of the owl package)

| File | What it is |
|---|---|
| `fabric_two_node_test.ipynb` | The two-node FABRIC test, run on the FABRIC JupyterHub. It creates a slice with two VMs at PTP sites, sets up PTP and owl, checks the clocks, runs `owl ping` both ways × IPv4/IPv6 × hw/sw, runs `owl daemon` on both VMs, and prints a "Save and share" summary. |
| `make_two_node_notebook.py` | Generates the notebook. **Edit this, not the .ipynb**, then run `python3 dev/make_two_node_notebook.py dev/fabric_two_node_test.ipynb`. |
| `fabric_bad_clock_test.ipynb` | The bad-clock test of `owl daemon`'s clock check. It creates its own slice (two VMs, PTP, owl), runs both daemons, and breaks owl-1's clock in two parts: its IPv4 NIC clock moved 1 ms ahead (expected: flagged by both daemons, latencies shift), then its system clock moved 1 ms ahead (expected: no flags, no shift, since hw timestamps don't use it). Each expectation is checked as PASS/FAIL, and the results are saved to a JSON file. |
| `make_bad_clock_notebook.py` | Generates it. **Edit this, not the .ipynb**, then run `python3 dev/make_bad_clock_notebook.py dev/fabric_bad_clock_test.ipynb`. |
| `nbharness/` | Dry-runs the notebooks' cells locally, with two Linux network namespaces standing in for the FABRIC VMs (software timestamps, no PTP). |

Dry run (needs Docker; takes about a minute):

```bash
docker run --rm --privileged -v "$PWD":/src:ro -v "$PWD/dev/nbharness":/h:ro python:3.9-slim bash /h/run.sh
```

The harness skips the setup cell (apt/ansible), fakes FABlib's node objects with `ip netns exec`, gives each
namespace its own `/tmp/owl-*` files, and switches the daemon cell to sw mode for 8 s. Expected in its output: hw
runs fail ("refused hardware timestamping", veth has no NIC clock), sw runs PLAUSIBLE, the clock check reports
"no clock data" (no ptp_kvm in a container), and summaries for both directions.

Dry run of the bad-clock notebook (about a minute):

```bash
docker run --rm --privileged -v "$PWD":/src:ro -v "$PWD/dev/nbharness":/h:ro \
  -e HARNESS=bad_clock.py -e NOTEBOOK=dev/fabric_bad_clock_test.ipynb python:3.9-slim bash /h/run.sh
```

The daemons run in sw mode with 6 s phases. Breaking and fixing a clock are no-ops, and offsets can't be measured.
Afterwards the harness runs the checks three more ways: on the records as collected (clock checks FAIL, because a
container has no clock check), on the same records edited to look like a real fault (expected: all PASS), and with
one detail wrong (expected: that check FAILs).
