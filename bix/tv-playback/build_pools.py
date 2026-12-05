"""Builds the per-category video pools in pools.json.

For each category: YouTube searches (yt-dlp, flat: IDs only) give candidates; each
candidate's formats are checked with yt-dlp (no download) against the category's
criteria, and its SponsorBlock segments (SB_CATEGORIES) are fetched from the public
SponsorBlock API (video ID only, no user data). start_s is chosen so the first
segment falls inside a run of RUN_S seconds (with 20 s of play before it).

Usage: ~/.venvs/playwright/bin/python -I bix/tv-playback/build_pools.py [--per-category 10]
Existing pool entries are kept; new ones are added until each pool has enough.
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness.common import HERE, log  # noqa: E402

YTDLP = str(Path.home() / '.venvs' / 'yt-dlp' / 'bin' / 'yt-dlp')
POOLS_FILE = HERE / 'pools.json'
RUN_S = 300
# The categories the account skips automatically (Matt, 2026-12-05); the harness scores exactly these.
SB_CATEGORIES = ['sponsor', 'selfpromo', 'interaction', 'intro', 'outro']
LEAD_S = 20  # play this long before the first segment

CATEGORIES = {
    'talk-1080p30': {
        'what': 'a person talking (talk, explainer, interview); best video 1080p, <= 30 fps',
        'height': (1080, 1080), 'fps': (29, 31), 'min_duration': 360,
        'queries': ['tech explainer video sponsored 1080p', 'talking head youtuber sponsor segment', 'interview podcast clip sponsored',
                    'commentary video essay sponsor', 'science explainer sponsored by', 'history explained sponsored'],
    },
    'game-1080p60': {
        'what': 'game capture; best video 1080p, 60 fps',
        'height': (1080, 1080), 'fps': (50, 61), 'min_duration': 360,
        'queries': ['lets play 1080p60 sponsored', 'gameplay commentary sponsor 1080p 60fps', 'minecraft lets play episode',
                    'speedrun explained 60fps', 'game review gameplay 60fps sponsor', 'indie game lets play part 1'],
    },
    '4k-source': {
        'what': 'a 2160p source (any frame rate)',
        'height': (2160, 4320), 'fps': (23, 61), 'min_duration': 360,
        'queries': ['4k tech review sponsored', 'smartphone review 4k', 'camera review 4k sponsor', 'travel vlog 4k sponsored',
                    'pc build 4k sponsored', 'laptop review 4k'],
    },
    'film-24fps': {
        'what': 'film-like content at 24 fps (short film, film essay, cinematic); best video >= 1080p',
        'height': (1080, 4320), 'fps': (23, 25.5), 'min_duration': 360,
        'queries': ['short film sponsored', 'film essay video', 'cinematic travel film', 'video essay cinema analysis sponsor',
                    'corridor crew vfx', 'documentary short film'],
    },
    'long-soak': {
        'what': 'longer than 1 h; best video >= 1080p',
        'height': (1080, 4320), 'fps': (23, 61), 'min_duration': 3600,
        'queries': ['podcast full episode sponsored', 'full documentary 2 hours', 'long video essay 1 hour', 'podcast episode 1080p',
                    'tech podcast full episode', 'interview full episode 2 hours'],
    },
}


def sponsor_segments(video_id: str) -> list[dict]:
    url = ('https://sponsor.ajay.app/api/skipSegments?videoID=' + urllib.parse.quote(video_id)
           + '&categories=' + urllib.parse.quote(json.dumps(SB_CATEGORIES)))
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


def search(query: str, n: int = 12) -> list[str]:
    proc = subprocess.run([YTDLP, '--no-warnings', '-q', '--flat-playlist', '--print', '%(id)s', f'ytsearch{n}:{query}'],
                          capture_output=True, text=True, timeout=120)
    return [l.strip() for l in proc.stdout.splitlines() if len(l.strip()) == 11]


def formats(video_id: str) -> dict | None:
    proc = subprocess.run([YTDLP, '--no-warnings', '-q', '-J', f'https://www.youtube.com/watch?v={video_id}'],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        log('WARNING', f'{video_id}: yt-dlp failed: {proc.stderr.strip()[:160]}')
        return None
    info = json.loads(proc.stdout)
    vids = [f for f in info.get('formats', []) if f.get('vcodec') not in (None, 'none') and f.get('height')]
    if not vids or info.get('is_live') or info.get('live_status') not in (None, 'not_live'):
        return None
    best = max(vids, key=lambda f: (f['height'], f.get('fps') or 0))
    return {'title': (info.get('title') or '')[:80], 'duration': info.get('duration'), 'height': best['height'],
            'fps': best.get('fps'), 'codecs': sorted({(f.get('vcodec') or '').split('.')[0] for f in vids})}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--per-category', type=int, default=10)
    ap.add_argument('--with-segments', type=int, default=4, help='minimum entries with a segment the run reaches')
    args = ap.parse_args()
    pools = json.loads(POOLS_FILE.read_text()) if POOLS_FILE.exists() else {}
    seen = {e['id'] for pool in pools.values() for e in pool['videos']}
    for cat, spec in CATEGORIES.items():
        pool = pools.setdefault(cat, {'what': spec['what'], 'videos': []})
        for query in spec['queries']:
            with_seg = sum(1 for e in pool['videos'] if e['segments_in_run'])
            if (len(pool['videos']) >= args.per_category and with_seg >= args.with_segments) or len(pool['videos']) >= 16:
                break
            for vid in search(query):
                if vid in seen:
                    continue
                seen.add(vid)
                with_seg = sum(1 for e in pool['videos'] if e['segments_in_run'])
                if (len(pool['videos']) >= args.per_category and with_seg >= args.with_segments) or len(pool['videos']) >= 16:
                    break
                segs = sponsor_segments(vid)
                # Plain videos only while there is room beside the segment-bearing ones still needed.
                room_for_plain = args.per_category - len(pool['videos']) > max(0, args.with_segments - with_seg)
                if not segs and not room_for_plain:
                    continue
                meta = formats(vid)
                time.sleep(1)
                if not meta:
                    continue
                lo, hi = spec['height']
                flo, fhi = spec['fps']
                if not (lo <= meta['height'] <= hi and flo <= (meta['fps'] or 0) <= fhi
                        and (meta['duration'] or 0) >= spec['min_duration']):
                    continue
                first = next((s for s in segs if s['start'] > 5), segs[0] if segs else None)
                start_s = max(1.0, round(first['start'] - LEAD_S)) if first else 1.0
                if cat == 'long-soak' and not first:
                    start_s = 1800.0  # well into the video, away from intros
                window_end = start_s + RUN_S - 10
                in_run = [s for s in segs if start_s <= s['start'] < window_end and s['end'] <= meta['duration']]
                pool['videos'].append({'id': vid, **meta, 'start_s': start_s, 'segments': segs,
                                       'segments_in_run': len(in_run), 'checked_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
                log('INFO', f'{cat}: + {vid} {meta["height"]}p{meta["fps"]} {meta["duration"]}s segments_in_run={len(in_run)}')
                POOLS_FILE.write_text(json.dumps(pools, indent=1) + '\n')
        n = len(pool['videos'])
        ws = sum(1 for e in pool['videos'] if e['segments_in_run'])
        log('INFO' if n >= 8 and ws >= 3 else 'WARNING', f'{cat}: {n} videos, {ws} with a segment in the run window')
    POOLS_FILE.write_text(json.dumps(pools, indent=1) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
