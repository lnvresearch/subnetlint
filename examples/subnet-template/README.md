# subnetlint inside the official subnet template

[test_subnetlint.py](test_subnetlint.py) tests the scoring function that ships with
[opentensor/bittensor-subnet-template](https://github.com/opentensor/bittensor-subnet-template). Repeat it (needs git and
Python 3.9 or newer; no chain, no wallet, no Bittensor SDK):

```bash
git clone https://github.com/lnvresearch/subnetlint
git clone https://github.com/opentensor/bittensor-subnet-template
git -C bittensor-subnet-template checkout 539b77c30d60dea236ab1c48a3bde7f495caf516
python3 -m venv venv
venv/bin/pip install ./subnetlint pytest
cp subnetlint/examples/subnet-template/test_subnetlint.py bittensor-subnet-template/tests/
cd bittensor-subnet-template
../venv/bin/python -m pytest tests/test_subnetlint.py -rP
```

Result with that commit (10 July 2026):

```
plugins: subnetlint-0.4.0
collected 2 items

tests/test_subnetlint.py ..                                              [100%]
...
SL301 [high] 6 validators publish practically identical weights (min pairwise cosine 1.0000), together 100.0% of validator stake; consistent with weight copying, one entity running several hotkeys, a shared scoring service, or scoring that gives every validator the same result.
dividends per stake, copier / honest: 1.0000
============================== 2 passed in 0.03s ===============================
```

## What it shows

* Miners that answer wrongly get nothing, and validators that ask different questions still agree.
* The default score is 1 for a right answer and 0 for any other. So all validators end up with the same weights, and one that asks
  no miner and repeats an old vote earns as much per stake as the others. `SL301` reports it. With the graded, noisy scores of the
  synthetic subnet the same rule stays silent.

The scoring is a placeholder that the template tells you to replace, so this is not a defect of the template. It is what to check
after you replace it: once each validator gives graded scores from its own measurements, the second test fails, and you can turn it
around into `assert "SL301" not in found`.

## What it does not show

* It runs the template's `get_rewards` and nothing else of the template: not its neurons, its moving average of scores or its
  choice of miners. Every validator asks all 42 miners once, and the same miners fail in both epochs.
* `bittensor` is replaced by a stand-in while the scoring file loads. The file uses it only to log.
* The subnet around the scoring function is synthetic.
