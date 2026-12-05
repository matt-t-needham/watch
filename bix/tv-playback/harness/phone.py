"""The "phone": headless Chromium signed in to watch.bix.computer, pressing Watch on TV."""

import time
from collections.abc import Callable

from playwright.async_api import Browser, Playwright
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from .common import SIGNED_IN_JS, STATE_FILE, WATCH_URL, log


class PhoneError(RuntimeError):
    pass


async def open_browser(pw: Playwright) -> Browser:
    if not STATE_FILE.exists():
        raise PhoneError(f'no browser sign-in at {STATE_FILE}; run bix/tv-playback/signin.py first')
    # Media is muted so the "phone" never plays sound; it only needs the page.
    return await pw.chromium.launch(args=['--mute-audio', '--autoplay-policy=user-gesture-required'])


async def press_watch_on_tv(browser: Browser, video_id: str, start_s: float, on_click: Callable[[], None]) -> float:
    """Opens the video's page, puts its player at start_s and presses Watch on TV.

    Returns the host wall time (time.time()) of the click. The web page sends its
    player's current time; a time of 1 s or more makes the TV start there, under 1 s
    makes it resume from watch history, so start_s should be >= 1 for repeatable runs.
    """
    context = await browser.new_context(storage_state=str(STATE_FILE), viewport={'width': 1280, 'height': 900})
    try:
        page = await context.new_page()
        await page.goto(f'{WATCH_URL}/watch/{video_id}', wait_until='domcontentloaded')
        if not await page.evaluate(SIGNED_IN_JS):
            raise PhoneError('the browser is not signed in any more; rerun signin.py')
        button = page.get_by_role('button', name='Watch on TV')
        await button.wait_for(state='visible', timeout=45_000)
        # Park the page's own player at start_s, paused, so the press carries that time. The page
        # first resumes from watch history once its media loads, so wait for that, then seek and check.
        # Media that never loads in the headless browser is fine: setting currentTime before
        # then sets the start position, which currentTime reads back and the press sends.
        try:
            await page.wait_for_function(
                '() => { const v = document.querySelector("video"); return v && v.readyState >= 1; }', timeout=30_000)
        except PlaywrightTimeoutError:
            log('WARNING', f'{video_id}: the browser player loaded no media in 30 s; parking it at {start_s}s anyway')
        await page.wait_for_function('() => !!document.querySelector("video")', timeout=15_000)
        await page.wait_for_timeout(2000)
        moved = -1.0
        for _ in range(5):
            moved = await page.evaluate(
                """async (t) => {
                    const v = document.querySelector('video');
                    v.muted = true;
                    v.pause();
                    v.currentTime = t;
                    v.dispatchEvent(new Event('timeupdate'));
                    await new Promise((r) => setTimeout(r, 1000));
                    v.pause();
                    v.dispatchEvent(new Event('timeupdate'));
                    return v.currentTime;
                }""",
                start_s,
            )
            if abs(moved - start_s) <= 0.5:
                break
        else:
            raise PhoneError(f'could not park the phone player at {start_s}s (it sits at {moved:.1f}s)')
        on_click()
        clicked_at = time.time()
        await button.click()
        toast = page.get_by_text('Sent to the TV')
        failed = page.get_by_text("Couldn't send to the TV")
        no_tv = page.get_by_text('Open Materialious on the TV once first')
        deadline = time.time() + 20
        while time.time() < deadline:
            if await toast.count():
                return clicked_at
            if await failed.count() or await no_tv.count():
                text = await (failed if await failed.count() else no_tv).first.inner_text()
                raise PhoneError(f'Watch on TV failed: {text[:200]}')
            await page.wait_for_timeout(200)
        raise PhoneError('Watch on TV showed no result within 20 s')
    except PlaywrightError as exc:
        raise PhoneError(f'browser step failed: {str(exc).splitlines()[0][:200]}') from exc
    finally:
        await context.close()
