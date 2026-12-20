"""Run with Python and Playwright using installed Edge, or pass a deployed URL."""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def check_playback(page):
    page.set_default_timeout(6500)
    page.fill('#label', 'TAKE-009')
    # Keep the native audio graph. Simulate stale output timestamps after
    # a phone resumes, even when the audio clock has barely advanced.
    page.evaluate("""() => {
        const original = AudioContext.prototype.getOutputTimestamp;
        window.restoreTimestamp = () => { AudioContext.prototype.getOutputTimestamp = original; };
        AudioContext.prototype.getOutputTimestamp = function() {
            return {contextTime:this.currentTime, performanceTime:performance.now()-5000};
        };
    }""")
    page.tap('#clap')
    page.wait_for_selector('.playing')
    assert page.input_value('#label') == 'TAKE-009'
    page.wait_for_selector('.busy', state='detached')
    assert page.input_value('#label') == 'TAKE-010'

    page.evaluate('restoreTimestamp()')
    page.tap('#clap')
    page.wait_for_selector('.playing')
    page.evaluate('ctx.suspend()')
    page.wait_for_selector('.busy', state='detached')
    assert page.input_value('#label') == 'TAKE-010'
    page.tap('#clap')
    page.wait_for_selector('.playing')
    page.wait_for_selector('.busy', state='detached')
    page.reload()
    assert page.input_value('#label') == 'TAKE-011'


if __name__ == '__main__':
    local = Path(__file__).resolve().parents[1] / 'docs' / 'index.html'
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel='msedge')
        page = browser.new_page(has_touch=True, is_mobile=True, viewport={'width':844,'height':390})
        page.goto(sys.argv[1] if len(sys.argv)>1 else local.as_uri())
        check_playback(page)
        browser.close()
