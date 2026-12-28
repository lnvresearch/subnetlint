"""Command line interface."""
from __future__ import annotations

import argparse
import functools
import glob
import json
import os
import sys
from typing import List, Optional

from . import __version__, ans104, archive, btcli
from .backtest import backtest, render_backtest
from .chain import Client, RpcError, UnknownSubnet, fetch_metagraph, pinned
from .findings import RULES, SEVERITIES
from .forecast import dump_weights, find_uid, forecast, load_weights, parse_setting, render_forecast
from .lint import lint, load_baseline
from .model import load_snapshot, save_snapshot
from .report import render_html, render_overview, render_text
from .sim import SCENARIOS, CannotSimulate, replay, replay_live, synthetic, synthetic_series


def _emit(text: str, out: Optional[str]) -> None:
    if out and out != "-":
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("wrote %s" % out, file=sys.stderr)
    else:
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except BrokenPipeError:             # the reader, for example head, has seen enough; the exit code still counts
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def _render(rep, fmt: str, color: bool, verbose: bool, width: int = 0) -> str:
    if fmt == "json":
        return json.dumps(rep.to_dict(), indent=2) + "\n"
    if fmt == "html":
        return render_html(rep)
    return render_text(rep, color=color, verbose=verbose, width=width)


def _say(text: str) -> None:
    print("subnetlint: " + text, file=sys.stderr, flush=True)


def _writable(*paths: Optional[str]) -> None:
    """Find out before the chain is read, not after, that a result cannot be written."""
    for p in paths:
        folder = os.path.dirname(p or "") or "."
        if p and p != "-" and (os.path.isdir(p) or not os.path.isdir(folder) or not os.access(p if os.path.exists(p) else folder, os.W_OK)):
            raise ValueError("cannot write to %s" % p)


def _client(args) -> Client:
    return Client(args.network, on_wait=_say)


def _load(args):
    block = getattr(args, "block", None)
    if getattr(args, "snapshot", None):
        if block is not None:
            raise ValueError("--block reads the chain, --snapshot does not: give one of them")
        m = load_snapshot(args.snapshot)
        if args.netuid not in (None, m.netuid):
            raise ValueError("%s is of subnet %d, not of subnet %d" % (args.snapshot, m.netuid, args.netuid))
        return m
    if args.netuid is None:
        raise ValueError("give --netuid N or --snapshot FILE")
    if sys.stderr.isatty():
        _say("reading subnet %d from %s, takes a few seconds" % (args.netuid, args.network))
    return fetch_metagraph(args.netuid, client=_client(args), block=block)


def cmd_scan(args) -> int:
    _writable(args.out, args.save)
    base = load_baseline(args.baseline, args.netuid) if args.baseline else None
    ignore = [c.strip().upper() for c in args.ignore.split(",") if c.strip()]
    unknown = [c for c in ignore if c not in RULES]
    if unknown:
        raise ValueError("--ignore: unknown rule %s" % ", ".join(unknown))
    prev = load_snapshot(args.previous) if args.previous else None
    m = _load(args)
    if args.baseline:
        load_baseline(args.baseline, m.netuid)
    if prev is not None and prev.netuid != m.netuid:
        raise ValueError("%s is of subnet %d, not of subnet %d" % (args.previous, prev.netuid, m.netuid))
    if args.save:
        save_snapshot(m, args.save)
    rep = lint(m, prev, baseline=base, ignore=ignore)
    color = sys.stdout.isatty() and not args.out or args.color
    _emit(_render(rep, args.format, color, args.verbose, args.width), args.out)
    if args.fail_on not in (None, "none") and rep.has_at_least(args.fail_on):
        return 2
    return 0


def cmd_snapshot(args) -> int:
    _writable(args.out)
    m = _load(args)
    save_snapshot(m, args.out)
    print("saved subnet %d at block %d (%d neurons) to %s" % (m.netuid, m.block, m.n, args.out), file=sys.stderr)
    return 0


