# What subnetlint finds on live subnets

All numbers below come from running `subnetlint survey` against every subnet on the main network (139 subnets, root
excluded) on 2026-12-16, read-only, through public endpoints. Each subnet is read at its own finalized block (the whole
survey spans under an hour). Snapshots of eight of them are committed under `tests/fixtures/` and drive the offline
regression tests. These are statements about on-chain patterns at one moment, not accusations: every finding lists the
benign explanations in [METRICS.md](METRICS.md).

> **Correction, 2026-12-22.** The first version of this page said commit-reveal was off on 96 subnets. It was off on
> **39**. The other 57 had never changed the setting, and the runtime default is on; subnetlint 0.1.0 read the missing
> value as off. The numbers below use the corrected values. All snapshots are archived on Arweave and can be checked with
> one command, see [ARCHIVE.md](ARCHIVE.md).

Reproduce: `subnetlint survey --save-dir snaps/` then `subnetlint scan --snapshot snaps/sn1.json.gz`.

## How common is each finding?

| Rule | Subnets | Share | Worst severity seen | Meaning |
|---|---:|---:|---|---|
| SL101 | 139 | 100% | high (107) | a validator holds a large share of consensus stake |
| SL401 | 122 | 88% | medium | most mature miners earn zero |
| SL201 | 101 | 73% | high (37) | validators with stake have not set weights within the activity cutoff |
| SL104 | 95 | 68% | medium (82) | 10% or more of incentive lands on validator neurons |
| SL403 | 90 | 65% | low | inactive neurons still earn incentive |
| SL301 | 75 | 54% | high (61) | clusters of validators publishing identical weights |
| SL102 | 54 | 39% | high (44) | miner incentive concentrated in a few miners |
| SL206 | 48 | 35% | medium | degenerate (uniform or single-target) weights |
| SL103 | 43 | 31% | medium | one validator receives most dividends |
| SL501 | 39 | 28% | medium (20) | commit-reveal is off |
| SL404 | 34 | 24% | medium (7) | many miner slots behind one IP address |
| SL601 | 34 | 24% | low | validator earns far below its stake share |

Health scores (100 minus 12 per high, 5 per medium, 2 per low finding) range from 30 to 81, median 61: no subnet scored
above 81, which says more about the current network than about the tool.

## Highlights

* **Stake concentration is nearly universal.** On 107 of 139 subnets a single validator hotkey holds more than half of
  effective consensus stake (alpha plus root TAO weight). Because that validator alone sets the stake-weighted median
  that clips everyone else, the subnet's consensus is effectively one opinion.
* **Many subnets pay validators instead of miners.** On 59 subnets 90% or more of the incentive sits on a
  validator-permit neuron at the snapshot block (typically the owner neuron receiving burned incentive); 97 subnets have
  90% or more of their mature miners at exactly zero incentive. SL104 and SL401 make that visible in one line.
* **Identical validator weights are common.** 75 subnets contain a cluster of validators with pairwise cosine similarity
  of at least 0.98, and on 61 of them the cluster is identical or nearly so (cosine 0.999 or higher) and holds at least a third of stake. On subnets
  54, 56, 66, 67, 75, 82, 96 and 97 the cluster holds essentially all validator stake: either one scoring pipeline feeds
  many hotkeys, or validators follow each other. Distinguishing the two needs two snapshots (below).
* **Whole validator sets gone stale.** On subnets 37 and 57 every permitted validator with stake had stopped setting
  weights for more than the activity cutoff; on another six subnets stale validators held more than 60% of stake
  (subnets 12, 44, 52, 60, 87, 100).
* **Miner slots behind a handful of addresses.** On subnet 32, seven IP addresses serve 250 miner slots that hold 64% of
  incentive (107 slots behind one address); on subnet 83, seven addresses serve 245 slots holding 99.8% of incentive; on
  subnet 5, nine addresses serve 221 slots with 94% of incentive. Multi-slot hosting can be legitimate (hosted inference
  behind a proxy) but it undermines any assumption of independent miners.
* **Commit-reveal is off on 39 subnets**, which makes weights public the moment they are set; on subnets where SL301 also
  fires, SL501 is raised to medium. Most subnets keep the default, which is on.

