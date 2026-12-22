# subnetlint: pitch

**One line:** a read-only linter and offline simulator that tells subnet teams, validators, miners and delegators when a
subnet's consensus is unhealthy, and lets developers unit-test incentive mechanisms without a chain.

## Problem

Bittensor subnets compete for emission, and a subnet's value depends on the integrity of its consensus. Yet the signals
that predict trouble (one validator holding most stake, validators publishing the same weights, stale validators still
counted, emission flowing to burn neurons instead of miners, many miner slots behind one IP) are only visible if someone
pulls the metagraph and computes them. Subnet developers have no standard tool for that and no way to test incentive
design offline; they find problems after miners complain.

## Solution

* `subnetlint scan` turns a live or recorded metagraph into a scored report with 24 documented rules, severity, uid
  evidence and remedies (terminal, JSON, HTML).
* `--previous` adds lagged weight-copy detection from two snapshots.
* `subnetlint sim` and the pytest plugin give developers a synthetic subnet generator and an offline Yuma-style consensus
  model for deterministic tests.
* A GitHub Action fails a pipeline when a subnet's health regresses.
* `subnetlint archive` stores snapshots permanently on Arweave, so a finding can be re-checked by anyone after ordinary
  nodes have discarded the state. Four full surveys (570 snapshots) are already published and verify with one command.

## Who uses it

| User | Job to be done |
|---|---|
| Subnet owner / core team | Continuous health check; catch validator drift, copiers, immunity-period churn |
| Validator teams | Verify their own weights are not clipped or stale before they lose dividends |
| Miners | Check whether a subnet pays a competitive market before registering |
| Delegators and analysts | Compare subnets on concentration and copy-risk, not just emission |
| Subnet developers | Test scoring code against cheaters in pytest, with no TAO |

## Why it is different

* Read-only by construction: no wallet or key material is ever loaded, so it is safe to run in CI.
* No SDK dependency: a small JSON-RPC client with a single numpy dependency; installs anywhere Python 3.9 runs.
* Snapshots and synthetic scenarios make every check reproducible and testable.
* Findings carry the *why* and the *fix*, not only a number.
* Claims stay checkable: the archive exposed a mistake in our own first survey, and the correction is published the same
  way (see [CHANGELOG.md](../CHANGELOG.md)).

## Interoperability and extensibility

Plain-JSON reports and snapshots, stable rule codes, `--network` accepts any node URL, rules are small pure functions
with a documented extension path, and the pytest plugin works with any Python subnet template.

## Go-to-market

1. **Open source (MIT), developer-first.** Publish on PyPI and the GitHub Marketplace action; README quick start works in
   one minute on any subnet.
2. **Proof by survey.** Publish periodic "state of the metagraph" reports covering every subnet (see
   [FINDINGS.md](FINDINGS.md)); each report is shareable content and drives installs.
3. **Embed in subnet templates.** Offer the pytest fixtures and the CI action as optional additions to subnet starter kits
   so new subnets inherit health checks.
4. **Community loop.** Rules are small and documented; subnet teams contribute rules specific to their mechanism.
5. **Sustainability.** Free core; optional hosted history, alerting and badge endpoints for subnet owners and delegator
   dashboards (planned, not part of this submission).

## Roadmap

Multiple mechanisms per subnet, root-stake aware consensus replay, historical trend reports across snapshot series,
alert webhooks, rule plug-ins loaded from a subnet's own repository.
