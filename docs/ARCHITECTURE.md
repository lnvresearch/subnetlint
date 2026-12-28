# Architecture

```
            public node (HTTP JSON-RPC, read-only)
                         |
                  chain.py  ---- hand-built storage keys, SCALE decoders, pinned block hash
                         |
   snapshot .json(.gz) <-+-> model.Metagraph (numpy arrays + Params)  <---- sim/gen.py (synthetic subnets)
                                   |                                          |
                                   v                                          v
                  metrics/*  (concentration, validators, weight_copy, miners, params)      sim/epoch.py, forecast.py, backtest.py, btcli.py
                                   |                                          |
                                   v                                          v
                              lint.Report  <----------------------------- pytest plugin / testing.py
                          /        |         \
                   report/text  report/json  report/html (one subnet), report/overview (all of them)
                                   |
                                  cli.py  (scan, forecast, dry-run, weights, snapshot, list, survey, sim, replay, backtest, explain, archive)

 tools/crosscheck.py: imports none of the above; recomputes a survey's main figures from the runtime's own calls
 tools/webdemo.py: snapshots -> docs/try/data/, one file per subnet; docs/try/yuma.js repeats sim/epoch.py for the settings that page has
 tools/refresh.py: public node -> a copy of docs/ with new data, once a day, see "New data for the page every day"
 tools/ledger.py: the forecasts of that day, and older ones beside what the chain did, see "The forecast ledger"
```

## Design choices

**No SDK, no wallet.** Everything subnetlint needs is plain on-chain storage, so `chain.py` talks to a node with
`chain_getFinalizedHead`, `chain_getHeader`, `state_queryStorageAt`, `state_getStorage` and `state_getKeysPaged`. Storage
keys are `twox128(pallet) ++ twox128(item) ++ key`, built by hand (a pure-python XXH64 is included and verified against
the Substrate `System.Account` prefix in the tests). Values are decoded with a few SCALE helpers. The only dependency is
numpy, the package installs on a bare Python 3.9 box, and the tool can never sign or spend anything because it has no key
material and issues no extrinsics.

**The official tools stay outside.** `btcli.py` reads an owner's command line itself, so the SDK need not be installed; `tests/sdk` compares it with the SDK's
own functions, on every push and once a week. `dryrun.py` is the one part that imports the SDK, and only to hold it back: it replaces `Executor`, through which
the SDK sends everything, and refuses `author_*` requests in `RpcSession`, through which every request to a node goes. If either is not where version 11 has it, nothing is run.
The SDK 10 sends in other places, so its releases are named one by one: the functions that set weights hand them over, `sign_and_send_extrinsic` reports, `submit_extrinsic` and any
request to submit on a `websockets` connection are refused. `tools/nothing_sent.py` tries every way against a local node, in a dry run and without.

**One consistent block.** All reads for a scan are pinned to the same finalized block hash, so a metagraph is a coherent
snapshot even while the chain moves. `--block N` pins an earlier one; if the node has discarded that state, it is read from
the public archive node.

**Few round trips, and patient ones.** One connection is kept open and storage is read in batches, so most subnets take a few
seconds. A busy node (HTTP 429 or an RPC rate limit) is asked again after the time it names; a wrong address fails at once.

**Snapshots are first class.** `subnetlint snapshot` writes a compact file (about 14 KB for a typical 256-neuron subnet, more where many weights are set).
Since version 3 it also holds bonds and consensus settings, so `forecast` works offline on a snapshot. Version 4 adds the
other mechanisms of subnets that have several. Older files still load and are judged as they were then.
Snapshots make tests deterministic, let CI lint a recorded state, and enable two-snapshot analyses such as lagged weight
copying (`--previous`).

**Dense model, sparse files.** `Metagraph.weights` is an `n x n` matrix of normalised rows (zero rows for validators that
set nothing); files store only non-zero entries.

**Rules are small pure functions** `check(metagraph, config) -> (findings, metrics)`. Adding a rule means adding a
function and a `RULES` entry; `tests/test_metrics.py` fails if a rule has no entry in `docs/METRICS.md`.

## New data for the page every day

The files in `docs/try/data/` are of 23 December 2026 and stay that way. Newer ones for the published page come from
[a workflow](../.github/workflows/refresh.yml) that runs once a day and after a change to the page. The page says which day it shows:

1. `tools/refresh.py` reads every subnet at one finalized block from a public node, one request at a time with a pause after each (about
   1,100 requests), and builds a copy of `docs/` with the new data. A request is tried four times, and after 20 waits or 40 minutes in all the
   program gives up until the next day. The second node of step 3 is treated the same way.
