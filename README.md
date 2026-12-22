# subnetlint

**A metagraph linter and offline simulator for Bittensor subnet developers.**

Point it at any subnet and it tells you, in plain terms, whether the subnet's validators and miners look healthy:
concentrated stake, stale validators, validators publishing identical (copied) weights, dead miners, many miner slots behind
one IP, risky hyperparameters. Run it from the terminal, from CI, or inside `pytest`. Everything is **read-only**: no
wallet, no keys, no staking, no registration. It only reads public chain state.

```
$ subnetlint scan --netuid 1
subnetlint 0.1.0  netuid 1 (finney)  block 9736984  256 neurons, 11 validators
health score 11/100  grade F   high 2  medium 5  low 3  info 1

FINDINGS
  [HIGH  ] SL101  1 validator(s) hold more than half of validator stake (top validator: 74%).
  [HIGH  ] SL301  9 validators publish identical weights (min pairwise cosine 0.9997), together 97.0% of validator stake; ...
  [MEDIUM] SL104  53% of all incentive goes to validator-permit neurons (largest: uid 248 with 53%), not to miners.
  ...
```

> **Hackathon note.** subnetlint is new code, written from scratch for the 2026 Bittensor Global Hackathon (Track 2,
> Developer Tools & Infrastructure). It reuses no pre-existing project code.

## Demo

