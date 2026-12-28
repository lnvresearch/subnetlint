import json

import numpy as np
import pytest

from subnetlint.cli import main
from subnetlint.forecast import find_uid, forecast, load_weights, parse_setting, render_forecast, split_with_miners, with_weights
from subnetlint.model import save_snapshot
from subnetlint.sim import synthetic


@pytest.fixture
def m():
    return synthetic(seed=5)


def favour(m, uid):
    return {int(uid): 1.0}


def test_without_a_change_there_is_only_a_baseline(m):
    fc = forecast(m)
    assert fc.new is None and fc.block == m.block + m.params.tempo
    assert abs(fc.base.incentive.sum() - 1) < 1e-9


def test_same_weights_change_nothing(m):
    fc = forecast(m, uid=0, weights={int(u): float(m.weights[0, u]) for u in np.flatnonzero(m.weights[0])})
    assert np.abs(fc.new.incentive - fc.base.incentive).max() < 1e-4
    assert fc.new.validator_trust[0] == pytest.approx(fc.base.validator_trust[0], abs=1e-3)


def test_off_consensus_weights_cost_trust_and_later_dividends(m):
    worst = m.miners()[np.argmin(m.incentive[m.miners()])]
    one = forecast(m, uid=0, weights=favour(m, worst))
    many = forecast(m, uid=0, weights=favour(m, worst), epochs=30)
    assert one.new.validator_trust[0] < 0.1 < one.base.validator_trust[0]
    assert many.new.dividends[0] < one.new.dividends[0] < one.base.dividends[0]


def test_input_is_not_modified(m):
    before = m.weights.copy(), m.last_update.copy(), m.params.kappa
    forecast(m, [("kappa", 40000)], 0, favour(m, 20), epochs=3)
    assert (m.weights == before[0]).all() and (m.last_update == before[1]).all() and m.params.kappa == before[2]


@pytest.mark.parametrize("setup,text", [
    (lambda m: m.validator_permit.__setitem__(0, False), "no validator permit"),
    (lambda m: setattr(m.params, "stake_threshold", 1e9), "below the chain's threshold"),
    (lambda m: setattr(m.params, "min_allowed_weights", 8), "requires 8"),
    (lambda m: m.last_update.__setitem__(0, m.block - 40), "can set weights in 60 blocks"),
    (lambda m: setattr(m.params, "weights_version", 21706), "version_key below 21706"),
])
def test_reasons_the_chain_would_refuse_or_ignore(m, setup, text):
    setup(m)
    _, notes = with_weights(m, 0, {20: 1.0, 21: 1.0})
    assert any(text in n for n in notes), notes


def test_accepts_the_usual_weight_files(tmp_path):
    p = tmp_path / "w.json"
    for d in ({"uids": [3, 9], "weights": [1, 3]}, {"3": 1, "9": 3}, [[3, 1], [9, 3]]):
        p.write_text(json.dumps(d))
        assert load_weights(str(p)) == {3: 1.0, 9: 3.0}
    for bad in ('{"uids": [1], "weights": []}', '{"1": -1}', '{"1": NaN}', "[[1, 1], [1, 2]]", "7", '{"uids": [1]}', "x"):
        p.write_text(bad)
        with pytest.raises(ValueError):
            load_weights(str(p))


def test_settings_are_parsed_and_checked():
    assert parse_setting("kappa=0.5") == ("kappa", 32767)
    assert parse_setting("yuma3=on") == ("yuma3", True)
    assert parse_setting("consensus_mode=null") == ("consensus_mode", "null")
    for bad in ("kappa", "kappa=2", "yuma3=maybe", "tempo=5", "bonds_moving_avg=1000001", "activity_cutoff=-1"):
        with pytest.raises(ValueError):
            parse_setting(bad)


def test_find_uid(m):
    assert find_uid(m, "7") == 7 and find_uid(m, m.hotkeys[9]) == 9
    with pytest.raises(ValueError):
        find_uid(m, "999")