2. It refuses to build the site if the block is not newer than the published one, or its time and the computer's clock are more than 30
   minutes apart; if the number of subnets is not the one the chain counts, or a subnet has gone that the chain still has; if values are cut
   short, or more of them are "not set" than there can be; or if subnets, uids, voting validators or bytes are too far from the published
   data. The limits (5 subnets gone, 12 new, totals between 0.6 and 1.6 times) are for a day, and grow after a standstill, so that it ends by itself.
3. A second node is asked for four to six subnets, others every day, and for each one that looks odd: a value missing that every subnet has, no
   stake, no epoch for weeks, votes or name lost since the last time. Its answer has to give exactly the same file of the page, and for the four to six
   the command line has to say what the page says. So an odd subnet does not stop the others, and a hole in the first node's answer does not get published. A
   subnet that cannot be calculated (no uids yet, or new rules) is named on the page instead; with more than three of them, or twelve odd ones, nothing is published.
   Then `tests/test_web.py` runs on that copy: the page has to calculate what the Python code calculates, on every subnet.
4. Only then a second job publishes the copy, if GitHub Pages is set to take the site from GitHub Actions. If it is set to a branch, the
   job says so and publishes nothing, and the page keeps the data of the repository. If anything fails, that job does not start, and the last site stays, with
   the date of its data on it.

The page's data are not committed: the copy is an artifact that GitHub deletes after a day. The job that reads the chain
may only read this repository, the one that publishes may only publish, and the one in between may write, but does nothing except adding to the branch `ledger`. There are no secrets, and actions and packages are fixed to a
commit or a hash.

