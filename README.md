# subnetlint

**Check a Bittensor subnet's health, and see what a change would do before you make it.** Read-only: no wallet, no keys,
no TAO.

| You run a... | Question | Command |
|---|---|---|
| validator | If I deploy this scoring code, do I keep my trust and dividends? | `subnetlint forecast --netuid 1 --uid 253 --weights new.json --current current.json` |
| subnet | What changes if I turn on liquid alpha or move kappa? | `subnetlint forecast --netuid 1 --set liquid_alpha=on --epochs 50` |
| subnet | Did anything get worse since last week? | `subnetlint scan --netuid 1 --baseline last-week.json --fail-on high` |
| miner | Does this subnet pay miners, or burn it? Who decides? | `subnetlint scan --netuid 1` |

**A real case.** In December 2026 a validator on subnet 101 changed its weights, and at block 9752046 its trust fell from
0.95 to 0.099. This is the forecast from the state two epochs earlier. The files are in this repository, so you can run it
yourself, offline:

```
$ subnetlint forecast --snapshot tests/fixtures/backtest-sn101-before.json.gz --uid 60 \
      --weights examples/real-event/new.json --current examples/real-event/current.json
subnet 101 Tag101 (finney)  block 9751326  next epoch around block 9751686 (in 360 blocks)
change: uid 60 sets 246 weights instead of what its current code would set now
effect on uid 60: trust 0.992 -> 0.100, dividends 8.01% -> 7.16% (-11%)
the dividends are a share of about 2,955 alpha a day for all validators and their stakers

WEIGHTS ABOVE CONSENSUS (what is above does not count, and is what lowers trust)
  uid  hotkey        yours%  consensus%  trust lost
  0    5H6Dezn7fr..  90.02   0.00        0.900
...
```

**How far to trust it.** Two separate questions, both checked against the chain:

* *Is the arithmetic right?* `subnetlint replay --netuid N` recomputes the last epoch of any subnet and compares every uid
  with what the chain stored. @@REPLAY@@
* *Do forecasts come true?* `subnetlint backtest --netuid N` repeats past weight updates with only what was known before.
  @@BACKTEST@@

Method, data and what this does not show: [docs/FINDINGS.md](docs/FINDINGS.md).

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
$ subnetlint scan --netuid 1
subnetlint 0.3.0  subnet 1 (finney)  block 9781707  256 neurons, 11 validators
health score 49/100  grade D   high 2  medium 5  low 1  info 1

FINDINGS
  [HIGH  ] SL101  1 validator(s) hold more than half of validator stake (top validator: 76%).
             uids: 252
  [HIGH  ] SL301  8 validators publish identical weights (min pairwise cosine 0.9999), together 98.7% of
                  validator stake; consistent with weight copying, one entity running several hotkeys, or a
                  shared scoring service.
             uids: 26, 30, 52, 138, 203, 226, 252, 253
  [MEDIUM] SL102  Top miner takes 41% of miner incentive; 3 of 245 miners earn anything (gini 0.99).
             uids: 182, 184
  [MEDIUM] SL103  Validator uid 252 receives 77% of all dividends.
             uids: 252
  [MEDIUM] SL104  53% of miner incentive goes to the subnet owner's hotkeys, where the chain burns or recycles
                  it.
             uids: 248
  [MEDIUM] SL201  3 of 11 validators have not set weights for more than 4950 blocks, holding 1.3% of validator
                  stake.
             uids: 65, 206, 248
  [MEDIUM] SL401  240 of 243 miners past immunity (99%) earn zero incentive.
             uids: 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 ...
  [LOW   ] SL503  weights_rate_limit (100) is above tempo (99).
  [INFO  ] SL405  3 earning miners never served an endpoint.
             uids: 32, 182, 184
...
```

25 rules, each with a stable code, a severity, the uids involved, why it matters and what to do
(`subnetlint explain SL301`, or [docs/METRICS.md](docs/METRICS.md) for all of them).

| Code | Finding | Code | Finding |
|---|---|---|---|
| SL101 | Validator stake concentration | SL401, SL402 | Dead miners, churn |
| SL102 | Miner incentive concentration | SL404 | Shared miner endpoints |
| SL103 | Dividend concentration | SL405 | Earning miners without endpoint |
| SL104 | Incentive burned or kept by validators | SL501 | Commit-reveal disabled |
| SL105 | Null consensus: one validator decides | SL502-505 | Activity cutoff, rate limit, immunity, min weights |
| SL201-203 | Stale / slow / weightless validators | SL601 | Validator earning far below stake share |
| SL204-205 | Low validator trust, weak agreement | SL701, SL702 | No usable data; several mechanisms |
| SL206 | Degenerate (uniform / single-target) weights | SL301, SL302 | Identical weights; lagged weight copying |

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
Exit codes: `0` ok, `1` bad input, `2` finding at or above `--fail-on` (or trust below `--min-vtrust`), `3` network error.

### In CI

Most live subnets have some high-severity finding today, so a plain `--fail-on high` would always be red. Accept the
current state once and fail only on what is new or worse:

```bash
subnetlint scan --netuid 64 --format json -o subnetlint-baseline.json      # commit this file
subnetlint scan --netuid 64 --baseline subnetlint-baseline.json --fail-on high
```

As a GitHub Action (full workflow in [examples/github-workflow.yml](examples/github-workflow.yml)):

```yaml
- uses: lnvresearch/subnetlint@main     # GitHub mirror of https://gitlab.com/lnvresearch/subnetlint
  with: {netuid: "64", fail-on: "high", baseline: "subnetlint-baseline.json"}
```

## Before you change something: `forecast`

`forecast` computes the next epoch from the subnet's current weights, stake, bonds and settings. With `--weights` or
`--set` it computes it a second time with your change and shows both.

* `--weights FILE --uid UID_OR_HOTKEY`: the `uids` and `weights` you would pass to the SDK, as
  `{"uids": [182, 32], "weights": [1, 1]}` or `{"182": 1, "32": 1}`. The output shows which uids cost you trust. It also lists
  reasons the chain would reject or ignore the weights: no permit, stake below the threshold, too few uids, over the weight
  limit, rate limit not over yet.
* `--current FILE`: what your present code would set *now*, in the same format. **Give this whenever you test new scoring
  code.** The weights on chain are an epoch or more old, and when miners' scores move, every validator moves. Compared with the
  old weights, even a perfect update looks like a loss of trust. With `--current` the other validators are assumed to move the
  way your present code did, and what remains is the effect of your change.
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

All 142 subnets, 2026-12-22 (details, data and method in [docs/FINDINGS.md](docs/FINDINGS.md)):

* on 85 of the 131 Yuma subnets one validator holds more than half of the validator stake;
* 11 subnets run Null consensus, where one validator decides alone; on subnet 57 its weights were about 20 days old;
* on 37 subnets 90% or more of the incentive goes to the owner's hotkeys and is burned or recycled;
* on 67 subnets a group of validators with a third or more of the stake publishes the same weights.

Versions before 0.3.0 reported wrong stake shares and one rule that was not a finding. What was wrong is listed in
[Corrections](docs/FINDINGS.md#corrections-to-earlier-versions-of-this-page).

## Archive snapshots permanently (Arweave)

```bash
subnetlint archive build snaps/ -o out/                      # lint + manifest.json (deterministic)
subnetlint archive push out/ --key arweave-key.json          # free tier only; needs: pip install ".[arweave]"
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