def cmd_list(args) -> int:
    nets = _client(args).list_netuids()
    print(" ".join(str(n) for n in nets))
    return 0


def cmd_survey(args) -> int:
    _writable(args.json, args.html)
    if args.snapshots:
        if args.netuids or args.block or args.save_dir:
            raise ValueError("--snapshots reads recorded files; it does not go with --netuids, --block or --save-dir")
        found = sorted(glob.glob(os.path.join(args.snapshots, "*.json")) + glob.glob(os.path.join(args.snapshots, "*.json.gz")))
        if not found:
            raise ValueError("no snapshots (*.json, *.json.gz) in %s" % args.snapshots)
        return _survey(args, ((os.path.basename(p), functools.partial(load_snapshot, p)) for p in found))
    names = [x.strip() for x in (args.netuids or "all").split(",")]
    if names != ["all"] and not all(x.isdigit() for x in names):
        raise ValueError("--netuids takes numbers separated by commas, or all")
    if names != ["all"] and any(int(x) > 65535 for x in names):
        raise ValueError("--netuids: subnet ids go up to 65535")
    c = _client(args)
    ids = [u for u in c.list_netuids() if u] if names == ["all"] else [int(x) for x in names]
    return _survey(args, (("subnet %d" % u, functools.partial(fetch_metagraph, u, client=c, block=args.block)) for u in ids))


def _survey(args, sources) -> int:
    rows, tried, code = [], 0, 0
    for label, load in sources:
        tried += 1
        try:
            m = load()
        except (RpcError, KeyError, ValueError, OSError) as ex:
            print("%s: skipped (%s)" % (label, str(ex)[:80]), file=sys.stderr)
            code = 3 if isinstance(ex, RpcError) and not isinstance(ex, UnknownSubnet) else code or 1
            continue
        if args.save_dir:
            os.makedirs(args.save_dir, exist_ok=True)
            save_snapshot(m, os.path.join(args.save_dir, "sn%d.json.gz" % m.netuid))
        r = lint(m)
        rows.append(r)
        print("SN%-3d score %3d %s  high %d medium %d low %d  codes: %s" % (
            m.netuid, r.score, r.grade, r.count("high"), r.count("medium"), r.count("low"),
            ",".join(sorted({f.code for f in r.findings if f.severity != "info"}))), flush=True)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump([r.to_dict() for r in rows], fh, indent=1)
    if args.html and rows:
        with open(args.html, "w", encoding="utf-8") as fh:
            fh.write(render_overview(rows))
    if code:
        print("%d of %d subnets are missing from the result" % (tried - len(rows), tried), file=sys.stderr)
    return code


def cmd_sim(args) -> int:
    scen = args.scenario or ["healthy"]
    if args.epochs > 1:
        series = synthetic_series(args.neurons, args.validators, args.seed, scen, args.epochs)
        m, prev = series[-1], series[-2]
    else:
        m, prev = synthetic(args.neurons, args.validators, args.seed, scen), None
    if args.save:
        save_snapshot(m, args.save)
    rep = lint(m, prev)
    _emit(_render(rep, args.format, sys.stdout.isatty() and not args.out, False), args.out)
    return 0


