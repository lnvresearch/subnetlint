# Rule reference

Every finding has a stable code. `subnetlint explain SL302` prints the same text. Thresholds live in `subnetlint.Config` and can be overridden in code.

Stake means effective consensus stake, computed like the runtime does: subnet alpha (`TotalHotkeyAlpha(hotkey, netuid)`) plus `TaoWeight` times root-network TAO (`TotalHotkeyAlpha(hotkey, 0)`), each after subtracting what the hotkey delegates to child keys and adding what parent keys delegate to it.

**Who counts as a miner.** The chain gives a validator permit to the uids with the most stake, whatever they do. A uid with a permit that earns incentive and has not set weights since it registered is a miner that happens to hold stake, and the rules treat it as one. A uid with a permit that never set weights and earns nothing is a silent validator (SL203). The subnet owner's own uids are never counted as miners.

**Several mechanisms.** A subnet can split its emission over several incentive mechanisms, each with its own weights. Rules about weights and voting (SL201 to SL203, SL206, SL301, SL302) check every mechanism that gets emission; the message starts with "Mechanism K:" and `data.mechanism` holds the number. Rules about incentive use the sum over all mechanisms, as the chain pays it. The same rule firing for two mechanisms costs points once.

Some rules changed in 0.3.0. Snapshots recorded by older versions lack the data the new behaviour needs and are still judged the old way, so that archived reports can be reproduced; this is noted where it applies. The health score is 100 minus 12 per high, 5 per medium and 2 per low finding (floor 0).

## SL101  Validator stake concentration

- **Trigger:** high if one validator holds >50% of validator stake; medium if 2 validators hold >50%; low if 3.
- **Why it matters:** When one or two validators hold most of the validator stake they alone decide the stake-weighted median that clips every other validator's weights, so consensus is effectively their opinion.
- **What to do:** Encourage delegation to additional validators, or cap the influence of a single hotkey in your incentive mechanism and document the trust assumption.

## SL102  Miner incentive concentration

- **Trigger:** high if the top miner takes >50% of miner incentive; medium if >25%, or if fewer than 5 of >20 miners earn.
- **Why it matters:** A handful of miners receiving nearly all incentive means the subnet is not a competitive market: newcomers cannot earn and the quality signal is thin.
- **What to do:** Review scoring: look for winner-take-all curves, saturated scores, or validators that all rank the same few miners first.

## SL103  Dividend concentration

- **Trigger:** medium if one validator receives >70% of dividends (3+ validators).
- **Why it matters:** Most validator emission flows to one validator, which usually means the rest are clipped or stale.
- **What to do:** Check the other validators' versions and weight cadence (see SL201, SL204).

## SL104  Incentive withheld from miners

- **Trigger:** low if >=10% of miner incentive lands on the subnet owner's hotkeys or on uids that vote as validators; medium if >=50%; high if >=90%. The message separates the two and says how much alpha a day the owner's part is, at the present emission. The owner's hotkeys are the hotkeys of the owner coldkey plus the registered owner hotkey, the same set the chain uses to decide what to burn or recycle.
- **Why it matters:** Incentive that lands on the subnet owner's hotkeys is burned or recycled by the chain, and incentive on other validator uids stays with validators. Burning is often deliberate, but a large share means the subnet is mostly not paying the people it is meant to reward.
- **What to do:** If you burn on purpose, publish the schedule so miners can plan. If not, check which validators weight these uids and why.
- **Older snapshots:** before 0.3.0 the owner was not recorded, so all incentive on validator-permit uids is counted. Before 0.4.0 the highest severity was medium.

## SL105  Null consensus: one validator decides

- **Trigger:** medium whenever `SubnetEpochConsensus` is Null. The rules about how validators relate to each other (SL101, SL103, SL202, SL204-SL206, SL301, SL302, SL601) do not apply then and are skipped; SL201 and SL203 look at the deciding validator only.
- **Why it matters:** The subnet runs Null consensus instead of Yuma. The weights of the single highest-stake validator are used as they are, nothing clips them, and dividends follow stake whether or not a validator does any work.
- **What to do:** Confirm this is intended and tell miners who sets the weights. The owner can switch the subnet back to Yuma.

## SL106  Little emission set aside for miners

