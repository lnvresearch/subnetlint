# Changelog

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
