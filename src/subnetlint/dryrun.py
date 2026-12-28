"""Run validator code as it is, and catch the weights it sets instead of sending them.

For code on the Bittensor SDK 11. Everything that code sends goes through ``Executor`` in the SDK, and every request to a node
through ``RpcSession``. Both are replaced while the code runs: the first hands over the weights, the second refuses to submit
anything, whatever way it came. If either is missing, as in another major version of the SDK, nothing is run at all.
"""
from __future__ import annotations

import contextlib
import importlib
import inspect
import os
import runpy
import sys
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

WEIGHTS = ("set_weights", "commit_weights")                 # what the SDK calls the two ways that carry readable weights
OTHER_WAYS = ("async_substrate_interface", "substrateinterface")            # other libraries that send to the chain
SENDS = ("execute", "submit_shielded", "submit_call", "submit_signature")


class NotSent(RuntimeError):
    """The code tried to reach the chain on a way that a dry run does not know."""


@dataclass
class Sent:
    """Weights that would have been sent."""

    netuid: int
    weights: Dict[int, float]
    mechanism: int = 0
    version_key: int = 0
    hotkey: Optional[str] = None            # None if the wallet does not say
    endpoint: Optional[str] = None          # the node the code talks to


def _sdk() -> Tuple[Any, Any, Any]:
    try:
        importlib.import_module("bittensor")
    except ImportError:
        raise ValueError("a dry run needs the Bittensor SDK 11 in the same environment: pip install bittensor") from None
    try:
        executor = importlib.import_module("bittensor.executor").Executor
        session = importlib.import_module("bittensor._transport.rpc").RpcSession
        result = importlib.import_module("bittensor.result").ExtrinsicResult
        known = all(inspect.iscoroutinefunction(getattr(executor, n)) for n in SENDS) and all(
            inspect.iscoroutinefunction(getattr(session, n)) for n in ("_submit", "_submit_batch"))
    except (ImportError, AttributeError):
        known = False
    if not known:
        raise ValueError("a dry run cannot hold back what this version of the Bittensor SDK sends (it knows version 11), so nothing was run")
    return executor, session, result


def _hotkey(wallet: Any) -> Optional[str]:
    try:
        from bittensor.signing import public_view

        return str(public_view(wallet, "hotkey").ss58_address)
    except Exception:                                       # no such wallet on this computer: the caller has to say who it is
        return None


@contextlib.contextmanager
def captured(on_weights: Optional[Callable[[Sent], None]] = None, on_other: Optional[Callable[[str], None]] = None) -> Iterator[List[Sent]]:
    """While this is open, the SDK sends nothing. The list fills with the weights the code sets.

    The code is told that everything it sent has worked. ``on_other`` hears what else it tried to send.
    """
    executor, session, result = _sdk()
    sent: List[Sent] = []

    async def execute(self, intent, wallet=None, *args, **kwargs):
        op = getattr(intent, "op", type(intent).__name__)
        if op not in WEIGHTS:
            if on_other:
                on_other(op)
            return result(success=True, message="dry run: not sent")
        one = Sent(int(intent.netuid), {int(u): float(w) for u, w in zip(intent.uids, intent.weights)}, int(intent.mechid),
                   int(intent.version_key), getattr(intent, "for_hotkey", None) or _hotkey(wallet), getattr(self.substrate, "endpoint", None))
        sent.append(one)
        if on_weights:
            on_weights(one)
        return result(success=True, message="dry run: not sent")

    async def raw(self, *args, **kwargs):
        raise NotSent("a dry run understands weights set with SetWeights, set_weights or CommitWeights; this code sends a call of its own")

    real_submit, real_batch = session._submit, session._submit_batch

    def refuse(frames) -> None:
        for f in frames:
            if str(f.get("method", "")).startswith("author_"):
                raise NotSent("dry run: %s was not sent" % f["method"])

    async def submit(self, frame):
        refuse([frame])
        return await real_submit(self, frame)

    async def batch(self, frames):
        refuse(frames)
        return await real_batch(self, frames)

    new = [(executor, "execute", execute), (executor, "submit_shielded", execute), (executor, "submit_call", raw),
           (executor, "submit_signature", raw), (session, "_submit", submit), (session, "_submit_batch", batch)]
    old = [(where, name, getattr(where, name)) for where, name, _ in new]
    for where, name, fn in new:
        setattr(where, name, fn)
    try:
        yield sent
    finally:
        for where, name, fn in old:
            setattr(where, name, fn)


def _no_way_around() -> None:
    """Another Python process would not know that this is a dry run, and other libraries send on their own. Neither may start."""
    def hook(event: str, args: tuple) -> None:
        if event in ("subprocess.Popen", "os.exec", "os.posix_spawn"):
            words = args[1] if isinstance(args[1], (list, tuple)) else [args[1]]
            words = [args[0], *words]
        elif event == "os.system":
            words = [args[0]]
        elif event == "import" and str(args[0]).split(".")[0] in OTHER_WAYS:
            raise NotSent("this code uses %s, which can send past the Bittensor SDK, and a dry run cannot hold that back" % args[0])
        else:
            return
        text = " ".join(os.fsdecode(w) for w in words if isinstance(w, (str, bytes, os.PathLike)))     # may be a line for a shell
        if any(os.path.basename(w.strip("'\"();&|`$")).startswith(("python", "btcli", "uv")) for w in text.split()):
            raise NotSent("a dry run starts no other Python program: that one could send for real")

    sys.addaudithook(hook)
    for name in ("popen_spawn_posix", "popen_forkserver", "popen_spawn_win32"):
        try:
            mod = importlib.import_module("multiprocessing." + name)
        except ImportError:                                 # not on this system
            continue

        def launch(self, process_obj, *args, **kwargs):
            raise NotSent("a dry run starts no other Python process: that one could send for real")

        mod.Popen.__init__ = launch


def run(target: str, args: List[str], module: bool, on_weights: Callable[[Sent], None], on_other: Callable[[str], None]) -> None:
    """``python target args`` (or ``python -m target args``) in this process, with nothing sent."""
    with captured(on_weights, on_other):
        _no_way_around()
        sys.argv = [target] + args
        if module:
            sys.path.insert(0, os.getcwd())
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            sys.path.insert(0, os.path.dirname(os.path.abspath(target)))
            runpy.run_path(target, run_name="__main__")
