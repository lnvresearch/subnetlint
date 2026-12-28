# dry-run on the validator code of real subnets

Does `subnetlint dry-run` run code that other people wrote, unchanged? Their repositories are fetched at a fixed commit and run on GitHub's machines only
([workflow](../../.github/workflows/real-subnets.yml), [starter](../../tools/real_subnets/start.py)). None of their code is copied here, and none of these teams has endorsed or been asked about this.

## The rule, written down before the first run (28 December 2026)
1. Only a repository that the subnet names on chain, at its commit of 28 December 2026, with an open-source licence file, whose SDK version `dry-run` supports.
2. First 44, 80 and 114 if they meet rule 1. Then upwards by netuid until 8 subnets have been tried.
3. Their own function or program that sets weights is started, unchanged. Where the whole validator needs a database, a GPU, or a paid or private service, a small starter of
   ours calls their weight-setting code with made-up scores, and the result says so.
4. A subnet is skipped only if one of these conditions fails, or no code that sets weights through the SDK is found.
5. Every subnet tried is listed, whether it works or fails. A failure is not replaced by another subnet.

**Picked:** 80, 1, 4, 5, 6, 8, 10, 11. **Skipped:** 44, 7 and 9 have no licence file; the validator of 114 names SDK 9; 2 and 3 name no SDK 10 or 11.

## Results
On all 8, their code ran unchanged until it set weights, the weights `dry-run` read were the ones asked for (3, 2 and 1 parts to three miners), and no request to
submit left the machine. [Run of 28 December 2026](https://github.com/lnvresearch/subnetlint/actions/runs/52262994439).

| Subnet | Repository and commit | SDK | What was started | Result |
|---|---|---|---|---|
| 80 | [openroboto-ai/openroboto-subnet](https://github.com/openroboto-ai/openroboto-subnet/tree/822e3b668c05ff5cfa2328ed2ff6b4a6cd5dfc70) | 10.5.0 | their function, by our starter | passed |
| 1 | [macrocosm-os/apex](https://github.com/macrocosm-os/apex/tree/1ca51f65e3de62c060d47185c465f3e76d9503c6) | 10.4.0 | their function, by our starter | passed |
| 4 | [manifold-inc/targon](https://github.com/manifold-inc/targon/tree/ea2ec08acb48208d908635318148c5c724a9294a) | 10.5.0 | their program that sets weights, whole | passed |
| 5 | [hone-subnet-org/hone-subnet](https://github.com/hone-subnet-org/hone-subnet/tree/5cb091f0acd94ffc1655ad7a7b4eebc4894c69b7) | 10.5.0 | their function, by our starter | passed |
| 6 | [numinouslabs/numinous](https://github.com/numinouslabs/numinous/tree/0ddaba5006e01a62eaa42f2684a052e8de770b6a) | 11.0.2 | their function, by our starter | passed |
| 8 | [taoshidev/vanta-network](https://github.com/taoshidev/vanta-network/tree/afe9855430a86f01e4eebd644aa5e943bba1e67a) | 10.3.0 | their function, by our starter | passed |
| 10 | [Pareton-ai/pareton](https://github.com/Pareton-ai/pareton/tree/9745a76037b843707fb561ca94e753b86ece2a08) | 11.0.2 | their function, by our starter | passed |
| 11 | [trajectoryRL/trajectoryRL](https://github.com/trajectoryRL/trajectoryRL/tree/ce7313ce9e95e88f05ef05787517a41658212c3e) | 10.3.2 | their function, by our starter | passed |

**What this does not show.** On seven of the eight only the part that sets weights ran, with scores we made up, not the scoring before it. It says nothing about the other subnets.

**The runs before.** The [first](https://github.com/lnvresearch/subnetlint/actions/runs/52256961796) passed on 80, 8 and 11, the [second](https://github.com/lnvresearch/subnetlint/actions/runs/52261266364) on
80, 8, 10 and 11. One failure was a fault of `dry-run`: on subnet 1 it took Python's question about its own program for the start of another one. That is corrected. The others
were faults of our runner and starter: a wrong path, an SDK not installed, names the SDK 11 has removed, and a start before the node was up. No subnet's code was changed or replaced.
