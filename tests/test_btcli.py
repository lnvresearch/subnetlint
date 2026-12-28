"""The owner's own btcli line: what it sets, and whether the chain would take it."""
import json
import os
import struct

import numpy as np
import pytest
from fake_chain import FakeClient, build_storage

from subnetlint import btcli
from subnetlint import chain as C
from subnetlint import cli
from subnetlint.forecast import forecast
from subnetlint.model import load_snapshot
from subnetlint.sim import synthetic

REAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "examples", "real-switch", "subnet-27.json.gz")


@pytest.fixture
def m():
    out = synthetic(seed=5)
    out.emission_split, out.alpha_per_block, out.last_epoch = [0.1, 0.0, 0.18, 0.31, 0.41], 1.0, out.block - 50
    return out


def settings(m, line):
    return btcli.parse([line]).settings(m)


@pytest.mark.parametrize("line,want", [
    ("btcli hparams set --netuid 5 --name yuma3_enabled --value true", ("yuma3", True)),
    ("btcli sudo set --name liquid_alpha_enabled --value 0 --netuid 5 -w owner --yes", ("liquid_alpha", False)),
    ("btcli hparams set --netuid 5 --name epoch_consensus --value Null", ("consensus_mode", "null")),
    ("btcli hparams set --netuid 5 --name bonds_penalty --value 0.57", ("bonds_penalty", 37355)),
    ("btcli hparams set --netuid 5 --name bonds_penalty --value 1", ("bonds_penalty", 1)),
    ("btcli hparams set --netuid 5 --name bonds_penalty --value 1.0", ("bonds_penalty", 65535)),
    ("btcli hparams set --netuid=5 --name=bonds_moving_avg --value=0.9", ("bonds_moving_avg", 900000)),
    ("btcli hparams set --netuid 5 --name alpha_sigmoid_steepness --value 1000", ("alpha_steepness", 1000)),
])
def test_names_and_units_are_those_of_btcli(m, line, want):
    assert settings(m, line) == [want]


