# subnetlint: pitch

**One line:** see what a change to your weights or your subnet's settings would do before you make it, and get told when a
subnet's consensus is unhealthy. Read-only, no wallet, no TAO.

## Problem

Validators and subnet owners make changes blind. Deploy new scoring code, and you learn whether consensus clips it from the
dividends you lose. Falls are not rare: in the month to 22 December 2026, 37 validators with at least 2% of their subnet's
dividends saw their trust go from above 0.8 to below 0.6 within 12 hours, for whatever reason. A localnet does not answer the
question, because it does not have your subnet's validators, stake, bonds and weights.

**What it costs.** On 5 December a validator on subnet 91 put all its weight on a uid that the others gave half. Its dividends fell
from 9.5% to 5.3% of the subnet's within 12 epochs. From the state two epochs before, `forecast` says 5.30% for the twelfth epoch;
the chain recorded 5.29%. The files are in the repository.

The second problem is that nobody watches. On 23 December 2026 miners on three subnets held incentive that pays nothing, because
the owner had set the miners' part of the emission to zero, one to eight days before. Which validator really decides, whose
weights are stale, what is burned: all of it is on chain, hard to see without decoding storage, and easy to get wrong. We got it
wrong ourselves, twice (see [corrections](FINDINGS.md#corrections-to-earlier-versions-of-this-page)).

## Solution

* `subnetlint forecast` takes the state of any subnet and computes the next epochs twice: with your present code's weights or
  the present settings, and with the new ones. It names the uids that cost you trust, and why the chain would reject or ignore
  your weights.
* `subnetlint scan` turns a subnet into a report with 26 documented rules: severity, uids, reason, remedy. Terminal, JSON,
  HTML. `subnetlint survey --html` does that for the whole network on [one page](https://lnvresearch.github.io/subnetlint/).
* `subnetlint forecast btcli ...` previews the owner's own command and says whether the chain would take it now. `subnetlint dry-run` runs a
  validator unchanged, holds its weights back and shows what they would do.
* A pytest plugin and a GitHub Action put both into a team's normal workflow. A baseline keeps CI green until something
  new breaks.
* `subnetlint archive` stores snapshots permanently, so that anyone can re-check a finding later.

## Evidence

* **The arithmetic is the chain's.** On all 142 subnets, a recomputed epoch matches incentive, consensus, trust and dividends
  to 1/65535, the smallest step the chain can store, on every uid. Repeat it: `subnetlint replay --netuid N`.
* **Forecasts are tested on history.** On 274 real weight updates from 24 subnets, most from epochs chosen because a validator lost
  trust, 24 of 34 falls were foreseen, with 14 false alarms. Another validator's real weights stood in for "your present code".
  Forecast trust was within 0.05 of what happened on 88%; guessing that nothing changes gets 81% and finds no fall. On random
  epochs both get 96%, 16 of the 24 falls are on two subnets, and a plain comparison with that other validator's weights finds the
  same number. [Limits and every row](FINDINGS.md#do-forecasts-come-true). Repeat it: `subnetlint backtest --netuid N`.
* **Settings are tested on real switches.** Three subnets went to Yuma3 between July and December 2026. From the block before, the forecast
  of the first payout was right to 0.01 percentage points on two (subnet 27: largest validator 46.7% before, 78.31% forecast, 78.32% on chain) and wrong on the
  third. All 114 changes of the miners' share were tested as well: at the second payout the total for miners was right in 99 of 108 cases, who gets it in 79.
  Keeping the last scores does as well for the second number (77), and what validators get was right in only a third. [Tables and limits](FINDINGS.md#do-previews-of-a-setting-come-true).
* **Forecasts are committed before owners act.** A [public ledger](https://lnvresearch.github.io/subnetlint/ledger/) compares them with the chain, misses included.
* **It changed because of that test.** The first version compared new weights with what others had on chain, and cried wolf on
  most good updates. The test on past epochs showed it, and `--current` is the fix.
* **The survey is checked by a second program.** `tools/crosscheck.py` uses none of subnetlint's code, reads the chain through the
  runtime's own calls, and agrees on all 142 subnets.

## Who uses it

| User | What for |
|---|---|
| Validator teams | Test new scoring weights against the real subnet before deploying |
| Subnet owners | Preview a hyperparameter change; get a failing check when health regresses |
| Subnet developers | Test scoring code against cheaters in pytest, without a chain |
| Miners | See whether a subnet pays miners at all, and who decides, before registering |
| Delegators and analysts | Compare subnets on concentration, not only on emission |

## How it differs from other tools

Dashboards show what already happened. Simulators and test chains answer "what if", most of them for a subnet you make up or a
simplified epoch. subnetlint answers it for a real subnet with its real stake, child keys, bonds and mechanisms, and ships the
two commands that check its answers against the chain. It needs neither the SDK nor a node: one dependency (numpy), Python 3.9
or newer.

## Interoperability and extensibility

Weight files have the shape the SDK's `set_weights` takes. Reports, forecasts and snapshots are plain JSON with stable rule
codes. `--network` accepts any node URL, `--block` any past block. A rule is a small pure function with a
[documented way to add one](ARCHITECTURE.md). The pytest plugin runs against the scoring
function of the official subnet template: [a tested example](../examples/subnet-template), repeatable in two minutes.

## Go-to-market

1. **Validators first.** They lose money on the exact mistake `forecast` catches. The first step is one command on their own
   uid, with no setup.
2. **Into the pipeline.** The pytest fixture and the GitHub Action, offered to subnet templates as optional additions.
3. **Proof by survey.** A regular report on every subnet, with the raw data archived.
4. **Sustainability.** Free MIT core. Possible paid service later: hosted history and alerts for subnet teams. Planned, not part
   of this submission.

## Roadmap

Trends over a series of snapshots, alert webhooks, rules loaded from a subnet's own repository.
