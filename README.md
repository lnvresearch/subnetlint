# The forecast ledger of subnetlint

Forecasts for every Bittensor subnet, written down once a day before anybody knows what its owner will do next, and what came of them.
**[Read it as a page](https://lnvresearch.github.io/subnetlint/ledger/)**

* `forecasts/BLOCK.json`: made from the state of the chain at that block. For each subnet, the parts of the pay at the 1st, 2nd and 20th payout, in millionths:
  as it is, and if Yuma3, liquid alpha or Null consensus were switched. Files are added and never edited.
* `rows.json`: one row for every change an owner made since, with the forecast that was committed before it and what the chain recorded. Misses included.

## The rules, written before the first row

1. A forecast counts only if its commit is older than the block of the change. The newest such one is used.
2. **Miners' share**, moved by 0.05 percentage points or more. The new share and the block of the change are filled in afterwards; nobody can know them before. *Right*: at most 5%
   of the pay went to other uids than forecast. Beside it stands a simple guess: every miner keeps the score it had when the forecast was made.
3. **Switches of Yuma3, liquid alpha and Null consensus.** *Right*: every validator with 1% or more of the validators' pay came within 1 percentage point. The simple guess: nothing changes.
4. If the setting changes again before a payout, or something cannot be compared, the row stays and says so. No row is removed.

The program is [tools/ledger.py](https://github.com/lnvresearch/subnetlint/blob/main/tools/ledger.py). To test that no forecast was edited, in a clone of the repository:

```bash
git worktree add ledger origin/ledger && PYTHONPATH=src python tools/ledger.py check ledger
```
