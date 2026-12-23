# subnetlint

**Check a Bittensor subnet's health, and see what a change would do before you make it.** Read-only: no wallet, no keys,
no TAO.

| You run a... | Question | Command |
|---|---|---|
| validator | If I deploy this scoring code, do I keep my trust and dividends? | `subnetlint forecast --netuid 1 --uid 253 --weights new.json --current current.json` |
| subnet | What would Yuma3 or another kappa change for my validators? | `subnetlint forecast --netuid 64 --set yuma3=on --epochs 50` |
| subnet | Did anything get worse since last week? | `subnetlint scan --netuid 1 --baseline last-week.json --fail-on high` |
| miner | Does this subnet pay miners at all? Who decides? | `subnetlint scan --netuid 60` |

**A real case.** On 5 December 2026 a validator on subnet 91 put all its weight on the subnet owner's uid, which is a vote to burn.
The others kept giving that uid half. For 12 epochs, 14 hours, its trust was 0.50 instead of 1.00, and its dividends fell from 9.5% to
5.3% of the subnet's. This is the forecast from the state two epochs before. `new.json` is what the validator set. What its old code
would have set is not on record, so `current.json` is what another validator set for the same epoch. The files are in this
repository, so you can run it offline:

```
$ subnetlint forecast --snapshot examples/real-event/subnet-91.json.gz --uid 139 --epochs 12 \
      --weights examples/real-event/new.json --current examples/real-event/current.json
subnet 91 cascade (finney)  block 9651616  12 epochs ahead, around block 9655936 (in 4320 blocks)
change: uid 139 puts weight on 1 uid instead of what its current code would set now
...
effect on uid 139: trust 1.000 -> 0.500, dividends 9.61% -> 5.30% (-45%)
...
WEIGHTS ABOVE CONSENSUS (what is above does not count, and is what lowers trust)
  uid  hotkey        yours%  consensus%  trust lost
  0    5FcCsoB2R5..  100.00  50.00       0.500       the owner's uid: a vote to burn
...
```

After 12 epochs with these weights the chain had recorded a trust of 0.500 and 5.29% of the dividends.

**And one for miners.** On 23 December 2026 miners on subnets 60 and 66 competed for incentive that pays nothing: the owners had set
the miners' part of the emission to zero on 18 and 15 December. On subnet 22 it had happened the day before, and 238 miners still
held incentive. Tables of incentive do not show it. `scan` says it in one line (rule SL106), and the chain's payout events [confirm it](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/FINDINGS.md#highlights).

**How far to trust it.** Two separate questions, both checked against the chain:

* *Is the arithmetic right?* `subnetlint replay --netuid N` recomputes the last epoch of any subnet and compares every uid
  with what the chain stored. On 2026-12-23 we did that for all 142 subnets: incentive, consensus, trust and dividends were
  never off by more than 1/65535, the smallest step the chain can store, on any uid.
* *Do forecasts come true?* `subnetlint backtest --netuid N` repeats past weight updates from the state before them. We did 274,
  most of them from epochs chosen because a validator lost trust. The forecast needs to know what your present code would set
  (`--current`); in the test, another validator's real weights for the same epoch played that part. Given that, trust came out within
  0.05 of the forecast on 88%, and 24 of 34 falls were foreseen, with 14 false alarms. Guessing "nothing changes" gets 81% and no
  fall. Without `--current` it is 43%, with 101 false alarms.
* *What does that not show?* On epochs picked at random the forecast and "nothing changes" both get 96%: it earns its keep when you
  change something. 16 of the 24 falls are on two subnets, and most falls were over within five epochs. Just comparing your weights
  with one good validator's finds the same 24. The forecast adds what the change costs, which uids cost it, and what a setting does.

Method, every row, and what this does not show: [docs/FINDINGS.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/FINDINGS.md).

> **Hackathon note.** subnetlint is new code, written from scratch for the 2026 Bittensor Global Hackathon (Track 2,
> Developer Tools & Infrastructure). It reuses no pre-existing project code.

## Install

