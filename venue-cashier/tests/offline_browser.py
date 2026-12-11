"""Run against a disposable database; no real event records are touched."""
import json
from contextlib import closing
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import expect, sync_playwright
from waitress import create_server

from app import create_app


def run():
    with tempfile.TemporaryDirectory(prefix='rose-offline-test-') as temp:
        database=str(Path(temp)/'event.sqlite')
        app=create_app({'DATABASE':database,'TESTING':True,'SECRET_KEY':'offline-test'})
        runner=app.test_cli_runner()
        assert runner.invoke(args=['init-db']).exit_code==0
        assert runner.invoke(args=['seed-demo']).exit_code==0
        server=create_server(app,host='127.0.0.1',port=0,threads=8)
        threading.Thread(target=server.run,daemon=True).start()
        base=f'http://127.0.0.1:{server.effective_port}'
        try:
            with sync_playwright() as p:
                profile=str(Path(temp)/'profile')
                context=p.chromium.launch_persistent_context(profile,headless=True)
                page=context.new_page()
                page.goto(base+'/login')
                page.get_by_label('Student ID number',exact=True).fill('256298')
                page.get_by_role('button',name='Sign in',exact=True).click()
                expect(page.locator('#connection')).to_contain_text('Server reachable')
                page.get_by_role('button',name='Shift',exact=True).click()
                page.get_by_label('Shift opening reference',exact=False).fill('offline-test-opening')
                page.get_by_role('button',name='Open shift',exact=True).click()
                expect(page.locator('#notice')).to_contain_text('Shift opened')
                page.evaluate("async()=>{const s=await api('/api/shift');await runOperation('/api/offline-grants',{shift_id:s.id,allocation:{'1':10}});}")
                page.reload()
                expect(page.locator('#connection')).to_contain_text('Server reachable')
                page.wait_for_function('navigator.serviceWorker.controller !== null')
                context.set_offline(True)
                page.reload()
                expect(page.get_by_role('button',name='Add Single red rose,',exact=False)).to_be_visible()
                assert page.evaluate("""Array.from(document.styleSheets).some(
                    sheet => sheet.href && new URL(sheet.href).pathname === '/static/cashier-venue.css' && sheet.cssRules.length > 0
                )"""), 'The cashier layout must still load from the offline shell.'
                page.get_by_role('button', name='Walkthrough', exact=True).click()
                expect(page.get_by_role('dialog', name='Administrator walkthrough')).to_be_visible()
                page.keyboard.press('Escape')
                page.get_by_role('button',name='Add Single red rose,',exact=False).click()
                page.get_by_role('button',name='Exact amount',exact=True).click()
                page.get_by_role('button',name='Complete sale',exact=True).dblclick()
                expect(page.locator('#success-text')).to_contain_text('Saved on this device')
                assert page.evaluate("async()=> (await Outbox.all('sales')).length")==1
                payload=page.evaluate("async()=> (await Outbox.all('sales'))[0].payload")
                # Stage a new worker while a pending sale exists. It must wait, not reload.
                context.set_offline(False)
                page.route('**/api/sales',lambda route:route.abort('failed'))
                from flask import Response
                source=Path('static/sw.js').read_text(encoding='utf-8').replace('rose-shell-6','rose-shell-update-test')
                app.view_functions['service_worker']=lambda:Response(source,mimetype='application/javascript')
                page.evaluate("async()=>{const r=await navigator.serviceWorker.getRegistration();await r.update();}")
                page.wait_for_function("async()=>Boolean((await navigator.serviceWorker.getRegistration()).waiting)")
                assert page.evaluate("async()=> (await Outbox.all('sales'))[0].payload")==payload
                context.close()
                context=p.chromium.launch_persistent_context(profile,headless=True)
                context.set_offline(True)
                page=context.new_page();page.goto(base+'/')
                expect(page.locator('#connection')).to_contain_text('Pending 1')
                assert page.evaluate("async()=> (await Outbox.all('sales'))[0].payload")==payload
                context.set_offline(False)
                context.clear_cookies()
                page.get_by_role('button',name='Sync',exact=True).click()
                expect(page.locator('#local-records')).to_contain_text('Authentication required')
                assert page.evaluate("async()=> (await Outbox.all('queue')).length")==1
                lost_responses=[]
                def lose_response(route):
                    result=route.fetch();assert result.status==200;route.abort('failed')
                    lost_responses.append(True)
                page.route('**/api/sales',lose_response,times=1)
                page.goto(base+'/login')
                switch_alerts=[]
                page.once('dialog',lambda dialog:(switch_alerts.append(dialog.message),dialog.dismiss()))
                page.get_by_label('Student ID number',exact=True).fill('256299')
                page.get_by_role('button',name='Sign in',exact=True).click()
                for _ in range(20):
                    if switch_alerts:break
                    page.wait_for_timeout(50)
                assert switch_alerts and 'Pending records exist' in switch_alerts[0],switch_alerts
                assert page.url.endswith('/login')
                page.get_by_label('Student ID number',exact=True).fill('256298')
                page.get_by_role('button',name='Sign in',exact=True).click()
                page.get_by_role('button',name='Sync',exact=True).click()
                for _ in range(100):
                    if lost_responses:break
                    page.wait_for_timeout(100)
                assert lost_responses,'Lost-response injection did not run'
                page.evaluate("async()=>await navigator.locks.request('rose-outbox-sync',async()=>{const r=(await Outbox.all('sales'))[0];r.state='Saved on this device — awaiting upload';await Outbox.update(r,{id:r.id,attempts:0,next:0});})")
                second=context.new_page();second.goto(base+'/')
                page.get_by_role('button',name='Sync',exact=True).click()
                second.get_by_role('button',name='Sync',exact=True).click()
                page.evaluate("async()=>{for(let n=0;n<100;n++){if((await Outbox.all('sales'))[0]?.state==='Confirmed by server')return;await new Promise(r=>setTimeout(r,100));}throw new Error('Acknowledgement timed out');}")
                with closing(sqlite3.connect(database)) as conn:
                    assert conn.execute('SELECT count(*) FROM sales').fetchone()[0]==1
                assert page.evaluate("async()=> (await Outbox.all('sales'))[0].payload")==payload
                assert page.evaluate("async()=> (await Outbox.all('queue')).length")==0
                # Valid recovery reimport is idempotent; altered duplicate payload aborts.
                assert page.evaluate("async()=>{const rows=await Outbox.all('sales');const r=rows[0];await Outbox.recover(rows,r.owner,r.installation);await Outbox.recover(rows,r.owner,r.installation);return (await Outbox.all('sales')).length;}")==1
                assert page.evaluate("async()=>{const r=(await Outbox.all('sales'))[0];r.payload.received++;try{await Outbox.recover([r],r.owner,r.installation);return false;}catch{return true;}}")
                # Simulate an operation missing from the restored profile; importing it twice must be safe.
                operation=page.evaluate("async()=>{const op=(await Outbox.all('operations'))[0];await new Promise((resolve,reject)=>{const r=indexedDB.open('rose-offline',2);r.onsuccess=()=>{const tx=r.result.transaction('operations','readwrite');tx.objectStore('operations').delete(op.id);tx.oncomplete=()=>{r.result.close();resolve();};tx.onabort=()=>reject(tx.error);};});return op;}")
                context.set_offline(True)
                recovery_file={'name':'sensitive-fixture.json','mimeType':'application/json','buffer':json.dumps({'format':'rose-recovery-1','records':[],'operations':[operation]}).encode()}
                page.locator('#import-local').set_input_files(recovery_file)
                page.wait_for_function("async id=>(await Outbox.read('operations',id))?.state==='awaiting confirmation'",arg=operation['id'])
                page.locator('#notice').evaluate("n=>{n.textContent='';}")
                page.locator('#import-local').set_input_files(recovery_file)
                page.wait_for_timeout(300)
                assert 'recovery conflict' not in page.locator('#notice').inner_text()
                assert page.evaluate("""async op=>{
                  const original=(await Outbox.all('sales'))[0],r=structuredClone(original);r.id=crypto.randomUUID();r.payload.transaction_id=r.id;
                  const changed=structuredClone(op);changed.body.reason='Changed original operation';
                  let rejected=false;try{await Outbox.recover([r],r.owner,r.installation,[changed]);}catch{rejected=true;}
                  if(!rejected||await Outbox.read('sales',r.id))return false;
                  const zero=structuredClone(r);zero.total=0;zero.payload.received=0;for(const s of zero.snapshots)s.price=0;
                  await Outbox.recover([zero,zero],zero.owner,zero.installation);
                  const accepted=await Outbox.read('sales',zero.id);
                  // Delete only this deliberately synthetic zero-price fixture before the stock race below.
                  await new Promise((resolve,reject)=>{const request=indexedDB.open('rose-offline',2);request.onsuccess=()=>{const db=request.result,tx=db.transaction(['sales','queue'],'readwrite');tx.objectStore('sales').delete(zero.id);tx.objectStore('queue').delete(zero.id);tx.oncomplete=()=>{db.close();resolve();};tx.onabort=()=>reject(tx.error);};});
                  return accepted.total===0;
                }""",operation)
                context.set_offline(False)
                # Failed local commit must not create another finalized sale.
                second.close();page.reload()
                expect(page.locator('#connection')).to_contain_text('Server reachable')
                page.get_by_role('button',name='Add Single red rose,',exact=False).click()
                page.get_by_role('button',name='Exact amount',exact=True).click()
                page.evaluate("()=>{Outbox.finalize=async()=>{throw new Error('QuotaExceededError')}}")
                page.get_by_role('button',name='Complete sale',exact=True).click()
                expect(page.locator('#notice')).to_contain_text('Not saved')
                assert page.evaluate("async()=> (await Outbox.all('sales')).length")==1
                page.reload()
                expect(page.locator('#connection')).to_contain_text('Server reachable')
                context.set_offline(True)
                page.evaluate("()=>{const finalize=Outbox.finalize,all=Outbox.all;window.testOriginalFinalize=finalize;window.testOriginalAll=all;Outbox.finalize=async(...args)=>{await finalize(...args);let once=true;Outbox.all=async(...values)=>{if(once){once=false;throw Error('Injected post-commit status read failure');}return all(...values);};};}")
                page.get_by_role('button',name='Exact amount',exact=True).click()
                page.get_by_role('button',name='Complete sale',exact=True).click()
                expect(page.locator('#success-text')).to_contain_text('Saved on this device')
                expect(page.locator('#notice')).to_contain_text('Injected post-commit status read failure')
                assert 'Not saved' not in page.locator('#notice').inner_text()
                page.evaluate('()=>{Outbox.finalize=window.testOriginalFinalize;Outbox.all=window.testOriginalAll;}')
                twin=context.new_page();twin.goto(base+'/')
                expect(twin.locator('#connection')).to_contain_text('Pending 1')
                attempt="""()=>{window.stockAttempt=(async()=>{const r=structuredClone((await Outbox.all('sales'))[0]);r.id=crypto.randomUUID();r.payload.transaction_id=r.id;r.payload.items[0].quantity=5;r.snapshots[0].quantity=5;r.total=40000;r.payload.received=40000;r.state='Saved on this device — awaiting upload';delete r.receipt;try{await Outbox.finalize(r,'test-draft',{'1':10});return 'stored';}catch{return 'blocked';}})();}"""
                page.evaluate(attempt);twin.evaluate(attempt)
                outcomes=[page.evaluate('()=>window.stockAttempt'),twin.evaluate('()=>window.stockAttempt')]
                assert sorted(outcomes)==['blocked','stored'],outcomes
                grant=payload['offline_grant']
                page.evaluate("async id=>await Outbox.put('meta','frozen:'+id,true)",grant)
                page.evaluate(attempt)
                assert page.evaluate('()=>window.stockAttempt')=='blocked'
                context.close()
        finally:
            server.close()
    print('Offline E2E PASS: offline reopen, atomic local save, repeated clicks, browser restart, lost commit response, two-tab retry, immutable payload, retained acknowledgment, failed local write.')

if __name__=='__main__':
    run()
