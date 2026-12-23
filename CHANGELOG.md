# Changelog

## 0.3.0 (2026-12-22)

**Wrong in earlier versions, now fixed**

* **Validator stake shares ignored child-key delegation.** A hotkey can delegate its stake to child keys, and the chain
  counts it there. 0.1.0 and 0.2.x counted it at the parent. On 114 of 142 subnets some validator's share was off by
  more than 10 percentage points; subnet 1's top validator holds 76%, not 56%. Shares now match the ones the chain stores
  to 0.03 points on every subnet. Everything that builds on stake shares (SL101, SL201, SL301 and SL601 severities, the
  stake column) was affected.
* **SL403 was not a finding.** The chain's active flag says when a uid last set weights. Miners do not set weights, so
  "inactive neurons earning incentive" described normal miners. Retired.
* **The activity cutoff came from a storage item the runtime no longer reads.** It is a multiple of the tempo now. Eight
  subnets were judged with the wrong value.
* **Subnets on Null consensus were judged by Yuma rules.** There were 11 of them on 2026-12-22. They get SL105 instead.
* **SL104 could not tell burning from paying validators.** It now reads which hotkeys belong to the subnet owner, whose
  incentive the chain burns or recycles.

Snapshots recorded by older versions lack this data. `scan` and `archive verify` still judge them the old way, so the
published archives verify as before.

**New**

* `subnetlint forecast`: compute the next epoch, or several, from a subnet's current state, with your own weights or other
  settings, and compare. Also as the pytest fixture `run_forecast`.
* The epoch model covers Yuma3, liquid alpha, the bonds penalty, Null consensus, activity and registration masks, and the
  owner's self-weight. It reproduces the incentive of the latest epoch to 1/65535 on all 142 subnets, and consensus,
  trust and dividends on the 132 where they can be compared, see [docs/FINDINGS.md](docs/FINDINGS.md).
  `subnetlint replay --netuid N` repeats that check on any subnet.
* `scan --baseline`: fail only on findings that are new or worse than an accepted report. `scan --ignore`: leave rules out.
  Both are inputs of the GitHub Action.
* SL702 says when a subnet has more than one mechanism. Snapshot format version 3 adds bonds and consensus settings.

## 0.2.1 (2026-12-22)

* **Fixed: parameters a subnet never set were read as zero.** On the chain a missing storage key means the runtime
  default, not zero. 0.1.0 therefore reported commit-reveal as off on subnets that had simply never changed it (the
  default is on), and showed a weights rate limit of 0 instead of 100 and a max weight limit of 0 instead of 65535.
  On 2026-12-16 commit-reveal was off on 39 of 139 subnets, not on 96 as [docs/FINDINGS.md](docs/FINDINGS.md) said
  before. Health scores of the affected subnets rise by 2 or 5 points.
* Snapshots recorded by 0.1.0 cannot say which of the two cases applied. They now load with commit-reveal `unknown`, and
  SL501 stays silent for them. New snapshots use format version 2.
* Added `subnetlint archive` (`keygen`, `build`, `push`, `verify`): permanent, checkable snapshot archives on Arweave.
  `build --recheck-params` reads the affected parameters again from an archive node and records them in the manifest;
  a manifest that replaces an earlier one names it in `supersedes`. See [docs/ARCHIVE.md](docs/ARCHIVE.md).

0.2.0 was used only for the first upload of the December archive and was not released.

## 0.1.0 (2026-12-16)

* First release.
