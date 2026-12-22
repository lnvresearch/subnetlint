# Permanent snapshot archive (Arweave)

Public nodes discard old state, so a claim such as "at block N, validator X held 60% of stake" cannot be re-checked
later without an archive node. `subnetlint archive` stores snapshots permanently on Arweave together with a manifest,
so anyone can download the same bytes, re-run the linter and get the same findings.

## What is stored

* One Arweave data item (ANS-104) per snapshot: the exact `.json.gz` bytes, tagged `Content-Type: application/gzip`,
  `App-Name: subnetlint`, `App-Version`, `Network`, `Netuid`, `Block`. No `Content-Encoding` tag is set, so gateways
  serve the file byte for byte and the sha256 matches.
* One manifest item (`application/json`, canonical JSON: sorted keys, no spaces), uploaded last. Top level: schema
  version, tool version, network, number of subnets, block range. Per subnet: netuid, block, block hash (null if built
  `--offline`), file, size and sha256 of the `.json.gz`, score, grade, sorted list of `[code, severity]`, and the
  transaction id of the item.

## Workflow

```bash
pip install "subnetlint[arweave]"                 # only needed for keygen and push
subnetlint archive keygen arweave-key.json        # prints the address; file is mode 600, never overwritten
subnetlint archive build snaps/ -o out/           # lints, copies the snapshots, writes out/manifest.json
subnetlint archive push out/ --key arweave-key.json --dry-run
subnetlint archive push out/ --key arweave-key.json   # prints the manifest transaction id
```

`push` uses the free tier of the Turbo upload service (`https://upload.ardrive.io`). It reads the per-item limit from
`/info` (`freeUploadLimitBytes`, 107520 bytes at the time of writing; the free tier is 10 MiB lifetime per address) and
refuses to start if any item, including the manifest, is larger. Paid uploads are not implemented. Progress is saved to
`out/push-state.json` after every item, so a rerun skips what is uploaded. The final manifest is also saved as
`out/manifest.published.json`.

## Verify

```bash
subnetlint archive verify <manifest-tx-id>                 # or a local manifest file
subnetlint archive verify <manifest-tx-id> --netuid 64 --check-chain
```

No key is needed and only numpy plus the standard library. For every entry: download, compare size and sha256, load,
re-lint, compare score, grade and findings. `--check-chain` also compares the recorded block hash with a public node
(`chain_getBlockHash`; block hashes remain available on ordinary nodes). One line per subnet, a summary, and exit status
1 on any mismatch or missing item. Downloads are size-capped, decompression is capped, and the data is only parsed as
JSON (nothing is evaluated or unpickled). Use `--gateway URL` to choose another
Arweave gateway, for example `--gateway https://arweave.net`.

## Correcting a published archive

Uploaded files cannot be changed, so a correction is a new manifest over the same files:

```bash
subnetlint archive build snaps/ -o out/ --recheck-params   # reads three parameters again from an archive node
subnetlint archive push out/ --key arweave-key.json        # uploads only the new manifest
```

`--recheck-params` adds a `chain_params` object to every entry (commit-reveal, weights rate limit, max weight limit, as
they were at the recorded block), and the findings are computed with those values. The new manifest names the one it
replaces in `supersedes` and in a `Supersedes` tag; the old one stays available. `verify` applies `chain_params` before
linting, and `verify --check-params` reads them from an archive node again. That node limits heavy use, so expect a few
seconds per subnet.

## The December 2026 archive

| Survey | Snapshots | Manifest |
|---|---:|---|
| 2026-12-16 | 139 | `tN87ymcA4JeFA1vKEL6Kwq06X7wArVpg2ZhX_SSxD10` |
| 2026-12-16, second look (subnets 107 and 117) | 2 | `21DCuoHLjnh30VfN6u8bDkG09Zf8faXw-yCHRbPPNj0` |
| 2026-12-22, first | 143 | `GUZQ6IJLpuSkQtNU18zvEH4bOmesrI4qezE3Ms-5nTg` |
| 2026-12-22, second | 143 | `1Fb7iyqecd1Lrbw1_AqUYY8ztlndLHpHTw8shE5n1GQ` |
| 2026-12-22, third | 143 | `lV-rd6tfgphpVHa4mD-skZjf_2BlLZ_WzcVC9-RrT0g` |

These manifests replace earlier ones that carried the 0.1.0 commit-reveal mistake (see
[CHANGELOG.md](../CHANGELOG.md)). The 2026-12-22 surveys include the root network (netuid 0).

## What this proves, and what it does not

* It proves the bytes have not changed since upload, and that the findings follow from those bytes with this tool's
  rules (the manifest records the tool version; use that version to reproduce scores exactly).
* It does **not** prove the snapshot was read honestly from the chain. Checking that needs an archive node: compare
  the stored values with the chain state at the recorded block. `--check-chain` only confirms the block hash.
* Uploads are signed by the key that pushed them, which shows who published, not that the content is correct. `verify`
  checks the snapshots against the manifest; it does not check signatures, so the manifest itself is only as trustworthy
  as the gateway that served it. Fetch it from a second gateway with `--gateway` if that matters to you.
* Limits: at most 4096 neurons per snapshot; items must fit the free upload limit.
