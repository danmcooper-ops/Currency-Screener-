"""The build entry point, offline: what date a run is published under."""

import json

from scripts import analyze_currencies as ac


def test_run_is_dated_by_its_rates_not_the_clock(monkeypatch, tmp_path):
    """Actions runs in UTC, hours late: an evening build of Friday's rates was
    stamped Saturday, and the daily check reads that date as the rates' day."""
    monkeypatch.setattr(ac.ecb_client, 'fetch_reference_rates',
                        lambda **kw: {'USD': {'2026-12-03': 1.08,
                                              '2026-12-04': 1.09}})
    monkeypatch.setattr(ac.bis_client, 'fetch_reer', lambda **kw: {})
    monkeypatch.setattr(ac.bis_client, 'fetch_policy_rates', lambda **kw: {})
    assert ac.main(['--output-dir', str(tmp_path), '--no-macro']) == 0
    payload = json.loads((tmp_path / 'results_2026-12-04.json').read_text())
    assert payload['date'] == payload['provenance']['run_date'] == '2026-12-04'
    assert (tmp_path / 'currency_screener_2026-12-04.html').is_file()