```bash
git clone https://gitlab.com/lnvresearch/subnetlint.git && cd subnetlint
python3 -m venv .venv && . .venv/bin/activate
pip install .                   # Python 3.9 or newer; the only dependency is numpy
subnetlint scan --netuid 1      # a few seconds; longer when the public node is busy
```

## Health check: `scan`

```
$ subnetlint scan --netuid 1 --block 9785384
subnetlint 0.4.0  subnet 1 Apex (finney)  block 9785384  256 neurons, 11 validators
health score 47/100  grade D   high 2  medium 5  low 2  info 1

FINDINGS
  [HIGH  ] SL101  1 validator holds more than half of validator stake (top validator: 76%).
             uids: 252
  [HIGH  ] SL301  8 validators publish practically identical weights (min pairwise cosine 0.9999), together
                  98.7% of validator stake; consistent with weight copying, one entity running several
                  hotkeys, or a shared scoring service.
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
(`subnetlint explain SL301`, or [docs/METRICS.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/METRICS.md) for all of them).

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

As a GitHub Action (full workflow in [examples/github-workflow.yml](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/examples/github-workflow.yml)):

```yaml
- uses: lnvresearch/subnetlint@main     # GitHub mirror of https://gitlab.com/lnvresearch/subnetlint
  with: {netuid: "64", fail-on: "high", baseline: "subnetlint-baseline.json"}
```

`fail-on: "none"` only reports. The Action runs on Linux and macOS runners.

## Before you change something: `forecast`

`forecast` computes the next epoch from the subnet's current weights, stake, bonds and settings. With `--weights` or
`--set` it computes it a second time with your change and shows both.

* `--weights FILE --uid UID_OR_HOTKEY`: the `uids` and `weights` you would pass to the SDK, as
  `{"uids": [182, 32], "weights": [1, 1]}` or `{"182": 1, "32": 1}`. `subnetlint weights --netuid 1 --uid 253` prints the ones on
  chain in that form, to start from. The output shows which uids cost you trust. It also lists
  reasons the chain would reject or ignore the weights: no permit, stake below the threshold, too few uids, rate limit not over
  yet, version key too low.
* `--current FILE`: what your present code would set *now*, in the same format. **Give this whenever you test new scoring
  code.** The weights on chain are an epoch or more old, and when miners' scores move, every validator moves. Compared with the
  old weights, even a perfect update looks like a loss of trust. With `--current` the other validators are assumed to move the
  way your present code did, less what they have moved already, and what remains is the effect of your change.
* Where the two files come from: run your new code and your present code once each, and write a file where they set weights. With
  the Bittensor SDK's `bt.set_weights(netuid, weights, ...)`, where `weights` is `{uid: weight}`:

  ```python
  if "DRY_RUN" in os.environ:                 # DRY_RUN=new.json python validator.py
      json.dump({int(u): float(w) for u, w in weights.items()}, open(os.environ["DRY_RUN"], "w"))
  else:
      bt.set_weights(netuid, weights, wallet=wallet)
  ```
* `--mechanism K`: which mechanism the weights are for, on subnets where more than one pays.
* `--set NAME=VALUE`, repeatable: `yuma3`, `liquid_alpha`, `kappa`, `bonds_penalty`, `bonds_moving_avg`, `alpha_low`,
  `alpha_high`, `alpha_steepness`, `activity_cutoff`, `consensus_mode`.
* `--epochs N`: bonds build up slowly, so look further ahead to see the full effect on dividends.
* `--min-vtrust 0.8`: exit with status 2 if your validator would end below that. Useful before deploying scoring code.

Validators that voted within the last epoch are assumed to keep voting. With commit-reveal on, weights that are still hidden
are not included.

## In your tests: pytest

Installing the package registers a pytest plugin. No chain and no TAO needed:

```python
def test_new_scoring_stays_in_consensus(chain_snapshot, run_forecast):      # pytest --subnetlint-snapshot=snap.json.gz
    weights = my_scoring(chain_snapshot)                                    # {uid: weight}
    assert run_forecast(chain_snapshot, uid=253, weights=weights).new.validator_trust[253] > 0.9

