"""Signs the harness's headless browser in to watch.bix.computer with quick connect.

Usage: on a signed-in device (the TV): Settings -> Account -> Quick connect -> Show code, then
  BIX_QC_CODE=<code> ~/.venvs/playwright/bin/python -I bix/tv-playback/signin.py
The code lives five minutes; it is read from the environment and never logged.

The browser state (Materialious token and keys in localStorage) is saved to
~/.config/bix/watch-harness/state.json (dir 700, file 600). Nothing from it is printed.
"""

import asyncio
import os
import sys
from pathlib import Path

from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness.common import SIGNED_IN_JS, STATE_DIR, STATE_FILE, WATCH_URL, log  # noqa: E402


async def main() -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(STATE_DIR, 0o700)
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        context = await browser.new_context(viewport={'width': 1280, 'height': 900})
        page = await context.new_page()
        await page.goto(f'{WATCH_URL}/login/internal', wait_until='networkidle')
        code = os.environ.get('BIX_QC_CODE', '').strip().replace('-', '').replace(' ', '')
        if not code:
            log('ERROR', 'set BIX_QC_CODE to the quick connect code shown on the TV')
            return 1
        await page.get_by_role('button', name='Use quick connect').click()
        await page.wait_for_timeout(500)
        # The code boxes are a melt PinInput: focus the first box, then type.
        await page.locator('[data-melt-pin-input-input], .pin input, input[maxlength="1"]').first.click()
        await page.keyboard.type(code, delay=80)
        # Signed in = the app holds an auth token; poll localStorage for it without reading it out.
        for _ in range(240):  # the TV must also press "Send sign-in details"
            await page.wait_for_timeout(1000)
            signed_in = await page.evaluate(SIGNED_IN_JS)
            if signed_in:
                break
        else:
            await page.screenshot(path=str(STATE_DIR / 'signin-failed.png'))
            log('ERROR', f'quick connect did not sign in within 240 s; screenshot in {STATE_DIR}/signin-failed.png')
            return 1
        await page.wait_for_timeout(3000)
        old_umask = os.umask(0o077)
        try:
            await context.storage_state(path=str(STATE_FILE))
        finally:
            os.umask(old_umask)
        os.chmod(STATE_FILE, 0o600)
        log('INFO', f'signed in; browser state saved to {STATE_FILE}')
        await browser.close()
    return 0


if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