## Lagged weight copying (two snapshots)

We re-scanned all 139 subnets about 35 minutes after the first pass (median gap 176 blocks, shorter than most tempos, so
many validators had not updated yet) and ran `subnetlint scan --snapshot NEW --previous OLD`. SL302 fired on two subnets
and stayed quiet on the other 137:

* **Subnet 107:** one validator (32% of stake) now publishes exactly the weights another validator published in the first
  snapshot (cosine 1.00, against 0.03 to its own previous weights).
* **Subnet 117:** four validators, including those with 64% and 29% of stake, moved onto the previous weight vector of one
  other validator (cosine 0.99, against about 0.00 to their own previous weights) while that validator moved on.

**Update, 2026-12-22:** the subnet 117 flag most likely named the wrong validators, see the next section. Because the gap was shorter than a tempo these are candidates, not conclusions: validators on a staggered schedule that read
one shared score source would look the same. A confirmation needs snapshots several tempos apart, which is what a cron job
running `subnetlint snapshot` gives you.

## Six days later: three more surveys

On 2026-12-22 we surveyed every subnet three more times, about three and a half hours apart (142 subnets, root excluded).
139 subnets appear in all four surveys. Number of those 139 where each rule fired:

| Rule | 12-16 | 12-22 a | 12-22 b | 12-22 c | in all four | in at least one |
|---|---:|---:|---:|---:|---:|---:|
| SL101 | 139 | 139 | 139 | 139 | 139 | 139 |
| SL401 | 122 | 123 | 122 | 122 | 121 | 123 |
| SL201 | 101 | 101 | 102 | 101 | 91 | 112 |
| SL104 | 95 | 100 | 102 | 100 | 89 | 106 |
| SL403 | 90 | 87 | 86 | 86 | 83 | 94 |
| SL301 | 75 | 74 | 73 | 75 | 70 | 79 |
| SL102 | 54 | 51 | 49 | 48 | 43 | 60 |
| SL206 | 48 | 54 | 52 | 53 | 46 | 55 |
| SL103 | 43 | 45 | 43 | 43 | 41 | 46 |
| SL501 | 39 | 41 | 41 | 41 | 39 | 41 |
| SL601 | 34 | 35 | 34 | 34 | 27 | 42 |
| SL404 | 34 | 33 | 33 | 34 | 33 | 35 |

Findings are stable, but the severity grade is less so: SL301 was high on 61, 61, 58 and 56 subnets, with only 45 high in
all four surveys and 72 high at least once.

**Subnet 117 again.** SL302 first said uids 0, 7, 10 and 11 (93% of stake) followed uid 3 (under 1%). In the later surveys
uid 3 twice showed exactly what that group had shown one survey earlier (no weight differs by more than 0.0001), so uid 3
is the one lagging. The first flag rested on a resemblance (cosine 0.991), not an exact match. **Subnet 48** shows the same
one-step lag between uids 17, 57, 115, 129, 136 and 205 (15% of stake) and uids 111, 133, 141 and 216 (65%). **Subnet 107**
did not repeat. In all three cases commit-reveal is on and a slower reader of one shared scoring source would look the same,
so none of this shows that anyone copied.

## How faithful is the offline simulator?

`subnetlint replay` pushes a subnet's real weights and stake through `subnetlint.sim.yuma` and compares the result with the
chain's own incentive vector. Across the 139 subnets:

| Result | Subnets |
|---|---:|
| Pearson correlation of incentive above 0.99 | 125 |
| Correlation undefined (constant incentive vector) | 3 |
| Correlation below 0.9 | 6 (subnets 12, 28, 43, 63, 73, 117) |

Mean overlap of the top five miners between simulator and chain is 0.95. Early in development the replay disagreed on
subnet 5 (correlation -0.15) until root-network stake was added to the validator stake model: the check caught a real
modelling gap, which is what it is for. The remaining disagreements are cases where the runtime applies behaviour that the
compact model leaves out (possibly subnet-specific consensus parameters; we have not isolated the cause); they are marked in
`tests/test_real_snapshots.py` as known divergences so a regression elsewhere still shows up.
