# What subnetlint finds on live subnets

Every subnet on the main network (142, root excluded) was read once on 2026-12-22 with subnetlint 0.3.0, each at the block
of its latest epoch (blocks 9779613 to 9781572). Read-only, through public endpoints. These are statements about on-chain
patterns at one moment, not accusations; [METRICS.md](METRICS.md) lists the benign explanations for each rule.

This page replaces the numbers published with 0.1.0 and 0.2.x. Several of them were wrong, see
[Corrections](#corrections-to-earlier-versions-of-this-page).

## How close is the epoch model to the chain?

`forecast` is only useful if the epoch model computes what the chain computes. So for every subnet we took the state one
block before its latest epoch, computed that epoch, and compared the result with what the chain stored, for every uid.

| Value | Subnets compared | Largest difference on any uid |
|---|---:|---:|
| Incentive | 142 of 142 | 1/65535 |
| Consensus | 132 | 1/65535 |
| Validator trust | 132 | 1/65535 |
| Dividends | 132 | 1/65535 |

1/65535 is the smallest step the chain can store. The chain uses fixed-point numbers and the model uses floats, so the last
digit can differ. The sample covers 131 subnets on Yuma (47 of them with Yuma3, 6 of those with liquid alpha) and 11 on
Null consensus.

The other 10 subnets (12, 44, 68, 70, 87, 89, 93, 104, 107, 120) run more than one mechanism. The chain stores incentive per
mechanism, but adds the other three values up over all mechanisms, and subnetlint models only the first. There only
incentive can be compared.

The table per subnet is in [data/epoch-check-2026-12-22.csv](data/epoch-check-2026-12-22.csv). To repeat the check on any
subnet's latest epoch: `subnetlint replay --netuid 1`. Four of these epochs (subnets 1, 2, 7 and 23) are test fixtures, so the
test suite repeats the comparison offline.

### What this does not show

It shows that the arithmetic is right when the inputs are known. A forecast made earlier does not know what others will do.
We measured that on every fourth subnet (36), one epoch ahead (360 blocks on most): incentive ended up on other uids than forecast
for less than 1% of the total on 26 subnets, and for more than 10% on 6 (at worst 97%, subnet 12), because validators had set
new weights in between. Assuming that the last epoch simply repeats is equally good for incentive. So use `forecast` to compare
with and without your change, not to predict the market.

## How common is each finding?

| Rule | Subnets | Worst severity | Meaning |
|---|---:|---|---|
| SL101 | 131 | high (85) | one to three validators hold more than half of validator stake |
| SL401 | 125 | medium (123) | a quarter or more of the mature miners earn nothing |
| SL104 | 105 | medium (91) | 10% or more of incentive is withheld from miners |
| SL201 | 103 | high (18) | validators with stake are past the activity cutoff |
| SL301 | 76 | high (67) | several validators publish near-identical weights |
| SL102 | 52 | high (35) | incentive is concentrated in a few miners |
| SL103 | 45 | medium | one validator receives most dividends |
| SL501 | 41 | medium (20) | commit-reveal is off |
| SL404 | 33 | medium (7) | many miner slots behind one address |
| SL206 | 21 | medium (20) | uniform or single-target weights |
| SL105 | 11 | medium | Null consensus, one validator decides |

In brackets: subnets at that severity. Health scores range from 34 to 93, median 66. 128 subnets have at least one high
finding, which is why CI needs [a baseline](../README.md#in-ci).

## Highlights

* **One validator holds more than half of the validator stake on 85 of the 131 Yuma subnets.** With the default kappa of
  0.5 that validator, when active, alone sets the median that clips everyone else.
* **On 11 subnets one validator decides by design.** Subnets 3, 23, 24, 37, 42, 46, 57, 58, 116, 120 and 135 run Null
  consensus: the highest-stake validator's weights are used as they are. On subnet 57 those weights were 143,945 blocks old
  (about 20 days) and still decided what miners earn.
* **On 37 subnets the owner's hotkeys receive 90% or more of the incentive**, which the chain then burns or recycles. On 30
  of them it is practically all of it. On 82 subnets the owner receives none.
* **Most miner slots earn nothing.** On 104 subnets at least 90% of the miners past immunity have zero incentive.
* **Identical validator weights are common.** On 67 subnets a group of validators with a third or more of the stake
  publishes the same weights (cosine 0.999 or higher).
* **Many slots, few addresses.** On subnet 83, seven addresses serve 244 miner slots with 99.8% of the incentive; on subnet 5,
  eight addresses serve 223 slots with 95%; on subnet 32, eight serve 251 slots with 65%. Hosting many slots behind a proxy
  can be legitimate, but these are not independent miners.

## Lagged weight copying needs a series of snapshots

Between 2026-12-16 and 2026-12-22 we compared surveys taken 35 minutes to six days apart (`scan --previous`). The lesson is
about the rule more than about the subnets:

* **Subnet 117.** SL302 first said uids 0, 7, 10 and 11 followed uid 3. In later surveys uid 3 twice showed exactly what
  that group had shown one survey earlier, so uid 3 is the one lagging. The first flag rested on a resemblance (cosine
  0.991), not on an exact match.
* **Subnet 48** shows the same one-step lag between uids 17, 57, 115, 129, 136 and 205 and uids 111, 133, 141 and 216.
* **Subnet 107** was flagged once and did not repeat.

Commit-reveal is on in all three cases, and a slower reader of one shared scoring source would look the same. None of this
shows that anyone copied.

## Corrections to earlier versions of this page

| Published before | What is right | Why it was wrong |
|---|---|---|
| Stake shares of validators | Off by more than 1 percentage point for some validator on 130 of 142 subnets, by more than 10 on 114 | A hotkey can delegate its stake to child keys and the chain counts it there. We counted it at the parent |
| On subnet 1 the top validator holds 52% (video), 56% (0.2.1, same day as this survey) | 76% | same |
| 107 of 139 subnets have a validator with more than half of the stake | Read the old way 113 of 142, read the chain's way 96, or 85 without the Null subnets | same |
| SL403: "inactive neurons earn incentive" on 90 subnets | Not a finding, rule retired | The chain's active flag says when a uid last set weights. Miners do not set weights |
| Subnets 37 and 57: every validator stopped setting weights | Both run Null consensus now, where only one validator needs to | Consensus mode was not read. We did not check which mode they ran on 2026-12-16 |
| SL206 on 48 to 54 subnets | 21 | A vote for the owner's hotkey is a decision to burn, not a broken validator; Null subnets were included |
| SL601 on 34 or 35 subnets | 1 | Followed from the wrong stake shares |
| Stale validators, measured against the wrong cutoff on subnets 1, 18, 19, 38, 82, 104, 136 and 139 | The cutoff is a multiple of the tempo | We read a storage item that the runtime no longer uses |
| "The simulator's incentive correlates above 0.99 on 125 subnets" | See the first section | True, but it hid that dividends did not match, and that Yuma3, liquid alpha and Null consensus were missing |
| Commit-reveal off on 96 subnets (0.1.0) | 39 on that day | A setting never changed was read as off; corrected in 0.2.1 |

With 0.3.0 the largest error in any validator's stake share, measured against the share the chain itself stores, is 0.03
percentage points.

The four surveys archived on Arweave (see [ARCHIVE.md](ARCHIVE.md)) contain correct raw data as far as it goes, but not the
child-key relations. `archive verify` therefore reproduces the findings as published, including these mistakes.