def test_cheater_is_clipped(make_subnet, run_yuma):
    m = make_subnet(n=48, validators=6, seed=7)                             # synthetic subnet
    cheater, friend = m.validators()[-1], m.miners()[-1]
    m.weights[cheater] = 0
    m.weights[cheater, friend] = 1.0
    assert run_yuma(m.weights, m.stake, m.validator_permit).validator_trust[cheater] < 0.2
```

Other fixtures: `make_subnet_series`, `lint_subnet`. More in
[examples/test_my_incentive_mechanism.py](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/examples/test_my_incentive_mechanism.py). `subnetlint sim --scenario copier`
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

All 142 subnets at block 9785384, 2026-12-23, [on one page](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/index.html) (download it to open it; details, data and method
in [docs/FINDINGS.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/FINDINGS.md)):

* on 91 of the 131 Yuma subnets one validator holds more than half of the validator stake;
* 11 subnets run Null consensus, where one validator decides alone; on subnet 57 its weights were 20 days old;
* on 29 subnets no alpha at all reaches a miner: on 26 no miner has incentive, on 3 incentive pays nothing. On 53 subnets the
  owner gives miners and validators different shares, and on 9 it burns or recycles 17% or more of the emission before anybody is paid;
* on 70 subnets a group of validators with a third or more of the stake publishes practically the same weights;
* on 52 subnets the top miner holds a validator permit, so tools that go by the permit take it for a validator.

[A separate program](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/tools/crosscheck.py) that shares no code with subnetlint
recomputes the figures behind most of this, for all 142 subnets, and found no difference. You can run it on any survey. Earlier
versions had errors: what they got wrong is listed in [Corrections](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/FINDINGS.md#corrections-to-earlier-versions-of-this-page).

## Archive snapshots permanently (Arweave)

```bash
subnetlint archive build snaps/ -o out/                      # lint + manifest.json (deterministic)
subnetlint archive push out/ --key arweave-key.json          # free tier only; needs: pip install ".[arweave]"
subnetlint archive verify <manifest-tx-id> --check-chain     # anyone can run this, no key
```

Anyone can later download the same bytes, re-run the linter and compare. This proves the data is unchanged since upload,
not that it was read honestly from the chain. See [docs/ARCHIVE.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/ARCHIVE.md).

## Limitations

* **Forecasts do not predict the market.** Registrations, stake changes and a change of mind by other validators are not
  foreseen. `--current` covers the common case, that everybody's scores move together.
* **Identical weights are evidence, not proof.** Validators running the same deterministic scorer, or one entity running
  several hotkeys, look the same as weight copying. SL301 says so in its message.
* **Snapshots from before 0.3.0** lack bonds and consensus settings. `scan` still judges them the way it did then, so that
  archived reports reproduce; `forecast` refuses them.
* Public endpoints rate-limit. The client waits and retries; use `--network` for your own node.

## Documentation

* [docs/FINDINGS.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/FINDINGS.md): the live network, and how close the epoch model is to the chain
* [docs/METRICS.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/METRICS.md): every rule, trigger and remedy
* [docs/ARCHITECTURE.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/ARCHITECTURE.md): data flow, chain storage used, epoch model, how to add a rule
* [docs/ARCHIVE.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/ARCHIVE.md): permanent snapshot archive on Arweave
* [docs/PITCH.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/docs/PITCH.md): summary and go-to-market
* [CHANGELOG.md](https://gitlab.com/lnvresearch/subnetlint/-/blob/main/CHANGELOG.md): releases and corrections
* Demo video: [demo/subnetlint-demo.mp4](https://gitlab.com/lnvresearch/subnetlint/-/raw/main/demo/subnetlint-demo.mp4)

## Development

```bash
pip install --upgrade pip  # the one that comes with Python 3.9 is too old for editable installs
pip install -e ".[test]"
pytest -q                  # no network needed
pytest -q examples
```

## License

MIT
