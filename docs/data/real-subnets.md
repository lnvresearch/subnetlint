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
Not run yet.