- **Trigger:** the miners' part of `SubnetEmissionWeights` is less than a tenth of the usual 41% (high) or less than half of it (medium); low if it is more, but 10% or more of the emission is burned or recycled before anybody is paid.
- **Why it matters:** The owner decides how each block's new alpha is split between burning, recycling, the owner, validators and miners. Incentive only shares out the miners' part, so miners can compete for all of it and still be paid next to nothing.
- **What to do:** Miners: compare the alpha a day with what registering and running a miner costs. Owners: if the split is on purpose, say so where miners look; if not, set it back.
- **Where the rest goes:** an owner can also give up to 10% per subnet to service credits of other subnets (gamma). The message says so.
- **Older snapshots:** the split is recorded since 0.4.0; without it the rule is silent.

## SL201  Stale validators

- **Trigger:** validators with stake whose last weight-set is older than the activity cutoff (`ActivityCutoffFactorMilli` / 1000 x tempo). high if all stale or >=25% of validator stake; medium >=1%; else low.
- **Why it matters:** A validator that has not set weights within the activity cutoff stops earning and stops counting, yet its stake may still be visible in stake-based statistics.
- **What to do:** Alert validator teams; check the validator process, wallet, and the weights rate limit.

## SL202  Slow weight-setting cadence

- **Trigger:** not stale, but last weight-set older than 3 x tempo. medium if >=20% of stake.
- **Why it matters:** Validators updating far less often than once per few tempos react slowly to miner changes and lose bonds to faster validators.
- **What to do:** Make sure the validator loop sets weights at least once per tempo.

## SL203  Validator permit without weights

- **Trigger:** permit + stake + no weights, or no vote since registration, and no incentive either (that would be a miner). medium if >=5% of stake; high under Null consensus if it is the deciding validator.
- **Why it matters:** A permitted validator with stake but no weights set contributes nothing to consensus.
- **What to do:** Verify the validator team is running the validator and that weight-setting is not failing silently.

## SL204  Low validator trust

- **Trigger:** validator trust < 0.5 with >=2% stake, not stale.
- **Why it matters:** Validators whose weights are mostly clipped by consensus earn reduced dividends and indicate disagreement about how to score miners.
- **What to do:** Compare the validator's scoring code with the majority; look for version drift or non-determinism.

## SL205  Weak validator agreement

- **Trigger:** stake-weighted mean validator trust < 0.7 (medium if < 0.5).
- **Why it matters:** The stake-weighted mean validator trust is low: validators disagree about miner quality.
- **What to do:** Make scoring deterministic and publish a reference validator; add unit tests with synthetic miners.

## SL206  Degenerate weight vectors

- **Trigger:** all weight on one uid, or near-uniform weights (max/min < 1.05) across >=90% of miners. All weight on the subnet owner's uid does not count: that is a vote to burn, see SL104.
- **Why it matters:** Uniform weights across every miner, or all weight on a single uid, carry little information and usually indicate a validator that is not really evaluating miners.
- **What to do:** Inspect the validator's scoring step; fall back to the previous scores rather than uniform weights.

## SL301  Near-identical validator weights

- **Trigger:** clusters of validators with pairwise cosine similarity >= 0.98 over their weight vectors (vectors with fewer than 3 non-zero entries are ignored). high if validators with >=1/3 of stake are identical, meaning every pair of them is >=0.999 alike; medium if the whole cluster is identical or holds >=20% of stake; else low. If only part of the cluster is identical, the message says how many and `data.identical_uids` lists them.
- **Why it matters:** Distinct validators publishing (almost) the same weight vector can come from weight copying, from several hotkeys run by one entity or from a shared scoring service: then independent scoring is reduced. Validators that each score by the same exact rules look the same, and that is harmless.
- **What to do:** Check whether each validator does its own scoring. If not, enable commit-reveal and add per-validator randomised probes.

## SL302  Lagged weight copying

- **Trigger:** needs `--previous`. Validator j's new weights are closer (cosine >= 0.97 and at least 0.02 better) to validator i's old weights than to its own old weights, and i itself changed. high if j earns >=10% of dividends.
- **Why it matters:** A validator's new weights match another validator's previous weights better than its own: it appears to follow the other validator with a delay (classic weight copying).
- **What to do:** Enable commit-reveal; use hidden or time-varying evaluation tasks so copied weights are stale.
- **Limits:** Two snapshots are thin evidence. Validators that read one shared scoring source at different times look the
  same as a copier, and the direction can be wrong: in our December 2026 surveys the rule first pointed at the larger
  group on subnet 117, and later snapshots showed the smaller validator lagging instead (see
  [FINDINGS.md](FINDINGS.md)). With commit-reveal on, the last-update block is the commit, not the reveal, so it does
  not settle the order. Compare a series of snapshots before drawing a conclusion.

