"""Drives the chart in a real browser and reports what works. Needs playwright.

  python tools/check_chart.py PORT edge|PATH-TO-CHROME OUTPUT-FOLDER PASSWORD [WIDTH HEIGHT]

Use it against a test copy with its own data folder and test password, never the real account."""
import asyncio, sys
from playwright.async_api import async_playwright
port,exe,out,pw=sys.argv[1:5]
W,H=(int(x) for x in (sys.argv[5:7] or (1366,768)))
async def m():
    async with async_playwright() as p:
        b=await p.chromium.launch(**({'channel':'msedge'} if exe=='edge' else {'executable_path':exe})); ok={}
        g=await b.new_page(viewport={'width':W,'height':H}); errs=[]
        g.on('pageerror',lambda e:errs.append(str(e))); g.on('console',lambda x:errs.append(x.text) if x.type=='error' and '401' not in x.text else None)
        await g.goto(f'http://localhost:{port}/'); await g.fill('input[type=password]',pw); await g.click('button[type=submit]')
        await g.wait_for_selector('header h1'); await g.goto(f'http://localhost:{port}/#charts'); await g.wait_for_selector('[data-testid=setup] >> text=/setup on|strategy/i',timeout=30000); await g.click('button:has-text("5m")'); await g.wait_for_timeout(2500)
        c=g.locator('[data-testid=chart]'); await c.scroll_into_view_if_needed(); bx=await c.bounding_box(); x,y=bx['x']+bx['width']*.45,bx['y']+bx['height']*.3
        axis={'x':bx['x']+bx['width']-74,'y':bx['y'],'width':72,'height':bx['height']*.6}; tx={'x':bx['x'],'y':bx['y']+bx['height']-26,'width':bx['width']-75,'height':22}
        async def crop(k): await g.mouse.move(5,5); await g.wait_for_timeout(500); return await g.screenshot(clip=k)
        ps=[]; a=await crop(axis)
        for _ in range(12): ps.append(await g.inner_text('[data-testid=price]')); await g.wait_for_timeout(1000)
        ok['price changes']=(len(set(ps))>1, ps[0],ps[-1],len(set(ps))); ok['price label on chart moves']=a!=await crop(axis)
        await g.screenshot(path=f'{out}/1-live.png')
        t0=await crop(tx); await g.mouse.move(x,y)
        for _ in range(4): await g.mouse.wheel(0,-240); await g.wait_for_timeout(60)
        t1=await crop(tx); ok['wheel zooms']=t0!=t1; await g.screenshot(path=f'{out}/2-zoom.png')
        await g.mouse.move(x,y); await g.mouse.down(); await g.mouse.move(x+260,y,steps=10); await g.mouse.up(); t2=await crop(tx); ok['drag sideways']=t1!=t2
        await g.wait_for_timeout(3500); ok['place kept while data arrives']=t2==await crop(tx)
        p1=await crop(axis); await g.mouse.move(x,y); await g.mouse.down(); await g.mouse.move(x,y+110,steps=10); await g.mouse.up(); p2=await crop(axis); ok['drag up/down']=p1!=p2; await g.screenshot(path=f'{out}/3-drag.png')
        await g.wait_for_timeout(3500); ok['height kept while data arrives']=p2==await crop(axis)
        await g.click('button:has-text("Fit")'); t3=await crop(tx); ok['fit returns']=t3!=t2
        await g.click('[aria-label="Zoom in"]'); ok['zoom button']=t3!=await crop(tx)
        await g.click('button:has-text("4h")'); await g.wait_for_timeout(2500)
        for s in ('BNB','BTC','ETH','SOL'):
            await g.click(f'button:has-text("{s}")'); await g.wait_for_timeout(1800); ok['setup '+s]=await g.inner_text('[data-testid=setup]')
            await g.screenshot(path=f'{out}/4-{s}.png')
        await g.screenshot(path=f'{out}/5-full.png',full_page=True)
        for k,v in ok.items(): print(k,':',v)
        print('page errors:',errs); await b.close()
asyncio.run(m())
