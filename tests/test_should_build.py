"""The scheduled-build gate.

Offline: the ECB fetch is stubbed. The cases that matter are the ones that
decide whether a weekday run happens at all, and the failure modes are
asymmetric — wrongly proceeding republishes identical output, wrongly skipping
leaves the site stale behind a green run.
"""

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import should_build

NY = ZoneInfo('America/New_York')


@pytest.fixture
def run(monkeypatch, capsys, tmp_path):
    """Invoke main() with a pinned clock, a stubbed ECB and a published site.

    Offsets are days from the pinned today; `published=None` means no manifest.
    """
    def _run(local_hour=17, ecb_offset_days=0, ecb=True, argv=None,
             published=-1, stale=False):
        now = datetime.now(NY).replace(hour=local_hour, minute=15)

        class FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        monkeypatch.setattr(should_build, 'datetime', FrozenDateTime)

        def fake_fetch(*a, **kw):
            if stale:
                kw['meta'].update(stale=True, error='CERTIFICATE_VERIFY_FAILED')
            if not ecb:
                return None
            day = (now.date() + timedelta(days=ecb_offset_days)).isoformat()
            return {'USD': {day: 1.15}}

        monkeypatch.setattr(should_build.ecb_client,
                            'fetch_reference_rates', fake_fetch)
        path = tmp_path / 'published.json'
        if published is not None:
            path.write_text(json.dumps({'run_date': (
                now.date() + timedelta(days=published)).isoformat()}))
        should_build.main(argv if argv is not None
                          else ['--tz', 'America/New_York', '--hour', '17',
                                '--published', str(path)])
        return capsys.readouterr().out
    return _run


def test_proceeds_at_the_target_hour_with_todays_rates(run):
    assert 'proceed=true' in run(local_hour=17, ecb_offset_days=0)


def test_skips_before_the_target_hour(run):
    """The EDT-side cron lands at 16:00 under EST."""
    out = run(local_hour=16)
    assert 'proceed=false' in out
    assert 'just before 17:00' in out


@pytest.mark.parametrize('local_hour', [18, 19, 20, 23])
def test_proceeds_when_the_cron_starts_late(run, local_hour):
    """GitHub delays scheduled runs by hours; a late run must still build.

    Requiring the exact target hour dropped every run from 2026-08-26 on.
    """
    assert 'proceed=true' in run(local_hour=local_hour, ecb_offset_days=0)


@pytest.mark.parametrize('local_hour', [0, 1, 5, 6, 15])
def test_a_run_delayed_to_the_next_day_still_publishes(run, local_hour):
    """2026-12-07 to 12-10: every run started the next morning and was dropped
    as 'before 17:00', with the previous day's rates still unpublished."""
    assert 'proceed=true' in run(local_hour=local_hour, ecb_offset_days=-1,
                                 published=-2)


@pytest.mark.parametrize('local_hour', [5, 18])
def test_skips_when_the_site_already_has_the_newest_rates(run, local_hour):
    """The second cron of the day, or a TARGET holiday."""
    out = run(local_hour=local_hour, ecb_offset_days=-1, published=-1)
    assert 'proceed=false' in out
    assert 'already has the newest ECB rates' in out


def test_missing_manifest_does_not_gate(run):
    """No pages-live branch yet, or a failed fetch: build rather than skip."""
    assert 'proceed=true' in run(published=None)


@pytest.mark.parametrize('text', ['', '[]', '{}', '{"run_date": null}',
                                  '{"run_date": "soon"}'])
def test_unreadable_manifest_has_no_date(tmp_path, text):
    p = tmp_path / 'm.json'
    p.write_text(text)
    assert should_build.published_date(str(p)) is None


def test_a_stale_cache_hit_is_unreachable_not_a_holiday(run):
    """cache.fetch serves the last good body when the request fails."""
    out = run(stale=True)
    assert 'proceed=false' in out
    assert 'ECB unreachable: CERTIFICATE_VERIFY_FAILED' in out


def test_skips_when_ecb_is_unreachable(run):
    out = run(local_hour=17, ecb=False)
    assert 'proceed=false' in out
    assert 'ECB unreachable' in out


def test_skip_freshness_flag_bypasses_the_data_check(run):
    out = run(local_hour=17, ecb_offset_days=-30,
              argv=['--hour', '17', '--skip-freshness'])
    assert 'proceed=true' in out


def test_omitting_hour_disables_the_time_check(run):
    out = run(local_hour=16, ecb_offset_days=0, argv=[])
    assert 'proceed=true' in out


def test_unknown_timezone_fails_open(run):
    """A bad tz must not silently suppress every build."""
    out = run(argv=['--tz', 'Not/AZone', '--hour', '17'])
    assert 'proceed=true' in out


def test_writes_github_output_file(monkeypatch, tmp_path, run):
    out_file = tmp_path / 'gho.txt'
    monkeypatch.setenv('GITHUB_OUTPUT', str(out_file))
    run(local_hour=17, ecb_offset_days=0)
    written = out_file.read_text()
    assert 'proceed=true' in written
    assert written.count('\n') == 2      # exactly proceed= and reason=
    assert 'reason=' in written
