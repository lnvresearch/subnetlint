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