The examples on the page, those of the README and the video show 23 December. The page takes its examples from `docs/try/fixed/`, which the
refresh copies unchanged and a test compares with what is said about them. [The overview of all subnets](https://lnvresearch.github.io/subnetlint/)
is of that day too.

What these checks cannot see: a node that gives plausible but wrong values for a subnet that is neither in that day's sample nor odd, such as
another number for a setting, or one validator's votes left out.

GitHub lets browsers keep a file for ten minutes. A page that still has the old list asks for the new one when a subnet's file is of another
block, and never shows numbers under the wrong date.

## The forecast ledger

The tests in [FINDINGS.md](FINDINGS.md#do-previews-of-a-setting-come-true) look back: the changes were known when the forecasts were calculated. The
[ledger](https://lnvresearch.github.io/subnetlint/ledger/) looks ahead. The same daily run writes one file with forecasts for every subnet,
`forecasts/BLOCK.json` on the branch [`ledger`](https://github.com/lnvresearch/subnetlint/tree/ledger), and a second job commits it through GitHub's
interface, so that GitHub sets the time. For the 1st, 2nd and 20th payout it holds each uid's part of the miners' and the validators' pay if nothing changes and if
Yuma3, liquid alpha or Null consensus is switched. Another miners' share moves the pot and not the parts, so one forecast serves for any number an owner may set.

`tools/ledger.py score` then finds what the owners did. The chain keeps the block of the last call of each kind (`LastRateLimitedBlock`), and the state before that
block has the call before it, so changes that were undone the same day are found too. Each one is compared with the newest forecast that was committed before
its block was made. The rules, fixed before the first row:

* **Miners' share** (moved by 0.05 points or more): *right* if at most 5% of the pay went to other uids than forecast, counted as in FINDINGS.md. The new share and the block of
  the change are filled in afterwards. The simple guess beside it: every miner keeps the score it had when the forecast was made.
* **Switches:** *right* if every validator with 1% or more of the validators' pay, before or after, came within 1 percentage point. The simple guess: the forecast for no change.
* A row that cannot be compared, or whose setting changes again first, stays and says why. Rows are never removed, and forecasts never edited: `tools/ledger.py check` reads that off
  the history, and the daily run stops if it fails.

Changes made by the network's root account leave no such record and are not found.

## Chain data used

| Quantity | Storage item (SubtensorModule) |
|---|---|
| neuron count, hotkeys | `SubnetworkN`, `Keys(netuid, uid)` |
| incentive, dividends, consensus, validator trust | `Incentive`, `Dividends`, `Consensus`, `ValidatorTrust` (u16, divided by 65535) |
| emission | `Emission` (alpha rao), `SubnetAlphaOutEmission` (alpha per block), `SubnetEmissionWeights` (parts for burning, recycling, owner, validators, miners; what is missing to 1 buys service credits of other subnets, gamma) |
| validator permit, activity | `ValidatorPermit`, `Active`, `LastUpdate` |
| registration block | `BlockAtRegistration(netuid, uid)` |
| stake | `TotalHotkeyAlpha(hotkey, netuid)` (alpha), `TotalHotkeyAlpha(hotkey, 0)` (root TAO, validators only), `TaoWeight`, `ParentKeys`, `ChildKeys`, `ChildkeyThresholdSuspended`, `StakeThreshold` |
| owner's hotkeys | `SubnetOwner`, `SubnetOwnerHotkey`, `OwnedHotkeys` |
| weights, bonds | `Weights(netuid, uid)` as `Vec<(u16, u16)>`, normalised; `Bonds(netuid, uid)`, raw |
| further mechanisms | the same maps and `LastUpdate`, `Incentive`, `ConsensusByMechanism` under `netuid + 4096 x mechanism`; `MechanismCountCurrent`, `MechanismEmissionSplit` |
| name | first field of `SubnetIdentitiesV3`, control characters removed |
| endpoints | `Axons(netuid, hotkey)` |
| hyperparameters | `Tempo`, `LastEpochBlock`, `PendingEpochAt`, `ImmunityPeriod`, `ActivityCutoffFactorMilli`, `MinAllowedWeights`, `MaxWeightsLimit`, `WeightsSetRateLimit`, `CommitRevealWeightsEnabled`, `MaxAllowedUids`, `Burn`, `WeightsVersionKey` |
| consensus settings | `SubnetEpochConsensus`, `Kappa`, `Yuma3On`, `BondsPenalty`, `BondsMovingAverage`, `LiquidAlphaOn`, `LiquidAlphaConsensusMode`, `AlphaValues`, `AlphaSigmoidSteepness` |

Subnet ids come from the keys of `NetworksAdded`. Weights of every permitted validator are fetched in one pass;
nothing else on a subnet is touched.

Whether the chain takes an owner's change now (`btcli.py`): `LastRateLimitedBlock` for the subnet and setting, `OwnerHyperparamRateLimit` (epochs) or
`SubnetEmissionWeightsRateLimit` (blocks), `AdminFreezeWindow`, `LastEpochBlock`, `PendingEpochAt`.

## Epoch model

`sim/epoch.py` computes one epoch the way `epoch_mechanism` in the public
[subtensor](https://github.com/RaoFoundation/subtensor) runtime does, in floating point:

1. Mask validators past the activity cutoff, without a permit, or below the stake threshold.
2. Mask self-weights (except the owner's) and weights set before the target uid registered; normalise rows.
3. Per uid, take the stake-weighted median at `kappa` and clip weights to it. Row sums are validator trust, and the
   stake-weighted column sums are incentive.
4. Update bonds, classic or Yuma3, with a fixed or liquid moving average and the bonds penalty. Dividends follow from
   bonds and incentive.
5. Under Null consensus skip all of that: incentive is the top validator's row, dividends are stake.
6. With several mechanisms, do this for each and blend the stored values by emission split, rounding down after every
   addition as the runtime does.

A forecast adds two assumptions. Validators that voted within the last epoch vote again in time; those that already skipped an
epoch keep ageing towards the activity cutoff. And the weights they vote are the ones they have now or, with `--current`, those
weights moved the way your own code's weights moved. The step is the difference between `--current` and what you have on chain.
For every other validator that voted within the last three epochs we measure how much of that step its row already shows (the
projection of its distance from your old row onto the step, between 0 and 1), because it may have voted since, and add the rest.
The row is then cut at zero and normalised. Disagreements between validators stay as they are. A validator silent for longer
keeps its weights, and the forecast names it if it is large.

Not modelled: the mask for miners that registered after a weight commit that is still hidden.

`subnetlint replay --netuid N` is the check: it reads the state one block before the subnet's last epoch, recomputes the
epoch, and compares every uid with what the chain stored. `tests/test_epoch.py` does the same offline on recorded epochs.
`forecast.py` runs the model on the current state, with and without a change. `backtest.py` checks the assumptions rather than
the arithmetic: it takes the state from before a past weight update became possible, forecasts, and compares with what followed.
`sim/yuma.py` exposes the arithmetic on plain arrays for unit tests.

`sim/gen.py` creates synthetic subnets from named scenarios (`healthy`, `whale`, `copier`, `clones`, `stale`,
`dead_miners`, `sybil`, `uniform`, `no_commit_reveal`) and multi-epoch series with drifting miner quality. Scenarios
can be combined.

## Extending

* New rule: add a `_r(...)` entry in `findings.py`, a `check` function in `metrics/`, call it from `lint.py`, document it in
  `docs/METRICS.md`, add a scenario to `sim/gen.py` and a test.
* Another chain or fork: pass `--network https://your-node` (any node that exposes the standard state RPCs); storage item
  names are the only coupling and live in `chain.py`.
* Another report: `Report.to_dict()` is the stable machine interface; renderers only read it and the metagraph.
