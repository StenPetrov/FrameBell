"""Run with Python and Playwright using installed Edge, or pass a deployed URL."""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def check_settings(page):
    page.tap('a[href="#settings"]')
    page.wait_for_selector('#settings')
    choices = {'delay':'2','duration':'2','behavior':'preload','view':'minimal'}
    for name,value in choices.items():
        page.select_option('#'+name,value)
    page.uncheck('#flash')
    page.reload()
    assert not page.is_checked('#flash')
    for name,value in choices.items():
        assert page.input_value('#'+name)==value
    page.tap('nav a[href="#slate"]')
    page.wait_for_selector('#slate')
    assert page.is_hidden('#delay')
    page.evaluate("""() => {
        window.flashCount = 0;
        document.querySelector('#endFlash').addEventListener('animationstart',()=>flashCount++);
    }""")
    page.tap('#clap')
    page.wait_for_selector('html.armed.minimal')
    assert page.is_hidden('header') and page.is_hidden('#clap') and page.is_hidden('#label')
    assert page.is_visible('#dateQR') and page.is_visible('#trigger')
    page.touchscreen.tap(20,20)
    page.wait_for_selector('.counting')
    assert page.is_hidden('#trigger') and page.is_hidden('header') and page.is_hidden('#label')
    page.wait_for_function("""() => {
        const bar = getComputedStyle(document.querySelector('#iso'),'::after');
        const button = getComputedStyle(document.querySelector('#clap'));
        return bar.height === '3px' && bar.visibility === 'visible'
            && parseFloat(bar.getPropertyValue('--progress')) > 10
            && bar.getPropertyValue('--progress') === button.getPropertyValue('--progress')
            && bar.backgroundImage.includes('rgb(255, 218, 66)')
            && bar.backgroundImage.includes(getComputedStyle(document.documentElement).backgroundColor);
    }""")
    page.wait_for_selector('.playing')
    assert page.evaluate("getComputedStyle(document.querySelector('#iso'),'::after').content") == 'none'
    assert page.is_hidden('header') and page.is_hidden('#clap') and page.is_hidden('#label')
    page.wait_for_selector('.busy',state='detached')
    assert page.is_visible('header') and page.is_visible('#clap') and page.is_visible('#label')
    assert page.evaluate('flashCount')==0
    page.tap('a[href="#settings"]')
    page.select_option('#behavior','immediate')
    assert page.is_disabled('#view')
    page.select_option('#duration','5')
    page.select_option('#delay','0.5')
    page.tap('nav a[href="#slate"]')
    page.wait_for_selector('#slate')
    page.locator('#clap').click(delay=1100)
    page.wait_for_selector('.playing')
    assert page.is_hidden('#trigger')
    page.wait_for_selector('.busy',state='detached',timeout=7000)


def check_minimal_portrait(page):
    page.set_viewport_size(dict(width=390,height=844))
    page.tap('a[href="#settings"]')
    page.select_option('#behavior','preload')
    page.select_option('#view','minimal')
    page.check('#flash')
    page.select_option('#duration','2')
    page.tap('nav a[href="#slate"]')
    page.wait_for_selector('#slate')
    page.evaluate("""() => {
        document.querySelector('#endFlash').addEventListener('animationstart', () => {
            window.hiddenAtFlash = ['header','#clap','#label'].every(
                s=>getComputedStyle(document.querySelector(s)).visibility==='hidden');
        });
    }""")
    for interrupt in (True,False):
        page.tap('#clap')
        page.wait_for_selector('#trigger')
        page.touchscreen.tap(20,20)
        page.wait_for_selector('.playing')
        assert page.is_hidden('#clap') and page.is_hidden('header')
        if interrupt:
            page.evaluate('ctx.suspend()')
        page.wait_for_selector('.busy',state='detached')
        assert page.is_visible('#clap') and page.is_visible('header')
    assert page.evaluate('window.hiddenAtFlash')


def check_hold(page):
    page.fill('#label', 'HOLD-1')
    button = page.locator('#clap').bounding_box()
    point = dict(x=button['x']+button['width']/2,y=button['y']+button['height']/2)
    session = page.context.new_cdp_session(page)
    session.send('Input.dispatchTouchEvent', dict(type='touchStart',touchPoints=[point]))
    page.wait_for_selector('html.armed', timeout=2000)
    session.send('Input.dispatchTouchEvent', dict(type='touchEnd',touchPoints=[]))
    page.wait_for_timeout(400)
    assert page.is_visible('#trigger') and not page.locator('.busy').count()
    link = page.locator('a[href="#trim"]').bounding_box()
    page.touchscreen.tap(link['x']+10,link['y']+10)
    page.wait_for_selector('.playing')
    assert not page.is_visible('#trigger') and page.is_hidden('#trim')
    page.wait_for_selector('.busy', state='detached')
    assert page.input_value('#label') == 'HOLD-2'
    session.detach()


def check_playback(page):
    page.set_default_timeout(6500)
    page.fill('#label', 'TAKE-009')
    page.evaluate("""() => {
        window.flashes = [];
        const flash = document.querySelector('#endFlash');
        flash.addEventListener('animationstart', () => {
            const effect = flash.getAnimations()[0].effect;
            flashes.push([effect.getTiming().duration, effect.getKeyframes().map(k=>k.offset),
                          flash.offsetWidth, flash.offsetHeight]);
        });
    }""")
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
    assert page.evaluate('flashes') == [[100,[0,.5,1],844,390]]
    assert page.is_hidden('#endFlash')

    page.evaluate('restoreTimestamp()')
    page.tap('#clap')
    page.wait_for_selector('.playing')
    page.evaluate('ctx.suspend()')
    page.wait_for_selector('.busy', state='detached')
    assert page.evaluate('flashes.length') == 1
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
        check_hold(page)
        check_playback(page)
        check_settings(page)
        check_minimal_portrait(page)
        browser.close()
