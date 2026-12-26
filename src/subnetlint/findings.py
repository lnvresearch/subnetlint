"""Finding / rule registry shared by every check."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

def _py(x: Any) -> Any:
    """Convert numpy scalars/arrays (and containers of them) to plain JSON-safe Python."""
    if isinstance(x, dict):
        return {str(k): _py(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_py(v) for v in x]
    if hasattr(x, "tolist"):
        return x.tolist()
    return x


SEVERITIES = ["info", "low", "medium", "high"]


def sev_rank(s: str) -> int:
    return SEVERITIES.index(s)


@dataclass
class Rule:
    code: str
    title: str
    why: str
    fix: str


RULES: Dict[str, Rule] = {}


def _r(code: str, title: str, why: str, fix: str) -> None:
    RULES[code] = Rule(code, title, why, fix)


_r("SL101", "Validator stake concentration",
   "When one or two validators hold most of the validator stake they alone decide the stake-weighted "
   "median that clips every other validator's weights, so consensus is effectively their opinion.",
   "Encourage delegation to additional validators, or cap the influence of a single hotkey in your "
   "incentive mechanism and document the trust assumption.")
_r("SL102", "Miner incentive concentration",
   "A handful of miners receiving nearly all incentive means the subnet is not a competitive market: "
   "newcomers cannot earn and the quality signal is thin.",
   "Review scoring: look for winner-take-all curves, saturated scores, or validators that all rank "
   "the same few miners first.")
_r("SL103", "Dividend concentration",
   "Most validator emission flows to one validator, which usually means the rest are clipped or stale.",
   "Check the other validators' versions and weight cadence (see SL201, SL204).")
_r("SL104", "Incentive withheld from miners",
   "Incentive that lands on the subnet owner's hotkeys is burned or recycled by the chain, and incentive on "
   "other validator uids stays with validators. Burning is often deliberate, but a large share means the "
   "subnet is mostly not paying the people it is meant to reward.",
   "If you burn on purpose, publish the schedule so miners can plan. If not, check which validators weight "
   "these uids and why.")
_r("SL105", "Null consensus: one validator decides",
   "The subnet runs Null consensus instead of Yuma. The weights of the single highest-stake validator are used "
   "as they are, nothing clips them, and dividends follow stake whether or not a validator does any work.",
   "Confirm this is intended and tell miners who sets the weights. The owner can switch the subnet back to Yuma.")
_r("SL106", "Little emission set aside for miners",
   "The owner decides how each block's new alpha is split between burning, recycling, the owner, validators and miners. "
   "Incentive only shares out the miners' part, so miners can compete for all of it and still be paid next to nothing.",
   "Miners: compare the alpha a day with what registering and running a miner costs. Owners: if the split is on purpose, "
   "say so where miners look; if not, set it back.")
_r("SL201", "Stale validators",
   "A validator that has not set weights within the activity cutoff stops earning and stops counting, "
   "yet its stake may still be visible in stake-based statistics.",
   "Alert validator teams; check the validator process, wallet, and the weights rate limit.")
_r("SL202", "Slow weight-setting cadence",
   "Validators updating far less often than once per few tempos react slowly to miner changes and "
   "lose bonds to faster validators.",
   "Make sure the validator loop sets weights at least once per tempo.")
_r("SL203", "Validator permit without weights",
   "A permitted validator with stake but no weights set contributes nothing to consensus.",
   "Verify the validator team is running the validator and that weight-setting is not failing silently.")
_r("SL204", "Low validator trust",
   "Validators whose weights are mostly clipped by consensus earn reduced dividends and indicate "
   "disagreement about how to score miners.",
   "Compare the validator's scoring code with the majority; look for version drift or non-determinism.")
_r("SL205", "Weak validator agreement",
   "The stake-weighted mean validator trust is low: validators disagree about miner quality.",
   "Make scoring deterministic and publish a reference validator; add unit tests with synthetic miners.")
_r("SL206", "Degenerate weight vectors",
   "Uniform weights across every miner, or all weight on a single uid, carry little information and "
   "usually indicate a validator that is not really evaluating miners.",
   "Inspect the validator's scoring step; fall back to the previous scores rather than uniform weights.")
_r("SL301", "Near-identical validator weights",
   "Distinct validators publishing (almost) the same weight vector can come from weight "
   "copying, from several hotkeys run by one entity or from a shared scoring service: then independent scoring is reduced. "
   "Validators that each score by the same exact rules look the same, and that is harmless.",
   "Check whether each validator does its own scoring. If not, enable commit-reveal and add per-validator randomised probes.")
_r("SL302", "Lagged weight copying",
   "A validator's new weights match another validator's previous weights better than its own: it "
   "appears to follow the other validator with a delay (classic weight copying).",
   "Enable commit-reveal; use hidden or time-varying evaluation tasks so copied weights are stale.")
_r("SL401", "Dead miners",
   "Registered miners past their immunity period that earn zero incentive occupy slots and burn "
   "registration fees without contributing.",
   "Check whether the scoring floor is too harsh, or whether the miner template is broken for newcomers. "
   "If only the best few are meant to be paid, this is the design.")
_r("SL402", "High registration churn",
   "A large fraction of neurons is still inside its immunity period: slots are recycled quickly, "
   "so miners rarely have time to be evaluated.",
   "Review immunity period and registration cost against tempo.")
_r("SL403", "Inactive neurons earning incentive",
   "Retired in 0.3.0. The chain's active flag only says when a uid last set weights. Miners do not set weights, "
   "so this described normal miners. Still computed for snapshots recorded before 0.3.0, so that archived "
   "reports can be reproduced.",
   "Nothing to do.")
_r("SL404", "Shared miner endpoints",
   "Several miner hotkeys advertising the same IP address are likely one entity (or a proxy) "
   "running multiple slots, which can skew incentive.",
   "If the subnet assumes independent miners, add per-IP limits or diversity scoring.")
_r("SL405", "Earning miners without a served endpoint",
   "Miners that earn incentive without ever posting an axon endpoint may be using a non-axon "
   "protocol, or validators may be scoring something other than served requests.",
   "Informational: confirm this matches the subnet design.")
_r("SL501", "Commit-reveal disabled",
   "Without commit-reveal, validator weights are public the moment they land on chain and can be "
   "copied by freeloaders.",
   "Enable commit-reveal via the subnet hyperparameters (owner action).")
_r("SL502", "Activity cutoff shorter than tempo",
   "If the activity cutoff is below one tempo every validator is flagged inactive between epochs.",
   "Raise activity_cutoff to several tempos.")
_r("SL503", "Weights rate limit above tempo",
   "Validators cannot set weights every tempo, so scores lag behind by design.",
   "Lower weights_rate_limit to at most one tempo.")
_r("SL504", "Immunity period shorter than two tempos",
   "New miners can be deregistered before a full epoch has scored them.",
   "Raise immunity_period.")
_r("SL505", "min_allowed_weights exceeds miner count",
   "Validators cannot satisfy the minimum number of weights, so weight-setting fails.",
   "Lower min_allowed_weights below the number of miner slots.")
_r("SL601", "Validator earning far below its stake share",
   "A validator earning a small fraction of what its stake would suggest is being clipped or is "
   "setting weights that do not match the market.",
   "See SL204; the validator team should compare against the consensus vector.")
_r("SL701", "Unusable subnet data",
   "No permitted validators, or no weights anywhere, so none of the weight checks can run.",
   "Confirm the netuid and network.")
_r("SL702", "More than one mechanism",
   "The subnet splits its emission over several mechanisms, each with its own weights and bonds. Findings about weights "
   "name the mechanism, incentive is added up by the split, and a mechanism that gets no emission is not judged.",
   "Informational. Check that the split is the one you want, and that validators set weights in every mechanism that pays.")


@dataclass
class Finding:
    code: str
    severity: str
    message: str
    uids: List[int] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)

    @property
    def title(self) -> str:
        return RULES[self.code].title

    def to_dict(self) -> Dict[str, Any]:
        r = RULES[self.code]
        return {"code": self.code, "title": r.title, "severity": self.severity,
                "message": self.message, "uids": _py(self.uids), "data": _py(self.data),
                "why": r.why, "fix": r.fix}
