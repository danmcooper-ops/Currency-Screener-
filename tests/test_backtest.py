"""The backtest's snapshot loading and window selection, offline."""

import json
from datetime import date

import pytest

from scripts import backtest as bt


def _payload(day, score=50.0):
    return {'date': day, 'results': [{'code': 'JPY', 'rating': 'LONG',
                                      '_composite_score': score,
                                      'nominal_carry': 0.0}]}


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding='utf-8')


def test_loads_the_history_layout_oldest_first(tmp_path):
    for day in ('2026-11-03', '2026-11-02'):
        _write(tmp_path / day / 'results.json', _payload(day))
        _write(tmp_path / day / 'manifest.json', {'run_date': day})
    (tmp_path / '2026-11-04').mkdir()
    _write(tmp_path / 'notes' / 'results.json', _payload('2026-11-05'))
    assert [s[0] for s in bt.load_snapshots(str(tmp_path))] == [
        date(2026, 11, 2), date(2026, 11, 3)]


def test_loads_the_output_layout_and_counts_a_date_once(tmp_path):
    _write(tmp_path / 'results_2026-11-02.json', _payload('2026-11-02'))
    _write(tmp_path / '2026-11-02' / 'results.json', _payload('2026-11-02'))
    (tmp_path / 'results_2026-11-03.json').write_text('{', encoding='utf-8')
    assert len(bt.load_snapshots(str(tmp_path))) == 1


@pytest.mark.parametrize('newest,used', [('2026-12-01', 0), ('2026-12-02', 1)])
def test_a_window_needs_rates_up_to_its_end(newest, used):
    """With stale rates the end price would come from inside the window."""
    snaps = [(date(2026, 11, 2), _payload('2026-11-02'), 'p')]
    spot = {'JPY': [('2026-11-02', 1.0), (newest, 1.1)]}
    by_signal, by_rating, n = bt.analyze(snaps, spot, 30)
    assert n == used
    if used:
        assert by_rating['LONG'] == [pytest.approx(0.1)]
        assert by_signal['_composite_score'] == [(50.0, pytest.approx(0.1))]


def test_default_folder_is_the_daily_checks_history(monkeypatch, tmp_path,
                                                    capsys):
    monkeypatch.setenv('CURRENCY_CHECK_HOME', str(tmp_path))
    _write(tmp_path / 'history' / '2026-11-02' / 'results.json',
           _payload('2026-11-02'))
    monkeypatch.setattr(bt.ecb_client, 'fetch_reference_rates', lambda: None)
    assert bt.main([]) == 2
    assert 'Loaded 1 snapshot(s)' in capsys.readouterr().out
