"""SponsorBlock: segments from the public API, and scoring the app's skips against them."""

import json
import re
import urllib.error
import urllib.parse
import urllib.request

# The categories the account skips automatically (Matt, 2026-12-05). The pass criterion uses exactly these.
SKIPPED = ['sponsor', 'selfpromo', 'interaction', 'intro', 'outro']
# Categories that must never be skipped; fetched so a wrong skip can be named.
NOT_SKIPPED = ['preview', 'filler', 'music_offtopic']

LAND_TOLERANCE_S = 1.0  # PLAN.md: lands within 1 s of the segment end
SKIP_MIN_S = 2.0  # a forward seek longer than this is treated as a skip

LOG_RE = re.compile(r'sponsorblock: skipping (\S+) from ([\d.]+)s to ([\d.]+)s')
SEGMENTS_LOG_RE = re.compile(r'sponsorblock: (\d+) segments for categories (\S+)')


def fetch_segments(video_id: str, categories: list[str]) -> list[dict]:
    """Skip segments for the video (video ID only; no user data). A 404 means none."""
    url = ('https://sponsor.ajay.app/api/skipSegments?videoID=' + urllib.parse.quote(video_id)
           + '&categories=' + urllib.parse.quote(json.dumps(categories)))
    req = urllib.request.Request(url, headers={'User-Agent': 'tv-playback-harness'})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return []
        raise
    return sorted(({'category': s['category'], 'start': round(s['segment'][0], 2), 'end': round(s['segment'][1], 2)}
                   for s in data if s.get('actionType', 'skip') == 'skip'), key=lambda s: s['start'])


def find_skips(samples: list[dict], events: list[dict]) -> list[dict]:
    """Forward seeks of more than SKIP_MIN_S, from the element's seeking events (ct = the target).

    The position before the seek is the last 1 s sample before it, advanced by the time since.
    """
    timed = [s for s in samples if s.get('ct') is not None and s.get('tv_ms')]
    skips = []
    for e in sorted(events, key=lambda e: e['t']):
        if e['type'] != 'video-seeking' or e.get('ct') is None:
            continue
        before = [s for s in timed if s['tv_ms'] <= e['t']]
        if not before:
            continue
        prev = before[-1]
        advance = 0 if prev.get('paused') else (e['t'] - prev['tv_ms']) / 1000 * (prev.get('rate') or 1)
        frm = prev['ct'] + max(0.0, min(advance, 1.5))
        if e['ct'] - frm > SKIP_MIN_S:
            skips.append({'from': round(frm, 2), 'to': round(e['ct'], 2), 'tv_ms': e['t']})
    return skips


def score_sponsorblock(segments: list[dict], wrong: list[dict], samples: list[dict], skips: list[dict],
                       console: list[str], played_from: float | None, played_to: float | None) -> dict:
    """Every SKIPPED-category segment the run reaches is skipped, landing within 1 s of its end; nothing else is."""
    result: dict = {'segments_total': len(segments), 'reached': [], 'missed': [], 'bad_landing': [], 'extra_skips': [],
                    'wrong_category_skips': [], 'log_skips': [], 'log_disagrees': [], 'app_segment_counts': []}
    for line in console:
        m = LOG_RE.search(line)
        if m:
            result['log_skips'].append({'category': m.group(1), 'start': float(m.group(2)), 'end': float(m.group(3))})
        m = SEGMENTS_LOG_RE.search(line)
        if m:
            result['app_segment_counts'].append({'segments': int(m.group(1)), 'categories': m.group(2)})
    if played_from is None or played_to is None:
        result['verdict'] = 'n/a (no playback)'
        return result
    matched_skips = set()
    for seg in segments:
        if not (played_from - 0.5 <= seg['start'] < played_to) or seg['end'] - seg['start'] < 1:
            continue
        result['reached'].append(seg)
        hit = next((i for i, s in enumerate(skips) if seg['start'] - 1.5 <= s['from'] <= seg['end']
                    and s['to'] > seg['start']), None)
        if hit is None:
            # Watched through (or never reached the segment start in time) without a skip.
            result['missed'].append(seg)
            continue
        matched_skips.add(hit)
        landing = skips[hit]['to'] - seg['end']
        if not (-0.5 <= landing <= LAND_TOLERANCE_S + 0.05):
            result['bad_landing'].append({**seg, 'landed_at': skips[hit]['to'], 'off_by_s': round(landing, 2)})
        if not any(abs(l['start'] - seg['start']) < 1 and abs(l['end'] - seg['end']) < 1 for l in result['log_skips']):
            result['log_disagrees'].append({**seg, 'why': 'skip seen but no matching PLAYBACK sponsorblock log line'})
    for i, s in enumerate(skips):
        if i in matched_skips:
            continue
        bad = next((w for w in wrong if w['start'] - 1.5 <= s['from'] <= w['end']), None)
        if bad:
            result['wrong_category_skips'].append({**s, 'category': bad['category']})
        else:
            result['extra_skips'].append(s)
    ok = not (result['missed'] or result['bad_landing'] or result['extra_skips'] or result['wrong_category_skips'])
    n = len(result['reached'])
    result['verdict'] = ('n/a (no segment in the run)' if n == 0 and ok else
                         f'{n - len(result["missed"]) - len(result["bad_landing"])}/{n} ok' + ('' if ok else ' FAIL'))
    result['ok'] = ok
    return result