def cmd_forecast(args) -> int:
    _writable(args.out)
    settings = [parse_setting(s) for s in args.set or []]
    order = btcli.parse(args.command) if args.command else None
    if order:
        if settings:
            raise ValueError("--set and a btcli command: give one of them")
        if args.netuid not in (None, order.netuid):
            raise ValueError("--netuid %d and a btcli command for subnet %d" % (args.netuid, order.netuid))
        args.netuid = order.netuid
        if order.network and args.network == "finney":
            args.network = order.network
    weights = load_weights(args.weights) if args.weights else None
    if args.min_vtrust is not None and args.uid is None:
        raise ValueError("--min-vtrust needs --uid")
    if weights is not None and args.uid is None:
        raise ValueError("say whose weights these are: --uid UID or hotkey")
    if args.current and weights is None:
        raise ValueError("--current says what --weights are compared with: give both")
    current = load_weights(args.current) if args.current else None
    if args.mechanism is not None and weights is None:
        raise ValueError("--mechanism says which mechanism --weights are for: give both")
    m = _load(args)
    if args.min_vtrust is not None and dict(settings).get("consensus_mode", m.params.consensus_mode) == "null":
        raise ValueError("--min-vtrust: under Null consensus nobody has validator trust")
    uid = find_uid(m, args.uid) if args.uid is not None else None
    if order:
        settings = order.settings(m)
    fc = forecast(m, settings, uid, weights, args.epochs, args.mechanism, current)
    if order:
        fc.commands = [order.text]
        if args.snapshot:
            fc.notes.append("a snapshot does not record when the owner last changed a setting, so whether the chain would take this now is not checked")
        else:
            c, at, _ = pinned(_client(args), m.block)
            fc.acceptance = btcli.acceptance(m, order.limit, btcli.limits(c, m.netuid, order.limit, at))
    _emit(json.dumps(fc.to_dict(), indent=2) + "\n" if args.format == "json" else render_forecast(fc), args.out)
    if args.min_vtrust is not None and fc.result.validator_trust[uid] < args.min_vtrust:
        print("uid %d: validator trust %.3f is below %.3f" % (uid, fc.result.validator_trust[uid], args.min_vtrust), file=sys.stderr)
        return 2
    return 0


def cmd_dry_run(args) -> int:
    from . import dryrun

    if not args.target:
        raise ValueError("say what to run: subnetlint dry-run validator.py [its options]")
    target, rest = args.target[0], args.target[1:]
    if not args.module and not os.path.isfile(target):
        raise ValueError("there is no file %s" % target)
    _writable(args.out)
    current = load_weights(args.current) if args.current else None
    given = load_snapshot(args.snapshot) if args.snapshot else None

    def report(w: dryrun.Sent) -> int:
        m = given or fetch_metagraph(w.netuid, client=_client(args))
        if m.netuid != w.netuid:
            raise ValueError("the code sets weights on subnet %d, the snapshot is of subnet %d" % (w.netuid, m.netuid))
        if args.uid is None and w.hotkey is None:
            raise ValueError("the wallet does not say which hotkey sets these weights: give --uid")
        uid = find_uid(m, args.uid if args.uid is not None else w.hotkey)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump({"uids": list(w.weights), "weights": list(w.weights.values())}, fh)
            _say("wrote the weights to %s" % args.out)
        fc = forecast(m, [], uid, w.weights, args.epochs, w.mechanism if m.mechanisms else None, current)
        if w.version_key < (m.params.weights_version or 0):
            fc.notes.append("this code sends version_key %d, so the chain would reject its weights" % w.version_key)
        sys.stdout.write("\n%s set weights for %d uids. Nothing was sent.\n\n" % (target, len(w.weights)) + render_forecast(fc))
        if args.min_vtrust is not None and fc.result.validator_trust[uid] < args.min_vtrust:
            _say("uid %d: validator trust %.3f is below %.3f" % (uid, fc.result.validator_trust[uid], args.min_vtrust))
            return 2
        return 0

    def weights(w: dryrun.Sent) -> None:
        try:
            code = report(w)
        except (RpcError, CannotSimulate, ValueError, OSError) as ex:
            print("error: %s" % ex, file=sys.stderr)
            code = 3 if isinstance(ex, RpcError) else 1
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)              # validators run for ever, and this may be a thread of the SDK

    def refused(why: str) -> None:
        sys.stdout.flush()
        print("error: %s" % why, file=sys.stderr, flush=True)
        os._exit(1)

    try:
        dryrun.run(target, rest, args.module, weights, lambda op: _say("%s was not sent" % op), refused)
    except dryrun.NotSent as ex:
        raise ValueError(str(ex)) from None
    raise ValueError("%s ended without setting weights" % target)


