"""Run validator code as it is, and catch the weights it sets instead of sending them.

For code on the Bittensor SDK 11. Everything that code sends goes through ``Executor`` in the SDK, and every request to a node
through ``RpcSession``. Both are replaced while the code runs: the first hands over the weights, the second refuses to submit
anything, whatever way it came. If either is missing, as in another major version of the SDK, nothing is run at all.

And for the SDK 10, which has the same two levels in other places, see ``_sdk10``. Only the releases in ``SDK10`` are run: their code
was read for every place that sends, and each was tried against a real node (tools/nothing_sent.py).
"""
from __future__ import annotations

import contextlib
import importlib
import inspect
import json
import os
import runpy
import sys
from dataclasses import dataclass
from importlib import metadata
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

WEIGHTS = ("set_weights", "commit_weights")                 # what the SDK calls the two ways that carry readable weights
OTHER_WAYS = ("async_substrate_interface", "substrateinterface")            # other libraries that send to the chain
SENDS = ("execute", "submit_shielded", "submit_call", "submit_signature")

SDK10 = ("10.3.0", "10.3.1", "10.3.2", "10.4.0", "10.4.1", "10.5.0")
SDK10_CHAIN = ("2.0.2", "2.0.3", "2.0.4", "2.1.0", "2.2.0", "2.2.1")       # async-substrate-interface, through which the SDK 10 sends
HARMLESS = ("author_pendingExtrinsics", "author_unwatchExtrinsic")          # the only author_ requests that submit nothing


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
        raise ValueError("a dry run needs the Bittensor SDK in the same environment: pip install bittensor") from None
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


def _version(package: str) -> str:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return ""


def _is_sdk10() -> bool:
    """Is it the SDK 10? A release of it that has not been read is refused here, before any of its code is loaded."""
    sdk, chain = _version("bittensor"), _version("async-substrate-interface")
    if sdk.split(".")[0] != "10":
        return False
    if sdk not in SDK10 or chain not in SDK10_CHAIN:
        raise ValueError("a dry run cannot vouch for bittensor %s with async-substrate-interface %s, so nothing was run. It knows bittensor 11, and %s to %s "
                         "with async-substrate-interface %s to %s" % (sdk, chain or "(not installed)", SDK10[0], SDK10[-1], SDK10_CHAIN[0], SDK10_CHAIN[-1]))
    return True


def _submits(message: Any) -> Optional[str]:
    """The method, if this text for a node submits something. Also inside a batch, and however the JSON is written."""
    if isinstance(message, (list, tuple)):                  # sent in pieces
        message = (b"" if all(isinstance(x, bytes) for x in message) else "").join(message)
    if not isinstance(message, (str, bytes, bytearray, memoryview)):
        return "a message in pieces that cannot be read"
    text = message if isinstance(message, str) else bytes(message).decode("utf-8", "replace")
    try:
        frames = json.loads(text)
    except ValueError:
        return "author_submit..." if "author_" in text else None
    for f in frames if isinstance(frames, list) else [frames]:
        method = str(f.get("method", "")) if isinstance(f, dict) else ""
        if method.startswith("author_") and method not in HARMLESS:
            return method
    return None


def _sdk10(got: Callable[[Sent], None], other: Callable[[str], None], refused: Callable[[str], None]) -> List[Tuple[Any, str, Any]]:
    """What to replace in the SDK 10, as (where, name, new).

    First level: the functions that set weights hand them over, every other transaction is reported and not made. Second level:
    ``submit_extrinsic``, through which the SDK submits, and below it the sending of the websockets library itself, which refuses
    any request to submit, also from a connection that the code has opened on its own.
    """
    load = importlib.import_module
    sync, asyn = load("bittensor.core.subtensor").Subtensor, load("bittensor.core.async_subtensor").AsyncSubtensor
    result = load("bittensor.core.types").ExtrinsicResponse
    chain, achain = load("async_substrate_interface.sync_substrate"), load("async_substrate_interface.async_substrate")
    sockets, asockets = load("websockets.sync.connection").Connection, load("websockets.asyncio.connection").Connection
    new: List[Tuple[Any, str, Any]] = []

    def ok() -> Any:
        return result(success=True, message="dry run: not sent")

    def stop(why: str) -> None:
        refused(why)                                        # code often catches every exception and goes on for ever
        raise NotSent(why)

    def replace(where: Any, name: str, act: Callable[[Any, inspect.BoundArguments], Any]) -> None:
        real = getattr(where, name)                         # an AttributeError here means: not the code that was read
        sig = inspect.signature(real)

        def bound(args: tuple, kwargs: Dict[str, Any]) -> inspect.BoundArguments:
            b = sig.bind(*args, **kwargs)
            b.apply_defaults()
            return b

        if inspect.iscoroutinefunction(real):
            async def fake(*args, **kwargs):
                return act(bound(args, kwargs).arguments)
        else:
            def fake(*args, **kwargs):
                return act(bound(args, kwargs).arguments)
        new.append((where, name, fake))

    def weights(a: Any) -> Any:
        client = a.get("subtensor", a.get("self"))
        try:
            hotkey = str(a["wallet"].hotkey.ss58_address)
        except Exception:                                   # no such wallet on this computer: the caller has to say who it is
            hotkey = None
        got(Sent(int(a["netuid"]), {int(u): float(w) for u, w in zip(a["uids"], a["weights"])}, int(a.get("mechid", 0)),
                 int(a.get("version_key", 0)), hotkey, getattr(client, "chain_endpoint", None)))
        return ok()

    def transaction(a: Any) -> Any:
        name = str(getattr(a["call"], "call_function", None) or "a transaction")
        if isinstance(getattr(a["call"], "value", None), dict):
            name = str(a["call"].value.get("call_function", name))
        if "weights" in name and "reveal" not in name:
            stop("this code sends %s as a call of its own; a dry run understands set_weights and commit_weights of the SDK" % name)
        other(name)
        return ok()

    def submit(a: Any) -> None:
        stop("dry run: a transaction made without the SDK's own functions was not sent")

    for where in (sync, asyn):
        for name in ("set_weights", "commit_weights"):
            replace(where, name, weights)
        replace(where, "sign_and_send_extrinsic", transaction)
    for module in ("bittensor.core.extrinsics.weights", "bittensor.core.extrinsics.asyncex.weights"):
        for name in ("set_weights_extrinsic", "commit_weights_extrinsic", "commit_timelocked_weights_extrinsic"):
            replace(load(module), name, weights)
    replace(chain.SubstrateInterface, "submit_extrinsic", submit)
    replace(achain.AsyncSubstrateInterface, "submit_extrinsic", submit)

    def check(message: Any) -> None:
        method = _submits(message)
        if method:
            stop("dry run: %s was not sent" % method)

    def guard(where: Any, name: str, texts: Callable[[Any], Any]) -> None:
        real = getattr(where, name)
        if inspect.iscoroutinefunction(real):
            async def fake(self, message, *args, **kwargs):
                check(texts(message))
                return await real(self, message, *args, **kwargs)
        else:
            def fake(self, message, *args, **kwargs):
                check(texts(message))
                return real(self, message, *args, **kwargs)
        new.append((where, name, fake))

    guard(sockets, "send", lambda x: x)
    guard(asockets, "send", lambda x: x)
    for name in ("send", "send_batch"):                     # the async client sends from another task, so it is stopped here first
        if name == "send" or hasattr(achain.Websocket, name):
            guard(achain.Websocket, name, json.dumps)
    return new


