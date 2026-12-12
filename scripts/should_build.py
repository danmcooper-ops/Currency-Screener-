"""Decide whether a scheduled build should proceed.

    python scripts/should_build.py --tz America/New_York --hour 17

Writes `proceed=true|false` and a `reason=` line in GitHub Actions output
format, so the workflow can gate its steps with an `if:` rather than failing
the job — a deliberate skip is not an error and should not show a red X.

Two checks.

**Unpublished rates.** The model's spine is the ECB daily reference rate
series, so the question that matters is whether the ECB has rates newer than
the ones on the site. `--published` names the `manifest.json` of the last
publish (the workflow reads it from `pages-live`); its `run_date` is the date
of the rates that build scored. Nothing newer means nothing to score, which
covers TARGET holidays, weekends and the second of the two crons with one
rule and no holiday calendar. A missing or unreadable manifest does not gate:
a duplicate build republishes identical output, while a wrong skip loses a day.

The comparison is deliberately not with today's date. GitHub starts scheduled
runs hours late, and in December 2026 so late that they began the next
morning. A gate asking "is it past 17:00, with rates dated today?" then
rejected every run, and the site froze for a week while every run showed
green. A run that starts at 05:48 now publishes the previous day's rates,
under their own date.

An unreachable ECB also skips. `cache.fetch` answers a failed request with
the last good response, so a stale hit is reported as unreachable rather than
mistaken for a day on which nothing was published.

**The early cron.** GitHub cron is fixed-UTC, and 17:00 America/New_York is
21:00 UTC under EDT but 22:00 UTC under EST. Both crons are registered, so
under EST the first fires at 16:00. `--hour 17` skips runs in the hour before
17:00, leaving the day to the second cron. Any earlier start can only be a
late run from the day before, so it is not held back.
"""

import argparse
import json
import os
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from data import ecb_client


def emit(proceed, reason):
    """Write GitHub Actions outputs, and echo for the run log."""
    line_p = 'proceed=%s' % ('true' if proceed else 'false')
    line_r = 'reason=%s' % reason
    out = os.environ.get('GITHUB_OUTPUT')
    if out:
        with open(out, 'a', encoding='utf-8') as f:
            f.write(line_p + '\n' + line_r + '\n')
    print('%s  (%s)' % (line_p, reason))
    return 0


def published_date(path):
    """`run_date` from a published manifest.json, or None if unreadable."""
    try:
        with open(path, encoding='utf-8') as f:
            return date.fromisoformat(json.load(f)['run_date']).isoformat()
    except (OSError, ValueError, TypeError, KeyError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--tz', default='America/New_York',
                    help='IANA timezone the --hour check is evaluated in')
    ap.add_argument('--hour', type=int, default=None,
                    help='target local hour; runs starting in the hour before '
                         'it are skipped. Omit to disable the time check')
    ap.add_argument('--published', default=None,
                    help='manifest.json of the last publish; skip unless the '
                         'ECB has newer rates. Missing or invalid is ignored')
    ap.add_argument('--skip-freshness', action='store_true',
                    help='do not require new ECB rates')
    args = ap.parse_args(argv)

    try:
        tz = ZoneInfo(args.tz)
    except Exception:
        return emit(True, 'unknown timezone %r, not gating on time' % args.tz)

    now = datetime.now(tz)

    if args.hour is not None and now.hour == args.hour - 1:
        return emit(False, 'local time is %s in %s, just before %02d:00; '
                           'leaving it to the next cron'
                    % (now.strftime('%H:%M'), args.tz, args.hour))

    if args.skip_freshness:
        return emit(True, 'freshness check disabled')

    newest, error = newest_ecb_date()
    if newest is None:
        return emit(False, error)

    published = published_date(args.published) if args.published else None
    if published is not None and newest <= published:
        return emit(False, 'site already has the newest ECB rates (%s)'
                    % published)
    return emit(True, 'ECB published %s, site has %s; building'
                % (newest, published or 'no readable date'))


def newest_ecb_date():
    """(iso_date, None) for the ECB's newest rates, or (None, why not).

    Shared with scripts/check_site.py. A stale cache hit means the request
    failed, so it is an error here: its newest date says when this machine
    last reached the ECB, not what the ECB has published.
    """
    meta = {}
    per_eur = ecb_client.fetch_reference_rates(ttl_days=0.0, meta=meta)
    if not per_eur or meta.get('stale'):
        return None, 'ECB unreachable: %s' % (meta.get('error')
                                              or 'no usable response')
    usd = per_eur.get('USD') or {}
    if not usd:
        return None, 'ECB responded without a USD series'
    return max(usd), None


if __name__ == '__main__':
    raise SystemExit(main())
