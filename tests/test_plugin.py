from pathlib import Path


def test_plugin_fixtures_available(pytester):
    pytester.makepyfile("""
        def test_it(make_subnet, lint_subnet, run_yuma):
            m = make_subnet(scenarios=["whale"])
            rep = lint_subnet(m)
            assert any(f.code == "SL101" for f in rep.findings)
            r = run_yuma(m.weights, m.stake, m.validator_permit)
            assert abs(r.incentive.sum() - 1) < 1e-9

        def test_snapshot_skipped_without_option(chain_snapshot):
            pass
    """)
    res = pytester.runpytest()
    res.assert_outcomes(passed=1, skipped=1)


def test_subnet_template_example(pytester):
    example = Path(__file__).resolve().parents[1] / "examples" / "subnet-template" / "test_subnetlint.py"
    copy = pytester.mkdir("tests") / example.name
    copy.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
    pytester.runpytest().assert_outcomes(skipped=2)            # not inside a template checkout

    reward = pytester.path / "template" / "validator" / "reward.py"
    reward.parent.mkdir(parents=True)
    reward.write_text("import bittensor as bt\nimport numpy as np\n\n\n"
                      "def get_rewards(self, query, responses):\n"
                      "    bt.logging.info('scoring')\n"
                      "    return np.array([float(r == query * 2) for r in responses])\n", encoding="utf-8")
    pytester.runpytest().assert_outcomes(passed=2)
