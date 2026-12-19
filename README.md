# National Backbone Network Simulation Lab

A runnable [Containerlab](https://containerlab.dev/) lab that models a national ISP backbone with **six core routers**, **two international gateways**, and **four dual-homed regional networks**. Routing is provided by **FRRouting**, link impairments use **Linux `tc`/netem**, throughput tests use **iperf3**, and faults are injected and recovered with **Python**.

The project is designed to be used as a hands-on lab for BGP/IGP design, traffic engineering, failure analysis, and automated verification.

![Physical topology](diagrams/physical-topology.svg)

## What is included

- 6 core routers in **AS 65000** running OSPF area 0 and an iBGP full mesh over loopbacks.
- 2 international gateways: `gw1` (**AS 65101**, primary) and `gw2` (**AS 65102**, backup), using eBGP, default-originate, and local-preference failover.
- 4 regional networks (`reg-north`, `reg-south`, `reg-east`, `reg-west`) in **AS 65001-65004**, each dual-homed to two core routers and attached to a regional host.
- Complete FRR configurations for every router under [`configs/frr/`](configs/frr/).
- A Python fault injector supporting netem impairments, link down/up, and node pause/unpause.
- Automated control-plane and data-plane connectivity tests with fault-specific expectation profiles.
- A fault regression suite that applies every scenario, verifies it, recovers it, and re-checks the baseline.
- An iperf3 throughput test script.
- Physical and routing-architecture topology diagrams in SVG/PNG, plus a Mermaid diagram.

## Prerequisites

- Linux host with Docker (the lab uses network namespaces and `tc`/netem).
- [Containerlab](https://containerlab.dev/install/) **0.83 or newer** (required for the native `kind: frr` and the `quay.io/frrouting/frr:containerlab-*` image).
- Python 3.11+ for the helper scripts (runtime scripts use only the standard library).
- `make` and `sudo` (Containerlab needs root privileges to create links and namespaces).
- The invoking user needs Docker CLI access; `docker ps` should work without `sudo` for the Python scripts.
- Optional for development: `pip install -r requirements-dev.txt` (pytest, PyYAML, Pillow). Pillow is only needed to regenerate PNG diagrams; SVG and Mermaid generation use the standard library.

The lab node image is built locally from `quay.io/frrouting/frr:containerlab-10.7.1` and adds `iperf3`, so neither FRR nor iperf3 needs to be installed on the host.

## Quick start

```bash
# Build the node image and deploy all 16 containers
make deploy

# Wait for convergence and run the 51 baseline connectivity checks
make test

# Run a 5-second iperf3 test between host-north and host-south
make perf

# Show active faults and live interface/qdisc state
make status
```

`make deploy` runs `sudo containerlab deploy -t national-net.clab.yml --reconfigure`. If you are already root or do not use sudo, pass `make deploy SUDO=`.

Initial BGP/OSPF convergence typically takes under 10 seconds. The test script polls for convergence up to 60 seconds by default.

Useful interactive commands:

```bash
sudo containerlab inspect -t national-net.clab.yml

# Enter the FRR CLI on core1
docker exec -it clab-national-net-core1 vtysh

# Non-interactive examples
docker exec clab-national-net-core1 vtysh -c 'show ip bgp summary'
docker exec clab-national-net-core1 vtysh -c 'show ip ospf neighbor'
docker exec clab-national-net-core1 vtysh -c 'show ip route'
docker exec clab-national-net-host-north ping -c 3 10.10.2.100

# Stop and remove the lab
make destroy
```

## Network design

### Physical and logical overview

- The six core routers form a **wheel topology**: outer ring `core1 - core4 - core2 - core6 - core3 - core1`, with `core5` as the central hub connected to every outer core.
- `gw1` is dual-homed to `core1` and `core3`; `gw2` is dual-homed to `core2` and `core6`.
- Each regional router is dual-homed to two cores and connects one regional host on a `/24` LAN.
- All core links are point-to-point `/30` links in `10.0.1.0/24`; gateway uplinks use `10.0.2.0/24`; regional uplinks use `10.0.3.0/24`.
- International gateway prefixes use documentation ranges: `203.0.113.0/24` (gw1) and `198.51.100.0/24` (gw2). National addressing uses RFC 1918 space.

### IGP and BGP design

| Layer | Protocol | Design |
|---|---|---|
| Core IGP | OSPFv2 | Area 0 on the 10 core links and core loopbacks. Core links are point-to-point; loopbacks are passive. Fast lab timers: hello 1s, dead 4s. |
| Core BGP | iBGP | Full mesh of 15 sessions (6 routers, 5 peers each) in AS 65000 over loopbacks, with `update-source lo`, `next-hop-self`, and keepalive/hold 3s/9s. |
| International gateways | eBGP | `gw1` (AS 65101) peers with `core1`/`core3`; `gw2` (AS 65102) peers with `core2`/`core6`. Each originates its international `/24` via `network` and sends `default-originate` to its core peers. |
| Gateway preference | BGP policy | Core routers apply `local-preference 200` to routes received from `gw1` and `local-preference 100` from `gw2`, making `gw1` primary and `gw2` backup. |
| Regional networks | eBGP | Each regional AS (65001-65004) is dual-homed to two core routers, originates its LAN `/24`, and receives national/international routes plus a default route from the core. |
| Filtering | Prefix lists / route maps | Core routers accept only the expected regional `/24` from each region. Regional routers advertise only their own `/24` and accept default, `10.0.0.0/8` routes, and the two international `/24`s. Gateways accept only `10.0.0.0/8` routes from the core. |

Default route behavior:

- With all links up, every core router selects the default route learned from `gw1` (origin AS 65101, local-preference 200).
- If both `gw1` uplinks fail, the default switches to `gw2` (origin AS 65102, local-preference 100), while `gw1`'s loopback becomes unreachable.
- If a single core router fails, the surviving core routers reconverge, regional routers use their remaining eBGP attachment, and hosts continue to reach both gateways through the surviving gateway uplink.

![Routing architecture](diagrams/routing-architecture.svg)

### Node inventory

| Node | Role | ASN | Loopback / host address | Attachments |
|---|---|---|---|---|
| `core1` | Core (North PoP) | 65000 | `10.255.0.1/32` | core4, core3, core5, gw1, reg-north, reg-east |
| `core2` | Core (South PoP) | 65000 | `10.255.0.2/32` | core4, core6, core5, gw2, reg-south |
| `core3` | Core (East PoP) | 65000 | `10.255.0.3/32` | core1, core6, core5, gw1, reg-east |
| `core4` | Core (West PoP) | 65000 | `10.255.0.4/32` | core1, core2, core5, reg-north, reg-west |
| `core5` | Core (Central hub) | 65000 | `10.255.0.5/32` | core1, core2, core3, core4, core6, reg-west |
| `core6` | Core (Southeast PoP) | 65000 | `10.255.0.6/32` | core2, core3, core5, gw2, reg-south |
| `gw1` | International gateway (primary) | 65101 | `203.0.113.1/24` | core1, core3 |
| `gw2` | International gateway (backup) | 65102 | `198.51.100.1/24` | core2, core6 |
| `reg-north` | Regional edge | 65001 | `10.255.1.1/32` | core1, core4, host-north (`10.10.1.0/24`) |
| `reg-south` | Regional edge | 65002 | `10.255.1.2/32` | core2, core6, host-south (`10.10.2.0/24`) |
| `reg-east` | Regional edge | 65003 | `10.255.1.3/32` | core3, core1, host-east (`10.10.3.0/24`) |
| `reg-west` | Regional edge | 65004 | `10.255.1.4/32` | core4, core5, host-west (`10.10.4.0/24`) |
| `host-north` | Regional host | - | `10.10.1.100/24` | gateway `10.10.1.1` (reg-north) |
| `host-south` | Regional host | - | `10.10.2.100/24` | gateway `10.10.2.1` (reg-south) |
| `host-east` | Regional host | - | `10.10.3.100/24` | gateway `10.10.3.1` (reg-east) |
| `host-west` | Regional host | - | `10.10.4.100/24` | gateway `10.10.4.1` (reg-west) |

### Link and addressing plan

| Link | Category | Endpoint A | IP A | Endpoint B | IP B | Subnet |
|---|---|---|---|---|---|---|
| `core1-core4` | Core / OSPF | `core1:eth1` | `10.0.1.1/30` | `core4:eth1` | `10.0.1.2/30` | `10.0.1.0/30` |
| `core1-core3` | Core / OSPF | `core1:eth2` | `10.0.1.5/30` | `core3:eth1` | `10.0.1.6/30` | `10.0.1.4/30` |
| `core1-core5` | Core / OSPF | `core1:eth3` | `10.0.1.9/30` | `core5:eth1` | `10.0.1.10/30` | `10.0.1.8/30` |
| `core2-core4` | Core / OSPF | `core2:eth1` | `10.0.1.13/30` | `core4:eth2` | `10.0.1.14/30` | `10.0.1.12/30` |
| `core2-core6` | Core / OSPF | `core2:eth2` | `10.0.1.17/30` | `core6:eth1` | `10.0.1.18/30` | `10.0.1.16/30` |
| `core2-core5` | Core / OSPF | `core2:eth3` | `10.0.1.21/30` | `core5:eth2` | `10.0.1.22/30` | `10.0.1.20/30` |
| `core3-core6` | Core / OSPF | `core3:eth2` | `10.0.1.25/30` | `core6:eth2` | `10.0.1.26/30` | `10.0.1.24/30` |
| `core3-core5` | Core / OSPF | `core3:eth3` | `10.0.1.29/30` | `core5:eth3` | `10.0.1.30/30` | `10.0.1.28/30` |
| `core4-core5` | Core / OSPF | `core4:eth3` | `10.0.1.33/30` | `core5:eth4` | `10.0.1.34/30` | `10.0.1.32/30` |
| `core5-core6` | Core / OSPF | `core5:eth5` | `10.0.1.37/30` | `core6:eth3` | `10.0.1.38/30` | `10.0.1.36/30` |
| `core1-gw1` | Gateway eBGP | `core1:eth4` | `10.0.2.1/30` | `gw1:eth1` | `10.0.2.2/30` | `10.0.2.0/30` |
| `core3-gw1` | Gateway eBGP | `core3:eth4` | `10.0.2.5/30` | `gw1:eth2` | `10.0.2.6/30` | `10.0.2.4/30` |
| `core2-gw2` | Gateway eBGP | `core2:eth4` | `10.0.2.9/30` | `gw2:eth1` | `10.0.2.10/30` | `10.0.2.8/30` |
| `core6-gw2` | Gateway eBGP | `core6:eth4` | `10.0.2.13/30` | `gw2:eth2` | `10.0.2.14/30` | `10.0.2.12/30` |
| `core1-reg-north` | Regional eBGP | `core1:eth5` | `10.0.3.1/30` | `reg-north:eth1` | `10.0.3.2/30` | `10.0.3.0/30` |
| `core4-reg-north` | Regional eBGP | `core4:eth4` | `10.0.3.5/30` | `reg-north:eth2` | `10.0.3.6/30` | `10.0.3.4/30` |
| `core2-reg-south` | Regional eBGP | `core2:eth5` | `10.0.3.9/30` | `reg-south:eth1` | `10.0.3.10/30` | `10.0.3.8/30` |
| `core6-reg-south` | Regional eBGP | `core6:eth5` | `10.0.3.13/30` | `reg-south:eth2` | `10.0.3.14/30` | `10.0.3.12/30` |
| `core3-reg-east` | Regional eBGP | `core3:eth5` | `10.0.3.17/30` | `reg-east:eth1` | `10.0.3.18/30` | `10.0.3.16/30` |
| `core1-reg-east` | Regional eBGP | `core1:eth6` | `10.0.3.21/30` | `reg-east:eth2` | `10.0.3.22/30` | `10.0.3.20/30` |
| `core4-reg-west` | Regional eBGP | `core4:eth5` | `10.0.3.25/30` | `reg-west:eth1` | `10.0.3.26/30` | `10.0.3.24/30` |
| `core5-reg-west` | Regional eBGP | `core5:eth6` | `10.0.3.29/30` | `reg-west:eth2` | `10.0.3.30/30` | `10.0.3.28/30` |
| `reg-north-host-north` | LAN | `reg-north:eth3` | `10.10.1.1/24` | `host-north:eth1` | `10.10.1.100/24` | `10.10.1.0/24` |
| `reg-south-host-south` | LAN | `reg-south:eth3` | `10.10.2.1/24` | `host-south:eth1` | `10.10.2.100/24` | `10.10.2.0/24` |
| `reg-east-host-east` | LAN | `reg-east:eth3` | `10.10.3.1/24` | `host-east:eth1` | `10.10.3.100/24` | `10.10.3.0/24` |
| `reg-west-host-west` | LAN | `reg-west:eth3` | `10.10.4.1/24` | `host-west:eth1` | `10.10.4.100/24` | `10.10.4.0/24` |

## Automated connectivity tests

[`scripts/connectivity_test.py`](scripts/connectivity_test.py) runs control-plane and data-plane checks against the deployed lab.

| Check | What is verified |
|---|---|
| Container states | All 16 containers are running, or the expected failure-profile node is paused. |
| OSPF | Every expected core adjacency reaches `Full` on the expected core interface. |
| BGP | Every expected iBGP/eBGP peer reaches `Established` (54 directed neighbor entries in baseline). |
| Default routes | Every core router selects `0.0.0.0/0` with the expected origin AS and local-preference. |
| Gateway routes | Each connected gateway has learned all four regional `/24` prefixes from the core. |
| Hosts | Each host has a default route via its regional router. |
| Ping mesh | 12 ordered host-to-host pings plus 8 host-to-gateway pings. Baseline requires 4/4 replies; a ping to an intentionally failed gateway must receive 0 replies. |

Profiles:

| Profile | Use case | Expected behavior |
|---|---|---|
| `baseline` | Normal lab | All sessions up, default via gw1 (AS 65101), all 20 pings pass. |
| `degraded` | Netem scenarios | Control plane remains healthy; pings must receive at least one reply; loss and extra latency are allowed. |
| `link-failure` | Core1-core4 link down | Only the two OSPF adjacencies on that link are excluded; all BGP sessions and pings pass. |
| `gw1-failover` | Both gw1 core uplinks down | gw1 eBGP sessions excluded, default via gw2 (AS 65102), gw1 loopback unreachable, all other pings pass. |
| `gw2-failover` | Both gw2 core uplinks down | gw2 eBGP sessions excluded, default remains via gw1, gw2 loopback unreachable, all other pings pass. |
| `core1-failure` | Core1 container paused | All sessions involving core1 excluded, remaining sessions converge, all 20 pings still pass. |

Examples:

```bash
# Baseline (expects 51 passed, 0 failed)
make test
python3 scripts/connectivity_test.py --wait 60 --json results/connectivity-baseline.json

# Verify a fault profile after applying the matching scenario
python3 scripts/fault_inject.py apply --scenario gw1-transit-failure
python3 scripts/connectivity_test.py --profile gw1-failover --wait 45
python3 scripts/fault_inject.py recover --scenario gw1-transit-failure
make test
```

The script exits non-zero if any check fails and can write a machine-readable report with `--json PATH`.

## Python fault injection

[`scripts/fault_inject.py`](scripts/fault_inject.py) applies faults through `docker exec` against the running Containerlab nodes. It keeps active scenario metadata in `results/fault_state.json` and exposes live state inspection.

### Predefined scenarios

| Scenario | Fault | Profile | Expected result |
|---|---|---|---|
| `core-link-degraded` | netem on `core1:eth3` and `core5:eth1`: 120 ms delay, ±20 ms jitter, 2% loss, 25 Mbit/s rate cap | `degraded` | All pings still reachable; paths using core1-core5 show added latency/loss. |
| `regional-last-mile-degraded` | netem on `reg-east:eth3` and `host-east:eth1`: 40 ms delay, ±10 ms jitter, 2% loss, 5 Mbit/s rate cap | `degraded` | East host traffic shows roughly 80 ms added RTT, possible loss, and throughput near 5 Mbit/s. |
| `core1-core4-link-failure` | Bring down `core1:eth1` (the core1-core4 link) | `link-failure` | OSPF removes the failed adjacency and reconverges; all other sessions and pings pass. |
| `gw1-transit-failure` | Bring down `core1:eth4` and `core3:eth4` (both gw1 uplinks) | `gw1-failover` | Default shifts to gw2; gw1 loopback unreachable; gw2 and all host pings pass. |
| `gw2-transit-failure` | Bring down `core2:eth4` and `core6:eth4` (both gw2 uplinks) | `gw2-failover` | Default remains on gw1; gw2 loopback unreachable; gw1 and all host pings pass. |
| `core1-router-failure` | Pause the `core1` container | `core1-failure` | Core1's sessions time out; OSPF/iBGP reconverge around core1; all 20 pings still pass. |

### Commands

```bash
# List scenarios
make scenarios
python3 scripts/fault_inject.py list

# Apply a scenario and inspect live state
make fault SCENARIO=gw1-transit-failure
make status
python3 scripts/fault_inject.py status --json

# Recover one scenario
python3 scripts/fault_inject.py recover --scenario gw1-transit-failure

# Recover everything (unpause nodes, clear netem, bring data interfaces up)
make recover
python3 scripts/fault_inject.py recover

# Preview commands without touching the lab
python3 scripts/fault_inject.py apply --scenario core1-router-failure --dry-run
```

Custom faults:

```bash
# Apply netem to one interface
python3 scripts/fault_inject.py netem --target core1:eth3 \
  --delay-ms 80 --jitter-ms 10 --loss-pct 2 --rate-mbit 20

# Set a link state
python3 scripts/fault_inject.py link --target core1:eth1 --state down

# Pause or resume a node
python3 scripts/fault_inject.py node --node core1 --action pause
python3 scripts/fault_inject.py node --node core1 --action resume

# Clear all custom and scenario faults
python3 scripts/fault_inject.py recover
```

Netem is applied as an egress qdisc (`tc qdisc replace dev <iface> root netem ...`). The predefined degraded scenarios apply it to both ends of a link for a symmetric effect. `recover` deletes the qdisc, which restores the default `noqueue` behavior.

### Fault regression suite

Run every scenario automatically:

```bash
make test-faults
# Equivalent to:
python3 scripts/run_fault_suite.py --wait 60 --json results/fault-suite.json
```

The suite:

1. Verifies the lab starts from a healthy baseline.
2. Applies each scenario.
3. Runs the matching connectivity profile.
4. Recovers the scenario.
5. Re-runs the baseline profile to confirm restoration.
6. Runs a final global recover.

Per-step logs and JSON reports are written under `results/fault-suite/`. To run a subset:

```bash
python3 scripts/run_fault_suite.py \
  --scenario gw1-transit-failure \
  --scenario core1-router-failure \
  --wait 45
```

If the initial baseline fails, the suite aborts before injecting faults. Run `make recover`, wait for convergence, and retry.

## iperf3 throughput tests

[`scripts/iperf_test.py`](scripts/iperf_test.py) launches a one-shot `iperf3 -s -1` server inside the destination host on a random high port (or `--port`), runs the client from the source host with JSON output, and reports throughput.

```bash
# Default: host-north -> host-south for 5 seconds
make perf
python3 scripts/iperf_test.py

# Choose endpoints/direction/duration
python3 scripts/iperf_test.py --source host-south --dest host-west --duration 5
python3 scripts/iperf_test.py --source host-north --dest host-east --duration 4 --reverse
python3 scripts/iperf_test.py --source host-north --dest host-east --duration 4 --json results/iperf.json
```

Example degradation workflow:

```bash
# Baseline throughput
python3 scripts/iperf_test.py --source host-north --dest host-east --duration 4

# Impair the eastern last mile and measure again
python3 scripts/fault_inject.py apply --scenario regional-last-mile-degraded
python3 scripts/iperf_test.py --source host-north --dest host-east --duration 4

# Restore
python3 scripts/fault_inject.py recover --scenario regional-last-mile-degraded
```

On a local test machine, baseline throughput between hosts was around 20 Gbit/s and the degraded 5 Mbit/s scenario measured about 4.6-5 Mbit/s received. Exact numbers depend on CPU and host performance.

## Topology diagrams

- Physical topology: [`diagrams/physical-topology.svg`](diagrams/physical-topology.svg) and [`diagrams/physical-topology.png`](diagrams/physical-topology.png)
- Routing architecture: [`diagrams/routing-architecture.svg`](diagrams/routing-architecture.svg) and [`diagrams/routing-architecture.png`](diagrams/routing-architecture.png)
- Mermaid source: [`diagrams/topology.mmd`](diagrams/topology.mmd)

Regenerate them from the Python lab model:

```bash
make diagrams
# or
python3 scripts/generate_diagrams.py
# Skip PNG rendering
python3 scripts/generate_diagrams.py --svg-only
```

SVG and Mermaid output uses only the Python standard library. PNG generation uses Pillow when available.

## Repository layout

```text
national-net-lab/
├── national-net.clab.yml          # Containerlab topology: 16 nodes, 26 links
├── docker/
│   └── network-node.Dockerfile    # FRR containerlab image + iperf3
├── configs/
│   └── frr/                       # core1-6, gw1-2, reg-north/south/east/west
├── scripts/
│   ├── lab_model.py               # Single source of truth: nodes, links, ASNs, tests
│   ├── lab_runtime.py             # Docker exec / command helpers
│   ├── fault_scenarios.py         # Declarative netem/link/pause scenarios
│   ├── fault_inject.py            # CLI fault injection, status, recovery
│   ├── connectivity_test.py       # Control-plane + data-plane checks and profiles
│   ├── iperf_test.py              # iperf3 throughput test runner
│   ├── run_fault_suite.py         # Full apply/verify/recover regression suite
│   └── generate_diagrams.py       # SVG/PNG/Mermaid topology diagram generator
├── diagrams/                      # physical-topology.*, routing-architecture.*, topology.mmd
├── tests/                         # Offline pytest tests for topology, configs, scripts
├── results/                       # Generated reports and fault state (gitignored)
├── requirements-dev.txt           # pytest, PyYAML, Pillow
├── Makefile
└── README.md
```

## Verification and troubleshooting

- `make check` runs the offline unit tests (topology/model consistency, FRR config-to-model checks, fault injector command/state logic, connectivity profile logic).
- `make test` runs the live baseline connectivity checks and expects `51 passed, 0 failed`.
- `make test-faults` runs all six scenarios and expects every scenario to pass its profile and return to baseline.
- If `make test` fails immediately after deploy, wait a few seconds and retry, or raise the timeout: `make test WAIT=90`.
- If a fault was left active, `make status` shows paused nodes, down interfaces, and netem qdiscs; `make recover` resets all managed state. If BGP/OSPF is still converging after recovery, rerun `make test` with a larger `WAIT`.
- If `tc` reports `Operation not permitted`, run the lab through Containerlab rather than starting FRR containers manually; Containerlab sets the required network capabilities.
- If Docker commands fail with permission errors, add your user to the `docker` group or run the scripts from an account with Docker CLI access.
- This lab uses accelerated protocol timers for fast failure detection. It is a simulation/learning topology, not a production configuration template.

## Cleanup

```bash
make destroy          # remove containers, veth links, and clab-national-net/
make clean-results    # remove generated reports and fault state
# optional: docker rmi national-net-node:10.7.1
```
