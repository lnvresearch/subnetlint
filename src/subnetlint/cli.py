"""Command line interface."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List, Optional

from . import __version__, ans104, archive
from .chain import Client, RpcError, fetch_metagraph
from .findings import RULES, SEVERITIES
from .lint import lint
from .model import load_snapshot, save_snapshot
from .report import render_html, render_text
from .sim import SCENARIOS, replay, synthetic, synthetic_series


def _emit(text: str, out: Optional[str]) -> None:
    if out and out != "-":
        with open(out, "w") as fh:
            fh.write(text)
        print("wrote %s" % out, file=sys.stderr)
    else:
        sys.stdout.write(text)


def _render(rep, fmt: str, color: bool, verbose: bool, width: int = 0) -> str:
    if fmt == "json":
        return json.dumps(rep.to_dict(), indent=2) + "\n"
    if fmt == "html":
        return render_html(rep)
    return render_text(rep, color=color, verbose=verbose, width=width)


def _load(args):
    if getattr(args, "snapshot", None):
        return load_snapshot(args.snapshot)
    if args.netuid is None:
        raise SystemExit("error: give --netuid N or --snapshot FILE")
    return fetch_metagraph(args.netuid, args.network)


def cmd_scan(args) -> int:
    m = _load(args)
    prev = load_snapshot(args.previous) if args.previous else None
    if args.save:
        save_snapshot(m, args.save)
    rep = lint(m, prev)
    color = sys.stdout.isatty() and not args.out or args.color
    _emit(_render(rep, args.format, color, args.verbose, args.width), args.out)
    if args.fail_on and rep.has_at_least(args.fail_on):
        return 2
    return 0


def cmd_snapshot(args) -> int:
    m = fetch_metagraph(args.netuid, args.network)
    save_snapshot(m, args.out)
    print("saved subnet %d at block %d (%d neurons) to %s" % (m.netuid, m.block, m.n, args.out), file=sys.stderr)
    return 0


def cmd_list(args) -> int:
    nets = Client(args.network).list_netuids()
    print(" ".join(str(n) for n in nets))
    return 0


def cmd_survey(args) -> int:
    ids = [int(x) for x in args.netuids.split(",")] if args.netuids else Client(args.network).list_netuids()
    rows = []
    for u in ids:
        try:
            m = fetch_metagraph(u, args.network)
        except (RpcError, KeyError, ValueError) as ex:
            print("subnet %d: skipped (%s)" % (u, str(ex)[:80]), file=sys.stderr)
            continue
        if args.save_dir:
            os.makedirs(args.save_dir, exist_ok=True)
            save_snapshot(m, os.path.join(args.save_dir, "sn%d.json.gz" % u))
        r = lint(m)
        rows.append(r)
        print("SN%-3d score %3d %s  high %d medium %d low %d  codes: %s" % (
            u, r.score, r.grade, r.count("high"), r.count("medium"), r.count("low"),
            ",".join(sorted({f.code for f in r.findings if f.severity != "info"}))), flush=True)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump([r.to_dict() for r in rows], fh, indent=1)
    return 0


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


def cmd_replay(args) -> int:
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


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="subnetlint", description="Metagraph linter and offline simulator for Bittensor subnet developers (read-only).")
    p.add_argument("--version", action="version", version="subnetlint " + __version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    net = argparse.ArgumentParser(add_help=False)
    net.add_argument("--network", default="finney", help="finney, test, lite, archive, or a node HTTP(S) URL (default: finney)")

    s = sub.add_parser("scan", parents=[net], help="lint one subnet (live or from a snapshot)")
    s.add_argument("--netuid", type=int)
    s.add_argument("--snapshot", help="lint a recorded snapshot instead of querying the chain")
    s.add_argument("--previous", help="older snapshot of the same subnet: enables lagged-copy detection")
    s.add_argument("--format", choices=["text", "json", "html"], default="text")
    s.add_argument("-o", "--out", help="write report to this file")
    s.add_argument("--save", help="also save the fetched snapshot (.json or .json.gz)")
    s.add_argument("--fail-on", choices=SEVERITIES, help="exit with status 2 if a finding of this severity or worse exists")
    s.add_argument("--color", action="store_true", help="force ANSI colors")
    s.add_argument("--width", type=int, default=0, help="wrap text output at this many columns (default: terminal width)")
    s.add_argument("-v", "--verbose", action="store_true", help="show remediation hints in text output")
    s.set_defaults(fn=cmd_scan)

    s = sub.add_parser("snapshot", parents=[net], help="record a subnet metagraph to a file")
    s.add_argument("--netuid", type=int, required=True)
    s.add_argument("-o", "--out", required=True)
    s.set_defaults(fn=cmd_snapshot)

    s = sub.add_parser("list", parents=[net], help="list subnet ids on the network")
    s.set_defaults(fn=cmd_list)

    s = sub.add_parser("survey", parents=[net], help="lint many subnets and print one line each")
    s.add_argument("--netuids", help="comma separated; default: all")
    s.add_argument("--save-dir")
    s.add_argument("--json", help="write full reports to this JSON file")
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

    s = sub.add_parser("replay", help="compare the offline Yuma simulator with a recorded real subnet")
    s.add_argument("snapshot")
    s.set_defaults(fn=cmd_replay)

    archive.add_parser(sub)

    s = sub.add_parser("explain", help="describe a rule (or 'list')")
    s.add_argument("code")
    s.set_defaults(fn=cmd_explain)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except RpcError as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 3
    except archive.ArchiveError as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 1
    except ans104.MissingCrypto as ex:
        print("error: %s" % ex, file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
