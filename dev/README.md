# dev/: FABRIC validation tooling (not part of the owl package)

| File | What it is |
|---|---|
| `fabric_two_node_test.ipynb` | The two-node FABRIC test, run on the FABRIC JupyterHub. It creates a slice with two VMs at PTP sites, sets up PTP and owl, checks the clocks, runs `owl ping` both ways × IPv4/IPv6 × hw/sw, runs `owl daemon` on both VMs, and prints a "Save and share" summary. |
| `make_two_node_notebook.py` | Generates the notebook. **Edit this, not the .ipynb**, then run `python3 dev/make_two_node_notebook.py dev/fabric_two_node_test.ipynb`. |
| `nbharness/` | Dry-runs the notebook's cells locally, with two Linux network namespaces standing in for the FABRIC VMs (software timestamps, no PTP). |

Dry run (needs Docker; takes about a minute):

```bash
docker run --rm --privileged -v "$PWD":/src:ro -v "$PWD/dev/nbharness":/h:ro python:3.9-slim bash /h/run.sh
```

The harness skips the setup cell (apt/ansible), fakes FABlib's node objects with `ip netns exec`, gives each
namespace its own `/tmp/owl-*` files, and switches the daemon cell to sw mode for 8 s. Expected in its output: hw
runs fail ("refused hardware timestamping", veth has no NIC clock), sw runs PLAUSIBLE, the clock check reports
"no clock data" (no ptp_kvm in a container), and summaries for both directions.
