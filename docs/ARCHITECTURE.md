# Architecture

```
            public node (HTTP JSON-RPC, read-only)
                         |
                  chain.py  ---- hand-built storage keys, SCALE decoders, pinned block hash
                         |
   snapshot .json(.gz) <-+-> model.Metagraph (numpy arrays + Params)  <---- sim/gen.py (synthetic subnets)
                                   |                                          |
                                   v                                          v
                  metrics/*  (concentration, validators, weight_copy, miners, params)      sim/yuma.py
                                   |                                          |
                                   v                                          v
                              lint.Report  <----------------------------- pytest plugin / testing.py
                          /        |         \
                   report/text  report/json  report/html
                                   |
                                  cli.py  (scan, snapshot, list, survey, sim, replay, explain)
```

## Design choices

**No SDK, no wallet.** Everything subnetlint needs is plain on-chain storage, so `chain.py` talks to a node with
`chain_getFinalizedHead`, `chain_getHeader`, `state_queryStorageAt`, `state_getStorage` and `state_getKeysPaged`. Storage
keys are `twox128(pallet) ++ twox128(item) ++ key`, built by hand (a pure-python XXH64 is included and verified against
the Substrate `System.Account` prefix in the tests). Values are decoded with a few SCALE helpers. The only dependency is
numpy, the package installs on a bare Python 3.9 box, and the tool can never sign or spend anything because it has no key
material and issues no extrinsics.

**One consistent block.** All reads for a scan are pinned to the same finalized block hash, so a metagraph is a coherent
snapshot even while the chain moves.

**Snapshots are first class.** `subnetlint snapshot` writes a compact file (about 12 KB for a 256-neuron subnet).
Snapshots make tests deterministic, let CI lint a recorded state, and enable two-snapshot analyses such as lagged weight
copying (`--previous`).

**Dense model, sparse files.** `Metagraph.weights` is an `n x n` matrix of normalised rows (zero rows for validators that
set nothing); files store only non-zero entries.

**Rules are small pure functions** `check(metagraph, config) -> (findings, metrics)`. Adding a rule means adding a
function and a `RULES` entry; `tests/test_metrics.py` fails if a rule has no entry in `docs/METRICS.md`.

## Chain data used

| Quantity | Storage item (SubtensorModule) |
|---|---|
| neuron count, hotkeys | `SubnetworkN`, `Keys(netuid, uid)` |
| incentive, dividends, consensus, validator trust | `Incentive`, `Dividends`, `Consensus`, `ValidatorTrust` (u16, divided by 65535) |
| emission | `Emission` (alpha rao) |
| validator permit, activity | `ValidatorPermit`, `Active`, `LastUpdate` |
| registration block | `BlockAtRegistration(netuid, uid)` |
| stake | `TotalHotkeyAlpha(hotkey, netuid)` (alpha), `TotalHotkeyAlpha(hotkey, 0)` (root TAO, validators only), `TaoWeight` |
| weights | `Weights(netuid, uid)` as `Vec<(u16, u16)>`, normalised |
| endpoints | `Axons(netuid, hotkey)` |
| hyperparameters | `Tempo`, `ImmunityPeriod`, `ActivityCutoff`, `MinAllowedWeights`, `MaxWeightsLimit`, `WeightsSetRateLimit`, `CommitRevealWeightsEnabled`, `MaxAllowedUids`, `Burn` |

Subnet ids come from the keys of `NetworksAdded`. Weights of every permitted validator are fetched in one pass;
nothing else on a subnet is touched.

## Offline simulator

`sim/yuma.py` is a compact consensus model: validator stake is normalised, a stake-weighted quantile (kappa, default 0.5)
per miner defines the consensus weight, validator weights are clipped to it, incentive is the stake-weighted sum of
clipped weights, bonds follow an exponential moving average, and dividends are bond-weighted incentive.
`subnetlint replay snapshot.json.gz` runs the model over a real subnet's own weights and stake and compares the result
with the chain's incentive, so you can see how far it can be trusted for that subnet.

`sim/gen.py` creates synthetic subnets from named scenarios (`healthy`, `whale`, `copier`, `clones`, `stale`,
`dead_miners`, `sybil`, `uniform`, `no_commit_reveal`) and multi-epoch series with drifting miner quality. Scenarios
can be combined.

## Extending

* New rule: add a `_r(...)` entry in `findings.py`, a `check` function in `metrics/`, call it from `lint.py`, document it in
  `docs/METRICS.md`, add a scenario to `sim/gen.py` and a test.
* Another chain or fork: pass `--network https://your-node` (any node that exposes the standard state RPCs); storage item
  names are the only coupling and live in `chain.py`.
* Another report: `Report.to_dict()` is the stable machine interface; renderers only read it and the metagraph.
