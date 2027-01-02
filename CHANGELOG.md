# Changelog

## 0.7.1 (2027-01-02)

* **Corrected: validators that vote every second epoch were taken for gone.** A look ahead of more than a few epochs let them fall silent at the activity cutoff. On subnet 12 on
  30 December that was every validator, and the forecast for the 20th payout was no pay for anybody; the chain paid 4,449 alpha a day. Who voted within the last three epochs is now
  expected to vote again. At three past blocks 15 validators on 9 subnets were in that position, and 14 of them voted again within 5,000 blocks.
* **Corrected: `backtest` stopped with "State already discarded"** when the public node gave one value of an old block and had dropped the rest. What it has dropped is now read from
  the archive node.
* The ledger page says "no pay for anybody was forecast" where that was the forecast. It had shown "50.0% went elsewhere", which looked better than the simple guess. Still a miss.
* The README's example of `emission_split` gave validators 52%, more than the chain and this tool allow.
* The tables in [FINDINGS.md](docs/FINDINGS.md) were made with the old voting rule and were not recomputed. Forecasts and rows already in the ledger stay as they are.

## 0.7.0 (2026-12-28)

**If you use 0.6.0, update:** `forecast btcli ...` gave three wrong answers there, the first two entries below.

* **Corrected: two changes the chain refuses, and `forecast btcli ...` said nothing stood in the way.** `alpha_low` and `alpha_high` are taken only while liquid alpha is on.
  `epoch_consensus` cannot be switched while committed weights wait to be revealed, which with commit-reveal on is nearly always. Both are said now, and with `--set` the
  btcli line for liquid alpha comes before the ones that need it.
* **Corrected: the block named after an epoch the owner asked for.** Once it has run, the count to the next one starts again, and changes are open. If the regular epoch was due
  fewer than ten blocks after it, `forecast btcli ...` named a block up to nine too late.
* **Asked of a real node:** 215 owner's changes sent to a local node, most of them one per block across the freeze and the end of both pauses. Our yes or no, the reason and the stored value were the same in
  all 215 ([table, and what was wrong before](docs/data/owner-on-node-2026-12-28.md)).
* **`dry-run` and `sent_weights` on the Bittensor SDK 10**, releases 10.3.0 to 10.5.0; any other release of it is refused before it runs. On chain, 51 subnets name a repository
  that asks for the SDK 10 and 34 one that asks for the SDK 11 (28 December 2026); that is what they name, not what was tried here. Every way of sending we know was
  [tried against a local node](docs/data/nothing-sent-2026-12-28.md) with a key that could send, and nothing arrived.
* **`dry-run` tried on code other people wrote:** the weight-setting code of 8 real subnets, picked by a rule published before the first run, ran unchanged on all 8
  ([table, and the two runs that failed before](docs/data/real-subnets.md)).
* `dry-run` names the program it does not start, and no longer stops when Python asks `file` about its own program (`platform.architecture()`).

## 0.6.0 (2026-12-28)

* **`subnetlint forecast btcli ...`: the owner's own command, previewed.** Put `subnetlint forecast` in front of a `btcli hparams set` or `btcli subnets emission`
  line. Names, units and the rescaling of the emission parts are btcli's, and the output says whether the chain would take the change now or from which block
  on (the pause between two changes, the freeze before an epoch). A preview made with `--set` and the page end with the btcli line that makes the change.
* **`subnetlint dry-run validator.py`: your validator unchanged, its weights held back.** Runs a program on the Bittensor SDK 11 until it first sets weights, sends
  nothing, and forecasts what they would do. `-o` and `--current` compare two versions of the code. The pytest fixture `sent_weights` does the same in a test.
