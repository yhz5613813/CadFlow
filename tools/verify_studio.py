"""Standalone acceptance against a running default demo, via Playwright."""
import sys
from pathlib import Path
from zipfile import ZipFile
import json
from playwright.sync_api import sync_playwright

url, browser, folder = sys.argv[1:]
out = Path(folder)
out.mkdir(exist_ok=True)
with sync_playwright() as pw:
    app = pw.chromium.launch(executable_path=browser, args=['--enable-unsafe-swiftshader', '--use-angle=swiftshader'])
    page = app.new_page(viewport={'width': 1280, 'height': 780})
    page.set_default_timeout(20000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(url)
    wait = lambda text: page.get_by_text(text, exact=True).wait_for()
    wait('全部通过')
    page.locator('#scenario').select_option(index=1)
    page.locator('#play').click()
    wait('播放')
    page.locator('canvas').click()
    print('Pick:', page.locator('#part').inner_text())
    page.locator('#frame').press('Home')
    page.locator('#checks button').last.click()
    assert page.locator('#frame').input_value() == '30'
    page.screenshot(path=out/'pass.png')
    rev = page.locator('#revision').inner_text()
    page.locator('#p-stroke').fill('92')
    wait('未通过')
    assert 'stop' in page.locator('#checks').inner_text()
    assert page.locator('#revision').inner_text() != rev
    page.screenshot(path=out/'collision.png')
    page.locator('#reset').click()
    wait('全部通过')
    assert page.locator('#revision').inner_text() == rev
    page.locator('#p-force').fill('0.1')
    wait('未通过')
    assert 'MuJoCo' in page.locator('#engine').inner_text()
    page.locator('#p-force').fill('8')
    assert page.locator('#export').is_disabled()
    page.locator('#reset').click()
    wait('全部通过')
    with page.expect_download() as event:
        page.locator('#export').click()
    event.value.save_as(out/'stage.zip')
    with ZipFile(out/'stage.zip') as z:
        r=json.loads(z.read('report.json'))
        assert r['ok'] and rev.endswith(r['revision']) and len(z.namelist())==6
    page.set_viewport_size({'width':390,'height':844})
    assert page.evaluate('document.documentElement.scrollWidth')<=390
    page.screenshot(path=out/'mobile.png',full_page=True)
    assert not errors, errors
    app.close()
    print('Browser acceptance passed', rev)