def cmd_weights(args) -> int:
    _writable(args.out)
    m = _load(args)
    d = dump_weights(m, find_uid(m, args.uid), args.mechanism)
    _emit(json.dumps(d) + "\n", args.out)
    return 0


def cmd_backtest(args) -> int:
    _writable(args.out)
    d = backtest(args.netuid, args.epochs, args.block, _client(args), _say if sys.stderr.isatty() else None)
    _emit(json.dumps(d, indent=2) + "\n" if args.format == "json" else render_backtest(d), args.out)
    return 0


def cmd_replay(args) -> int:
    if (args.snapshot is None) == (args.netuid is None):
        raise ValueError("give a snapshot file or --netuid N")
    if args.netuid is not None:
        r = replay_live(args.netuid, client=_client(args))
        print("epoch of subnet %d at block %d, recomputed from block %d (%s%s, %d uids)" % (
            r["netuid"], r["epoch_block"], r["epoch_block"] - 1, "Yuma3" if r["yuma3"] and r["consensus_mode"] == "yuma" else r["consensus_mode"].capitalize(),
            " + liquid alpha" if r["liquid_alpha"] and r["consensus_mode"] == "yuma" else "", r["uids"]))
        for k in [k for k in ("incentive", "consensus", "validator_trust", "dividends") if k in r]:
            print("  %-16s largest difference %d/65535, uids off by more than 1/65535: %d" % (
                k, r[k]["max_diff"], r[k]["uids_off_by_more_than_1"]))
        if (r["mechanisms"] or 1) > 1:
            print("  the subnet has %d mechanisms: incentive is compared for each, the rest as the chain blends them" % r["mechanisms"])
        return 0
    m = load_snapshot(args.snapshot)
    r = replay(m)
    print("offline Yuma replay of subnet %d at block %d" % (m.netuid, m.block))
    for k, v in r.items():
        print("  %-20s %.4f" % (k, v))
    return 0


def cmd_explain(args) -> int:
    if args.code == "list":
        for r in RULES.values():
            print("%s  %s" % (r.code, r.title))
        return 0
    r = RULES.get(args.code.upper())
    if not r:
        print("unknown rule %s (try: subnetlint explain list)" % args.code, file=sys.stderr)
        return 1
    print("%s  %s\n\nWhy:  %s\nFix:  %s" % (r.code, r.title, r.why, r.fix))
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(1, "error: %s\n" % message)          # argparse exits with 2, which here means a finding


def _netuid(text: str) -> int:
    if not text.isdigit() or int(text) > 65535:
        raise argparse.ArgumentTypeError("%r is not a subnet id" % text)
    return int(text)


