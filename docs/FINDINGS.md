# What subnetlint finds on live subnets

Every subnet on the main network (142, root excluded) was read at one block, 9785384 (2026-12-23), with subnetlint 0.4.0.
Read-only, through public endpoints. [The whole result is one page](https://lnvresearch.github.io/subnetlint/); `subnetlint survey --block 9785384` repeats it.
These are statements about on-chain patterns at one moment, not accusations; [METRICS.md](METRICS.md) lists the benign
explanations for each rule.

This page replaces the numbers published with earlier versions. Many of those were wrong, see
[Corrections](#corrections-to-earlier-versions-of-this-page). For that reason the main numbers here were computed a second time
by a separate program, [tools/crosscheck.py](../tools/crosscheck.py), that uses no code of subnetlint and gets its input from the
chain's own `get_metagraph` and `get_subnet_emission_weights` runtime calls: Null consensus, the top validator's stake share,
incentive withheld from miners, the top miner's share, how many miners earn, how many mature miners earn nothing, how the
emission is split, and (on subnets with one mechanism) which have identical weights and how much validator stake has gone silent. The two agreed on all 142
subnets. To repeat that: `subnetlint survey --block 9785384 --json survey.json`, then `python tools/crosscheck.py survey.json`.

## Is the arithmetic right?

`forecast` is only useful if the epoch model computes what the chain computes. So for every subnet we took the state one
block before its latest epoch, computed that epoch, and compared the result with what the chain stored, for every uid.

| Value | Subnets compared | Uids | Largest difference on any uid |
|---|---:|---:|---:|
| Incentive | 142 of 142 | 35,332 | 1/65535 |
| Consensus | 142 of 142 | 35,332 | 1/65535 |
| Validator trust | 142 of 142 | 35,332 | 1/65535 |
| Dividends | 142 of 142 | 35,332 | 1/65535 |

1/65535 is the smallest step the chain can store. The chain uses fixed-point numbers and the model uses floats, so the last
digit can differ. The epochs lie between blocks 9780929 and 9785578. The sample covers 131 subnets on Yuma (47 of them with
Yuma3, 8 with liquid alpha), 11 on Null consensus, and the 10 subnets with several mechanisms (12, 44, 68, 70, 87, 89, 93, 104, 107,
120), where incentive is compared for each mechanism.

The table per subnet is in [data/epoch-check-2026-12-23.csv](data/epoch-check-2026-12-23.csv). To repeat the check on any
subnet's latest epoch: `subnetlint replay --netuid 1`. Seven recorded epochs (subnets 1, 2, 7, 23, 44, 70 and 107) are test
fixtures, so the test suite repeats the comparison offline.

## Do forecasts come true?

Exact arithmetic does not make a forecast right, because other validators change their weights too. So we repeated past weight
updates with only what was known before each of them, and compared the forecast with what the chain recorded afterwards.

**Which updates.** 34 epochs between 29 November and 22 December 2026 in which some validator's trust fell, found by comparing
samples 12 hours apart, and 12 epochs between 26 November and 23 December picked at random. In these epochs 274 updates on 24
subnets can be tested. Another 23 updates, five of them falls, and with them ten more epochs could not be: no other validator in
consensus had changed its weights for the same epoch, so none could stand in for the present code.

**What the forecast got.** The state from before the weights could be submitted (one epoch earlier, plus as many as
commit-reveal hides them), and the validator's new weights. `--current` needs what the validator's present code would have set
at that moment, which history does not record. Another validator's weights for the same epoch stand in for it: the one with the
least stake among those that were in consensus beforehand.

| All 274 updates | Trust within 0.05 of what happened | Falls of more than 0.2 foreseen (34) | False alarms | Dividends within 10% |
|---|---:|---:|---:|---:|
| `forecast --weights --current` | **88%** | **24** | 14 | 86% |
| `forecast --weights` alone, the only way before 0.4.0 | 43% | 10 | 101 | 55% |
| Guess: nothing changes | 81% | 0 | 0 | 77% |
| Guess: trust will be the overlap of the new weights with the stand-in's | 82% | 24 | 16 | |

**These figures need care**, because the test is easier in some places than in others:

| Part of the updates | Updates | Falls | `--current` within 0.05 | "Nothing changes" within 0.05 | Falls foreseen |
|---|---:|---:|---:|---:|---:|
| The validator's weights were its own | 132 | 29 | 80% | 65% | 24 |
| They were the same as the stand-in's (99.9% overlap or more) | 142 | 5 | 96% | 96% | 0 |
| Epochs picked at random | 67 | 2 | 96% | 96% | 0 |
| Epochs chosen because a trust fell | 207 | 32 | 86% | 77% | 24 |

* **In an ordinary epoch the forecast is no better than expecting no change.** Its use is in the other epochs: when a validator
  starts to do something the others do not.
* **Without `--current`, `forecast --weights` cries wolf.** The weights on chain are one or more epochs old. When miners' scores
  move, all validators move, and against the others' old weights a perfectly good update looks like a loss of trust. This is why
  0.4.0 has `--current`, and why the forecast says so if it is missing.
* **With it, 24 of 34 falls were foreseen**, given what another validator set for the same epoch. That is public only afterwards; in
  use, your present code plays that part. 16 of the 24 are on two subnets, 18 and 71.
* **Most falls were short.** After 28 of the 34, trust was back within 0.2 of its old value one, two, three or five epochs later. Some
  were glitches: on subnet 101 uid 60 put 90% of its weight on the owner's uid for one epoch, twice within a month.
* **One that lasted:** on subnet 91 uid 139 put all its weight on the owner's uid from block 9652336 to 9656296, while the others gave
  it half. Forecast from the state at block 9651616, with the other weights held still:

  | Epochs with the new weights | 1 | 3 | 6 | 9 | 12 |
  |---|---:|---:|---:|---:|---:|
  | Trust, forecast and chain | 0.500 | 0.500 | 0.500 | 0.500 | 0.500 |
  | Dividends, forecast | 5.84% | 5.69% | 5.52% | 5.39% | 5.30% |
  | Dividends, chain | 6.12% | 5.69% | 5.51% | 5.38% | 5.29% |

  Its last share before was 9.5%, and with its old weights it would have had 9.6%. The difference was about 70 alpha over the 14 hours, and more until its bonds had
  recovered. The files are in [examples/real-event](../examples/real-event).
* **Ten falls were missed**, and in each of them the stand-in fell as well. If your present code is itself about to leave the
  majority, comparing with it cannot show that.
* **Comparing your weights with one good validator's finds the same number of falls.** What the epoch model adds is precision
  (80% against 67% on the 132), the effect on dividends, which uids cost the trust, and settings.

Every row is in [data/backtest-2026-12-23.csv](data/backtest-2026-12-23.csv). To repeat one:
`subnetlint backtest --netuid 91 --block 9652336 --epochs 1`; to see how forecasts do on your subnet lately:
`subnetlint backtest --netuid N`. The cases of subnets 91 and 101 are also tests.

**About the test of weights:** all of these subnets have commit-reveal on (on the others, no update had a stand-in). In 16 of the 34
epochs chosen for a fall, no update in the table fell: in most of them the validator that lost trust had kept its old weights while
the others moved on.

Trust falls are not rare. Between 23 November and 22 December, sampled every 12 hours, 37 validators with at least 2% of their
subnet's dividends, on 26 subnets, fell from above 0.8 to below 0.6 between two samples, for whatever reason. Falls to exactly
zero are left out, because there the validator may simply have stopped voting. The 84 falls are listed in
[data/trust-falls-2026-12-23.csv](data/trust-falls-2026-12-23.csv).

## Do previews of a setting come true?

### Yuma3: three cases

We looked for every subnet that switched to Yuma3 between 8 July and 23 December
2026, in samples of all of today's subnets one week apart (new subnets that start with Yuma3 left out). There are three. For each we
wrote down the test first, took the state one block before the switch, and compared `forecast --set yuma3=on` with the dividends the
chain recorded later. The largest validator's share of dividends:

| Subnet, switch | Before | Payout | Forecast | Chain |
|---|---:|---:|---:|---:|
| 27, block 9540498 (19 November) | 46.67% | 1 | **78.31%** | **78.32%** |
| | | 5 | 63.58% | 63.22% |
| | | 10 | 55.43% | 55.70% |
| | | 20 | 49.47% | 49.63% |
| | | 100 | 46.78% | 44.28% |
| 15, block 8776140 (5 August) | 44.05% | 1 | **70.99%** | **70.99%** |
| | | 5 | 67.24% | 61.98% |
| | | 10 | 64.58% | 56.50% |
| | | 20 | 62.24% | 63.95% |
| | | 100 | 59.90% | 34.88% |
| 14, block 9094557 (18 September) | 69.86% | 1 | 69.87% | **86.50%** |
| | | 5 | 69.87% | 69.60% |
| | | 20 | 69.87% | 73.96% |

* **Two of three first payouts were right for every validator** with 1% of dividends or more: at most 0.01 percentage points off on subnet
  27 (nine validators) and on subnet 15 (seven). Expecting no change would have been off by 32 and 25 points.
* **One was wrong, because the votes changed.** On subnet 14 the forecast said that the switch changes nothing, and the largest validator went
  to 86.50%. In the 43 minutes between the switch and the payout, that validator's new votes became visible, for other miners than
  before. With those votes the old rules would have given it 87% too. The subnet was unsettled: the same validator had received nothing in the 11 payouts
  before the last one. The forecast could not know, and does not claim to: it holds everybody's votes still.
* **How long it stays right depends on the others.** On subnet 27 all nine validators stayed within 0.85 points of the forecast for 20
  payouts, a day. On subnet 15 the forecast was 5 points off by the fifth payout, and from the tenth on no better than expecting no change:
  validators changed their votes, and by the 20th payout liquid alpha was on as well.
* **Three other switches** in the month to 23 December (subnets 23 and 46 to Null consensus, 133 to liquid alpha) came out as forecast, but
  moved less than 1% of dividends.

Every row, for all validators, is in [data/switches-2026-12-24.csv](data/switches-2026-12-24.csv). To repeat one:
`python tools/switchtest.py read 27 9540498 yuma3=on --payouts 1,5,10,20`, or offline, the forecast alone:
`subnetlint forecast --snapshot examples/real-switch/subnet-27.json.gz --set yuma3=on --epochs 5`.

### The miners' share: 114 cases, and what the preview gets wrong

An owner can say which part of the new tokens goes to miners. We looked for every change of it from 18 June to 24 December 2026, in
samples of all subnets one week apart. The chain also keeps the block of the owner's last call, so changes that were undone within a week
are found too. The setting is young: the first call came on 19 October. There were 138 calls on 62 subnets; 114 of them changed the
miners' share, 86 by 5 points or more. The other 24 changed only other parts, or nothing.

We wrote the test down first: take the subnet one block before the call, give `forecast --set miners_share=` the new share and nothing
else, and compare with the alpha the chain paid each uid at the 1st, 2nd, 5th and 20th payout after it, until the owner changed the split
again. *Total right*: the alpha for all miners together is within 1%. *Who gets it right*: at most 5% of the pay goes elsewhere than
calculated (half the sum of all differences). Two guesses stand beside it: that nothing changes, and that every miner keeps the score of
the last payout.

| Payout | Cases | Total right | if nothing changed | Who gets it right | if nothing changed | with the last scores |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 114 | 103 | 26 | 95 | 56 | 87 |
| 2 | 108 | **99** | 17 | **79** | 27 | 77 |
| 5 | 103 | 96 | 17 | 69 | 26 | 66 |
| 20 | 94 | 87 | 14 | 49 | 17 | 47 |
| 2, 5 points or more | 82 | 75 | 7 | 58 | 8 | 56 |

The second payout is the first one that follows the new share alone.

* **The total comes true.** Of the nine misses at the second payout, seven were paid by an older rule of the chain: until block 9334380,
  on 21 October, miners got the mean of their share and the validators'. Payouts since then follow the share as set, and 98 of 100 were
  right. In the other two (subnets 134 and 136) no miner had a score one block before the call, so the preview said zero, and then votes
  came in.
* **Who gets it depends on the votes,** and knowing the last scores does nearly as well as our calculation: 77 cases against 79. The
  change moves the pot and not the scores, so this is what one should expect. Of the 29 misses at the second payout, four are only the
  older rule's total (16, 41, 47, 122). In 21 of the other 25 the votes changed after the call: with the state one block before that
  payout the same calculation gives the right list. In the last four (7, 98 and twice 116) it does not either. By the 20th payout, about a
  day, half of the cases are off. On subnets where one miner takes all (3, 43, 47, 73, 98) another winner than calculated makes the list
  entirely wrong, with the total still right.
* **Where the rest goes, the preview mostly gets wrong.** One number does not say who pays for a change. The preview assumes that what
  miners lose is burned. In 63 cuts of more than half a point the owner's own part rose in 32, the validators' in 17, and the burned part
  in 17; in 6 everything was burned. Over all 114 cases the validators' part was right within a point in 42 and the owner's in 44. So the
  line about validators' pay in a preview of the miners' share is an assumption, not a forecast. Since this test, `forecast` says so and
  takes all five parts: `--set emission_split=0,0,0.26,0.41,0.33`.
* **The first payout after a change is a mix** of both shares, by the block of the call. The four misses there that the older rule does
  not explain: in three, a part that had been buying service credits of other subnets was set to zero, and what had gathered for it since
  the last payout went to miners as well; the fourth is subnet 134.

One detail was settled after the first look at the results: amounts below the chain's smallest unit count as zero. Three owners set a
share of 2^-64, and the preview's 0.0000000000000004 alpha a day against the chain's 0 had counted as a miss.

All 114 cases with every payout, the reason where one could not be compared, and the second calculation for the 29 misses are in
[data/miners-share-2026-12-24.csv](data/miners-share-2026-12-24.csv). To repeat one: `python tools/switchtest.py split 91 9568784
--payouts 1,2,5,20`, or offline, the forecast alone: `subnetlint forecast --snapshot examples/real-switch/subnet-91.json.gz --set
miners_share=0.4`.

### Kappa: no case

No subnet changed kappa in that half year: in 28 weekly samples all of them have the default, 0.5. So the preview of kappa is **not tested on a real
change**. What is tested is the calculation, at the kappa in force.

### Why Yuma3 moves the pay

**Why the largest validator gains, and why it passes.** Yuma stores bonds that already contain each validator's stake. Yuma3 keeps
bonds without stake and multiplies by stake when it pays. A switch does not reset the bonds, so for a while stake counts twice. The old bonds
fade with every payout, and how fast that shows depends on the subnet: a day on subnet 27, about four on subnet 5. Previewed
on the 84 Yuma subnets of the survey, the switch would move more than 10% of dividends at the first payout on 64 of them, on 7
after 50 payouts and on none after 100 ([data/yuma3-preview-2026-12-23.csv](data/yuma3-preview-2026-12-23.csv)). So look at more than one moment: an
earlier version of our README said that Yuma3 takes subnet 5's largest validator from 75% to 86% of dividends. That is the 50th payout. It is
97% at the first and 75% again after 120.

## Changes that nobody made, against the chain's own code

A real change of a setting is rare, so most of what `forecast --set` can do has no real case to test it on. There is another way to test the arithmetic. [Dryfork](https://github.com/edycutjong/dryfork),
another entry of this hackathon, runs the chain's released runtime on a copy of a subnet, in an epoch that has already happened, with one thing changed. Its
repository has the results, uid by uid. We took every case in its files `evidence/what-if-*.json` and `evidence/yuma3-114.json` that changes the calculation of the epoch, and
calculated it with our model from the state one block earlier:

| Subnet, epoch | Change | Uids whose pay moves | Largest difference, in steps of 1/65535 | Our calculation | Dryfork's run |
|---|---|---:|---:|---:|---:|
| 13, 9785974 | activity cutoff of one epoch | 0 | 48 (0 with the opened votes) | 0.007 s | 27 s |
| 13, 9785974 | validator 89 silent | 47 | 29 (0 with the opened votes) | 0.003 s | 13 s |
| 13, 9785974 | Yuma3 on | 7 | 48 (0 with the opened votes) | 0.004 s | 14 s |
| 44, 9785943 | Null consensus | 25 | 0 | 0.010 s | 34 s |
| 44, 9785943 | activity cutoff of one epoch | 0 | 0 | 0.015 s | 14 s |
| 44, 9785943 | both mechanisms paid equally | 11 | 0 | 0.010 s | 13 s |
| 44, 9785943 | validator 156 silent | 7 | 0 | 0.006 s | 10 s |
| 44, 9785943 | Yuma3 on | 8 | 0 | 0.016 s | 14 s |
| 80, 9785907 | activity cutoff of one epoch | 3 | 0 | 0.005 s | 26 s |
| 80, 9785907 | validator 44 silent | 9 | 0 | 0.004 s | 11 s |
| 80, 9785907 | Yuma3 on | 9 | 0 | 0.005 s | 14 s |
| 114, 9785873 | Null consensus | 6 | 0 | 0.004 s | 33 s |
| 114, 9785873 | activity cutoff of one epoch | 0 | 0 | 0.005 s | 14 s |
| 114, 9785873 | validator 0 silent | 5 | 1 | 0.003 s | 12 s |
| 114, 9785873 | Yuma3 on | 5 | 0 | 0.005 s | 15 s |
| 114, 9780113 | Yuma3 on | 5 | 0 | 0.005 s | 17 s |

* **12 of the 16 cases are the same in the incentive and the dividends of every uid in the report, and one is off by a single step.**
* **The three on subnet 13 are off by up to 48 steps (0.07 percentage points),** and so is the epoch without any change. Two validators' hidden votes were opened in the block of the epoch
  itself, and the state one block earlier cannot have them. With those votes all three are the same too.
* In three of the cases the change moves nobody's pay, on the chain's code and in our model.
* **The times are not a race.** Dryfork's are from its reports, on its author's computer, and include reading the state from the chain and running the real code, which a model cannot replace. Ours are the calculation
  alone; reading a subnet takes us some seconds as well. What a fast model adds is looking ahead: 150 payouts instead of one, or every subnet every day.
* Its four cases that only divide the pay in another way (`--split`) are not compared here, because they do not change the calculation of the epoch.

All columns: [data/dryfork-2026-12-26.csv](data/dryfork-2026-12-26.csv). To repeat it: `tools/dryforktest.py`, which reads those files and runs none of Dryfork's code.

## How common is each finding?

| Rule | Subnets | Worst severity | Meaning |
|---|---:|---|---|
| SL101 | 131 | high (91) | one to three validators hold more than half of validator stake |
| SL401 | 125 | medium (122) | a quarter or more of the mature miners earn nothing |
| SL102 | 83 | high (62) | incentive is concentrated in a few miners |
| SL301 | 75 | high (70) | several validators publish near-identical weights |
| SL104 | 55 | high (35) | 10% or more of incentive is withheld from miners |
| SL203 | 49 | medium (2) | a validator permit, stake, and no vote |
| SL501 | 41 | medium (20) | commit-reveal is off |
| SL103 | 40 | medium | one validator receives most dividends |
| SL201 | 37 | high (4) | validators with stake are past the activity cutoff |
| SL404 | 33 | medium (8) | many miner slots behind one address |
| SL206 | 23 | medium (21) | uniform or single-target weights |
| SL106 | 12 | high (5) | the owner set aside little of the emission for miners, or burns part of it first |
| SL105 | 11 | medium | Null consensus, one validator decides |

In brackets: subnets at that severity. Health scores range from 32 to 93, median 64. 136 subnets have at least one high
finding, which is why CI needs [a baseline](../README.md#in-ci).

## Highlights

* **On three subnets miners held incentive that pays nothing.** The owner of a subnet decides how its new alpha is split between
  miners, validators, the owner, burning and recycling (`SubnetEmissionWeights`). The usual split gives miners 41%. On subnets 22, 60
  and 66 the miners' part is zero, while 238, 2 and 3 miners held incentive at block 9785384; 94%, 76% and 94% of the emission is
  burned before anybody is paid. All three went there from the usual split in one step, by a call that carries the owner's key: at
  blocks 9777646 (22 December), 9751681 (18 December) and 9730591 (15 December). On subnet 22 that was a day before this survey, and
  one epoch after it only 5 miners were left with incentive.
  We checked the money, not only the setting: at the last epoch before the survey the chain's own payout event
  (`IncentiveAlphaEmittedToMiners`) adds up to 0 alpha on all three, against 147.6 on subnet 4 and 57.6 on subnet 44, and no miner's
  stake grew. The part is also zero on subnets 33 and 69, where no miner has incentive. An owner may have good reasons, mean it for a
  few days, or pay miners in another way; a miner should ask.
* **Taking both together, no alpha reaches a miner on 29 subnets**, and on 39 miners get less than a tenth of the usual 41%. The
  median is 33%. Ten subnets spend 1% to 10% on service credits of other subnets (gamma). Nine burn or recycle 17% or more first (3,
  22, 44, 60, 66, 69, 76, 118 and 120).
* **One validator holds more than half of the validator stake on 91 of the 131 Yuma subnets.** With the default kappa of
  0.5 that validator, when active, alone sets the median that clips everyone else.
* **On 11 subnets one validator decides by design.** Subnets 3, 23, 24, 37, 42, 46, 57, 58, 116, 120 and 135 run Null
  consensus: the highest-stake validator's weights are used as they are. On subnet 57 those weights were 148,307 blocks old
  (more than 20 days) and still decided what miners earn.
* **On 35 subnets the owner's hotkeys receive 90% or more of the incentive**, which the chain then burns or recycles. On 26
  subnets no miner earns anything. On 76 subnets the owner receives none.
* **Few miners earn.** On 100 subnets at least 90% of the miners past immunity have zero incentive, and on 62 a single miner takes
  more than half of what miners get.
* **Many top miners look like validators.** The chain gives validator permits to the uids with the most stake. 209 of the 1,328
  permits, on 68 subnets, belong to uids that earn incentive and have never set weights. On 52 subnets the top miner is one of them.
  Tools that take the permit for a role misread these subnets, as ours did.
* **Identical validator weights are common.** On 70 subnets a group of validators with a third or more of the stake
  publishes practically the same weights (every pair with a cosine of 0.999 or higher).
* **Many slots, few addresses.** On subnet 83, seven addresses serve 244 miner slots with 99.8% of the incentive; on subnet 5,
  eight addresses serve 222 slots with 94%; on subnet 32, eight serve 252 slots with 64%. Hosting many slots behind a proxy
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

**Published on 24 December, before the test of the miners' share.** This page and the browser page said that owners rarely change the miners'
share. They had done so 114 times in nine weeks.

**Published with 0.4.0.** The README's example of Yuma3 on subnet 5 gave the 50th payout as if it were the effect, see
[above](#do-previews-of-a-setting-come-true).

**Published with 0.3.0.** To separate errors from the passing of time, the 0.3.0 rules were run on the same data as this page.

| 0.3.0 said | What is right | Why it was wrong |
|---|---|---|
| Incentive is withheld from miners on 105 subnets (110 on today's data) | 55 | Miners who hold enough stake get a validator permit. Their pay was counted as kept by validators |
| Stale validators on 103 subnets, 18 of them high (105 and 17) | 37 and 4 | Same reason: those miners never vote. Validators that never voted at all are now SL203. And *high* began at 10% of the stake, not at the documented 25% |
| Miner incentive is concentrated on 52 subnets (49) | 83 | Same reason: the top earners were left out |
| Subnet 44: 13 of 15 validators stale, all incentive burned, no miner earns | All false. 8 validators vote and 3 miners share the incentive | Only mechanism 0 was read, and subnet 44 pays through mechanism 1. Subnets 12, 68, 70, 87, 89, 93, 104, 107 and 120 also have several |
| On 67 subnets validators with a third of the stake publish the same weights | 75 on that day | One loosely similar validator hid an identical group |
| On 82 subnets the owner receives no incentive | 75 on that day | Shares below 0.1% were counted as none |
| `forecast --weights` shows what happens to your trust | Only right on 43% of past updates | See [above](#do-forecasts-come-true): it needs `--current` |
| Forecasts on subnet 28 | Were nonsense: "nobody votes" | The activity cutoff there is one epoch, and validators were not expected to vote again |

**Published with 0.1.0 and 0.2.x.**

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

The error in any validator's stake share, measured against the share the chain itself stores, was at most 0.03 percentage points
when we checked all subnets on 2026-12-22 ([data/epoch-check-2026-12-22.csv](data/epoch-check-2026-12-22.csv)).

The four surveys archived on Arweave (see [ARCHIVE.md](ARCHIVE.md)) contain correct raw data as far as it goes, but not the
child-key relations. `archive verify` therefore reproduces the findings as published, including these mistakes.
