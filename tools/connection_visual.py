"""Phone/desktop recovery checks using an isolated server and fake seats.

No real agent is sent a message. Screenshots are written outside public/.
Run with a Python that has Playwright and Edge installed.
"""
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.test_seat_rules import BoardCase
from playwright.sync_api import sync_playwright

out = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[1]/'.visual-connection'
out.mkdir(parents=True, exist_ok=True)
case = BoardCase();case.setUp()
results = {}
try:
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel='msedge',headless=True)
        context=browser.new_context(viewport={'width':390,'height':844},locale='ja-JP',service_workers='block')
        page=context.new_page(); errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        mode={'fail':True, 'unauthorized':False}
        def overview(route):
            if mode['unauthorized']:route.fulfill(status=401,json={'error':'unauthorized'})
            elif mode['fail']:route.abort()
            else:route.continue_()
        page.route('**/api/overview',overview)
        page.goto(f'http://127.0.0.1:{case.port}/')
        page.wait_for_selector('.needs-connection')
        assert not page.is_visible('#login'), 'Network failure must not masquerade as logged out'
        results['initial_failure_no_login']=True
        page.screenshot(path=str(out/'01-reconnecting.png'),full_page=True)
        mode['fail']=False
        page.wait_for_selector('.person-family', timeout=15000)
        assert page.locator('.needs-connection').count()==0
        results['initial_failure_recovered']=True
        page.locator('.pin-agent').first.click()
        page.locator('[data-agent-filter=pinned]').click()
        assert page.locator('.person-family').count()==1
        results['pinned_filter']=True
        page.locator('[data-agent-filter=all]').click()
        page.locator('.connection-drawer>summary').click()
        page.click('#toggle-density')
        assert page.locator('body.compact-view').count()==1
        results['density_toggle']=True
        page.screenshot(path=str(out/'02-team-phone.png'),full_page=True)
        before=page.locator('.person-family').count()
        mode['fail']=True
        page.evaluate('reconnectNow()')
        assert page.locator('.person-family').count()==before
        assert page.locator('.needs-connection').count()==1
        results['failure_retains_roster']=True
        page.screenshot(path=str(out/'03-retained-phone.png'),full_page=True)
        mode['fail']=False
        page.evaluate('reconnectNow()')
        page.evaluate('stopLivePoll()')
        assert page.evaluate('''async()=>{
          const old=api;let calls=0;
          api=async()=>{calls++;await new Promise(r=>setTimeout(r,40));return state.overview;};
          try {await Promise.all(Array.from({length:8},()=>pollOverview()));return calls===1;}
          finally{api=old;}
        }''')
        results['overlapping_updates_coalesced']=True
        # A delayed response body must also be bounded by the API deadline.
        page.route('**/api/slow',lambda route:route.fulfill(json={'ok':True}))
        result=page.evaluate('''async()=>{const old=fetch;fetch=async()=>({text:()=>new Promise(()=>{})});
          // Fetch normally rejects on AbortSignal; this stub specifically exercises hung fetch.
          fetch=(url,options)=>new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>reject(new Error('abort'))));
          try{await api('/api/slow',{timeoutMs:30});return false;}catch(e){return e.message===t('net.timeout');}finally{fetch=old;}}''')
        assert result;results['request_deadline']=True
        page.reload();page.wait_for_selector('.person-family')
        assert page.locator('body.compact-view').count()==1
        assert page.locator('.pin-agent[aria-pressed=true]').count()>=1
        results['preferences_survive_reload']=True
        page.set_viewport_size({'width':1280,'height':900})
        page.screenshot(path=str(out/'04-team-desktop.png'),full_page=True)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.set_viewport_size({'width':390,'height':844})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        mode['unauthorized']=True
        page.evaluate('reconnectNow()')
        page.wait_for_selector('#login:not(.hidden)')
        assert page.evaluate('liveEnabled') is False
        results['auth_stops_polling']=True
        assert errors==[], errors
        results['page_errors']=errors
        browser.close()
finally:
    case.tearDown()
(out/'results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(results,ensure_ascii=False))