@contextlib.contextmanager
def captured(on_weights: Optional[Callable[[Sent], None]] = None, on_other: Optional[Callable[[str], None]] = None,
             on_refused: Optional[Callable[[str], None]] = None) -> Iterator[List[Sent]]:
    """While this is open, the SDK sends nothing. The list fills with the weights the code sets.

    The code is told that everything it sent has worked. ``on_other`` hears what else it tried to send. On the SDK 10, ``on_refused``
    hears what was refused before the code gets the ``NotSent``.
    """
    if _is_sdk10():
        sent10: List[Sent] = []

        def got(one: Sent) -> None:
            sent10.append(one)
            if on_weights:
                on_weights(one)

        try:
            new10 = _sdk10(got, on_other or (lambda op: None), on_refused or (lambda why: None))
        except (ImportError, AttributeError) as ex:
            raise ValueError("a dry run cannot hold back what this installation of the Bittensor SDK 10 sends (%s), so nothing was run" % ex) from None
        with _replaced(new10):
            yield sent10
        return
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
    with _replaced(new):
        yield sent


@contextlib.contextmanager
def _replaced(new: List[Tuple[Any, str, Any]]) -> Iterator[None]:
    old = [(where, name, getattr(where, name)) for where, name, _ in new]
    for where, name, fn in new:
        setattr(where, name, fn)
    try:
        yield
    finally:
        for where, name, fn in old:
            setattr(where, name, fn)


def _no_way_around(other_ways: Tuple[str, ...]) -> None:
    """Another Python process would not know that this is a dry run, and other libraries send on their own. Neither may start."""
    def hook(event: str, args: tuple) -> None:
        if event in ("subprocess.Popen", "os.exec", "os.posix_spawn"):
            words = args[1] if isinstance(args[1], (list, tuple)) else [args[1]]
            if words[:2] == ["file", "-b"]:                 # Python's own platform.architecture() asks this about the Python program
                return
            words = [args[0], *words]
        elif event == "os.system":
            words = [args[0]]
        elif event == "import" and str(args[0]).split(".")[0] in other_ways:
            raise NotSent("this code uses %s, which can send past the Bittensor SDK, and a dry run cannot hold that back" % args[0])
        else:
            return
        text = " ".join(os.fsdecode(w) for w in words if isinstance(w, (str, bytes, os.PathLike)))     # may be a line for a shell
        if any(os.path.basename(w.strip("'\"();&|`$")).startswith(("python", "btcli", "uv")) for w in text.split()):
            raise NotSent("a dry run starts no other Python program: that one could send for real (%s)" % text[:200])

    sys.addaudithook(hook)
    for name in ("popen_spawn_posix", "popen_forkserver", "popen_spawn_win32"):
        try:
            mod = importlib.import_module("multiprocessing." + name)
        except ImportError:                                 # not on this system
            continue

        def launch(self, process_obj, *args, **kwargs):
            raise NotSent("a dry run starts no other Python process: that one could send for real")

        mod.Popen.__init__ = launch


def run(target: str, args: List[str], module: bool, on_weights: Callable[[Sent], None], on_other: Callable[[str], None],
        on_refused: Optional[Callable[[str], None]] = None) -> None:
    """``python target args`` (or ``python -m target args``) in this process, with nothing sent."""
    sys.argv = [target] + args                              # before the SDK is loaded: the SDK 10 looks at it
    with captured(on_weights, on_other, on_refused):
        _no_way_around(OTHER_WAYS[1:] if _is_sdk10() else OTHER_WAYS)      # the SDK 10 needs the first one, which is held back too
        if module:
            sys.path.insert(0, os.getcwd())
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            sys.path.insert(0, os.path.dirname(os.path.abspath(target)))
            runpy.run_path(target, run_name="__main__")