def test_the_activity_cutoff_is_a_multiple_of_the_epoch(m):
    assert settings(m, "btcli hparams set --netuid 5 --name activity_cutoff_factor --value 2500") == [("activity_cutoff", 2500 * m.params.tempo // 1000)]


@pytest.mark.parametrize("line,text", [
    ("btcli hparams set --netuid 5 --name kappa --value 0.6", "only root"),
    ("btcli hparams set --netuid 5 --name activity_cutoff --value 500", "activity_cutoff_factor"),
    ("btcli hparams set --netuid 5 --name immunity_period --value 500", "not a setting whose effect"),
    ("btcli hparams set --name yuma3_enabled --value true", "no --netuid"),
    ("btcli hparams set --netuid 5 --name yuma3_enabled", "--name and --value"),
    ("btcli hparams set --netuid 5 --name yuma3_enabled --value on", "true or false"),
    ("btcli hparams set --netuid 5 --name epoch_consensus --value null", "Yuma or Null"),
    ("btcli hparams set --netuid 5 --name bonds_penalty --value 65536", "0 to 65535"),
    ("btcli hparams set --netuid 5 --name bonds_penalty --value inf", "0 to 65535"),
    ("btcli hparams set --netuid 5 --name alpha_sigmoid_steepness --value nan", "whole number"),
    ("btcli hparams set --netuid 5 --name bonds_moving_avg --value 0.98", "only root higher"),
    ("btcli subnets emission set-value --netuid 5 --slot miners --value 40%", "--slot"),
    ("btcli subnets emission set-value --netuid 5 --slot gamma:3 --value 5%", "other subnets"),
    ("btcli subnets emission set-value --netuid 5 --slot miner --value 140%", "not a share"),
    ("btcli subnets emission set --netuid 5 --owner 18% --miner 41%", "are needed"),
    ("btcli subnets emission decrease --netuid 5 --slot burn --by 20%", "is only 10%"),
    ("btcli stake add --netuid 5 --amount 3", "changes no pay"),
    ("btcli", "no --netuid"),
])
def test_what_cannot_be_previewed_says_why(m, line, text):
    with pytest.raises(ValueError, match=text.replace("(", r"\(")):
        settings(m, line)


def test_one_part_of_the_emission_moves_and_the_others_keep_their_proportions(m):
    (_, got), = settings(m, "btcli subnets emission set-value --netuid 5 --slot miner --value 70.5%")
    assert got == pytest.approx([0.05, 0, 0.09, 0.155, 0.705])
    (_, up), = settings(m, "btcli subnets emission increase --netuid 5 --slot miner --by 0.295")
    assert up == pytest.approx(got)
    (_, down), = settings(m, "btcli subnets emission decrease --netuid 5 --slot burn --by 10%")
    assert down == pytest.approx([0, 0, 0.2, 0.31 / 0.9, 0.41 / 0.9])
    (_, all5), = settings(m, "btcli subnets emission set --netuid 5 --owner 18% --validator 0.41 --miner 41%")
    assert all5 == pytest.approx([0, 0, 0.18, 0.41, 0.41])


def test_what_goes_to_other_subnets_stays():
    assert btcli.rescale([0, 0, 0.18, 0.36, 0.36], 4, 0.45) == pytest.approx([0, 0, 0.15, 0.30, 0.45])
    assert btcli.rescale([0, 0, 0, 0, 0.9], 4, 0.5) == pytest.approx([0.1, 0.1, 0.1, 0.1, 0.5])
    with pytest.raises(ValueError, match="at most 90%"):
        btcli.rescale([0, 0, 0.18, 0.36, 0.36], 4, 0.95)


LIM = {"last": 0, "freeze": 10, "epochs": 2, "blocks": 360}


def test_when_the_chain_takes_a_change(m):
    m.params.tempo, m.block, m.last_epoch = 360, 100_050, 100_000
    assert btcli.acceptance(m, 21, LIM) == {"now": True, "from_block": 100_051, "blocks": 1, "why": []}
    got = btcli.acceptance(m, 21, dict(LIM, last=100_000))
    assert (got["now"], got["from_block"]) == (False, 100_720) and "may again after 720 blocks" in got["why"][0]
    assert btcli.acceptance(m, btcli.EMISSION, dict(LIM, last=99_600))["now"]              # its own pause, not two epochs
    assert not btcli.acceptance(m, 21, dict(LIM, last=99_600))["now"]


def test_the_freeze_before_an_epoch(m):
    m.params.tempo, m.last_epoch = 360, 100_000
    m.block = 100_349                                       # the next block is 10 before the epoch: still open
    assert btcli.acceptance(m, 21, LIM)["now"]
    m.block = 100_350
    got = btcli.acceptance(m, 21, LIM)
    assert (got["now"], got["from_block"]) == (False, 100_360) and "last 10 blocks" in got["why"][0]
    m.block = 100_340                                       # the pause ends inside the freeze of a later epoch
    assert btcli.acceptance(m, 21, dict(LIM, last=99_995))["from_block"] == 100_720
    m.block, m.pending_epoch = 100_100, 100_108             # an epoch the owner has asked for freezes until it runs
    assert btcli.acceptance(m, 21, LIM)["from_block"] == 100_108
    m.block, m.pending_epoch = 100_349, 100_355             # it runs shortly before the regular one, which then does not come
    assert btcli.acceptance(m, 21, LIM)["from_block"] == 100_355
    m.block = 100_354
    assert btcli.acceptance(m, 21, LIM)["now"]


def test_alpha_values_need_liquid_alpha_first(m):
    line = "btcli hparams set --netuid 5 --name alpha_low --value 0.6"
    m.params.liquid_alpha, m.params.yuma3 = False, True
    with pytest.raises(ValueError, match="only while liquid alpha is on"):
        settings(m, line)
    assert forecast(m, [("alpha_low", 40000)]).commands == []
    both = forecast(m, [("alpha_low", 40000), ("liquid_alpha", True)]).commands
    assert "liquid_alpha_enabled" in both[0] and "alpha_low" in both[1]
    m.params.liquid_alpha = True
    assert settings(m, line) == [("alpha_low", 39321)]


@pytest.mark.parametrize("mechanism", [0, 3])
def test_no_switch_of_the_consensus_while_weights_are_hidden(m, mechanism):
    m.params.tempo, m.last_epoch = 360, m.block - 50
    st = build_storage(m, [bytes([i]) * 32 for i in range(m.n)])
    null, yuma = (btcli.parse(["btcli hparams set --netuid %d --name epoch_consensus --value %s" % (m.netuid, x)]) for x in ("Null", "Yuma"))
    m.params.consensus_mode = "yuma"
    assert btcli.ask(FakeClient(st, m.block), m, null, "0xabc")["now"]
    st[C.netuid_key("TimelockedWeightCommits", m.netuid + 4096 * mechanism) + b"12345678" + struct.pack("<Q", 7)] = b"\x00"
    got = btcli.ask(FakeClient(st, m.block), m, null, "0xabc")
    assert (got["now"], got["from_block"]) == (False, None) and "wait to be revealed" in btcli.describe(got)
    assert btcli.ask(FakeClient(st, m.block), m, yuma, "0xabc")["now"]                      # no switch, nothing to refuse


def test_limits_are_read_from_the_chain(m, monkeypatch, capsys):
    pubs = [bytes([i]) * 32 for i in range(m.n)]
    st = build_storage(m, pubs)
    st[C.prefix("LastRateLimitedBlock") + b"\x01" + C.u16(m.netuid) + bytes([21])] = struct.pack("<Q", m.block - 5)
    client = FakeClient(st, m.block)
    assert btcli.limits(client, m.netuid, 21, "0xabc") == dict(LIM, last=m.block - 5)
    assert btcli.limits(client, m.netuid, 39, "0xabc") == LIM
    monkeypatch.setattr(cli, "_client", lambda args: client)
    line = ["btcli", "hparams", "set", "--netuid", str(m.netuid), "--name", "yuma3_enabled", "--value", "true"]
    assert cli.main(["forecast", "--epochs", "3"] + line) == 0
    out = capsys.readouterr().out
    assert "yuma3: False -> True" in out and "chain: refuses this until block" in out and "3 epochs ahead" in out
    assert cli.main(["forecast", "--format", "json", " ".join(line)]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["acceptance"]["now"] is False and d["commands"] == [" ".join(line)]


def test_the_command_forecasts_the_same_as_set(capsys):
    line = "btcli hparams set --netuid 27 --name yuma3_enabled --value true"
    assert cli.main(["forecast", "--snapshot", REAL, "--format", "json"] + line.split()) == 0
    a = json.loads(capsys.readouterr().out)
    assert cli.main(["forecast", "--snapshot", REAL, "--format", "json", "--set", "yuma3=on"]) == 0
    b = json.loads(capsys.readouterr().out)
    assert a["validators"] == b["validators"] and b["commands"] == [line]
    assert a["acceptance"] is None and any("not checked" in n for n in a["notes"])
    assert cli.main(["forecast", "--netuid", "5", "--snapshot", REAL] + line.split()) == 1
    assert cli.main(["forecast", "--set", "yuma3=on", "--snapshot", REAL] + line.split()) == 1


def test_a_preview_ends_with_the_command_that_makes_the_change(m):
    wanted = [("yuma3", True), ("consensus_mode", "null"), ("bonds_penalty", 30000), ("activity_cutoff", 700), ("emission_split", [0, 0, 1 / 3, 1 / 3, 1 / 3])]
    for name, value in wanted:
        (back, got), = btcli.parse([btcli.command_for(m, name, value)]).settings(m)
        assert back == name and (got == value or got == pytest.approx(value, abs=1e-6))
    assert btcli.command_for(m, "kappa", 40000) is None                                    # not the owner's to change
    assert btcli.command_for(m, "emission_split", [0, 0, 0.18, 0.31, 0.41]) is None        # the rest goes to other subnets
    fc = forecast(m, [("miners_share", 0.5)])
    assert len(fc.commands) == 1 and "--miner 50%" in fc.commands[0]
    assert np.allclose(btcli.parse(fc.commands).settings(m)[0][1], fc.after.emission_split)


def test_no_line_for_a_split_that_other_subnets_share_in(m):
    m.emission_split = [0, 0, 0.18, 0.36, 0.36]
    fc = forecast(m, [("miners_share", 0.3)])
    assert fc.commands == [] and any("no btcli line" in n for n in fc.notes)


def test_real_snapshot_has_what_the_command_needs():
    assert load_snapshot(REAL).netuid == 27
