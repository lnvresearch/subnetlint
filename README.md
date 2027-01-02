# subnetlint

**Before you change a setting or your weights on a real Bittensor subnet, see who will gain and who will lose. And see what is already
wrong with it.** Read-only: no wallet, no keys, no TAO.

### [Try it in your browser](https://lnvresearch.github.io/subnetlint/try/): pick a subnet, see what is wrong, change a setting

[**Forecast ledger**](https://lnvresearch.github.io/subnetlint/ledger/): forecasts for every subnet, committed every day before an owner changes
something, and what came of them, misses included.

The page says of which day its data are. [How they are renewed](docs/ARCHITECTURE.md#new-data-for-the-page-every-day), and what is checked before.
[Every subnet on one page, 23 December 2026](https://lnvresearch.github.io/subnetlint/) · [Demo video](demo/subnetlint-demo.mp4) (74 seconds, data of 23 December 2026) · [Findings](docs/FINDINGS.md) · [All 26 rules](docs/METRICS.md)

## A real switch, forecast from the block before

On 19 November 2026 subnet 27 switched from Yuma to Yuma3. This is what `forecast` says from the state one block earlier, and
what the chain then recorded, for the largest validator's share of all dividends (46.7% before the switch):

| Payout after the switch | 1st | 5th | 10th | 20th (a day later) |
|---|---:|---:|---:|---:|
| Forecast | **78.31%** | 63.58% | 55.43% | 49.47% |
| Chain | **78.32%** | 63.22% | 55.70% | 49.63% |

The switch gave one validator a windfall, most of which was gone a day later, and cost all the others. Repeat it from the recorded state, with Python 3.9 or newer:

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install subnetlint
curl -LO https://raw.githubusercontent.com/lnvresearch/subnetlint/main/examples/real-switch/subnet-27.json.gz
subnetlint forecast --snapshot subnet-27.json.gz --set yuma3=on
```

We looked for every subnet that went to Yuma3 since July and tested all three. The first payout was right to 0.01 percentage points on
subnets 27 and 15 (71.0% forecast and recorded). It was wrong on subnet 14 (69.9% forecast, 86.5% recorded), where the largest validator changed its votes
in the same hour. [All rows](docs/FINDINGS.md#do-previews-of-a-setting-come-true).

## What is wrong with a subnet, in one command

With [uv](https://docs.astral.sh/uv/) there is nothing to install first:

```bash
uvx subnetlint scan --netuid 60 --block 9785384
```

```
  [HIGH  ] SL106  None of the subnet's emission is set aside for miners (standard: 41%), about 0 alpha a day;
                  validators get 6%, the owner 18%, and 76% is burned or recycled before anybody is paid.
```

On 18 December 2026 the owner had set the miners' part of the emission to zero, and the chain's own payout events
[confirm it](docs/FINDINGS.md#highlights): 0 alpha to miners. The subnet looks parked, as only 2 of its 244 miners still have a score. Tables of incentive show
those scores and not that they pay nothing, which is good to know before you register.
(Leave out `--block` to see the subnet as it is now.)

**Judging this?** Where to check each Track 2 criterion:

| Criterion | Look at |
|---|---|
| Relevance | [What is wrong with a subnet](#what-is-wrong-with-a-subnet-in-one-command), from live chain data |
| Utility | [Pick a subnet and change a setting](https://lnvresearch.github.io/subnetlint/try/), nothing to install |
| Execution | [How far to trust it](#how-far-to-trust-it), and the [ledger](https://lnvresearch.github.io/subnetlint/ledger/) with its misses |
| Originality | Forecasts [committed before owners act](docs/ARCHITECTURE.md#the-forecast-ledger), then compared with the chain |
| Developer experience | [Install](#install): one command, one dependency; then [pytest](#in-your-tests-pytest) |
| Interoperability | [With `btcli` and the SDK](#with-the-official-tools), [CI](#in-ci), [Python](#from-python) |

Pitch and go-to-market: [docs/PITCH.md](docs/PITCH.md).

## What it is for

| You run a... | Question | Command |
|---|---|---|
| subnet | Who gains and who loses if I send this? Would the chain take it now? | `subnetlint forecast btcli hparams set --netuid 5 --name yuma3_enabled --value true` |
| subnet, validator | If I release this scoring code, does it keep its trust and dividends? | `subnetlint dry-run --uid 253 validator.py --netuid 1` |
| subnet | Did anything get worse since last week? | `subnetlint scan --netuid 1 --baseline last-week.json --fail-on high` |
| miner | Does this subnet pay miners at all? Who decides? | `subnetlint scan --netuid 60` |

`subnetlint survey --html` puts every subnet on one page ([open it](https://lnvresearch.github.io/subnetlint/)):

[![Overview of all 142 subnets: who holds the stake, how much of the emission reaches miners, how many miners earn](docs/overview.png)](https://lnvresearch.github.io/subnetlint/)

## With the official tools

**Put `subnetlint forecast` in front of your `btcli` command.** It reads the line as `btcli` does, with the same names, units and rescaling, shows
who would earn more or less, and says whether the chain would take the change now. Nothing is signed or sent.

```
$ subnetlint forecast --block 9811700 btcli subnets emission set-value --netuid 111 --slot miner --value 40%
subnet 111 Claims (finney)  block 9811700  next epoch around block 9811796 (in 96 blocks)
change: emission: owner 26% -> 23.28%, validators 41% -> 36.72%, miners 33% -> 40%
chain: refuses this until block 9812047, in about 69 minutes: the owner changed this at block 9811687, and may
       again after 360 blocks
...
alpha a day: all miners 2,376 -> 2,880, validators and their stakers 2,952 -> 2,644

INCENTIVE (largest changes)
  uid  hotkey        incentive%  alpha/day
  0    5EyBH8EkBK..  89.10       2117.0 -> 2566.1  burned/recycled
  5    5EvTLW1Pno..  7.63        181.3 -> 219.7
  66   5DDWdHB4tG..  2.18        51.8 -> 62.8
  163  5HH8JzH6AH..  1.09        25.9 -> 31.4
```

It reads `btcli hparams set` for the 9 settings that change pay and that an owner may set, and `btcli subnets emission set`, `set-value`, `increase` and `decrease`.
A preview made with `--set` or [in the browser](https://lnvresearch.github.io/subnetlint/try/) ends with the `btcli` line that makes the change,
except for a split of the emission on a subnet that gives part of it to other subnets.

What it says about the chain's limits was compared with all 114 changes of the miners' share that owners made in half a year ([rows](docs/data/owner-calls-2026-12-28.csv),
repeat it with `tools/ownertest.py`). The chain took all of them, and the check says yes to all of them. Refused changes leave no trace on chain, so a check that always
says yes would pass that as well. We therefore also sent 215 changes to a local node, 28 of them as `btcli` commands: the chain refused 78, and yes or no, the reason and the
stored value were the same as ours each time ([table](docs/data/owner-on-node-2026-12-28.md)). Writing that test showed three wrong answers in version 0.6.0, corrected in 0.7.0:
if you use 0.6.0, update ([which ones](CHANGELOG.md)). Not checked: whether you hold the owner's key, and whether validators are left enough by a split.

**Run your validator without sending its weights.** `dry-run` starts your program unchanged, on the real Bittensor SDK (version 11, or 10.3.0 to 10.5.0), up to the first time it
sets weights. They are held back, and you see what they would do to the validator's trust and dividends on the subnet as it is now:

```bash
subnetlint dry-run -o current.json validator.py --netuid 1            # the code you run today
subnetlint dry-run --current current.json --min-vtrust 0.9 validator_new.py --netuid 1     # the code you want to release
```

The second line ends with status 2 if trust would fall below 0.9, so it can stand before a release. Without a wallet on that computer, name the validator with `--uid`.
Other transactions of the program (serving an endpoint, for example) are held back too, and it is told that they worked. A dry run does not start if it
does not know how that SDK sends. It refuses to let the program start another Python process or load `substrateinterface` (on the SDK 11 also `async_substrate_interface`), which
could send for real.
**It is not a sandbox:** what the program sends without the SDK, or through a shell script it starts, is not held back.

The SDK 10 needs subnetlint 0.7.0. On it, every way of sending we know, 22 of them, was
[tried against a real local node](docs/data/nothing-sent-2026-12-28.md) on all six releases, with a key that could send: nothing arrived, and the same calls without a dry run did.
We also ran the weight-setting code of 8 real subnets through it, unchanged and picked by a rule published beforehand. [It worked on all 8](docs/data/real-subnets.md), 6 on the SDK 10 and
2 on the SDK 11; on seven of them only that part ran, with made-up scores, not the whole validator.
In pytest, the fixture `sent_weights` does the same inside a test, [see below](#in-your-tests-pytest).

## How far to trust it

* **The arithmetic is the chain's.** We recomputed one epoch of all 142 subnets. Incentive, consensus, trust and dividends were never off
  by more than 1/65535, the smallest step the chain can store, on any uid. Repeat it on any subnet: `subnetlint replay --netuid N`.
* **The same as the chain's own code on changes nobody made.** [Dryfork](https://github.com/edycutjong/dryfork), another entry of this hackathon, runs the chain's real runtime. Of its 16 published
  cases that change an epoch, our model gives 12 exactly and one within a single step of 1/65535. The other three differ by up to 0.07 percentage points, because votes were opened in the epoch's own block
  ([table](docs/FINDINGS.md#changes-that-nobody-made-against-the-chains-own-code)).
* **Changes of a setting.** Tested on the three subnets that switched to Yuma3 since July 2026: two first payouts right to 0.01 percentage
  points, one wrong because votes changed. It holds for as long as the others go on voting as before: a day on subnet 27, a few hours on subnet 15.
* **Changes of the miners' share.** Tested on all 114 changes since the setting exists. At the second payout after the change the total for miners
  was right in 99 of 108 cases, and who gets it in 79 (77 if one simply keeps the last scores); votes change, and after a day it is half. What
  validators and the owner get is an assumption that was right in about a third, so give all five parts if you know them ([every case](docs/FINDINGS.md#do-previews-of-a-setting-come-true)).
  A preview of kappa is not tested on a real change: no subnet made one.
* **Changes of weights: 274 real updates repeated**, most of them from epochs chosen because a validator lost trust. Of 34 real falls in
  trust, 24 were foreseen, with 14 false alarms. Repeat it: `subnetlint backtest --netuid N`. One of them, on subnet 91: trust 1.000
  before, 0.500 forecast, 0.500 on chain; dividends after 12 epochs 5.30% forecast, 5.29% on chain ([repeat it](#before-you-change-something-forecast)).
* **Limits.** For spotting a fall in trust alone, comparing your weights with one good validator's does as well (the same 24, with 16
  false alarms); the forecast adds what it costs, which uids cause it, and what a *setting* would do. In an ordinary epoch it is no better
  than expecting no change. In that test another validator's weights stood in for "your present code".
  [All figures, every row and what they do not show](docs/FINDINGS.md#do-forecasts-come-true).

> **Hackathon note.** subnetlint is new code, written from scratch for the 2026 Bittensor Global Hackathon (Track 2,
> Developer Tools & Infrastructure). It reuses no pre-existing project code.

## Install

`pip install subnetlint`, or `uvx subnetlint` to run it without installing. Python 3.9 or newer; the only dependency is numpy.
The newest state of the repository: `pip install git+https://github.com/lnvresearch/subnetlint`.
A scan takes a few seconds, longer when the public node is busy.

## Health check: `scan`

```
$ subnetlint scan --netuid 1 --block 9785384
subnetlint 0.7.1  subnet 1 Apex (finney)  block 9785384  256 neurons, 11 validators
health score 47/100  grade D   high 2  medium 5  low 2  info 1

FINDINGS
  [HIGH  ] SL101  1 validator holds more than half of validator stake (top validator: 76%).
             uids: 252
  [HIGH  ] SL301  8 validators publish practically identical weights (min pairwise cosine 0.9999), together
                  98.7% of validator stake; consistent with weight copying, one entity running several
                  hotkeys, a shared scoring service, or scoring that gives every validator the same result.
             uids: 26, 30, 52, 138, 203, 226, 252, 253
  [MEDIUM] SL102  Top miner takes 41% of miner incentive; 3 of 245 miners earn anything (gini 0.99).
             uids: 182, 184
  [MEDIUM] SL103  Validator uid 252 receives 77% of all dividends.
             uids: 252
  [MEDIUM] SL104  56% of miner incentive goes to the subnet owner's hotkeys, where the chain burns or recycles
                  it (about 1,652 alpha a day).
             uids: 248
  [MEDIUM] SL201  1 of 11 validators have not set weights for more than 4950 blocks, holding 1.2% of validator
                  stake.
             uids: 248
  [MEDIUM] SL401  240 of 243 miners past immunity (99%) earn zero incentive.
             uids: 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 ...
  [LOW   ] SL203  2 permitted validators with stake have no weights set (0.1% of stake).
             uids: 65, 206
  [LOW   ] SL503  weights_rate_limit (100) is above tempo (99).
  [INFO  ] SL405  3 earning miners never served an endpoint.
             uids: 32, 182, 184

VALIDATORS (top by stake)
  uid  hotkey        stake%  vtrust  div%  idle_blocks  weights
  252  5HbNZ77cXQ..  76.1    1.000   77.2  91           4
  253  5CUbyC2Ez7..  9.6     1.000   9.8   87           4
  26   5Ev5mQXPh6..  8.7     0.990   8.7   15           8
  ...

PARAMETERS
  tempo 99, immunity 7200, activity_cutoff 4950, rate_limit 100, min_weights 1, commit_reveal on, consensus
  Yuma
  emission: 41% for miners, 41% for validators, 18% for the owner, 0% burned or recycled; 7,200 alpha a day
  in all
```

26 rules, each with a stable code, a severity, the uids involved, why it matters and what to do
(`subnetlint explain SL301`, or [docs/METRICS.md](docs/METRICS.md) for all of them).

| Code | Finding | Code | Finding |
|---|---|---|---|
| SL101 | Validator stake concentration | SL401, SL402 | Dead miners, churn |
| SL102 | Miner incentive concentration | SL404 | Shared miner endpoints |
| SL103 | Dividend concentration | SL405 | Earning miners without endpoint |
| SL104 | Incentive burned or kept by validators | SL501 | Commit-reveal disabled |
| SL105 | Null consensus: one validator decides | SL502-505 | Activity cutoff, rate limit, immunity, min weights |
| SL106 | Little emission set aside for miners | SL601 | Validator earning far below stake share |
| SL201-203 | Stale / slow / weightless validators | SL701, SL702 | No usable data; several mechanisms |
| SL204-205 | Low validator trust, weak agreement | SL301, SL302 | Near-identical weights; lagged weight copying |
| SL206 | Degenerate (uniform / single-target) weights | | |

```bash
subnetlint scan --netuid 64 --format html -o report.html     # single file, no scripts, easy to share
subnetlint scan --netuid 64 --format json                    # machine readable
subnetlint scan --netuid 64 --ignore SL401,SL405             # leave rules out
subnetlint scan --netuid 64 --block 9700000                  # as it was then (from an archive node if need be)
subnetlint survey --netuids 1,3,8,64 --html overview.html    # several subnets on one page; all of them by default
subnetlint snapshot --netuid 64 -o monday.json.gz            # record now, lint or forecast later, offline
subnetlint scan --netuid 64 --previous monday.json.gz        # lagged weight copying needs two points in time
```

Subnets that split their emission over several incentive mechanisms are checked mechanism by mechanism.

`--network` takes `finney` (default), `test`, `lite`, `archive` or the HTTP(S) URL of your own node.
Exit codes: `0` ok, `1` bad input, `2` finding at or above `--fail-on` (or trust below `--min-vtrust`), `3` network error,
`130` interrupted.

### In CI

Most live subnets have some high-severity finding today, so a plain `--fail-on high` would always be red. Accept the
current state once and fail only on what is new or worse. Worse means a higher severity, a share that grew by 10 percentage points,
or another validator behind the finding:

```bash
subnetlint scan --netuid 64 --format json -o subnetlint-baseline.json      # commit this file
subnetlint scan --netuid 64 --baseline subnetlint-baseline.json --fail-on high
```

As a GitHub Action (full workflow in [examples/github-workflow.yml](examples/github-workflow.yml)):

```yaml
- uses: lnvresearch/subnetlint@main
  with: {netuid: "64", fail-on: "high", baseline: "subnetlint-baseline.json"}
```

`fail-on: "none"` only reports. The Action is tested on Linux runners.

## Before you change something: `forecast`

`forecast` computes the next epoch from the subnet's current weights, stake, bonds and settings. With `--weights` or
`--set` it computes it a second time with your change and shows both.

A real case to try, offline, from a clone of this repository (the files are in `examples/`). A validator on subnet 91 put all its weight on one uid, and the others gave that uid half:

```bash
subnetlint forecast --snapshot examples/real-event/subnet-91.json.gz --uid 139 --epochs 12 \
    --weights examples/real-event/new.json --current examples/real-event/current.json
```

```
effect on uid 139: trust 1.000 -> 0.500, dividends 9.61% -> 5.30% (-45%)
```

The chain then recorded 0.500 and 5.29%.

* `--weights FILE --uid UID_OR_HOTKEY`: the `uids` and `weights` you would pass to the SDK, as
  `{"uids": [182, 32], "weights": [1, 1]}` or `{"182": 1, "32": 1}`. `subnetlint weights --netuid 1 --uid 253` prints the ones on
  chain in that form, to start from. The output shows which uids cost you trust. It also lists
  reasons the chain would reject or ignore the weights: no permit, stake below the threshold, too few uids, rate limit not over
  yet, version key too low.
* `--current FILE`: what your present code would set *now*, in the same format. **Give this whenever you test new scoring
  code.** The weights on chain are an epoch or more old, and when miners' scores move, every validator moves. Compared with the
  old weights, even a perfect update looks like a loss of trust: in the test on past updates that gave 101 false alarms instead of 14.
  With `--current` the other validators are assumed to move the
  way your present code did, less what they have moved already, and what remains is the effect of your change.
* Where the two files come from: [`dry-run -o FILE`](#with-the-official-tools) writes them for code on the Bittensor SDK 10 and 11. Other code can
  write `{uid: weight}` as JSON where it sets weights.
* `--mechanism K`: which mechanism the weights are for, on subnets where more than one pays.
* `--set NAME=VALUE`, repeatable, 12 settings: `yuma3`, `liquid_alpha`, `kappa`, `bonds_penalty`, `bonds_moving_avg`, `alpha_low`,
  `alpha_high`, `alpha_steepness`, `activity_cutoff`, `consensus_mode`, `miners_share`, `emission_split`. An owner can change all of them
  but `kappa`, which only the network's root account can.
  `miners_share=0.41` gives miners that part of the new tokens. What they gain comes out of the burned part first, then the recycled
  part, then validators and owner in proportion; what they lose is counted as burned. Owners mostly give it to validators or keep it, so set
  all five parts if you know them: `emission_split=0,0,0.18,0.50,0.32` (burned, recycled, owner, validators, miners; the owner can take at most
  33%, validators 50%). The output then shows alpha a day for each miner.
* `--epochs N`: bonds build up slowly, so look further ahead to see the full effect on dividends.
* `--min-vtrust 0.8`: exit with status 2 if your validator would end below that. Useful before deploying scoring code.

Validators that voted within the last three epochs are assumed to keep voting. With commit-reveal on, weights that are still hidden
are not included.

## In your tests: pytest

Installing the package registers a pytest plugin. No chain and no TAO needed:

```python
def test_new_scoring_stays_in_consensus(chain_snapshot, run_forecast):      # pytest --subnetlint-snapshot=snap.json.gz
    new, old = my_scoring(chain_snapshot), my_old_scoring(chain_snapshot)   # {uid: weight}
    fc = run_forecast(chain_snapshot, uid=253, weights=new, current=old)
    assert fc.new.validator_trust[253] > 0.9

def test_the_whole_validator(sent_weights, chain_snapshot, run_forecast):   # needs the Bittensor SDK
    my_validator.one_round()                                                # sets weights as always; nothing is sent
    fc = run_forecast(chain_snapshot, uid=253, weights=sent_weights[-1].weights)
    assert fc.new.validator_trust[253] > 0.9

def test_cheater_is_clipped(make_subnet, run_yuma):
    m = make_subnet(n=48, validators=6, seed=7)                             # synthetic subnet
    cheater, friend = m.validators()[-1], m.miners()[-1]
    m.weights[cheater] = 0
    m.weights[cheater, friend] = 1.0
    assert run_yuma(m.weights, m.stake, m.validator_permit).validator_trust[cheater] < 0.2
```

[examples/subnet-template](examples/subnet-template) runs the plugin on the scoring function of the official Bittensor subnet template.

Other fixtures: `make_subnet_series`, `lint_subnet`. More in
[examples/test_my_incentive_mechanism.py](examples/test_my_incentive_mechanism.py). `subnetlint sim --scenario copier`
builds a synthetic broken subnet from the command line; the scenarios are `whale`, `copier`, `clones`, `stale`, `dead_miners`,
`sybil`, `uniform` and `no_commit_reveal`.

## From Python

```python
import subnetlint as sl
from subnetlint.chain import fetch_metagraph
from subnetlint.forecast import forecast

m = fetch_metagraph(64)                      # or sl.load_snapshot("snap.json.gz")
print(sl.lint(m).to_dict()["findings"])      # stable, plain JSON
print(forecast(m, [("yuma3", True)], epochs=50).to_dict()["validators"][0])
```

## What it found on the live network

All 142 subnets at block 9785384, 2026-12-23, [on one page](https://lnvresearch.github.io/subnetlint/) (details, data and method
in [docs/FINDINGS.md](docs/FINDINGS.md)):

* on 91 of the 131 Yuma subnets one validator holds more than half of the validator stake;
* 11 subnets run Null consensus, where one validator decides alone; on subnet 57 its weights were more than 20 days old;
* on 29 subnets no alpha at all reaches a miner: on 26 no miner has incentive, on 3 (22, 60 and 66) incentive pays nothing. On 53 subnets the
  owner gives miners and validators different shares, and on 9 it burns or recycles 17% or more of the emission before anybody is paid;
* on 70 subnets a group of validators with a third or more of the stake publishes practically the same weights;
* on 52 subnets the top miner holds a validator permit, so tools that go by the permit take it for a validator.

[A separate program](tools/crosscheck.py) that shares no code with subnetlint
recomputes the figures behind most of this, for all 142 subnets, and found no difference. You can run it on any survey. Earlier
versions had errors: what they got wrong is listed in [Corrections](docs/FINDINGS.md#corrections-to-earlier-versions-of-this-page).

## Archive snapshots permanently (Arweave)

```bash
subnetlint archive build snaps/ -o out/                      # lint + manifest.json (deterministic)
subnetlint archive push out/ --key arweave-key.json          # free tier only; needs: pip install "subnetlint[arweave]"
subnetlint archive verify <manifest-tx-id> --check-chain     # anyone can run this, no key
```

Anyone can later download the same bytes, re-run the linter and compare. This proves the data is unchanged since upload,
not that it was read honestly from the chain. See [docs/ARCHIVE.md](docs/ARCHIVE.md).

## Limitations

* **Forecasts do not predict the market.** Registrations, stake changes and a change of mind by other validators are not
  foreseen. `--current` covers the common case, that everybody's scores move together.
* **Identical weights are evidence, not proof.** Validators running the same deterministic scorer, or one entity running
  several hotkeys, look the same as weight copying. SL301 says so in its message.
* **Snapshots from before 0.3.0** lack bonds and consensus settings. `scan` still judges them the way it did then, so that
  archived reports reproduce; `forecast` refuses them.
* Public endpoints rate-limit. The client waits and retries; use `--network` for your own node.

## Documentation

* [docs/FINDINGS.md](docs/FINDINGS.md): the live network, and how close the epoch model is to the chain
* [docs/METRICS.md](docs/METRICS.md): every rule, trigger and remedy
* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): data flow, chain storage used, epoch model, how to add a rule
* [docs/ARCHIVE.md](docs/ARCHIVE.md): permanent snapshot archive on Arweave
* [docs/PITCH.md](docs/PITCH.md): summary and go-to-market
* [CHANGELOG.md](CHANGELOG.md): releases and corrections
* Demo video: [demo/subnetlint-demo.mp4](demo/subnetlint-demo.mp4)

## Development

```bash
pip install --upgrade pip  # the one that comes with Python 3.9 is too old for editable installs
pip install -e ".[test]"
pytest -q                  # no network needed
pytest -q examples
```

## License

MIT. Mirror of this repository: https://gitlab.com/lnvresearch/subnetlint
