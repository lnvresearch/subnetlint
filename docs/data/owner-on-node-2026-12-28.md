# Does the chain answer what `forecast btcli ...` says?

`subnetlint forecast btcli ...` says whether the chain would take an owner's change now, and if not, why and from which block on. Here the change was then really sent, to a
[local node](../../tools/owner_on_node.py) (runtime 603) with a key made for the test. For each transaction we took the block it ran in, gave our check the state one block earlier, and
compared yes or no, the reason for a no, and after a yes the value the chain stored. **All 215 answers are the same: 137 yes, 78 no**
([run of 28 December 2026](https://github.com/lnvresearch/subnetlint/actions/runs/52266894315)).

## 28 commands, run with the real btcli (SDK 11.3.18)
If btcli refused before it sent anything, the same change was sent to the chain without it.

| Case | Commands | Chain | Ours |
|---|---|---|---|
| first change, or no pause set: yuma3, liquid alpha, alpha_low, steepness, bonds_penalty, bonds_moving_avg, activity cutoff, consensus, emission `set`, `set-value`, `increase`, `decrease` | 12 | accepted | yes, and the stored values are the ones we said |
| outside pause and freeze | 1 | accepted | yes, the same |
| inside the pause: yuma3, alpha_high after alpha_low, emission | 3 | `TxRateLimitExceeded` | no, the pause |
| inside the freeze before an epoch | 1 | `AdminActionProhibitedDuringWeightsWindow` | no, the freeze |
| signed with another key than the owner's | 2 | `BadOrigin` | "The owner's key has to sign it" (we cannot see who will sign) |
| only root may set it: kappa, weights_rate_limit | 2 | `BadOrigin` | no, only root |
| alpha_low while liquid alpha is off | 1 | `LiquidAlphaDisabled` | no, liquid alpha first |
| another consensus while committed weights wait to be revealed | 1 | `InvalidValue` | no, hidden weights wait |
| value out of bounds: alpha_low above alpha_high, bonds_moving_avg 0.98, activity cutoff of half an epoch, owner 40%, validators 60% | 5 | refused, each with its own error | no |

## One change in every block

| Across | Blocks | Tried | Accepted | Same answer | Open again in block | Named beforehand |
|---|---|---:|---:|---:|---:|---:|
| an epoch and the freeze of 10 blocks before it | 436 to 551 | 116 | 107 | 116 | 522 | 522 |
| an epoch the owner asked for | 557 to 577 | 21 | 15 | 21 | 563 | 563 |
| the end of the pause of two epochs | 765 to 789 | 25 | 1 | 25 | 777 | 777 |
| the end of the emission's pause of 360 blocks | 1138 to 1162 | 25 | 1 | 25 | 1150 | 1150 |

## What was wrong before
Writing this test and running it showed three wrong answers in version 0.6.0. All three are corrected in 0.7.0; if you use 0.6.0, update.
* `alpha_low` and `alpha_high` while liquid alpha is off: we said nothing stood in the way, the chain refuses.
* `epoch_consensus` while committed weights wait to be revealed: the same.
* After an epoch the owner asked for, we could name a block up to nine too late.

The [first run](https://github.com/lnvresearch/subnetlint/actions/runs/52262994711) stopped after 4 answers through a fault of the test. In the [second](https://github.com/lnvresearch/subnetlint/actions/runs/52264753564) 188 of 190
were the same. One of the other two was the third mistake above. The other was no mistake for the main network: this node lets an owner change the emission again after 1 block,
the main network after 360. The test sets 360 since then.

## Not the same as on the main network, and not checked
* Epochs had 100 blocks here instead of 360, to save time, and for the one command inside the freeze the freeze was made 60 blocks long, because btcli needs a few seconds.
* Three rules of the chain are not part of our answer: the validators' part has to stay above root's share (the output says so), on subnets made through a lease the owner's part has a lower bound,
  and a subnet with more than 256 uids cannot go from Null back to Yuma.