* **Corrected: kappa is not the owner's to change.** The README named it as a question for subnet owners. On chain only the network's root account can set it.
* A change of the emission is shown by name (`owner 18% -> 33%`) and no longer as five bare numbers.
* **[A forecast ledger](https://lnvresearch.github.io/subnetlint/ledger/).** The daily refresh now commits, for every subnet, what each miner and validator would get if
  the owner changed the miners' share or switched Yuma3, liquid alpha or Null consensus. When an owner does, the forecast that was committed before is
  compared with the 1st, 2nd and 20th payout, beside a simple guess. Misses stay ([rules](docs/ARCHITECTURE.md#the-forecast-ledger)).
* **Compared with the chain's own code** on the 16 cases of a changed epoch that Dryfork publishes: 12 are the same for every uid, one is off by one step, and three
  differ by up to 0.07 percentage points because votes were opened in the block of the epoch ([table](docs/FINDINGS.md#changes-that-nobody-made-against-the-chains-own-code)).
* The page opens with a switch to Yuma3 on a subnet of today, installs with `pip install subnetlint`, and no longer ranks subnets by score in its list.
* **Corrected: "miners compete for nothing" on subnet 60.** Its miners' share is zero, but only 2 of its 244 miners still have a score, so it looks parked. The texts and the demo video say so now or leave it out.

## 0.5.0 (2026-12-26)

* A page to try it in the browser, `docs/try/`: every subnet of the survey with its findings in plain words, and a preview of the miners' share,
  Yuma3 and kappa. The part of the epoch model it needs is ported to JavaScript; the tests compare it with Python on every subnet and
  with recorded epochs of the chain.
* `forecast --set miners_share=0.41`: what another miners' share of the new tokens would pay each miner. With a change of settings the
  forecast now also shows alpha a day.
* **Previews of a setting are tested on real switches.** Three subnets went to Yuma3 since July. From the block before, `forecast --set
  yuma3=on` gives the first payout to 0.01 percentage points on two of them and misses the third
  ([table](docs/FINDINGS.md#do-previews-of-a-setting-come-true)). `tools/switchtest.py` repeats it; one case is in `examples/real-switch`.
* **The preview of the miners' share is tested, on all 114 changes of half a year.** At the second payout the total was right in 99 of 108 cases,
  who gets it in 79. It also showed what the preview gets wrong: owners mostly do not burn what miners lose. `forecast` now says so, and
  `--set emission_split=0,0,0.26,0.41,0.33` takes all five parts. `tools/switchtest.py split` repeats a case. Kappa stays untested: nobody changed it.
* A preview of the miners' share no longer fails where owner and validators get nothing. Numbers and names that a node cuts short are refused
  instead of being read as smaller ones.
* **Corrected: Yuma3 on subnet 5.** The README said that it takes the largest validator from 75% to 86% of dividends. That was the 50th payout of
  a swing: 97% at the first, 75% again after 120. `forecast` now says so when a change switches between Yuma and Yuma3.
* The page looks up to 150 payouts ahead instead of 50, says in words what was changed, why a validator's votes are not counted and how the
  score is made up, and shows the test on subnet 27.
* The page can have new data every day: a workflow reads all subnets, checks the result and publishes it only if every check passes
  ([how](docs/ARCHITECTURE.md#new-data-for-the-page-every-day)). The examples stay as they were on 23 December and say so. A link to a view holds the
  block, so that newer numbers are not taken for the ones that were sent.
* **Corrected on the page:** with another miners' share and another rule at once, the line about 150 payouts said "that is over, back to" the new
  amount. It compared a miner's part of the pot, not what it gets. Where the largest miner of the last payout is no longer the largest in the next
  one, the page now says so (seven subnets on 23 December), and no longer seems to contradict itself.
* **Corrected on the page:** "Two validators have more say than all others together" also appeared where one of the two had stopped voting and has
  no say (subnets 60, 94, 100 and 106 on 23 December). It now says who no longer counts.
* Fairer wording: validators with the same weights may also just score by the same exact rules, few paid miners may be the design, and a contest
  without pay is not called a split. The page says when the chain may refuse a larger miners' share.
* [An example](examples/subnet-template) that runs the pytest plugin on the scoring function of the official subnet template.
* README and demo video open with the page, a real switch and what the chain recorded.
* Links of the README also work outside the repository, on the page of a package index.

## 0.4.0 (2026-12-23)

**Wrong in 0.3.0, now fixed**

* **`forecast --weights` cried wolf.** It compared new weights with the ones other validators had set an epoch or more ago. When
  miners' scores move, all validators move, and against old weights a good update looks like a loss of trust. On 274 past
  updates the forecast trust was within 0.05 of what happened on only 43%. With the new option `--current` it is 88%.
* **Miners with a validator permit were judged as validators.** The chain gives permits to the uids with the most stake, and on
  68 subnets some of those are miners. Their pay counted as "kept by validators" (SL104), their missing votes as stale weights
  (SL201), and they were left out of miner concentration (SL102). What a uid does decides now, not the permit. A validator that
  has a permit and never voted is SL203.
* **Subnets that pay through several mechanisms were judged by the first one only.** There are 10. On subnet 44, which pays
  through the second, every finding about miners was false.
* **SL301 missed groups.** One loosely similar validator could hide a group with identical weights. It can now report *high*
  where it was silent or lower before.
* **Forecasts on subnets whose activity cutoff is one epoch** said that nobody votes. Validators that voted in the last epoch
  are now expected to vote again.
* **`--epochs N` kept silent validators alive.** They now age towards the activity cutoff and drop out. Those that vote once an
  epoch stay.
* **Forecasts and rate limits follow the runtime more closely**: the owner needs no minimum stake, a uid that just registered
  has to wait for the rate limit, bonds left from before a switch between Null consensus and Yuma are used, and `kappa` 0 is
  computed as the chain does. The warning about a maximum weight is gone, because the chain no longer enforces one.
* **`--baseline` missed findings that got worse at the same severity.** A share that grew by 10 percentage points or another
  validator behind a finding (with 1% of the stake or more) now counts as worse. A baseline from another subnet is refused.
* **Exit code 1 for a mistyped option or an unknown subnet.** It was 2, the code for a finding, so a typing error in CI looked like
  an unhealthy subnet. Ctrl-C ends with 130, at once.
* **SL201 was *high* from 10% of the stake**, although the documentation said 25%. Now it is 25%.
* The GitHub Action always passed if the baseline had the name of the report it writes, `subnetlint-report.json`.
* A brief network failure in the middle of a scan or survey is retried instead of reported as a wrong address, and an unreadable
  answer or a damaged snapshot file is named instead of ending in a traceback.
* `archive verify` took ids that start with a dash for an option.

If you use `--baseline`, look at the new report once and commit a new baseline.

**New**

* SL106: how much of the emission is set aside for miners at all. On five subnets it is nothing, and on three of those miners held
  incentive all the same. `scan` and `survey --html` show the split. SL104 is high from 90% withheld when the split is known.
* `forecast --current FILE`: what your present code would set now. The market is assumed to move the way it does, less what each
  validator has moved already.
* `subnetlint weights --netuid N --uid U`: the weights a validator has on chain, as a file for `forecast` to start from.
* `forecast --set` refuses values the chain refuses, and says when a setting is already in place or has no effect.
* `survey` says how many subnets are missing if some could not be read, and ends with 3 (network) or 1 (files). With `--block` it goes
  on with an archive node when the public one lacks the block.
* `subnetlint backtest`: repeat past weight updates of a subnet and compare the forecast with what happened.
* `forecast` lists the weights above consensus and the trust each one costs, and says how many alpha a day are at stake.
* `--block N` for `scan`, `snapshot`, `survey` and `forecast`: the chain as it was, from an archive node if need be.
* `forecast --mechanism K`, for subnets with several. `replay` checks each of them.
* `survey --html`: all subnets on one page. `survey --snapshots DIR` works from recorded files.
* Subnet names in reports. Mistakes in options and files are reported before the chain is read.
* Reading a subnet takes fewer, larger requests, and waits as long as a busy node asks for.
* GitHub Action: runs in its own environment, writes a job summary, can be used more than once in a run. The report artifact is
  now called `subnetlint-report-<netuid>`. `fail-on: "none"` only reports.
* `tools/crosscheck.py` recomputes the main figures of a survey without using any code of subnetlint.
* Snapshot format version 4. Older snapshots load. Those from before 0.3.0 are judged as they were then.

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
