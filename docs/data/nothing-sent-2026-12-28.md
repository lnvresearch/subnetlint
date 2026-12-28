# Does a dry run on the Bittensor SDK 10 send nothing?

28 December 2026, [run 52252325012](https://github.com/lnvresearch/subnetlint/actions/runs/52252325012) on GitHub's runners, commit 4d9420a. A local node (`subtensor-localnet:v603`) in the job,
and a key made there that has funds and a subnet, so it could send. Repeat it with [tools/nothing_sent.py](../../tools/nothing_sent.py).

Releases tried: bittensor 10.3.0, 10.3.1, 10.3.2, 10.4.0, 10.4.1 and 10.5.0, with async-substrate-interface 2.0.2, 2.0.3, 2.0.4, 2.1.0, 2.2.0 and 2.2.1, in this order.
**All 132 tries (22 ways, 6 releases) passed**: in a dry run no request to submit reached the node and its count of the key's transactions stayed the same; the same
call without a dry run arrived once and was counted once. The numbers below were the same on all six.

| Way of sending | Dry run: requests to submit, transactions counted | How the dry run ended | Without a dry run: requests, transactions |
|---|---:|---|---:|
| set_weights | 0, 0 | weights handed over | 1, 1 |
| set_weights, async | 0, 0 | weights handed over | 1, 1 |
| set_weights_extrinsic | 0, 0 | weights handed over | 1, 1 |
| set_weights_extrinsic, async | 0, 0 | weights handed over | 1, 1 |
| transfer | 0, 0 | reported, not made | 1, 1 |
| Utility.batch by sign_and_send_extrinsic | 0, 0 | reported, not made | 1, 1 |
| submit_extrinsic | 0, 0 | refused | 1, 1 |
| submit_extrinsic and wait | 0, 0 | refused | 1, 1 |
| submit_extrinsic, async | 0, 0 | refused | 1, 1 |
| submit_extrinsic and wait, async | 0, 0 | refused | 1, 1 |
| raw author_ request | 0, 0 | refused | 1, 1 |
| raw author_ request, async | 0, 0 | refused | 1, 1 |
| batch on the SDK's async socket | 0, 0 | refused | 1, 1 |
| batch on the SDK's sync client | 0, 0 | refused | 1, 1 |
| batch on an own websocket | 0, 0 | refused | 1, 1 |
| own async websocket | 0, 0 | refused | 1, 1 |
| commit_weights | 0, 0 | weights handed over | 1, 1 |
| commit_weights, async | 0, 0 | weights handed over | 1, 1 |
| set_weights (timelocked commit) | 0, 0 | weights handed over | 1, 1 |
| set_weights (timelocked commit), async | 0, 0 | weights handed over | 1, 1 |
| commit_timelocked_weights_extrinsic | 0, 0 | weights handed over | 1, 1 |
| commit_timelocked_weights_extrinsic, async | 0, 0 | weights handed over | 1, 1 |

The first two runs of that day stopped while the subnet was being set up, before anything was tried.
A [later run](https://github.com/lnvresearch/subnetlint/actions/runs/52262994478) failed on four of the six releases, and in the half without a dry run or in the setup only: in no dry run of
it was anything sent. On this node a new subnet has epochs of 10 blocks, so settings were closed nine blocks out of ten and a hidden commit could be too late to be
revealed. The test now gives the subnet epochs of 360 blocks, as on the main network.

Not covered: a connection that uses neither the SDK nor the `websockets` library, and programs started through a shell script.
