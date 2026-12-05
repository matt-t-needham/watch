"""Scores one run's timeline against PLAN.md's pass criteria."""

import re

from .sponsorblock import find_skips, score_sponsorblock

# PLAN.md pass criteria.
MAX_STALLS = 0
MAX_REBUFFER_S = 1.0
MAX_JUMP_S = 0.5
MAX_DROPPED_PCT = 0.5
MAX_STARTUP_S = 8.0
HW_CODECS = ('avc1', 'avc3', 'vp09', 'vp9', 'hev1', 'hvc1')  # Shield: H.264, VP9, HEVC in hardware; no AV1

# A freeze the harness sees itself: the clock or the picture standing still while playing.
FREEZE_MIN_S = 1.5

SPONSOR_RE = re.compile(r'sponsorblock: skipping \S+ from ([\d.]+)s to ([\d.]+)s')


def codec_family(codec: str | None) -> str:
    return (codec or '').split('.')[0].lower()


def score(samples: list[dict], events: list[dict], console: list[str], press_host_t: float,
          first_frame_host_t: float | None, planned_s: float, sb_segments: list[dict] | None = None,
          sb_wrong: list[dict] | None = None) -> dict:
    """sb_segments: SponsorBlock segments of the skipped categories; sb_wrong: those of categories never
    skipped. None means the API could not be asked, and the SponsorBlock criterion is reported as unknown."""
    reasons: list[str] = []
    playing = [s for s in samples if s.get('ct') is not None]
    first_frame_tv = None
    if first_frame_host_t is not None and playing:
        # Samples after the first frame; tv_ms gives sub-poll timing on the TV's own clock.
        first_frame_tv = next((s['tv_ms'] for s in playing if s['host_t'] >= first_frame_host_t), None)
    after = [s for s in playing if first_frame_tv is not None and s['tv_ms'] >= first_frame_tv]

    # Startup.
    startup = None if first_frame_host_t is None else round(first_frame_host_t - press_host_t, 2)
    if startup is None:
        reasons.append('no first frame: playback never started')
    elif startup >= MAX_STARTUP_S:
        reasons.append(f'startup {startup}s >= {MAX_STARTUP_S}s')

    # SponsorBlock skips: jumps onto a skipped segment's end are the app working, not a fault.
    skip_ends = [float(m.group(2)) for line in console for m in [SPONSOR_RE.search(line)] if m]
    skip_ends += [seg['end'] for seg in sb_segments or []]

    # Jumps and harness-seen freezes from consecutive samples (TV clock).
    jumps, backwards, freezes = [], [], []
    max_jump = 0.0
    freeze_start = None
    for prev, cur in zip(after, after[1:]):
        dt = (cur['tv_ms'] - prev['tv_ms']) / 1000
        if dt <= 0:
            continue
        dct = cur['ct'] - prev['ct']
        expected = dt * (prev.get('rate') or 1) if not prev.get('paused') else 0
        dev = dct - expected
        if cur.get('ended') or prev.get('ended'):
            continue
        if dct < -0.05:
            if not any(abs(cur['ct'] - e) < 2 for e in skip_ends):
                backwards.append({'at_ct': round(prev['ct'], 2), 'step_s': round(dct, 2)})
        elif dev > MAX_JUMP_S:
            if any(abs(cur['ct'] - e) < 3 for e in skip_ends):
                continue
            jumps.append({'at_ct': round(prev['ct'], 2), 'step_s': round(dev, 2)})
        max_jump = max(max_jump, dev if dct >= -0.05 else abs(dct))
        # Freeze: not paused by the viewer (the harness never pauses), clock or picture still.
        frames_still = cur.get('total') is not None and cur.get('total') == prev.get('total')
        clock_still = abs(dct) < 0.05
        if (clock_still or frames_still) and not cur.get('ended'):
            freeze_start = freeze_start or prev
        else:
            if freeze_start is not None:
                length = (prev['tv_ms'] - freeze_start['tv_ms']) / 1000 + dt
                if length >= FREEZE_MIN_S:
                    freezes.append({'at_ct': round(freeze_start['ct'], 2), 'length_s': round(length, 1)})
            freeze_start = None
    if freeze_start is not None and after:
        length = (after[-1]['tv_ms'] - freeze_start['tv_ms']) / 1000
        if length >= FREEZE_MIN_S:
            freezes.append({'at_ct': round(freeze_start['ct'], 2), 'length_s': round(length, 1), 'until_end': True})

    if jumps:
        reasons.append(f'{len(jumps)} forward jump(s) > {MAX_JUMP_S}s (largest {max(j["step_s"] for j in jumps)}s)')
    if backwards:
        reasons.append(f'{len(backwards)} backwards step(s)')

    # Stalls: Shaka buffering episodes and stall detections after the first frame.
    buffering_on = [e for e in events if e['type'] == 'buffering' and e.get('on')
                    and first_frame_tv is not None and e['t'] > first_frame_tv]
    shaka_stalls = 0
    rebuffer = None
    with_shaka = [s for s in after if s.get('shaka')]
    if with_shaka:
        shaka_stalls = (with_shaka[-1]['shaka'].get('stallsDetected') or 0) - (with_shaka[0]['shaka'].get('stallsDetected') or 0)
        rebuffer = round((with_shaka[-1]['shaka'].get('bufferingTime') or 0) - (with_shaka[0]['shaka'].get('bufferingTime') or 0), 2)
    stalls = len(buffering_on) + shaka_stalls
    if stalls > MAX_STALLS:
        reasons.append(f'{stalls} stall(s): {len(buffering_on)} buffering episode(s), {shaka_stalls} Shaka stall detection(s)')
    if freezes:
        reasons.append(f'{len(freezes)} freeze(s) >= {FREEZE_MIN_S}s seen by the harness (longest {max(f["length_s"] for f in freezes)}s)')
    if rebuffer is not None and rebuffer >= MAX_REBUFFER_S:
        reasons.append(f'rebuffering {rebuffer}s >= {MAX_REBUFFER_S}s')

    # Screensaver (Daydream) during playback: the app did not keep the screen awake.
    screensavers = [e for e in events if e['type'] == 'screensaver']
    if screensavers:
        reasons.append(f'screensaver during playback ({len(screensavers)}x, first at {screensavers[0].get("ct")}s)')

    # Unasked pauses (the harness sends no input after the press).
    pauses = [e for e in events if e['type'] == 'video-pause' and first_frame_tv is not None and e['t'] > first_frame_tv]
    if pauses:
        reasons.append(f'{len(pauses)} pause(s) without input')

    # Dropped frames over the measured span.
    dropped_pct = None
    with_q = [s for s in after if s.get('total') is not None]
    if len(with_q) >= 2:
        decoded = with_q[-1]['total'] - with_q[0]['total']
        dropped = with_q[-1]['dropped'] - with_q[0]['dropped']
        if decoded < 0 or dropped < 0:
            # The player was rebuilt mid-run (a recovery reload resets the counters).
            decoded = sum(max(0, b['total'] - a['total']) for a, b in zip(with_q, with_q[1:]))
            dropped = sum(max(0, b['dropped'] - a['dropped']) for a, b in zip(with_q, with_q[1:]))
        dropped_pct = round(100 * dropped / decoded, 3) if decoded > 0 else None
        if dropped_pct is not None and dropped_pct >= MAX_DROPPED_PCT:
            reasons.append(f'dropped frames {dropped_pct}% >= {MAX_DROPPED_PCT}%')

    # Popup.
    popup_texts = sorted({t for s in samples for t in s.get('popups', [])})
    if popup_texts:
        reasons.append(f'error UI shown: {popup_texts[0][:80]}')

    # Codec / resolution / path.
    variants = [s['variant'] for s in samples if s.get('variant')]
    codecs = sorted({codec_family(v.get('videoCodec')) for v in variants})
    heights = sorted({v.get('height') for v in variants if v.get('height')})
    bad = [c for c in codecs if c and c not in HW_CODECS]
    if bad:
        reasons.append(f'codec not hardware-decodable on the Shield: {", ".join(bad)}')
    manifests = sorted({s['manifest'] for s in samples if s.get('manifest')})

    # SponsorBlock: every segment of the skipped categories the run reaches is skipped, nothing else is.
    events_after = [e for e in events if first_frame_tv is not None and e['t'] >= first_frame_tv]
    skips = find_skips(after, events_after)
    if sb_segments is None:
        sponsorblock: dict = {'verdict': 'unknown (SponsorBlock API not reached)'}
    else:
        played_from = after[0]['ct'] if after else None
        played_to = max(s['ct'] for s in after) - 1 if after else None
        sponsorblock = score_sponsorblock(sb_segments, sb_wrong or [], after, skips, console, played_from, played_to)
        if not sponsorblock.get('ok', True):
            bits = [f'{len(sponsorblock[k])} {k.replace("_", " ")}' for k in
                    ('missed', 'bad_landing', 'extra_skips', 'wrong_category_skips') if sponsorblock[k]]
            reasons.append('SponsorBlock: ' + ', '.join(bits))

    # Played enough? (A video that ends early is fine; one that stopped is not.)
    played = round(after[-1]['ct'] - after[0]['ct'], 1) if len(after) >= 2 else 0
    measured = round((after[-1]['tv_ms'] - after[0]['tv_ms']) / 1000, 1) if len(after) >= 2 else 0
    ended = any(s.get('ended') for s in samples)
    if first_frame_host_t is not None and not ended and played < 0.9 * max(0, measured):
        reasons.append(f'played {played}s of media in {measured}s of wall time')

    return {
        'result': 'PASS' if not reasons else 'FAIL',
        'reasons': reasons,
        'startup_s': startup,
        'stalls': stalls,
        'buffering_episodes': len(buffering_on),
        'shaka_stalls_detected': shaka_stalls,
        'freezes': freezes,
        'rebuffer_s': rebuffer,
        'max_jump_s': round(max_jump, 2),
        'jumps': jumps,
        'backwards': backwards,
        'unasked_pauses': len(pauses),
        'screensavers': len(screensavers),
        'dropped_pct': dropped_pct,
        'popup_seen': bool(popup_texts),
        'popup_texts': popup_texts,
        'video_codecs': codecs,
        'heights': heights,
        'variants_seen': [dict(t) for t in {tuple(sorted(v.items())) for v in variants}],
        'manifest': manifests,
        'media_played_s': played,
        'measured_wall_s': measured,
        'planned_s': planned_s,
        'ended': ended,
        'sponsorblock': sponsorblock,
        'skips_seen': skips,
    }
