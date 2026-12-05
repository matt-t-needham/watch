"""Video pools (pools.json, built by build_pools.py) and the log of IDs already played on the TV.

Anything in the pipeline may cache a video it has seen (WebView HTTP cache, Shaka, the
in-app Node server, watch-proxy, YouTube's edge), so a run plays an ID the TV has never
played unless a repeat is asked for. Every ID pressed is appended to results/used-ids.jsonl.
"""

import json
import re

from .common import HERE, RESULTS_DIR, utc_now

POOLS_FILE = HERE / 'pools.json'
USED_FILE = RESULTS_DIR / 'used-ids.jsonl'
ID_RE = re.compile(r'[A-Za-z0-9_-]{11}')


class PoolError(RuntimeError):
    pass


def load_pools() -> dict:
    if not POOLS_FILE.exists():
        raise PoolError(f'no {POOLS_FILE}; run build_pools.py first')
    return json.loads(POOLS_FILE.read_text())


def used_ids() -> set[str]:
    if not USED_FILE.exists():
        return set()
    return {json.loads(line)['id'] for line in USED_FILE.read_text().splitlines() if line.strip()}


def mark_used(video_id: str, category: str, label: str, run_dir: str) -> None:
    USED_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(USED_FILE, 'a') as fh:
        fh.write(json.dumps({'id': video_id, 'category': category, 'label': label, 'run': run_dir,
                             'utc': utc_now().isoformat(timespec='seconds')}) + '\n')


def entry_for(video_id: str) -> tuple[str, dict] | None:
    for cat, pool in load_pools().items():
        for e in pool['videos']:
            if e['id'] == video_id:
                return cat, e
    return None


def pick(category: str) -> dict:
    """The next fresh entry of the category: ones with a SponsorBlock segment in the run window first."""
    pools = load_pools()
    if category not in pools:
        raise PoolError(f'unknown category {category!r}; pools.json has: {", ".join(pools)}')
    used = used_ids()
    fresh = [e for e in pools[category]['videos'] if e['id'] not in used]
    if not fresh:
        raise PoolError(f'every video in the {category} pool has been played; extend it with build_pools.py --per-category N')
    fresh.sort(key=lambda e: 0 if e.get('segments_in_run') else 1)  # stable: keeps pool order within each group
    return fresh[0]


def remaining() -> dict[str, dict[str, int]]:
    used = used_ids()
    return {cat: {'fresh': sum(e['id'] not in used for e in p['videos']),
                  'fresh_with_segment': sum(e['id'] not in used and bool(e.get('segments_in_run')) for e in p['videos'])}
            for cat, p in load_pools().items()}