A 2 minute 10 second walkthrough (terminal plus HTML report, captioned, synthetic narration) is in `demo/subnetlint-demo.mp4` ([watch/download](https://gitlab.com/lnvresearch/subnetlint/-/raw/main/demo/subnetlint-demo.mp4)); the narration text is in `demo/narration-captions.txt`.

## Why

Subnet owners, miners and validators currently judge health by eyeballing explorers. Weight copying, validator cartels,
stale validators and burn-dominated emission are all visible in the metagraph, but nobody runs those checks
continuously, and nobody can unit-test an incentive mechanism without spending testnet TAO. subnetlint gives subnet teams:

* **`scan`**: 24 documented rules over a live subnet or a recorded snapshot, with severity, evidence (uids), why it
  matters and how to fix it. Terminal, JSON and a self-contained HTML report.
* **`--previous`**: two-snapshot analysis that catches *lagged* weight copying (validator B's new weights equal
  validator A's old weights).
* **`sim`** and the **pytest plugin**: a synthetic-subnet generator and an offline Yuma-style consensus model, so you
  can test scoring code and incentive design in plain pytest with no chain at all.
* **CI**: a GitHub Action and workflow example that fail a job when a subnet turns unhealthy.
* **`archive`**: store snapshots permanently on Arweave with a manifest, so anyone can re-check a finding later, when
  ordinary nodes have already discarded that state. 570 snapshots from December 2026 are published this way.

## Install

```bash
git clone https://gitlab.com/lnvresearch/subnetlint.git && cd subnetlint
python -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"        # only dependency: numpy. Python >= 3.9
subnetlint --version
```

## Quick start

```bash
subnetlint list                                  # subnet ids on finney (default network)
subnetlint scan --netuid 64                      # terminal report
subnetlint scan --netuid 64 --format html -o report.html     # shareable single-file report
subnetlint scan --netuid 64 --format json                    # machine readable
subnetlint scan --netuid 64 --fail-on high       # exit status 2 in CI if a high finding exists
subnetlint scan --netuid 64 --network test       # testnet;  --network lite|archive|https://your-node
subnetlint snapshot --netuid 64 -o sn64-a.json.gz            # record
# ... later ...
subnetlint snapshot --netuid 64 -o sn64-b.json.gz
subnetlint scan --snapshot sn64-b.json.gz --previous sn64-a.json.gz   # lagged copy detection
subnetlint survey --netuids 1,3,8,64 --save-dir snaps/       # one line per subnet
subnetlint explain SL302                         # rule description; `explain list` for all
```

Offline (no network at all):

```bash
subnetlint sim --scenario copier --scenario whale            # synthetic broken subnet, linted
subnetlint sim --scenario clones --format html -o sim.html
subnetlint replay tests/fixtures/sn1.json.gz                 # how close is the offline model to the chain?
```

Exit codes: `0` ok, `2` finding at/above `--fail-on`, `3` network/RPC error.

## Archive snapshots permanently (Arweave)

```bash
subnetlint archive build snaps/ -o out/                      # lint + manifest.json (deterministic)
subnetlint archive push out/ --key arweave-key.json          # free tier only; needs: pip install "subnetlint[arweave]"
subnetlint archive verify <manifest-tx-id> --check-chain     # anyone can run this, no key
```

Anyone can later download the same bytes, re-run the linter and compare. This proves the data is unchanged since upload,
not that it was read honestly from the chain. See [docs/ARCHIVE.md](docs/ARCHIVE.md).

## What it checks

| Code | Finding | Code | Finding |
|---|---|---|---|
| SL101 | Validator stake concentration | SL404 | Shared miner endpoints |
| SL102 | Miner incentive concentration | SL405 | Earning miners without endpoint |
| SL103 | Dividend concentration | SL501 | Commit-reveal disabled |
| SL104 | Incentive routed to validator neurons | SL502-505 | Hyperparameter sanity (activity cutoff, rate limit, immunity, min weights) |
| SL201-203 | Stale / slow / weightless validators | SL601 | Validator earning far below stake share |
| SL204-205 | Low validator trust, weak agreement | SL701 | Unusable subnet data |
| SL206 | Degenerate (uniform / single-target) weights | SL301 | Near-identical validator weights |
| SL401-403 | Dead miners, churn, inactive earners | SL302 | Lagged weight copying |

Every rule, threshold and remedy is documented in [docs/METRICS.md](docs/METRICS.md); thresholds are overridable
through `subnetlint.Config`.

## What it found on the live network

Surveying all 139 subnets on the main network (2026-12-16, read-only), see [docs/FINDINGS.md](docs/FINDINGS.md):

* a single validator holds more than half of effective consensus stake on **107** subnets;
* **75** subnets contain clusters of validators publishing (near-)identical weights, **61** of them with a match of
  0.999 or higher and at least a third of stake;
* commit-reveal is switched off on **39** subnets (0.1.0 wrongly said 96, see [CHANGELOG.md](CHANGELOG.md));
* on **59** subnets at least 90% of incentive sits on a validator neuron rather than on miners;
* on subnets **37** and **57** every validator with stake had stopped setting weights;
* on subnet **32**, seven IP addresses serve 250 miner slots that hold 64% of incentive;
* the offline simulator reproduces the chain's incentive (correlation above 0.99) on **125** subnets.

## Use it in tests (pytest plugin)

Installing the package registers a pytest plugin with fixtures `make_subnet`, `make_subnet_series`, `lint_subnet`,
`run_yuma` and `chain_snapshot`:

```python
from subnetlint.testing import assert_healthy

def test_cheater_is_clipped(make_subnet, run_yuma):
    m = make_subnet(n=48, validators=6, seed=7)
    cheater = m.validators()[-1]
    m.weights[cheater] = 0
    m.weights[cheater, m.miners()[-1]] = 1.0            # puts everything on a friend
    res = run_yuma(m.weights, m.stake, m.validator_permit)
    assert res.incentive[m.miners()[-1]] < 0.2          # consensus clips the outlier
    assert res.validator_trust[cheater] < 0.2

def test_my_live_subnet(chain_snapshot, lint_subnet):   # pytest --subnetlint-snapshot=snap.json.gz
    assert_healthy(lint_subnet(chain_snapshot), "high")
```

A complete sample is in [examples/test_my_incentive_mechanism.py](examples/test_my_incentive_mechanism.py).

## Use it in CI

[examples/github-workflow.yml](examples/github-workflow.yml) scans your subnet every six hours and uploads the HTML
report; the repository root also contains a composite `action.yml`:

```yaml
- uses: lnvresearch/subnetlint@main     # GitHub mirror of https://gitlab.com/lnvresearch/subnetlint
  with: {netuid: "64", fail-on: "high"}
```

## Python API

```python
import subnetlint as sl
from subnetlint.chain import fetch_metagraph

m = fetch_metagraph(64)                      # or sl.load_snapshot("snap.json.gz")
report = sl.lint(m)
print(report.score, [f.code for f in report.findings])
open("r.html", "w").write(__import__("subnetlint.report", fromlist=["x"]).render_html(report))
```

## How the offline simulator relates to the chain

`subnetlint.sim.yuma` is a compact re-implementation of stake-weighted-median clipping plus bonds, intended for fast,
deterministic tests. `subnetlint replay` quantifies its fidelity on a real subnet by feeding the chain's own weights and
stake through it; see the results table below. It is an approximation, not a replacement for the runtime.

## Limitations (honest list)

* **Stake** is modelled as the hotkey's subnet alpha plus the root-network TAO weight (`alpha + tao_weight x root TAO`).
  Delegation details, liquid-alpha settings and per-subnet runtime options are not modelled, so absolute shares can differ
  slightly from what the runtime computes.
* **Identical weights are evidence, not proof.** Several validators running the same deterministic scorer, or one
  entity running several hotkeys, produce the same pattern as weight copying. SL301 says so in its message; use
  `--previous` (SL302) for directional evidence.
* **Emission fields are what the chain reports at the finalized block**, which may be up to one tempo old.
* Multiple mechanisms per subnet (mechanism ids above 0) are not read yet; mechanism 0 is analysed.
* Reads rely on a public node; public endpoints rate-limit (the client backs off automatically; use `--network` for your own).

## Documentation

* [docs/METRICS.md](docs/METRICS.md): every rule, trigger and remedy
* [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): data flow, chain storage used, simulator model, extension points
* [docs/ARCHIVE.md](docs/ARCHIVE.md): permanent snapshot archive on Arweave
* [docs/PITCH.md](docs/PITCH.md): summary and go-to-market
* [docs/FINDINGS.md](docs/FINDINGS.md): results from running subnetlint on live subnets

## Development

```bash
pip install -e ".[test]"
pytest -q                  # unit + recorded-subnet regression tests, no network needed
pytest -q examples         # the sample plugin tests
```

## License

MIT
