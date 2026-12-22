# owl2 — Architecture & Implementation Plan

**Created:** 2026-11-24
**Last updated:** 2026-12-22 (Step A done; Step C: jupyter-examples merged, new Artifact Manager version published, docs link fix merged; Step D: mflib and MeasurementFramework PRs wait for Charles, probably until January; fabric-docker-images PR open)

## Where we left off (2026-12-22)

**State.**
- **owl2 is on `main`** (2026-12-21, PR #14, merge commit `744e325`). Docs and notebooks clone `main`; the wiki links to `main`. `v2.0.0` is not tagged yet.
- The code is the version tested on FABRIC (`53eb30f`, unchanged through `76ca8ef`), plus three small fixes from 2026-12-18. The clock check says whether a clock is ahead or behind. The http sink counts a 2xx other than 204 as dropped and logs it once. `owl daemon --check` fails on a missing or empty `token_file`. Other later commits are docs and `dev/` tooling.
- **Phases 1 and 2 are done:** ping/reflect, the daemon, the jsonl and InfluxDB sinks, summaries, the clock check with remote clock state, `owl.pyz`, and the systemd unit. 54 tests pass in Linux containers on Python 3.9 and 3.13.
- **FABRIC tests:** the two-node test passed on 2026-12-16, and the bad-clock and three-node InfluxDB tests on 2026-12-18, including a confirmation run of the final InfluxDB notebook (13 of 13).
- **User docs:** `docs/fabric.md` and the user notebook `examples/fabric_two_node.ipynb` (2026-12-17). The notebook ran on FABRIC (TOKY ↔ AMST) and found a real 8 ms route asymmetry on FABNetv4. See "Fourth FABRIC run".
- **The dashboard redesign is a tentative plan with a mockup:** `latency-dashboard/.claude/dashboard-redesign-plan.md` on branch `dev`, which may still be uncommitted. The branch has no upstream yet.

**Waiting on others (2026-12-22):** Charles (`cscarp`) is probably out until January 2027; his two PRs aren't urgent.

| PR | What | Who |
|---|---|---|
| mflib#55 | remove `mflib/owl.py` and `owl_data.py` | Charles; ready to merge (jupyter-examples#360 is in) |
| MeasurementFramework#148 | remove the stale bootstrap `service_scripts/owl.py` | Charles |
| fabric-docker-images#139 | delete the v1 OWL Dockerfiles; README points to owl 2 | Michael Stealey (`mjstealey`) or Komal (`kthare10`); one should confirm Jenkins leaves the published images alone |

**jupyter-examples#360 merged 2026-12-21**, including the KNIT6 move (#361, which Komal merged into #360's branch first). **Now:**
- **Artifact Manager: done 2026-12-22.** The user published version 2026-12-22 and disabled the 2024 one; the download matches jupyter-examples `main`.
- **Docs link fix: done**, documentation-v2-dev#34 merged 2026-12-22.
- **In progress:**
  - "Demos and Tutorials" artifact: a new version built from `main` is ready to upload (drops the KNIT7 OWL notebooks, adds KNIT6 and KNIT9), if the user has edit rights; its authors are Komal and Paul Ruth.
- **On hold: the "Monitoring with MFLib Examples" artifact** (see Step C).

**Next for Claude:** Step B (dashboard). Step D is waiting only on its three PRs. Step A is done. **Way of working (2026-12-21):** a feature branch in every repo; get the user's approval before each important change and before each commit.

**FABRIC tests (all done):**
1. ~~Rerun the two-node notebook.~~ Done 2026-12-16 (FIU ↔ UCSD): hw, sw and the daemon's clock check all work. See "Third FABRIC run".
2. ~~Bad-clock test of the daemon's clock check.~~ Done 2026-12-18 (UCSD ↔ RUTG, `dev/fabric_bad_clock_test.ipynb`): all 22 checks passed. See "Bad-clock test".
3. ~~Three-node test with InfluxDB.~~ Done 2026-12-18 (FIU, HAWI, TOKY, `dev/fabric_influx_test.ipynb`), writing to the self-hosted InfluxDB the latency dashboard uses (v2.7.10), in test buckets `owl_test_raw` and `owl_test_1m`. **Decided (2026-12-18):** test against that server, because that's where production data goes and other apps rely on it. Every delivery check passed on the second run. See "InfluxDB test". The final notebook (`929a7ac`) then passed 13 of 13 on a new slice (AMST, CLEM, NCSA).

**Can be done without FABRIC:**
- **Dashboard:** collect colleagues' feedback on the mockup, then settle its open questions (auth: FABRIC token or API keys; host; rate limits; retention; map or no map).
- **Phase 3 API and dashboard:** can be built locally against a Docker InfluxDB fed by local daemons, as in the sink test.

**Notes for the next session:**
- **Test notebook:** edit `dev/make_two_node_notebook.py` and regenerate; dry-run with `dev/nbharness` (see `dev/README.md`).
- **User notebook:** `examples/fabric_two_node.ipynb` has no generator; edit it directly. Keep it in step with `docs/fabric.md`.
- **Clocks:** `docs/clock-chain.md` explains the clock chain and is the reference for anything clock-related.
- **Commits:** GPG-signed (`-S`). Claude can sign (pinentry-mac prompts if needed). `main` needs one approving review (or the admin bypass) and signed commits; work goes on `dev`. GitHub CLI calls need the account with write access to fabric-testbed repos.

This document supersedes `.claude/owl-redesign-plan.md` (2026-04) as the top-level plan. That file is still the detailed reference for the measurement core (socket setup, event loop, `MSG_ERRQUEUE` handling, hardware-timestamp filter). owl2 keeps that core and changes everything around it. Where the two conflict, this file wins.

## Roadmap after Phase 2 (2026-12-18)

Three things outside this repo depend on owl: the **dashboard** (`latency-dashboard`), the **documentation and sample notebook** (`documentation-v2-dev`, `jupyter-examples`, and possibly FABRIC's Artifact Manager), and the **service module**. They come after one step in this repo: **merging `owl2` into `main`**. Proposed order: A, B, C, D. The order of B and C is open (see the decisions below).

### Step A: merge `owl2` into `main` (first)

**Why first:**
- **Docs and the sample notebook** are what users copy. They should clone `main` (or a tag), not a development branch that will go away.
- **The dashboard's daemon VMs** install owl. Pinning them to `main` or a tag is better than pinning them to `owl2`.
- **Fixes to owl found later** in steps B to D become ordinary PRs to `main`. A long-lived `owl2` branch would only drift.

**Why it is safe:**
- Every v1 user found runs a pinned Docker image that is already on Docker Hub:
  - jupyter-examples' KNIT6 and KNIT7 demos, `mflib/run_owl.ipynb` and `complex_recipes/owl`, using `fabrictestbed/owl:0.1.3` to `0.2.0`;
  - `mflib/owl.py`.
- The only thing that clones `main` is `fabric-docker-images/owl/0.3.0/Dockerfile`, and only when that image is rebuilt. Step D retires it anyway.
- v1 stays at the `v1-final` tag.

**Steps:**
1. **On `owl2`, replace the hard-coded branch name `owl2` with `main`:**
   - `README.md`: the status note, and the `@owl2` install lines (`uv tool install` / `pipx install`).
   - `docs/fabric.md`: the `git clone -b owl2` line and its comment.
   - `examples/fabric_two_node.ipynb`: the branch it clones.
   - `dev/make_*_notebook.py`: `OWL_BRANCH`. Regenerate the three dev notebooks.
   - `CLAUDE.md`: the "Active Redesign" paragraph becomes "v2 lives on `main`; v1 is at `v1-final`".
   - Left as is: "owl2" as the name of the version, as in `docs/clock-chain.md` §7.
2. **Merge `origin/main` into `owl2`.** `main` has 2 commits `owl2` lacks: a Dependabot bump to v1's `requirements.txt`, which owl2 deleted. Resolve by keeping it deleted. (There is no Dependabot config file; the bump came from GitHub's Dependabot alerts and stops once `main` has no `requirements.txt`.)
3. **Run the checks:** unit tests on Python 3.9 and 3.13, and the three nbharness dry runs.
4. **Open a PR from `owl2` into `main`** for review, and merge it with a merge commit so `owl2`'s history stays readable.
5. **After the merge:**
   - Point the wiki links at `main` (they now point at `owl2` files).
   - Check that `main` is still GitHub's default branch.
   - Keep the `owl2` branch for a few weeks, then delete it.
   - Optionally, run `examples/fabric_two_node.ipynb` once on FABRIC from `main`.
6. **Tag `v2.0.0`: at the merge, or later** (see the decisions below).

**Done when:** `main` is owl2, the test suite passes on `main` (there is no CI; run it in Docker as in CLAUDE.md), and every notebook and doc clones `main`.

### Step B: dashboard (Phase 3, `latency-dashboard` repo)

As in "Repo 2" and the Phase 3 checklist:
1. Copy this plan into that repo's `.claude/`.
2. Settle the open questions from the mockup review: auth (FABRIC token or API keys), host, rate limits, retention, and map or no map.
3. Set up the InfluxDB buckets, retention and the write-only token.
4. Build the slice manager (`reconcile`, `sites.json`). Its daemon VMs:
   - install owl from `main` or a tag;
   - need the `/etc/gai.conf` IPv4-first line (see "InfluxDB test").
5. Build the API, then refactor the dashboard onto it.
6. Write the legacy backfill.

**owl's InfluxDB schema** (measurements, tags and fields; README "Running as a daemon") is the contract between the two repos. A change to it is an owl PR to `main`, made before the dashboard relies on it.

### Step C: documentation and sample notebook

- **Documentation** (`documentation-v2-dev`, `docs/guides/monitoring/owl-latency.md`):
  - The page describes v1: a sender and capturer, "GPS-disciplined timestamps", and four manual steps.
  - It links to the Artifact Manager artifact "One-Way Latency (OWL) Measurements" (`d7e7584b-3a2a-455b-8005-c420e604e7ec`).
  - Rewrite it for owl2 as a short page: what owl measures, why PTP matters, and links to the owl repo's `docs/fabric.md`, `docs/clock-chain.md` and the sample notebook. As with the wiki, the explanations stay in this repo and the docs site links to them rather than copying them.
  - **Done: PR documentation-v2-dev#32, merged 2026-12-21.** It also fixes the glossary entry.
  - **Decided (2026-12-21): OWL is kept apart from the docs site's PTP Timestamping page.** Someone else wrote that page and its PTP setup (install `linuxptp` yourself), which conflicts with owl's guide (the `fabric-testbed/ptp` playbook; a pre-installed `ptp4l` breaks it). So the PTP page no longer mentions OWL, and the OWL page links to owl's own PTP section instead. The user will ask the PTP page's author whether they'd change it; don't edit that page's instructions.
  - **Decided (2026-12-21): OWL removed from the MFLib pages** (MFLib Overview, Prometheus & Grafana related pages, glossary MF entry), in the same PR. See Step D.
- **Sample notebook:** `examples/fabric_two_node.ipynb` (cloning `main`). **Decided (2026-12-21): both `jupyter-examples` and the Artifact Manager.**
  - **`jupyter-examples`: PR #360** (branch `feature/owl2-notebook`), merged 2026-12-21. `complex_recipes/owl/owl.ipynb` is now a **full copy** of owl's notebook (name kept, so links still work), with a note in its first cell that the latest version lives in the owl repo (copied from owl `44f8f0d`). **When owl's notebook changes, re-copy it there.**
  - **Artifact Manager** (`artifacts.fabric-testbed.net`; the portal's Artifacts page is a front end to it). The artifact "One-Way Latency (OWL) Measurements" (`d7e7584b-3a2a-455b-8005-c420e604e7ec`) was created by Komal Thareja on 2024-09-12 in the project "FABRIC Tutorials", with the user as co-author; it has one version (2024-09-12, v1, 375 downloads). `jupyter-examples/artifacts.json` only records which folder matches which artifact: nothing syncs it, and Komal uploads new versions by hand.
    - **Decided (2026-12-21): upload the `jupyter-examples` folder as a new version of the same artifact; don't delete the artifact** (its UUID is linked from the docs and elsewhere, and its history stays). **Done 2026-12-22:** the user uploaded `fabric_examples/complex_recipes/owl` from `main` as version 2026-12-22 (an `owl.tgz` containing `owl/owl.ipynb`), updated the description, and disabled the 2024 version.
    - **Then:** (4) a docs PR in `documentation-v2-dev`: the OWL page links this artifact under "Earlier version" as v1; move it to "Get started" as the ready-to-run notebook. (5) Publish a new version of "Demos and Tutorials" (`public_demos`), whose 2024 version still contains the v1 KNIT7 OWL notebooks.
    - **Decided (2026-12-22): leave "Monitoring with MFLib Examples" alone until the rest of MFLib catches up.** It still contains `run_owl.ipynb` and the `KNIT6_owl*` notebooks. **Don't upload `fabric_examples/mflib` from `main` over it:** the published 2026-06-08 version has changes that `jupyter-examples` lacks (setup code in `prepare_a_slice`, `instrumentize_a_slice` and `prometheus_grafana`; a "currently not working" warning in `prepare_a_slice_via_images`; `START-HERE.ipynb`). Charles should know that `jupyter-examples` is behind.
    - **Later option:** the Artifact Manager can link an artifact to a public GitHub repo and import its releases or tags as versions (by hand or from GitHub Actions). Once owl is tagged (`v2.0.0`), the artifact could import owl's releases instead, so the notebook can't drift. Not decided.
- **v1 notebooks retired in #360:** deleted `mflib/run_owl.ipynb`, the five `mflib/KNIT6/KNIT6_owl*` notebooks and `public_demos/KNIT7/one_way_latency_measurements/`; indexes, `artifacts.json` and `prepare_a_ptp_enabled_slice.ipynb` no longer point at v1. **Decided (2026-12-21): delete, don't mark "OBSOLETE"**: a banner doesn't reach readers or LLMs that see only part of a notebook, and the notebooks would break once MFLib's OWL support is gone. For the record, the KNIT6 and KNIT7 indexes keep one line linking to the notebooks as archived at jupyter-examples `123f0a8`.
  - The user's old PR jupyter-examples#336 (v1 fix, plus moving `mflib/KNIT6` to `public_demos/KNIT6`) was closed as superseded; its `owl` branch still exists. The KNIT6 move became its own PR, jupyter-examples#361 (2026-12-21): stacked on #360, with `copier.py` and the MFLib and demos indexes fixed, and merged by Komal into #360's branch, so it reached `main` with #360.
- **Doesn't depend on the dashboard:** the notebook and docs cover `owl ping` between a user's own VMs. The page could mention the dashboard once it exists.

### Step D: service module

**Decided (2026-12-21): remove MFLib's OWL support.** owl doesn't need MFLib: users run `owl` directly (the notebook, `docs/fabric.md`), and the dashboard runs `owl daemon`. No thin mflib helper. The notebooks that called it are removed in jupyter-examples#360. Background:
- `fabric-docker-images/owl/README.md` calls OWL "a FABRIC Measurement Framework service module".
- Its pieces are:
  - `MeasurementFramework/instrumentize/experiment_bootstrap/service_scripts/owl.py`;
  - `mflib/mflib/owl.py` and `owl_data.py`, which run the Docker image with hardcoded paths, IPv4 and the `rocky` user;
  - the `fabrictestbed/owl` Docker image.
- **Done 2026-12-21 (PRs open, reviewer Charles Carpenter, `cscarp`, who maintains both repos):**
  - **mflib#55** (branch `remove-owl`) deletes `mflib/owl.py` and `owl_data.py`. Nothing else in mflib imports them, and they have no docs page. Dependencies are unchanged (`scapy` and `pandas` are also used by `mf_timestamp.py`). Its prerequisite, jupyter-examples#360, is merged. Charles is preparing mflib 1.1.0 on `dec26changes`, which doesn't touch OWL.
  - **MeasurementFramework#148** (branch `remove-owl`) deletes `service_scripts/owl.py`. `setup_service_dirs.py` runs every `service_scripts/*.py` on meas-node setup, and this one copied from `user_services/owl/`, which no longer exists. (`meas_node_binaries.tgz` only matches "owl" in `lowlydba`; it has nothing of OWL's.)
- **`fabric-docker-images`: PR #139 open 2026-12-22** (branch `retire-owl-v1`, from `master`): deletes the 11 v1 Dockerfiles and replaces `owl/README.md` with a "v1 retired" note. The images already on Docker Hub stay, so pinned users keep working.

### Decisions to make

1. **When to tag `v2.0.0`:** at the merge, or once the dashboard has settled the schema. Suggested: wait, so that a schema change found during Step B doesn't need a 2.0.1 at once.
2. ~~**The order of B and C.**~~ Decided 2026-12-21: C first, then D, then B.
3. ~~**Where the sample notebook is published.**~~ Decided 2026-12-21: both (`jupyter-examples` first, then the Artifact Manager).
4. ~~**What the service module (Step D) becomes.**~~ Decided 2026-12-21: remove MFLib's OWL support; owl doesn't need MFLib.

## Context

OWL measures one-way latency between FABRIC VMs using PTP-synced clocks. The current stack is fragile and heavy:
- Docker per sender/receiver pair, about 400 containers for 20 sites.
- A tcpdump → rotating PCAP → `tail -f | tcpdump -A` → regex → InfluxDB pipeline.
- A C extension that finds the PTP device by grepping `ps`.
- IPv4 only.

Site names are attached only inside the dashboard, using a hand-written `slice.csv`. The monitoring slice has been rebuilt with new IPs at least three times (2025-08, 2026-07, 2026-09), so data keyed by IP is ambiguous across rebuilds. There is no API. Users have asked for an on-demand "latency between SITE1 and SITE2" answer from a standby slice, triggered from the testbed GUI.

### Platform facts that shape the design

These come from exploring fabrictestbed-extensions, ControlFramework, MeasurementFramework, mflib, jupyter-examples and loomai.
- **Management NIC:** reachable inbound only via bastion SSH, plus ICMP. Outbound works over IPv6 with DNS64/NAT64, which is how nodes reach InfluxDB today. So any service-to-VM control channel would have to SSH through the bastion. Answering on-demand from continuous data avoids that.
- **Lease:** the default is 24h and the maximum is about 2 weeks. A `Slice.NoLimitLifetime` project tag allows up to 26 weeks; we can get it.
- **PTP-capable sites:** fablib's `site['ptp_capable']`. VM-side PTP is set up with the `fabric-testbed/ptp` Ansible playbook; see the reference sequence in FABlib's `fablib/crease/crinkle.py:93-131`.
- **Current OWL users:** `mflib/mflib/owl.py` runs the Docker image with hardcoded paths, IPv4 and the `rocky` user. Several notebooks (KNIT6, MF OWL service) are already broken. All of these get cleaned up at the end.
- **A public-API pattern to follow:** FABRIC's `infrastructure-metrics.fabric-testbed.net`.

## Big picture

```
 repo: owl  (generic, FABRIC-agnostic, pure Python stdlib, Py ≥3.9)
 ┌──────────────── VM at site A ────────────────┐        ┌── VM at site B ──┐
 │ owl daemon (systemd)                          │ probe  │ owl daemon       │
 │  • reflects incoming probes (rx_hw_ns back)   │──────▶ │  stamps RX in HW │
 │  • probes every peer every N s                │◀────── │  report(rx_hw)   │
 │  • latency = rx_hw − tx_hw (on sender)        │ report │                  │
 │  • sinks: stdout/JSONL file | HTTP line-proto │        └──────────────────┘
 └───────────────┬───────────────────────────────┘
                 │ outbound HTTPS over mgmt NIC (IPv6/NAT64), batched line protocol,
                 │ tags already carry site names (from config labels)
                 ▼
 repo: fabric-latency (grows out of latency-dashboard; FABRIC-specific)
 ┌──────────────────────────────────────────────────────────────────────┐
 │ InfluxDB (self-hosted v2)  bucket owl_raw (~7 d retention)           │
 │                            bucket owl_1m  (1-min summaries, keep)    │
 │ API  /api/v1/sites /latest /latency /matrix  (only DB reader)        │
 │ Dashboard (Dash) → calls the API, no direct Flux                     │
 │ ── on a separate admin host ──                                       │
 │ slice manager (FABlib, cron): reconcile 1 VM per PTP site, install   │
 │   owl + PTP, generate daemon config (peer IP + site label),          │
 │   publish sites.json to the API host                                 │
 │ legacy backfill: dated slice.csv files → add site tags to old data   │
 └──────────────────────────────────────────────────────────────────────┘
 Portal / LoomAI "latency SITE1→SITE2" button → GET /api/v1/latest
```

## Decisions (2026-11-24)

- **Repos:**
  - `owl` is a generic, FABRIC-agnostic tool.
  - A separate FABRIC repo, grown from `latency-dashboard`, holds the slice manager, API, dashboard and backfill.
  - owl2 lives in this repo as v2.0. Tag the last old commit `v1-final`, build on a branch, then merge.
- **Language:** Python 3.9+, standard library only, shipped as a single-file zipapp. Precision comes from the NIC's hardware timestamps, which every language reads the same way, so it doesn't depend on the language. The C extension goes away.
- **No Docker:** run under systemd on the VM.
- **Ingest:** the daemon batches line protocol and POSTs it directly to InfluxDB with a write-only token scoped to the bucket. There is no separate shipper process.
- **Site names:** written at the source. The slice manager writes peer labels (site codes) into each daemon's config, and the daemon emits them as tags.
- **On-demand:** answered from recent continuous data (≤ about 5 s old). No fresh-probe trigger channel.
- **Slice:** one no-limit-lifetime slice for both monitoring and on-demand.
  - Probe interval 5 s.
  - Raw samples kept about 7 days; 1-minute summaries kept indefinitely.
  - FABNetv4 only at first; FABNetv6 later. The tool supports both from day one.
- **API:** read-only, with rate limiting. It runs as Flask routes under `/api/v1` on the Dash server (`app.server`), so there is one deployable unit.
  - *Revised 2026-11-25:* the API requires a token (proposal: the user's FABRIC token, as FABlib uses; not decided). The dashboard pages, including Health, stay public; the dashboard calls the API server-side.
  - Endpoints and response shapes are drafted in the dashboard design mockup (Design canvas "FABRIC Latency Dashboard", API page): `/latest`, `/latency`, `/matrix`, `/sites`, `/health`.
    - Sites are site codes; latencies are `_ms`; times are RFC 3339 UTC or relative (`-24h`).
    - Every latency carries `ptp_ok`.
    - Errors are 400/401/404/429 with `{error, detail}`.
- **InfluxDB:** stay on self-hosted v2. Only the API's query module would change for a future v3 move.
- **Hosting:**
  - API and dashboard run on the InfluxDB host.
  - The reconcile cron job runs on a separate admin machine, so the FABRIC token and bastion key stay off the public host.
- **Compatibility:** no backward compatibility, except a one-time backfill that maps old IP-tagged data to sites.

## Repo 1: `owl` (generic tool)

**Measurement core.** Keep the 2026-04 design from `owl-redesign-plan.md`:
- Probe/report packets.
- `SO_TIMESTAMPING` with RAW_HARDWARE.
- `SIOCSHWTSTAMP` with `HWTSTAMP_FILTER_ALL`.
- `MSG_ERRQUEUE` to read the TX timestamp.
- A single-thread selector loop and `reap_stale`.

Changes from 2026-04:
- **IPv4 and IPv6:** resolve with `getaddrinfo`, use `AF_INET6` sockets, and parse the cmsg the same way for both. One socket per address family in use.
- **Packet:** add a version byte so the format can change later: `[ver][type][seq]…`.
- **No third-party dependencies:**
  - Replace `psutil` with `socket.if_nameindex()` plus an address lookup via ioctl or `ip -j addr`.
  - Replace YAML config with a JSON file and CLI flags.
- **Distribution:** single-file zipapp `owl.pyz`. It is also installable with pip or `uv tool install` from git. A systemd unit file ships in the repo.
- **Commands:**
  - `owl ping <peer>`: ping-like per-probe lines plus a summary, and `--json` output.
  - `owl daemon -c config.json`: all-to-all prober and reflector.
- **Labels:**
  - Config: `{"label": "STAR", "peers": [{"addr": "10.140.135.2", "label": "PSC"}, ...]}`.
  - Labels are generic strings emitted as output tags.
- **Sinks, in process and pluggable:**
  - `stdout` / `jsonl` file, the default.
  - `http-lineprotocol`: batched POST via `urllib` to any line-protocol endpoint (InfluxDB v2/v3, Telegraf, VictoriaMetrics). It keeps a bounded in-memory retry buffer. If the endpoint is down, measurement continues; on overflow the oldest points are dropped and counted.
  - **Summaries:** every `summary_sec` (default 60), emit a per-peer summary (count, lost, min, p50, mean, max, stddev) alongside the raw samples. Raw and summary samples can be routed to different buckets or measurements.
- **Clock-health guard:** each round, compare the dataplane NIC's PHC with `CLOCK_REALTIME`, using the tightest of N `clock_gettime` triples on the `/dev/ptpN` fd, or the `PTP_SYS_OFFSET` ioctl. Mark samples `ptp_ok=false` rather than dropping them. The FABRIC test (2026-11-24) showed this is essential: without `phc2sys@<iface>` the PHC drifts by ppm and is off by hundreds of ms.
- **Counters:** probes sent, TX-timestamp failures, zero RX timestamps, reaped and sink drops, logged each round to journald.

## Repo 2: FABRIC latency service (`latency-dashboard`, possibly renamed `fabric-latency`)

- **Slice manager** (`slice/`, FABlib): an idempotent `reconcile`, run hourly by cron on the admin host.
  1. Find active sites where `site['ptp_capable']` is true.
  2. Make sure each has exactly one VM with a FABNetv4 NIC.
  3. Run the `fabric-testbed/ptp` playbook.
  4. Install `owl.pyz` and its systemd unit.
  5. Write the daemon config with every peer's IP and site label plus the write-only InfluxDB token.
  6. Restart the daemon only if the config changed.
  7. Renew the slice if needed.
  8. Write `sites.json` (site, VM, IPs, lat/lon, `since`) and publish it to the API host.
- **Data model (InfluxDB v2):** what owl's `http-lineprotocol` sink writes (revised 2026-11-25, when the sink was built):
  - Measurement `owl` for probes and `owl_stats` for counters.
  - Probe tags: `src_label, dst_label` (the slice manager sets them to site names), `src_ip, dst_ip, af` (address family, 4 or 6), `clock`, `status`.
  - Probe fields: `seq, owl_ns, rtt_ns, tx_ns, rx_ns`, plus `ptp_ok` once the clock-health guard exists.
  - Lost probes are written too, without `owl_ns`/`rtt_ns`, so loss is queryable by `status`.
  - Changes from the original draft: `src_site/dst_site` became `src_label/dst_label`, because owl stays FABRIC-agnostic. `latency_ns` became `owl_ns`, matching `owl ping`. `tx_hw_ns/rx_hw_ns` became `tx_ns/rx_ns`, because they are software timestamps in sw mode and the `clock` tag says which.
  - Raw samples go to `owl_raw` (~7 d retention); summaries go to `owl_1m` (kept indefinitely).
  - Rough load: 30 sites × 29 peers / 5 s ≈ 174 points/s raw, ≈ 15 points/s summaries.
- **API:** Flask routes on the Dash server. It is the only component that knows Flux, and all queries are parameterized. Endpoints:
  - `GET /api/v1/sites`
  - `GET /api/v1/latest?src=&dst=`: last N raw samples plus their age. This is the on-demand answer.
  - `GET /api/v1/latency?src=&dst=&start=&end=&step=`: reads `owl_1m`, or raw for short windows.
  - `GET /api/v1/matrix`: latest all-pairs grid.
- **Dashboard:** keep Dash but make it a client of the API.
  - Drop `slice.csv` and the `.str.contains` site matching.
  - Add a latest matrix/map view and an on-demand "SITE1 → SITE2" form.
  - Remove `debug=True` and stop printing the token.
- **Legacy backfill:** a one-time script that applies the dated `data_*/slice.csv` files as time-ranged IP→site maps and rewrites old points with site tags into the new schema.
- **Portal/LoomAI integration:** both call `GET /api/v1/latest`. No inbound access to VMs is needed.

## Cleanup (last phase)

- **mflib:** replace `mflib/owl.py` and `owl_data.py` with a thin "install owl.pyz + run `owl ping --json`" helper, or remove them.
- **jupyter-examples:** remove or rewrite the KNIT6, KNIT7 and `complex_recipes/owl` notebooks.
- **MeasurementFramework:** delete the stale `instrumentize/experiment_bootstrap/service_scripts/owl.py`.
- **Docker Hub:** retire the `fabrictestbed/owl` image.
- **Docs:** update `documentation-v2-dev` `docs/guides/monitoring/owl-latency.md`.

## Still open (decide during implementation)

- The name of repo 2 (`fabric-latency`, or keep `latency-dashboard`).
- The VM image for the slice: Ubuntu 24.04 (Python 3.12) vs Rocky, whichever the `fabric-testbed/ptp` playbook supports best.

## Verification

- `owl ping` between two PTP VMs:
  - Latency is roughly RTT/2 on symmetric paths.
  - There are no zero timestamps.
  - It works over FABNetv4 and FABNetv6.
- The daemon on 3 VMs produces all 6 directed pairs, and summaries reach `owl_1m` with correct site tags.
- Stop InfluxDB for 5 minutes: measurement continues, the buffer drains on recovery, and the drop counter is logged.
- Reconcile is idempotent: running it twice changes nothing. Removing a site makes the peers drop it.
- API: `/latest` returns samples less than 2 intervals old, and `/latency` agrees with the raw data.
- Backfill: old IP-tagged series appear under the correct sites for each dated range.

## Phase 1 implementation notes (2026-11-24)

Decisions made while building, which refine the design above:

- **Wire format.**
  - Probe: 16 bytes, `ver, type, flags, reserved, session:u32, seq:u64`, optionally padded with `-s`.
  - Report: 24 bytes, the header plus `rx_ns:u64`.
  - `session` is random for each sender run, so stale or foreign reports are ignored.
  - `FLAG_HW` in a probe asks for the hardware RX timestamp; without it the reflector returns the software one. The reflector returns `rx_ns=0` rather than substituting a timestamp of the other kind.
- **TX timestamps are matched with `SOF_TIMESTAMPING_OPT_ID` keys**, not by "send, then read the next error-queue entry" as in the April plan. Report sends and driver delays can interleave error-queue entries, so ordering isn't reliable.
  - After a failed `sendto()`, the socket resets the kernel counter (toggling SO_TIMESTAMPING) and starts a new token generation, so matching can never drift off by one.
  - This also makes the daemon's batched sends (Phase 2) straightforward: no blocking wait after each probe.
- **Reports go back to the probe's source address and port.** `owl ping` uses an ephemeral port, so it can probe a host running the daemon on 49005, even from a host that runs the daemon itself. The single default port is 49005 (49006 from the April plan is dropped).
- **`owl reflect`** is a standalone reflector, like `iperf -s`, so ad-hoc tests don't need the daemon.
- **`--clock hw|sw`.**
  - Software timestamps (kernel, `CLOCK_REALTIME`) are a first-class mode, not just a test fallback.
  - Hardware timestamps are in the NIC PHC's timebase, often TAI, about 37 s ahead of UTC. Never mix the two kinds.
- **The April plan's `SOF_TIMESTAMPING_*` bit values were wrong** (TX_HARDWARE is `1<<0`, not `1<<2`). `owl/sockets.py` has the correct values from `linux/net_tstamp.h`.

### FABRIC two-node hardware test results (2026-11-24)

Run with `dev/fabric_two_node_test.ipynb`.
- **Setup:** UCSD ↔ TOKY, `default_ubuntu_22` (kernel 5.15.0-185), dataplane NICs are ConnectX VFs (`mlx5_core`, fw 20.43), owl at `ae80b6f`.
- **Earlier open risk:** whether a VF's NIC hardware clock (PHC) is disciplined at all. Answer: only if the PTP playbook's `phc2sys` services run.

**Clocks.**
- **Before PTP was set up correctly,** each NIC's PHC was free-running: 0.3–0.7 s off the host clock, drifting 1.7–5.8 ppm. Raw `--clock hw` across sites would have been meaningless.
- **The `fabric-testbed/ptp` playbook does sync it.** Besides `phc2sys@CLOCK_REALTIME`, it starts `phc2sys@<iface>` for every interface with a PHC. That service steers the NIC's PHC from `ptp_kvm` with `-O +0`, so the PHC runs on UTC, not TAI. A VF *is* allowed to adjust its PHC.
- **Measured with those services running:** system clock vs `ptp_kvm` within 0.4–0.5 µs, and NIC PHC vs system clock within 0.4–0.65 µs. Drift is under 0.06 ppm.
- **One clock per card:** both VFs on a VM (`/dev/ptp0`, `/dev/ptp1`) read identically, so they are probably one card clock steered by two `phc2sys` instances. That caused no visible problem. If hw results ever look noisier than expected, run one `phc2sys` per physical clock.

**`owl ping --clock hw`: works.** 50/50 probes in every run.

| | UCSD→TOKY min | TOKY→UCSD min | rtt min | rtt − sum |
|---|---|---|---|---|
| IPv4 | 54.331 ms | 62.498 ms | 116.898 ms | 69 µs |
| IPv6 | 62.499 ms | 62.500 ms | 125.077 ms | 78 µs |

- **Clock agreement:** over IPv6 the two directions differ by 0.2 µs, which bounds the clock offset between the VMs.
- **Reflector turnaround:** `rtt − sum`, 69–78 µs. It does not affect `owl`.
- **IPv4 routing is asymmetric:** the two directions differ by 8.2 ms. That is real (the clocks are proven consistent), and it is exactly what RTT/2 hides.
- **Jitter:** average − min is 13–37 µs.

**`--clock sw`: broken on these VMs (fixed 2026-11-25, see below).**
- `mlx5_core` on 5.15 produces no software TX timestamps; `ethtool -T` lists only `hardware-*` capabilities. Loopback works on the same VM, and running as root makes no difference.
- Every sw run is `no_tx_ts`.

### Second FABRIC run (2026-11-25): CLEM ↔ NCSA

Same notebook and image, owl at `0a61f76`, plus a TX timestamp diagnostic that sends one packet per timestamp kind from each VM.

**TX timestamp kinds on `mlx5_core` VFs** (both VMs, IPv4 and IPv6 alike):

| flags | to the FABNet peer | to loopback |
|---|---|---|
| `TX_SOFTWARE` (with or without OPT_ID) | nothing | SND |
| `TX_HARDWARE` | SND, hw time | nothing |
| `TX_SCHED` | SCHED, sw time | SCHED |

**Decision: `--clock sw` now uses `TX_SCHED` everywhere, not `TX_SOFTWARE`.**
- It is taken in `__dev_queue_xmit()` for every device, so sw mode means the same thing on every driver.
- It gives one error-queue entry per packet, so OPT_ID matching is unchanged.
- It is earlier than the driver's timestamp by the time spent in the qdisc and driver, usually a few µs. That is small next to the sw RX timestamp's own interrupt and softirq latency.
- Preferring SND and falling back to SCHED was rejected: a run could mix the two kinds, and matching would have to wait for a second entry that may never come.

**PTP failed on one VM (owl-a at CLEM)**, even though FABRIC lists CLEM as PTP-capable.
- `phc2sys@*` inactive, `/dev/ptp_kvm` present: the system clock was 0.9 ms off `ptp_kvm` and drifting 6.6 ppm, and the NIC PHC was 0.88 s off and drifting 10.5 ppm. The cause is not known yet.
- The hw runs still completed: A→B 903.93 ms, B→A −858.55 ms. The verdict said BROKEN. The apparent offset (881.24 ms) matches the clock check's PHC offset (0.8815 s), and sum vs rtt still agreed (turnaround 0.28 ms), because the offset cancels in the sum. That validates both the clock check and the verdict logic.
- `ptp_capable` therefore does not guarantee working PTP on a given VM. The notebook now prints the `phc2sys` status, journal and playbook errors when the service isn't running, and warns before measuring. The Phase 3 slice manager must check the clocks itself and treat a failed site as down.

### Third FABRIC run (2026-12-16): FIU ↔ UCSD

Same notebook and image, owl at `53eb30f`, PTP services running on both VMs. Raw results: `owl2_two_node_FIU_UCSD_20261216T221430Z.json` (not in the repo).

**`owl ping`: 400/400 probes ok,** all four verdicts PLAUSIBLE. Medians:

| | FIU→UCSD hw | UCSD→FIU hw | FIU→UCSD sw | UCSD→FIU sw |
|---|---|---|---|---|
| IPv4 | 33.4717 ms | 33.4704 ms | 33.4936 ms | 33.4977 ms |
| IPv6 | 33.4731 ms | 33.4702 ms | 33.4930 ms | 33.4958 ms |

- **`--clock sw` works end to end on mlx5 VFs.** It reads 20–27 µs higher than hw, with about 5 µs of jitter; hw jitter is under 0.5 µs (first probe excluded).
- **Clocks (notebook check):** system clock vs `ptp_kvm` 0.41–0.47 µs, NIC PHC vs system clock 0.42–0.64 µs, drift under 0.1 ppm.
- **Clock agreement:** the hw directions differ by 1.3–2.9 µs, so the apparent offset is under 1.5 µs.
- **First probe of a hw run can be slow:** in 3 of the 4 hw runs, seq 0 had a one-way latency 0.86–0.91 ms above the median. The delay is between the two NIC timestamps, so it is not owl or the sending kernel. Cause not established (a first-packet slow path in the host or network is one guess). It accounts for nearly all of those runs' avg − min and mdev, so prefer min or median for short runs. The daemon's first window did not show it.

**Daemon: 240/240 probes ok** over 60 s in hw mode, nothing dropped, summaries both ways for IPv4 and IPv6.
- The clock check found both VFs' PHCs, read `/dev/ptp_kvm`, and reported OK (worst logged offset 0.7 µs). `ptp_ok` was true in all 28 summaries, which needs the local and the remote verdict, so the report flags work between VMs.
- Over the minute, the IPv4 medians moved by +1.2 µs one way and −1.2 µs the other: the clocks moving relative to each other, not the path.
- **Not tested:** a clock that is actually bad.

**Consequences for later phases:**
- **`--clock hw` stays the default and is the FABRIC mode.** Its timebase there is UTC.
- **Clock-health guard (Phase 2):** judge each dataplane NIC's PHC and `CLOCK_REALTIME` against `/dev/ptp_kvm` when it exists (against each other otherwise), as the notebook's clock check does since 2026-11-25. Offsets should be within a few µs and drift under 1 ppm (drift over 5 s is noise below ~0.2 ppm). Mark samples `ptp_ok=false` otherwise. Losing `phc2sys@<iface>` silently corrupts hw data, and that was the first failure seen here.
- **Slice manager (Phase 3):** must verify that `phc2sys@CLOCK_REALTIME` *and* `phc2sys@<dataplane iface>` are active.
- **Don't install Ubuntu's `linuxptp` package before the playbook.** The playbook then skips installing gcc/make, its linuxptp 4.4 build fails, and no `phc2sys` units are created.
- **FABlib pitfall:** `node.execute(timeout=N)` runs `sudo timeout N <cmd>`, which breaks commands that start with a shell builtin such as `cd`.
- **Image:** `default_ubuntu_22` works with the playbook. This partly settles the image question in "Still open".

### Fourth FABRIC run (2026-12-17): TOKY ↔ AMST, user notebook

First run of the user notebook `examples/fabric_two_node.ipynb` (owl built from `owl2`; code unchanged since `53eb30f`). Screenshots only, no raw results saved. owl-0 at TOKY, owl-1 at AMST.

**Clocks:** after the regex fix below, all six `phc2sys` clocks were synchronized: rms 13–185 ns, max 23–323 ns from `ptp_kvm`.

**`owl ping`, hw, 20 probes per row, all 80 ok:**

| | owl min | owl median | rtt min |
|---|---|---|---|
| FABNetv4 TOKY→AMST | 135.474 ms | 135.517 ms | 262.858 ms |
| FABNetv4 AMST→TOKY | 127.292 ms | 127.305 ms | 262.859 ms |
| FABNetv6 TOKY→AMST | 135.460 ms | 135.517 ms | 271.022 ms |
| FABNetv6 AMST→TOKY | 135.457 ms | 135.463 ms | 271.016 ms |

- **A real route asymmetry on FABNetv4:** AMST→TOKY is 8.17 ms shorter than on FABNetv6, while TOKY→AMST matches FABNetv6 to 14 µs. The clocks aren't the cause:
  - FABNetv6 between the same VMs agrees to 1.5 µs, and every clock on a VM follows the same `ptp_kvm`.
  - The FABNetv4 round trip is shorter by the same 8.16 ms, and a round trip is timed on one VM only, so no clock offset can change it.
- **This is the first observed case of what one-way latency is for:** ping would only have shown a round trip 8 ms shorter.
- **rtt − sum** (the reflectors' turnaround) was 92–99 µs. TOKY↔AMST is the longest pair tested so far.

**Notebook bugs found and fixed in this run:**
- **The clock check's regex missed padded numbers.** `phc2sys` prints `rms %4.0f max %4.0f`, so values under 1000 ns have extra spaces. The cell then showed "no summary yet" for the good clocks, and stale start-up lines for the rest.
- **The direction check called a half difference over 1 ms "the clocks disagree".** It now compares the networks: when the other network between the same VMs is symmetric, it reports route asymmetry.

**Consequence for Phase 3:** the dashboard must not flag large direction differences as clock faults. Clock health comes from the clock check (`ptp_ok`), not from comparing the two directions. Showing the per-direction difference next to the clock state makes asymmetric routes visible.

### Bad-clock test (2026-12-18): UCSD ↔ RUTG

`dev/fabric_bad_clock_test.ipynb`, owl at `75212d6` (code unchanged since `53eb30f`), hw mode, owl-0 at UCSD, owl-1 at RUTG. Two parts on owl-1, each with a 40 s baseline, fault and recovery. Raw results: `owl2_bad_clock_UCSD_RUTG_20261218T170919Z.json` (not in the repo). **All 22 automatic checks passed.**

**Part 1: owl-1's IPv4 NIC clock moved 1 ms ahead** (`phc2sys@enp8s0` stopped, `phc_ctl enp8s0 adj 0.001`):
- **owl-1's log:** `NOT SYNCHRONIZED … /dev/ptp1 (enp8s0) is -1.001 ms from /dev/ptp_kvm`, then OK again after `phc2sys` restarted. Its stats showed `clock_ok=False`, `clock_offset_ns` −1000384 and −1000190. owl-0 never flagged itself.
- **Flags in both directions:** every probe from owl-1 had `local_clock_ok=false`, and every probe from owl-0 to owl-1 had `remote_clock_ok=false` (from the report flags). All had `ptp_ok=false`, and 24 of 52 summaries had `ptp_ok=false`. This is the first time the report flags have been seen carrying a bad clock between VMs.
- **The latencies match the clock exactly:** the NIC clock moved +1000.0 µs (measured against `ptp_kvm`). IPv4 latencies moved +1000.1 µs owl-0→owl-1 and −1000.2 µs back. IPv6, on the other NIC, moved under 0.3 µs.
- **Timing:**
  - **Detection:** the first flagged probe was 3 s after the fault, at the next 5 s check. The 4 IPv4 probes before it had wrong latencies but `ptp_ok=true`, so with the default 10 s interval up to 10 s of wrong data can go unflagged.
  - **Recovery:** after the restart, `phc2sys` took about 4.7 s to step the clock back. Flags cleared at the following check, about 8 s after the restart.
- **Over-flagging, as designed:** 96 probes with correct latencies were marked bad. 90 were IPv6, because the verdict covers the whole VM, not each NIC. The other 6 were IPv4 probes after the clock was fixed but before the next check.

**Part 2: owl-1's system clock moved 1 ms ahead** (`phc2sys@CLOCK_REALTIME` stopped, `phc_ctl CLOCK_REALTIME adj 0.001`):
- The system clock was measured +1000.4 µs off, and both NIC clocks moved under 0.5 µs.
- Nothing was flagged: 492 of 492 probes had `ptp_ok=true`, and every latency moved under 1 µs. This confirms that hw mode doesn't depend on the system clock, and that judging each clock against `ptp_kvm` keeps a bad system clock from being blamed on the NIC.

**Noted:**
- **The log's sign read backwards.** The offset is `ptp_kvm` − clock, so a clock 1 ms *ahead* was logged as "-1.001 ms from /dev/ptp_kvm". Fixed the same day: it now says "is 1.001 ms ahead of /dev/ptp_kvm". The stats field `clock_offset_ns` keeps the `ptp_kvm` − clock sign.
- **Healthy clocks during the run:** both VMs' NIC clocks stayed within about 2 µs of `ptp_kvm`, and IPv6 latencies drifted by about ±1.9 µs in opposite directions. That's the two VMs' clocks moving relative to each other, as on FIU ↔ UCSD.

### InfluxDB test (2026-12-18): FIU, HAWI, TOKY

`dev/fabric_influx_test.ipynb`, owl at `7695f6d`, hw mode. Three VMs ran `owl daemon` as the systemd service from the README (`/opt/owl/owl.pyz`, `/etc/owl/owl.json`, token in `/etc/owl/influx-token`), the first time the hardened unit ran on FABRIC. Each probed the other two over IPv4 and IPv6 every 5 s (12 series), with summaries and stats every 60 s. Probes and stats went to `owl_test_raw`, summaries to `owl_test_1m`, and everything to a local JSONL file as the reference. Phases: 5 min normal, 5 min with InfluxDB blocked by an `iptables`/`ip6tables` DROP rule on each VM, 5 min recovery. Raw results: `owl2_influx_FIU_HAWI_TOKY_20261218T201430Z.json` and `…T205559Z.json` (not in the repo).

**Second run (after the `gai.conf` fix below): every delivery check passed.**
- InfluxDB held exactly what the VMs recorded: 2169 of 2169 probes, 192 of 192 summaries, 48 of 48 stats. Nothing was in the wrong bucket, and the site names were the `src_label` tags.
- Measuring was unaffected: 99.9–100% of probes ok in every phase (1 lost).
- All six sinks logged "delivery failing" 20–40 s after the block (posts every 10 s, 10 s timeout), and "delivering again" within about 60 s of the unblock (the longest backoff). The backlog grew by 53 lines a minute per VM, to 264, and drained at once. Nothing was dropped. All three daemons stopped within a second.
- **Two real clock excursions, flagged as designed:** FIU's `enp8s0` PHC 20 µs behind `ptp_kvm`, and HAWI's `enp8s0` 11 µs behind, each for one 10 s check (limit 10 µs). 32 answered probes were marked `ptp_ok=false`; their latencies were within the paths' normal ±20–30 µs spread. As in the bad-clock test, the per-VM verdict also flagged IPv4 probes. The notebook now reports the clock check as information, not PASS/FAIL.

**Confirmation run with the final notebook (owl `929a7ac`, AMST, CLEM, NCSA): 13 of 13 checks passed.** InfluxDB held 2171 of 2171 probes, 192 of 192 summaries and 48 of 48 stats; no probe was lost, no clock was flagged, the backlog peaked at 264 lines per VM and drained, and all three daemons stopped at once. All three sites have IPv6 management (the blocked sinks logged "Network is unreachable" for IPv4, like HAWI), so this run didn't exercise the `gai.conf` fix; the second FIU/HAWI/TOKY run did. Raw results: `owl2_influx_AMST_CLEM_NCSA_20261218T214342Z.json`.

**Found on the way:**
- **A dead IPv6 default route at sites with IPv4-only management (FIU, TOKY).** The only IPv6 default route comes from the FABNetv6 router's advertisement (`proto ra`), and it doesn't lead outside FABRIC. The InfluxDB host has an AAAA record, so Python tried IPv6 first and every POST hung for the 10 s timeout before using IPv4. Data arrived anyway, but the shutdown deadline (5 s + timeout + 1 s) ran out on TOKY, which lost its last 5 lines ("5 lines not delivered at shutdown"; 2168 of 2172 probes and 47 of 48 stats in the first run). HAWI, with IPv6 management and no IPv4 route, was fine. **Fix:** `precedence ::ffff:0:0/96 100` in `/etc/gai.conf` (try IPv4 first). It's safe where management is IPv6, because IPv4 fails at once there. Python's `urllib` went from 30 s to 0.13–0.47 s. Now in the notebook's install step and in `docs/fabric.md`. **The production VMs (Phase 3) need it too.**
- **A trailing slash in the URL** (`…:8086/`) made `…:8086//api/v2/write`, which InfluxDB 2.7.10 answers with its web UI and **200**, storing nothing. owl counted that as delivered. Fixed: the sink now treats a 2xx other than 204 as dropped and logs it once, and the notebook removes a trailing slash.
- **`owl daemon --check` passed with the token file missing** (deleted by the notebook's cleanup cell before a rerun), so the service started and exited at once. Fixed: `--check` now reads each `token_file`.

## Phase 2 implementation notes (2026-11-25)

- **`ProbeEngine` (in `ping.py`)** now holds the probe/TX-timestamp/report matching that was inside `Pinger`. `send(sockaddr, target)` returns the target with each Result, so one engine probes many peers. `Pinger` is a single-peer loop around it, and `owl ping` output is unchanged.
- **Sockets:** the daemon probes from one wildcard-bound socket per address family on an ephemeral port, and reflects on the listen port (default 49005, all addresses), using the same `Reflector` as `owl reflect`. Each peer's source IP for the records is looked up from the routing table at startup. A peer with no route only logs a warning, and its sends are counted as `send_failed` until the route returns.
- **hw interfaces** are found from the routes to the peers unless the config sets `ifaces`.
- **Scheduling:** each peer is probed every `interval`, staggered evenly across it. After a stall, missed rounds are skipped rather than sent in a burst.
- **Startup delay:** probing starts 0.2 s after the sockets open. The first socket on a host to ask for software RX timestamps makes the kernel enable them through deferred work (`net_enable_timestamp`), and in testing about 1 in 3 fresh starts got `no_rx_ts` on seq 0 without the delay.
- **Records:** `probe` records carry `time_ns, src_label, dst_label, src_ip, dst_ip, af, clock, seq, status, owl_ns, rtt_ns, tx_ns, rx_ns` (and `error`). `stats` records carry the cumulative counters (`sent`, each status, `pending`, `reflected`, `reflect_errors`, `sink_dropped`). The stats are also logged to stderr every `stats_interval`.
- **Config** is strict: unknown keys are errors, so typos fail `owl daemon --check`, which the slice manager can run before restarting the service.
- **`http-lineprotocol` sink:**
  - `emit()` only appends to a bounded deque, and a sender thread POSTs batches (gzip, `Authorization: Token`). A slow endpoint can't stall the selector loop, which would also make probes expire as falsely `lost`.
  - A failed batch (network error, 429, 5xx) is retried before anything newer, with backoff of 1 s doubling to 60 s. New records arriving during an outage do not cut the backoff short.
  - Other 4xx: the batch is dropped as rejected and logged.
  - When full, the buffer drops the oldest lines. `close()` spends up to 5 s delivering what is left.
  - Sinks take `records: [...]` to receive only probes or only stats.
- **Verified against InfluxDB 2.7 in Docker (2026-11-25):** daemon at 0.2 s interval with two peers over IPv4 and IPv6, InfluxDB stopped from about 6 s to 14 s. Measurement was unaffected (297/297 ok). Delivery resumed 15 s after the first failure, and InfluxDB held 149 + 148 = 297 probe points exactly once, plus 15 stats points. Labels with spaces were escaped correctly.
- **Summaries:**
  - Windows of `summary_interval` (default 60 s) aligned to the wall clock, keyed by each probe's send time.
  - A window is emitted once no more results can arrive (window end + timeout + 1 s). Shutdown emits the partial windows.
  - Fields: `sent, ok, lost (incl. send_failed), invalid, owl_{min,p50,mean,max,stddev}_ns, rtt_{min,p50}_ns, ptp_bad`, and `ptp_ok` when any probe's clock state was known.
  - Latency statistics include bad-clock probes; `ptp_ok`/`ptp_bad` let the dashboard grey them out instead of hiding them.
  - Measurement `owl_summary`; sinks can take `records: ["summary"]` to send them to their own bucket.
- **Clock check (`clockcheck.py`, `ClockGuard`):**
  - The reference is `/dev/ptp_kvm` if present, else the system clock (hw only).
  - Checked: the PHC of each probing NIC in hw mode (index via the `ETHTOOL_GET_TS_INFO` ioctl, no `ethtool` binary), or the system clock in sw mode.
  - Tightest of 100 ref/clock/ref triples every `clock_check_interval` (10 s). Healthy within `clock_max_offset_us` (10 µs) of 0 or of 37 s (a TAI NIC clock).
  - Without a reference, for example sw mode on a host without `ptp_kvm`, the check is disabled and state stays unknown.
- **Remote clock state (new report flags):** `FLAG_CLOCK_CHECKED` (0x02) and `FLAG_CLOCK_BAD` (0x04) in reports. The daemon's reflector sets them from its own check. `owl reflect` sets neither, so its state is "unknown".
  - Probe records carry `local_clock_ok`, `remote_clock_ok` and `ptp_ok` (false if either is false, true if both are true, omitted otherwise).
  - This closes the gap that a sender could only vouch for its own clock. Backward compatible, because readers ignore unknown flag bits.
  - `owl ping` prints a note when the reflector reports a bad clock, and `--json` includes `remote_clock_ok`.
- **Packaging:**
  - `scripts/build_pyz.py` writes `dist/owl.pyz`, about 31 KB. It embeds `owl/_build.py` with the git commit (`+dirty` if `owl/` has uncommitted changes), so `owl --version` and the daemon's startup line say exactly what's deployed; the slice manager can compare that with what it means to deploy.
  - `contrib/owl.service`:
    - runs `/usr/bin/python3 /opt/owl/owl.pyz daemon -c /etc/owl/owl.json`, with `--check` as ExecStartPre;
    - `Restart=on-failure` after 10 s, and `TimeoutStopSec=30` (the http sink may spend about 15 s flushing);
    - root with `CapabilityBoundingSet=CAP_NET_ADMIN`, `ProtectSystem=strict`, and `LogsDirectory=owl` for jsonl output.
  - `ProtectClock=` and `PrivateDevices=` are deliberately absent: both restrict device access and would block `/dev/ptp*`. `systemd-analyze security` rates the unit 4.5 (OK).
- **Tested under systemd 252 (Debian 12 container, 2026-11-25):** `systemd-analyze verify` passes; enable --now starts it after the config check; stats appear in the journal; `systemctl stop` is clean (final summaries written, 28/28 ok); jsonl lands in `/var/log/owl`. A config typo fails the start with the bad key named in the journal, and systemd retries every 10 s.
- **Not yet:** config reload (the slice manager restarts the service instead). Publishing `owl.pyz` (a GitHub release asset, or the slice manager builds it from a pinned commit) is for Phase 3 to decide.

## Implementation checklist

### Phase 0: housekeeping
- [x] Save this plan to `.claude/owl2-plan.md` (2026-11-24)
- [x] Tag the last v1 commit `v1-final` (c9e84a0); create the `owl2` branch (2026-11-24)
- [x] Point CLAUDE.md at this plan (2026-11-24)

### Phase 1: owl core (this repo)
- [x] Scaffolding: `pyproject.toml` with no dependencies, the `owl/` package, delete the v1 code, `Dockerfile` and `requirements.txt` (2026-11-24)
- [x] `packets.py`: versioned probe/report pack and unpack, the `SCM_TIMESTAMPING` / `sock_extended_err` parsers (offline unit tests) (2026-11-24)
- [x] `sockets.py`: v4/v6 `TimestampedSocket` with OPT_ID TX tokens, `SIOCSHWTSTAMP`, interface lookup via `ip -j addr` (2026-11-24)
- [x] `owl ping` (per-probe output, summary, `--json`) and `owl reflect`. Loopback tests pass with software timestamps on Linux, Python 3.9, IPv4 and IPv6 (2026-11-24)
- [x] Two-node hardware test on FABRIC, over FABNetv4 and FABNetv6. Notebook: `dev/fabric_two_node_test.ipynb`. **hw passes; sw has no TX timestamps on mlx5 VFs.** See "FABRIC two-node hardware test results" (2026-11-24).
- [x] `--clock sw` on drivers without software TX timestamps: sw mode uses `SOF_TIMESTAMPING_TX_SCHED`, which works on FABRIC's mlx5 VFs. See "Second FABRIC run" (2026-11-25)
- [x] Rerun the two-node test with PTP working on both VMs to confirm `--clock sw` end to end on FABRIC (2026-12-16). See "Third FABRIC run"

### Phase 2: owl daemon (this repo)
- [x] JSON config with labels; the daemon event loop; counters; `jsonl` sink (2026-11-25). See "Phase 2 implementation notes"
- [x] Sinks: stdout/jsonl, `http-lineprotocol` with a bounded retry buffer (2026-11-25). Verified against a real InfluxDB 2.7 with an 8 s outage: all 297 probes stored once, in order
- [x] Per-peer summaries; clock-health guard (`ptp_ok`), with the peer's verdict carried in report flags (2026-11-25)
- [x] Validate the clock check on FABRIC with healthy clocks: phc_index ioctl on mlx5 VFs, `/dev/ptp_kvm` reads, flags between two VMs (2026-12-16)
- [x] Validate the clock check on FABRIC with a bad clock on one VM: NOT SYNCHRONIZED in its log, `ptp_ok=false` both ways (2026-12-18). See "Bad-clock test"
- [x] systemd unit, zipapp build, README (2026-11-25). Tested under real systemd (Debian 12 container): config check, start, journal, clean stop, bad-config failure
- [x] 3-node test with InfluxDB, including an outage test (2026-12-18, FIU/HAWI/TOKY; confirmed with the final notebook on AMST/CLEM/NCSA). See "InfluxDB test"

### Phase 2b: merge into `main` (Step A of the roadmap)
- [x] Replace the hard-coded `owl2` branch in the README, `docs/fabric.md`, `examples/fabric_two_node.ipynb`, the dev notebook generators and CLAUDE.md (2026-12-21). Unit tests (3.9, 3.13) and the three dry runs pass
- [x] Merge `origin/main` into `owl2` (keep `requirements.txt` deleted); tests and dry runs pass (2026-12-21)
- [x] PR `owl2` → `main`, merged (2026-12-21, #14, `744e325`)
- [x] Wiki links to `main` (2026-12-21)
- [ ] Delete the `owl2` branch (after a few weeks, e.g. mid-January 2027)
- [ ] Tag `v2.0.0` (when: see "Decisions to make")

### Phase 3: FABRIC service (dashboard repo)
- [ ] Copy this plan into that repo's `.claude/`
- [ ] Slice manager `reconcile` plus `sites.json` publishing
- [ ] InfluxDB buckets, retention and write-only token. The daemon VMs need `/etc/gai.conf` set to try IPv4 first (see "InfluxDB test")
- [ ] API routes (`/sites`, `/latest`, `/latency`, `/matrix`), parameterized queries, rate limiting
- [ ] Dashboard refactor onto the API; matrix/map view; on-demand form. Tentative design (2026-11-25): `latency-dashboard/.claude/dashboard-redesign-plan.md` (Overview with an all-pairs median/asymmetry/loss matrix, Pair, public Health, API reference) and its mockup sources in `.claude/dashboard-mockup-2026-11-25/`
- [ ] Legacy backfill script

### Phase 4: integration and cleanup
- [ ] Portal/LoomAI hook calling `/api/v1/latest`
- [x] Documentation page for owl2 in `documentation-v2-dev` (Step C): PR #32 merged (2026-12-21); also drops OWL from the PTP and MFLib pages
- [x] Sample notebook in `jupyter-examples` and the v1 notebooks retired (Step C): PR #360 merged (2026-12-21)
- [x] New version of the Artifact Manager artifact "One-Way Latency (OWL) Measurements" (Step C): published 2026-12-22, 2024 version disabled
- [x] Docs link fix for the artifact (Step C): documentation-v2-dev#34 merged 2026-12-22
- [ ] New "Demos and Tutorials" version without the v1 OWL notebooks (Step C)
- [ ] "Monitoring with MFLib Examples" artifact without the v1 OWL notebooks (Step C): on hold until the rest of MFLib catches up
- [ ] Service module (Step D): remove MFLib's OWL support (mflib#55) and the MF bootstrap script (MeasurementFramework#148), both open 2026-12-21; retire the Docker image folders (fabric-docker-images#139, open 2026-12-22)
- [x] KNIT6 moved to `public_demos` (jupyter-examples#361, merged 2026-12-21 with #360)