## SL401  Dead miners

- **Trigger:** miners past immunity with zero incentive: low if >=25%, medium if >=50%.
- **Why it matters:** Registered miners past their immunity period that earn zero incentive occupy slots and burn registration fees without contributing.
- **What to do:** Check whether the scoring floor is too harsh, or whether the miner template is broken for newcomers. If only the best few are meant to be paid, this is the design.

## SL402  High registration churn

- **Trigger:** share of neurons still inside the immunity period: low >=30%, medium >=50%.
- **Why it matters:** A large fraction of neurons is still inside its immunity period: slots are recycled quickly, so miners rarely have time to be evaluated.
- **What to do:** Review immunity period and registration cost against tempo.

## SL403  Inactive neurons earning incentive (retired)

- **Trigger:** none for snapshots recorded by 0.3.0 or later. The chain's active flag only says when a uid last set weights. Miners do not set weights, so this rule described normal miners.
- **Older snapshots:** still computed (low), so that archived reports can be reproduced.

## SL404  Shared miner endpoints

- **Trigger:** 3 or more miner hotkeys advertising the same IP (addresses are masked in reports). medium if they hold >=25% of incentive.
- **Why it matters:** Several miner hotkeys advertising the same IP address are likely one entity (or a proxy) running multiple slots, which can skew incentive.
- **What to do:** If the subnet assumes independent miners, add per-IP limits or diversity scoring.

## SL405  Earning miners without a served endpoint

- **Trigger:** info only.
- **Why it matters:** Miners that earn incentive without ever posting an axon endpoint may be using a non-axon protocol, or validators may be scoring something other than served requests.
- **What to do:** Informational: confirm this matches the subnet design.

## SL501  Commit-reveal disabled

- **Trigger:** low; medium when SL301/SL302 are also present.
- **Note:** a subnet that never changed this setting has it **on**, which is the runtime default. 0.1.0 reported those
  subnets as off. Snapshots recorded by 0.1.0 load as `unknown` and do not trigger this rule.
- **Why it matters:** Without commit-reveal, validator weights are public the moment they land on chain and can be copied by freeloaders.
- **What to do:** Enable commit-reveal via the subnet hyperparameters (owner action).

## SL502  Activity cutoff shorter than tempo

- **Trigger:** activity_cutoff < tempo.
- **Why it matters:** If the activity cutoff is below one tempo every validator is flagged inactive between epochs.
- **What to do:** Raise activity_cutoff to several tempos.

## SL503  Weights rate limit above tempo

- **Trigger:** weights_rate_limit > tempo.
- **Why it matters:** Validators cannot set weights every tempo, so scores lag behind by design.
- **What to do:** Lower weights_rate_limit to at most one tempo.

## SL504  Immunity period shorter than two tempos

- **Trigger:** immunity_period < 2 x tempo.
- **Why it matters:** New miners can be deregistered before a full epoch has scored them.
- **What to do:** Raise immunity_period.

## SL505  min_allowed_weights exceeds miner count

- **Trigger:** min_allowed_weights larger than the miner count.
- **Why it matters:** Validators cannot satisfy the minimum number of weights, so weight-setting fails.
- **What to do:** Lower min_allowed_weights below the number of miner slots.

## SL601  Validator earning far below its stake share

- **Trigger:** validator with >=3% of stake earning <25% of its fair dividend share.
- **Why it matters:** A validator earning a small fraction of what its stake would suggest is being clipped or is setting weights that do not match the market.
- **What to do:** See SL204; the validator team should compare against the consensus vector.

## SL701  Unusable subnet data

- **Trigger:** no permitted validator has set weights.
- **Why it matters:** No permitted validators, or no weights anywhere, so none of the weight checks can run.
- **What to do:** Confirm the netuid and network.

## SL702  More than one mechanism

- **Trigger:** info when the subnet has more than one mechanism. The message lists the emission split.
- **Why it matters:** The subnet splits its emission over several mechanisms, each with its own weights and bonds. Findings about weights name the mechanism, incentive is added up by the split, and a mechanism that gets no emission is not judged.
- **What to do:** Informational. Check that the split is the one you want, and that validators set weights in every mechanism that pays.
- **Older snapshots:** those from before 0.4.0 hold mechanism 0 only, and the finding says so.
