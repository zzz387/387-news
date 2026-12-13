import json
from pathlib import Path
import argparse,functools,http.server,os,shutil,threading
parser=argparse.ArgumentParser(description='Headless catalog interaction checks, no model calls.')
parser.add_argument('--base')
parser.add_argument('--screenshots',type=Path)
args=parser.parse_args()
server=None
if not args.base:
 handler=functools.partial(http.server.SimpleHTTPRequestHandler,directory=str(Path(__file__).resolve().parents[1]))
 server=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler)
 threading.Thread(target=server.serve_forever,daemon=True).start()
base=args.base or f'http://127.0.0.1:{server.server_port}'
from playwright.sync_api import sync_playwright, expect
with sync_playwright() as p:
 binary=shutil.which('chromium') or shutil.which('google-chrome')
 browser=p.chromium.launch(headless=True, **({'executable_path':binary} if binary else {}), args=['--no-sandbox'])
 page=browser.new_page(viewport={'width':1440,'height':1000})
 # Tile outages are an explicit resilience check; no OSM tiles are downloaded in tests.
 page.route('https://tile.openstreetmap.org/**',lambda route:route.abort())
 errors=[];page.on('pageerror',lambda e: errors.append(str(e)))
 page.goto(base+'/studio');page.wait_for_selector('#catalog article')
 page.wait_for_selector('.studio-pin')
 expect(page.locator('.studio-pin')).to_have_count(15)
 expect(page.locator('.studio-origin')).to_have_count(1)
 expect(page.locator('#catalog article:visible')).to_have_count(15)
 expect(page.locator('#comparison tbody tr:visible')).to_have_count(15)
 expect(page.locator('nav a[href="/studio/"]')).to_have_count(1)
 page.locator('[name=name]').fill('Леонардо')
 expect(page.locator('#catalog article:visible')).to_have_count(1)
 expect(page.locator('#comparison tbody tr:visible')).to_have_count(1)
 expect(page.locator('.studio-pin')).to_have_count(1)
 page.locator('[type=reset]').click();page.wait_for_timeout(100)
 page.locator('[name=price]').fill('2000')
 expect(page.locator('#catalog article:visible')).to_have_count(3)
 page.locator('[type=reset]').click();page.wait_for_timeout(100)
 page.locator('[name=transfers]').select_option('0')
 assert all(s['transfers']==0 for s in json.loads(page.locator('#studio-data').text_content())['studios'] if page.locator('[id="'+s['slug']+'"]' ).is_visible())
 page.locator('[type=reset]').click();page.wait_for_timeout(100)
 page.locator('[name=sort]').select_option('name')
 names=page.locator('#catalog article:visible h2').all_text_contents();assert names[0]=='8bit Studio'
 page.locator('[name=name]').fill('Не существует')
 expect(page.locator('#studio-empty')).to_be_visible()
 expect(page.locator('#comparison tbody tr:visible')).to_have_count(0)
 page.locator('[type=reset]').click();page.wait_for_timeout(100)
 if args.screenshots:
  args.screenshots.mkdir(parents=True,exist_ok=True)
  page.evaluate('scrollTo(0,0)');page.screenshot(path=str(args.screenshots/'studio-desktop.png'))
 for width in [390,768,1440]:
  page.set_viewport_size({'width':width,'height':844});page.wait_for_timeout(100)
  assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),width
 if args.screenshots:
  page.set_viewport_size({'width':390,'height':844});page.evaluate('scrollTo(0,0)');page.screenshot(path=str(args.screenshots/'studio-mobile.png'))
 # Shared script must supply navigation on an untouched historical page.
 page.goto(base+'/issues/2026-12-13/')
 expect(page.locator('nav a[href="/studio/"]')).to_have_count(1)
 page.goto(base+'/archive/');assert page.locator('h1').is_visible()
 # Simulate the map library failing; static content and filtering survive.
 page.route('**/assets/vendor/leaflet/leaflet.js',lambda route:route.abort())
 page.goto(base+'/studio/');page.wait_for_timeout(300)
 expect(page.locator('#catalog article')).to_have_count(15)
 page.locator('[name=name]').fill('BASE');expect(page.locator('#catalog article:visible')).to_have_count(1)
 assert not errors,errors
 context=browser.new_context(java_script_enabled=False)
 offline=context.new_page();offline.goto(base+'/studio/')
 assert offline.locator('#catalog article').count()==15
 assert offline.locator('#comparison tbody tr').count()==15
 assert offline.locator('#catalog dd a[href*="rtt=mt"]').count()==15
 print('Browser checks passed: filters, sorting, table sync, responsive widths, map failure, archive navigation, no-JS; no JavaScript errors.')
 browser.close()
if server:server.shutdown()
