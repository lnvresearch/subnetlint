# subnetlint: pitch

**One line:** see what a change to your weights or your subnet's settings would do before you make it, and get told when a
subnet's consensus is unhealthy. Read-only, no wallet, no TAO.

## Problem

Validators and subnet owners make changes blind. Deploy new scoring code, and you learn whether consensus clips it from the
dividends you lose over the next hours. Switch on Yuma3 or move kappa, and you learn the effect on the live subnet. A
localnet does not answer the question, because it does not have your subnet's validators, stake, bonds and weights.

The second problem is that nobody watches. Which validator really decides, whose weights are stale, whether incentive goes to
miners or is burned: all of it is on chain, none of it is visible without decoding storage, and it is easy to get wrong. We got
it wrong ourselves (see [corrections](FINDINGS.md#corrections-to-earlier-versions-of-this-page)).

## Solution

* `subnetlint forecast` takes the live state of any subnet and computes the next epochs twice: as things stand, and with your
  weights or settings. It also says why the chain would reject or ignore your weights.
* `subnetlint scan` turns a subnet into a report with 25 documented rules: severity, uids, reason, remedy. Terminal, JSON,
  HTML.
* A pytest plugin and a GitHub Action put both into a team's normal workflow. A baseline keeps CI green until something
  new breaks.
* `subnetlint archive` stores snapshots permanently, so that anyone can re-check a finding later.

**Evidence.** On 2026-12-22 we recomputed the latest epoch of all 142 subnets. Incentive matched the chain to 1/65535, the
smallest step it can store, for every uid on every subnet. So did consensus, validator trust and dividends on the 132
subnets where they can be compared. Anyone can repeat it: `subnetlint replay --netuid N`.

## Who uses it

| User | What for |
|---|---|
| Validator teams | Test new scoring weights against the live subnet before deploying |
| Subnet owners | Preview a hyperparameter change; get a failing check when health regresses |
| Subnet developers | Test scoring code against cheaters in pytest, without a chain |
| Miners | See whether a subnet pays miners, and who decides, before registering |
| Delegators and analysts | Compare subnets on concentration, not only on emission |

## How it differs from other tools

Local simulators and test chains start from a subnet you make up. Dashboards show what already happened. subnetlint starts from
a real subnet as it is now and answers "what if". It needs neither the SDK nor a node: one dependency (numpy), Python 3.9 or
newer.

## Interoperability and extensibility

Weight files have the shape the SDK's `set_weights` takes. Reports and snapshots are plain JSON with stable rule codes.
`--network` accepts any node URL. A rule is a small pure function with a
[documented way to add one](ARCHITECTURE.md). The pytest plugin works with any Python subnet template.

## Go-to-market

1. **Validators first.** They lose money on the exact mistake `forecast` catches. The first step is one command on their own
   uid, with no setup.
2. **Into the pipeline.** The pytest fixture and the GitHub Action, offered to subnet templates as optional additions.
3. **Proof by survey.** A regular report on every subnet, with the raw data archived.
4. **Sustainability.** Free MIT core. Possible paid service later: hosted history and alerts for subnet teams. Planned, not part
   of this submission.

## Roadmap

A PyPI release, more than one mechanism per subnet, trends over a series of snapshots, alert webhooks, rules loaded from a
subnet's own repository.