def test_cli(tmp_path, m, capsys):
    s, w = str(tmp_path / "s.json.gz"), tmp_path / "w.json"
    save_snapshot(m, s)
    w.write_text(json.dumps({"20": 1}))
    base = ["forecast", "--snapshot", s]
    assert main(base) == 0
    assert "next epoch around block" in capsys.readouterr().out
    assert main(base + ["--uid", "0", "--weights", str(w), "--min-vtrust", "0.5"]) == 2
    assert "is below 0.500" in capsys.readouterr().err
    assert main(base + ["--set", "yuma3=on", "--epochs", "5", "--format", "json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["epochs"] == 5 and d["changes"] == ["yuma3: False -> True"]
    assert sum(v["dividends"]["changed"] for v in d["validators"]) == pytest.approx(1, abs=1e-4)
    for wrong in (["--weights", str(w)], ["--min-vtrust", "1"], ["--set", "x=1"], ["--epochs", "0"], ["--uid", "0", "--weights", "none.json"]):
        assert main(base + wrong) == 1
        assert capsys.readouterr().err.startswith("error: ")


def test_fixture_is_registered(pytester):
    pytester.makepyfile("""
        def test_it(make_subnet, run_forecast):
            m = make_subnet(seed=1)
            assert run_forecast(m, uid=0, weights={20: 1.0}).new.validator_trust[0] < 0.2
    """)
    pytester.runpytest().assert_outcomes(passed=1)


def test_it_says_which_weights_cost_the_trust():
    m = synthetic(seed=2)
    uid, a, b = int(m.validators()[0]), int(m.miners()[-1]), int(m.miners()[0])
    fc = forecast(m, uid=uid, weights={a: 3.0, b: 1.0, uid: 5.0})          # a weight on oneself is not counted
    cut = fc.clipped()
    assert cut[0][0] == a and cut[0][1] == pytest.approx(0.75, abs=1e-4)
    assert sum(w - c for _, w, c in cut) == pytest.approx(1 - fc.new.validator_trust[uid], abs=1e-4)
    text = render_forecast(fc)
    assert "WEIGHTS ABOVE CONSENSUS" in text and fc.to_dict()["clipped"][0]["uid"] == a
    assert forecast(m).clipped() == [] and "WEIGHTS ABOVE" not in render_forecast(forecast(m))
    m.weights[m.validators()] = m.weights[uid]                             # everybody agrees: nothing to explain
    same = {int(j): float(m.weights[uid, j]) for j in np.flatnonzero(m.weights[uid])}
    assert "WEIGHTS ABOVE" not in render_forecast(forecast(m, uid=uid, weights=same))


def test_the_owner_votes_whatever_its_stake(m):
    m.params.stake_threshold, m.owner_uid = 1e9, 0
    assert not any("threshold" in n for n in with_weights(m, 0, {20: 1.0})[1])


@pytest.mark.parametrize("given,text", [
    ([("activity_cutoff", 50)], "1 to 50 epochs"), ([("activity_cutoff", 360 * 51)], "1 to 50 epochs"),
    ([("alpha_low", 60000), ("alpha_high", 50000)], "alpha_low"), ([("alpha_low", 100)], "alpha_low"),
])
def test_settings_the_chain_refuses_are_refused(m, given, text):
    with pytest.raises(ValueError, match=text):
        forecast(m, given)


@pytest.mark.parametrize("given,text", [
    ([("liquid_alpha", True)], "it needs yuma3 to be on"), ([("alpha_steepness", 5), ("yuma3", True)], "it needs liquid_alpha to be on"),
    ([("consensus_mode", "null"), ("kappa", 100)], "kappa changes nothing here: it needs Yuma consensus"),
])
def test_settings_without_effect_are_pointed_out(m, given, text):
    assert any(text in n for n in forecast(m, given).notes)
    assert not any("changes nothing" in n for n in forecast(m, [("liquid_alpha", True), ("yuma3", True)]).notes)


def test_new_weights_are_judged_under_the_new_settings(m):
    m.params.commit_reveal = True
    uid = int(m.validators()[np.argmin(m.stake[m.validators()])])
    fc = forecast(m, [("consensus_mode", "null")], uid=uid, weights=favour(m, m.miners()[-1]))
    assert any("not the highest-stake validator" in n for n in fc.notes) and fc.clipped() == []
    assert not any("commit-reveal" in n or "--current" in n for n in fc.notes)


def test_a_silent_validator_reaches_the_cutoff_in_a_longer_forecast(m):
    m.params.activity_cutoff = 5000
    m.last_epoch = m.block
    silent = int(m.validators()[1])
    m.last_update[:] = m.block - 20
    m.last_update[silent] = m.block - 4600
    assert forecast(m, epochs=1).base.active_stake[silent] > 0
    assert forecast(m, epochs=2).base.active_stake[silent] == 0
    assert forecast(m, epochs=9).base.active_stake[int(m.validators()[0])] > 0


def test_miners_with_a_permit_are_not_listed_as_validators(m):
    top = int(m.miners()[np.argmax(m.incentive[m.miners()])])
    m.owner_uids, m.validator_permit[top] = [], True
    m.weights[top], m.last_update[top] = 0, m.registered_at[top]
    listed = forecast(m).to_dict()["validators"]
    assert top not in [v["uid"] for v in listed] and sum(v["stake_share"] for v in listed) == pytest.approx(1, abs=1e-4)
    asked = forecast(m, uid=top, weights=favour(m, m.miners()[0])).to_dict()["validators"]
    assert top in [v["uid"] for v in asked]


def test_a_subnet_without_epochs():
    m = synthetic()
    m.params.tempo = 0
    with pytest.raises(ValueError, match="no epochs"):
        forecast(m)


def test_a_change_of_settings_is_summed_up(m):
    fc = forecast(m, [("kappa", 39321), ("yuma3", True)], epochs=20)
    d = fc.to_dict()
    assert fc.changes == ["kappa: 0.5 -> 0.6", "yuma3: False -> True"] and d["dividends_moved"] > 0
    assert "%.1f%% of dividends move" % (100 * d["dividends_moved"]) in render_forecast(fc)
    assert any("yuma3 is what the subnet has already" in n for n in forecast(m, [("yuma3", False)]).notes)


def test_settings_the_chain_or_the_user_cannot_mean(m):
    with pytest.raises(ValueError, match="bad value"):
        parse_setting("alpha_steepness=99999")                       # an i16 on chain
    assert parse_setting("alpha_low=0.025")[1] == 1639               # the lowest value the chain takes
    with pytest.raises(ValueError, match="twice: kappa"):
        forecast(m, [("kappa", 1), ("kappa", 2)])
    m.params.consensus_mode = m.params.alpha_low = m.params.alpha_high = None
    with pytest.raises(ValueError, match="before 0.3.0"):
        forecast(m, [("alpha_low", 20000)])


def test_min_vtrust_has_to_mean_something(m, tmp_path, capsys):
    p = str(tmp_path / "s.json.gz")
    save_snapshot(m, p)
    with pytest.raises(SystemExit) as ex:
        main(["forecast", "--snapshot", p, "--uid", "0", "--min-vtrust", "nan"])
    assert ex.value.code == 1
    assert main(["forecast", "--snapshot", p, "--uid", "0", "--min-vtrust", "0.5", "--set", "consensus_mode=null"]) == 1
    assert "Null consensus" in capsys.readouterr().err


def test_another_part_for_the_miners():
    assert split_with_miners([.76, 0, .18, .06, 0], .41) == pytest.approx([.35, 0, .18, .06, .41])           # out of the burned part
    assert split_with_miners([.1, .1, .2, .4, .2], .5) == pytest.approx([0, 0, .2 * 5 / 6, .4 * 5 / 6, .5])  # then recycled, then the rest
    assert split_with_miners([0, 0, .18, .41, .41], .3) == pytest.approx([.11, 0, .18, .41, .3])             # what they lose is burned
    for share in (0, .2, .41, 1):
        assert sum(split_with_miners([.1, .1, .2, .4, .2], share)) == pytest.approx(1)
    with pytest.raises(ValueError, match="at most 0.9"):
        split_with_miners([0, 0, .1, .4, .4], .95)


def test_the_miners_share_changes_pay_and_not_the_votes(m):
    m.emission_split, m.alpha_per_block = [.41, 0, .18, .41, 0], 1.0
    fc = forecast(m, [parse_setting("miners_share=0.41")])
    assert np.array_equal(fc.base.incentive, fc.new.incentive) and np.array_equal(fc.base.dividends, fc.new.dividends)
    d = fc.to_dict()
    json.dumps(d)
    paid = {x["uid"]: x["alpha_per_day"] for x in d["miners"]}
    top = int(np.argmax(fc.base.incentive))
    assert paid[top]["now"] == 0
    assert paid[top]["changed"] == pytest.approx(.41 * 7200 * fc.base.incentive[top], rel=1e-3)
    assert "all miners 0 -> 2,952" in render_forecast(fc)


def test_more_for_miners_where_nothing_is_left_to_take():
    assert split_with_miners([.59, 0, 0, 0, .41], .9) == pytest.approx([.1, 0, 0, 0, .9])
    assert split_with_miners([.59, 0, 0, 0, .41], 1.0) == pytest.approx([0, 0, 0, 0, 1])          # not a division by zero, whatever the rounding
    assert split_with_miners([.59 - 1e-12, 0, 0, 0, .41], 1.0)[2:4] == [0, 0]


def test_the_whole_split_can_be_set(m):
    """An owner who takes from miners rarely burns it, so the other parts can be given too."""
    m.emission_split, m.alpha_per_block = [0.0, 0.0, 0.18, 0.41, 0.41], 1.0
    fc = forecast(m, [parse_setting("emission_split=0,0,0.33,0.34,0.33")])
    assert fc.after.emission_split == [0, 0, .33, .34, .33] and (fc.new.incentive == fc.base.incentive).all()
    d = fc.to_dict()
    assert d["changes"] == ["emission: owner 18% -> 33%, validators 41% -> 34%, miners 41% -> 33%"]
    assert (d["alpha_per_day_changed"]["miners"], d["alpha_per_day_changed"]["validators"]) == (2376.0, 2448.0)
    assert any("no more than root's share" in n for n in d["notes"]) and not any("burned" in n for n in d["notes"])
    assert any("counted as burned" in n for n in forecast(m, [("miners_share", .33)]).notes)
    assert not any("counted as burned" in n for n in forecast(m, [("miners_share", .5)]).notes)
    assert any("4% of the emission is not in the split" in n for n in forecast(m, [parse_setting("emission_split=0,0,0.18,0.41,0.37")]).notes)
    for bad in ("0,0,0.4,0.2,0.4", "0,0,0.1,0.6,0.3"):
        with pytest.raises(ValueError, match="at most 33%"):
            forecast(m, [parse_setting("emission_split=" + bad)])
    for bad in ("0.41", "0,0,0.5,0.5,0.5", "0,0,0.18,0.41,x", "0,0,-0.1,0.5,0.6", "nan,0,0,0,1"):
        with pytest.raises(ValueError, match="five numbers"):
            parse_setting("emission_split=" + bad)
    with pytest.raises(ValueError, match="set one of them"):
        forecast(m, [("miners_share", .3), ("emission_split", [0, 0, .33, .34, .33])])


def test_the_miners_share_needs_a_known_split(m):
    m.emission_split = None
    with pytest.raises(ValueError):
        forecast(m, [("miners_share", .41)])