def _trust(text: str) -> float:
    try:
        if 0 <= float(text) <= 1:
            return float(text)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("%r is not a number from 0 to 1" % text)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="subnetlint", description="Metagraph linter and offline simulator for Bittensor subnet developers (read-only).")
    p.add_argument("--version", action="version", version="subnetlint " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    net = argparse.ArgumentParser(add_help=False)
    net.add_argument("--network", default="finney", help="finney, test, lite, archive, or a node HTTP(S) URL (default: finney)")
    past = argparse.ArgumentParser(add_help=False)
    past.add_argument("--block", type=int, metavar="N", help="read the chain as it was at this block (default: now)")

    s = sub.add_parser("scan", parents=[net, past], help="lint one subnet (live or from a snapshot)")
    s.add_argument("--netuid", type=_netuid)
    s.add_argument("--snapshot", help="lint a recorded snapshot instead of querying the chain")
    s.add_argument("--previous", help="older snapshot of the same subnet: enables lagged-copy detection")
    s.add_argument("--format", choices=["text", "json", "html"], default="text")
    s.add_argument("-o", "--out", help="write report to this file")
    s.add_argument("--save", help="also save the fetched snapshot (.json or .json.gz)")
    s.add_argument("--fail-on", choices=SEVERITIES + ["none"], help="exit with status 2 if a finding of this severity or worse exists (default: none)")
    s.add_argument("--baseline", help="JSON report of an earlier scan: --fail-on then only counts new or worse findings")
    s.add_argument("--ignore", default="", metavar="CODES", help="comma separated rule codes to leave out")
    s.add_argument("--color", action="store_true", help="force ANSI colors")
    s.add_argument("--width", type=int, default=0, help="wrap text output at this many columns (default: terminal width)")
    s.add_argument("-v", "--verbose", action="store_true", help="show remediation hints in text output")
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("snapshot", parents=[net, past], help="record a subnet metagraph to a file")
    s.add_argument("--netuid", type=_netuid, required=True)
    s.add_argument("-o", "--out", required=True)
    s.set_defaults(fn=cmd_snapshot)

    s = sub.add_parser("list", parents=[net], help="list subnet ids on the network")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("survey", parents=[net, past], help="lint many subnets and print one line each")
    s.add_argument("--netuids", help="numbers separated by commas (default: all)")
    s.add_argument("--save-dir")
    s.add_argument("--snapshots", metavar="DIR", help="lint the snapshots in this directory instead of reading the chain")
    s.add_argument("--json", help="write full reports to this JSON file")
    s.add_argument("--html", help="write one page with all subnets to this file")
    s.set_defaults(fn=cmd_survey)

    s = sub.add_parser("sim", help="generate a synthetic subnet, run offline consensus, and lint it")
    s.add_argument("--scenario", action="append", choices=sorted(SCENARIOS), help="repeatable; default healthy")
    s.add_argument("--neurons", type=int, default=64)
    s.add_argument("--validators", type=int, default=8)
    s.add_argument("--epochs", type=int, default=2)
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--format", choices=["text", "json", "html"], default="text")
    s.add_argument("-o", "--out")
    s.add_argument("--save")
    s.set_defaults(fn=cmd_sim)

    s = sub.add_parser("forecast", parents=[net, past], help="compute the next epoch, optionally with other weights or settings",
                       description="Compute what the next epoch pays from the subnet's current state. With --weights or --set, "
                                   "compute it again with that change and show the difference. Nothing is sent to the chain. "
                                   "Or put `subnetlint forecast` in front of the btcli command that would make the change: "
                                   "subnetlint forecast btcli hparams set --netuid 27 --name yuma3_enabled --value true")
    s.add_argument("--netuid", type=_netuid)
    s.add_argument("--snapshot", help="use a recorded snapshot (0.3.0 or later) instead of the chain")
    s.add_argument("--current", metavar="FILE", help="what your current code would set now; --weights are compared with that")
    s.add_argument("--uid", help="validator uid or hotkey the weights belong to")
    s.add_argument("--weights", metavar="FILE", help='JSON: {"uids": [...], "weights": [...]} or {"uid": weight, ...}')
    s.add_argument("--mechanism", type=int, metavar="K", help="mechanism the weights are for, if several of them pay")
    s.add_argument("--set", action="append", metavar="NAME=VALUE", help="repeatable, for example --set yuma3=on --set kappa=0.6")
    s.add_argument("--epochs", type=int, default=1, help="look this many epochs ahead, with weights unchanged (default 1)")
    s.add_argument("--min-vtrust", type=_trust, help="exit with status 2 if --uid ends below this validator trust")
    s.add_argument("--format", choices=["text", "json"], default="text")
    s.add_argument("-o", "--out")
    s.set_defaults(fn=cmd_forecast, command=None)

    s = sub.add_parser("dry-run", parents=[net], help="run your validator as it is and forecast the weights it sets, without sending them",
                       description="Run validator code written for the Bittensor SDK 11 or 10 (10.3.0 to 10.5.0), unchanged, until it sets weights for the first time. "
                                   "They are not sent: you see what they would do to its trust and dividends on the subnet as it is now. "
                                   "Options for subnetlint go before the file, what follows the file is passed on to it.")
    s.add_argument("--uid", help="validator uid or hotkey (default: the hotkey of the wallet the code uses)")
    s.add_argument("--current", metavar="FILE", help="what your current code would set now; the new weights are compared with that")
    s.add_argument("--snapshot", help="use a recorded snapshot instead of the chain")
    s.add_argument("--epochs", type=int, default=1, help="look this many epochs ahead (default 1)")
    s.add_argument("--min-vtrust", type=_trust, help="exit with status 2 if the validator ends below this trust")
    s.add_argument("-o", "--out", metavar="FILE", help="also write the weights to this file, in the form --current reads")
    s.add_argument("-m", "--module", action="store_true", help="what follows is a module, as in python -m")
    s.add_argument("target", nargs=argparse.REMAINDER, metavar="validator.py ...", help="the program to run, and its own options")
    s.set_defaults(fn=cmd_dry_run)

    s = sub.add_parser("weights", parents=[net, past], help="print a validator's weights on chain, in the form forecast reads")
    s.add_argument("--netuid", type=_netuid)
    s.add_argument("--snapshot", help="use a recorded snapshot instead of the chain")
    s.add_argument("--uid", required=True, help="validator uid or hotkey")
    s.add_argument("--mechanism", type=int, metavar="K", help="which mechanism, if several of them pay")
    s.add_argument("-o", "--out")
    s.set_defaults(fn=cmd_weights)

    s = sub.add_parser("backtest", parents=[net, past], help="compare forecasts of past weight updates with what happened")
    s.add_argument("--netuid", type=_netuid, required=True)
    s.add_argument("--epochs", type=int, default=3, help="how many past epochs to check (default 3)")
    s.add_argument("--format", choices=["text", "json"], default="text")
    s.add_argument("-o", "--out")
    s.set_defaults(fn=cmd_backtest)

    s = sub.add_parser("replay", parents=[net], help="check the epoch model against a real epoch")
    s.add_argument("snapshot", nargs="?", help="recorded snapshot (offline, approximate)")
    s.add_argument("--netuid", type=_netuid, help="recompute this subnet's last epoch and compare every uid with the chain")
    s.set_defaults(fn=cmd_replay)

    archive.add_parser(sub)

    s = sub.add_parser("explain", help="describe a rule (or 'list')")
    s.add_argument("code")
    s.set_defaults(fn=cmd_explain)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    # One Arweave id in 64 starts with "-". The space keeps argparse from taking it for an option.
    argv = [" " + a if a[:1] == "-" and archive.TXID.match(a) else a for a in (sys.argv[1:] if argv is None else argv)]
    order = next((i for i, a in enumerate(argv) if a == "btcli" or a.startswith("btcli ")), None) if argv[:1] == ["forecast"] else None
    args = build_parser().parse_args(argv[:order])      # what follows btcli is btcli's
    if order is not None:
        args.command = argv[order:]
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except UnknownSubnet as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 1
    except RpcError as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 3
    except BrokenPipeError:                             # the reader, for example head, has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (CannotSimulate, ValueError, OSError) as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 1
    except archive.ArchiveError as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 1
    except ans104.MissingCrypto as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 1


def run() -> None:
    """The ``subnetlint`` command: ``main``, and an exit that neither waits for unfinished requests nor trips over a closed pipe."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")            # subnet names use letters that not every terminal has
    code = main()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except OSError:                                     # for example a pipe to a program that has ended
            os._exit(code)
    if code in (3, 130):                                    # threads may still be waiting for the node, and Python would wait for them
        os._exit(code)
    sys.exit(code)
