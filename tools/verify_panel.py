"""Usage: python tools/verify_panel.py BASE_URL CHROME OUTPUT_DIR"""
import json, sys, zipfile
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

url,chrome,folder=sys.argv[1:]
d=Path(folder);d.mkdir(exist_ok=True,parents=True)
with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path=chrome,args=['--enable-unsafe-swiftshader','--use-angle=swiftshader'])
    page=browser.new_page(viewport={'width':1360,'height':820});errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    page.on('console',lambda msg:print(msg.text[:240]) if msg.type=='error' else None)
    page.goto(url+'/panel');expect.set_options(timeout=12000)
    ready=lambda:expect(page.locator('#result')).to_have_text('通过')
    ready();rev=page.locator('#revision').inner_text();page.screenshot(path=d/'panel.png')
    dot=page.locator('#pin-crown');box=dot.bounding_box();x=box['x']+box['width']/2;y=box['y']+box['height']/2
    page.mouse.move(x,y);page.mouse.down();page.mouse.move(x,y-30,steps=6);page.mouse.up();ready()
    assert page.locator('#p-crown').input_value()=='17'
    changed=page.locator('#revision').inner_text();assert changed!=rev
    page.locator('#undo').click();ready();assert page.locator('#revision').inner_text()==rev
    page.locator('#redo').click();ready();assert page.locator('#revision').inner_text()==changed
    canvas=page.locator('canvas');before=canvas.screenshot();page.locator('#stripes').click();assert before!=canvas.screenshot()
    page.screenshot(path=d/'zebra.png')
    with page.expect_download() as dl:page.locator('#export').click()
    dl.value.save_as(d/'panel.zip')
    with zipfile.ZipFile(d/'panel.zip') as z:
        report=json.loads(z.read('report.json'));assert report['parameters']['crown']==17
        assert all(c['ok'] for c in report['step_checks']) and changed.endswith(report['revision'])
        for key in ('quality','step_quality'):
            assert report[key]['ok'] and not report[key]['warnings']
    expect(page.locator('#quality')).to_contain_text('0 条警告')
    page.locator('#p-strength').evaluate("slider => {slider.value=20;slider.dispatchEvent(new Event('input'));}")
    ready()
    expect(page.locator('#quality')).to_contain_text('控制网波动')
    assert page.locator('#export').is_enabled()
    page.screenshot(path=d/'warnings.png')
    page.set_viewport_size({'width':390,'height':844});assert page.evaluate('document.documentElement.scrollWidth')<=390
    assert not errors,errors
    print('PASS: drag, undo/redo, zebra, STEP reimport, mobile layout')
    browser.close()
