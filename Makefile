SHELL := /usr/bin/env bash
.DEFAULT_GOAL := help

LAB_NAME := national-net
TOPO := national-net.clab.yml
IMAGE := national-net-node:10.7.1
CLAB ?= containerlab
SUDO ?= sudo
PYTHON ?= python3
PYTEST ?= $(PYTHON) -m pytest
SCENARIO ?= gw1-transit-failure
WAIT ?= 60

.PHONY: help build deploy destroy redeploy inspect test perf fault recover recover-scenario status scenarios test-faults diagrams unit-test check clean-results clean

help:
	@echo "National Backbone Lab targets"
	@echo "  make build             Build the FRR + iperf3 node image"
	@echo "  make deploy            Build and deploy the Containerlab topology (uses sudo)"
	@echo "  make destroy           Destroy the lab and its lab directory"
	@echo "  make redeploy          Destroy, then build and deploy"
	@echo "  make inspect           Show Containerlab node inventory"
	@echo "  make test              Run baseline connectivity checks (51 checks)"
	@echo "  make perf              Run a 5-second iperf3 TCP test between two hosts"
	@echo "  make scenarios         List predefined fault scenarios"
	@echo "  make fault SCENARIO=x  Apply the named fault scenario"
	@echo "  make status            Show active scenarios and live fault state"
	@echo "  make recover           Recover all faults (unpause, clear netem, link up)"
	@echo "  make recover-scenario SCENARIO=x  Recover one scenario"
	@echo "  make test-faults       Apply/verify/recover every scenario, then verify baseline"
	@echo "  make diagrams          Regenerate SVG/PNG/Mermaid topology diagrams"
	@echo "  make unit-test         Run offline unit tests"
	@echo "  make check             Run offline validation (unit tests)"
	@echo "  make clean-results     Remove generated test reports and fault state"
	@echo ""
	@echo "Variables: CLAB=$(CLAB) SUDO=$(SUDO) PYTHON=$(PYTHON) WAIT=$(WAIT) SCENARIO=$(SCENARIO)"

build:
	docker build -t $(IMAGE) -f docker/network-node.Dockerfile docker

deploy: build
	$(SUDO) $(CLAB) deploy -t $(TOPO) --reconfigure

destroy:
	$(SUDO) $(CLAB) destroy -t $(TOPO) --cleanup

redeploy: destroy deploy

inspect:
	$(SUDO) $(CLAB) inspect -t $(TOPO)

test:
	$(PYTHON) scripts/connectivity_test.py --wait $(WAIT) --json results/connectivity-baseline.json

perf:
	$(PYTHON) scripts/iperf_test.py --duration 5 --json results/iperf.json

scenarios:
	$(PYTHON) scripts/fault_inject.py list

fault:
	$(PYTHON) scripts/fault_inject.py apply --scenario $(SCENARIO)

recover:
	$(PYTHON) scripts/fault_inject.py recover

recover-scenario:
	$(PYTHON) scripts/fault_inject.py recover --scenario $(SCENARIO)

status:
	$(PYTHON) scripts/fault_inject.py status

test-faults:
	$(PYTHON) scripts/run_fault_suite.py --wait $(WAIT) --json results/fault-suite.json

diagrams:
	$(PYTHON) scripts/generate_diagrams.py

unit-test:
	$(PYTEST) -q tests

check: unit-test

clean-results:
	rm -rf results/fault-suite results/fault-suite.json results/fault_state.json results/connectivity-*.json results/iperf*.json

clean: destroy clean-results
