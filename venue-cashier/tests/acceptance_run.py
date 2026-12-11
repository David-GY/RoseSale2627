"""Real-process, real-browser acceptance/load measurements on disposable event data.

Run: python tests/acceptance_run.py [--probe] [--ui-sales 30] [--load-sales 500]
No real event database, credentials or browser profiles are used.
"""
import argparse
import asyncio
import copy
from contextlib import closing
import json
import math
import os
import platform
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import create_app
from playwright.async_api import async_playwright, expect


def summary(values):
    ordered=sorted(values)
    return {'n':len(values),'median_ms':round(statistics.median(values),2),'p95_ms':round(ordered[math.ceil(len(ordered)*.95)-1],2),'max_ms':round(max(values),2)} if values else {}


async def run(args):
    output=Path('test-results');output.mkdir(exist_ok=True)
    report={'configuration':{'os':platform.platform(),'python':platform.python_version(),'server':'Waitress, 8 threads; SQLite WAL + synchronous FULL','network':'127.0.0.1 loopback — NOT physical LAN','profiles':'two separate persistent Chromium profile directories','viewport':'1366x900; second touch emulation 1024x900','workload':{'ui_sales_each':args.ui_sales,'http_sales_each':args.load_sales,'http_clients':4,'event_assumption':'two cashiers; 2,000 sales/event; no measured organizer forecast supplied','margin':'four simultaneous clients, unpaced request loops; two additional cashier accounts'}} , 'checks':{},'metrics':{},'failures':[]}
    check=lambda name,value:report['checks'].update({name:bool(value)})
    if sys.platform=='win32':
        host=json.loads(subprocess.check_output(['powershell','-NoProfile','-Command',"[pscustomobject]@{cpu=(Get-CimInstance Win32_Processor).Name;ram_bytes=(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory}|ConvertTo-Json"],text=True))
        report['configuration']['host']=host
    report['configuration']['cpu_throttling']='none; desktop host, not a physical tablet benchmark'
    with tempfile.TemporaryDirectory(prefix='rose-acceptance-') as temp:
        root=Path(temp);database=root/'rose.sqlite'
        application=create_app({'TESTING':True,'DATABASE':str(database),'SECRET_KEY':'acceptance-fixture'})
        runner=application.test_cli_runner()
        assert runner.invoke(args=['init-db']).exit_code==0
        assert runner.invoke(args=['seed-demo']).exit_code==0
        for account in ['256301','256302']:assert runner.invoke(args=['add-user',account]).exit_code==0
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        base=f'http://127.0.0.1:{port}'
        env=dict(os.environ,ROSE_DATA_DIR=temp,ROSE_PORT=str(port),ROSE_HOST='127.0.0.1',PYTHONIOENCODING='utf-8')
        for name in ['ROSE_DATABASE','ROSE_PUBLIC_DEMO','ROSE_HTTPS','ROSE_BACKUP_DIR','ROSE_BACKUP_SECONDS','ROSE_SESSION_SECRET']:env.pop(name,None)
        log=(output/'acceptance-server.log').open('w',encoding='utf-8')
        process=None
        def start():
            nonlocal process
            process=subprocess.Popen([sys.executable,'app.py'],env=env,stdout=log,stderr=log)
        async def ready():
            for _ in range(200):
                try:
                    with urlopen(base+'/login',timeout=.2) as response:
                        if response.status==200:return
                except Exception:pass
                await asyncio.sleep(.05)
            raise AssertionError('Test server did not become ready')
        start()
        try:
            await ready()
            async with async_playwright() as p:
                contexts=[]
                try:
                    for i in range(2):contexts.append(await p.chromium.launch_persistent_context(str(root/f'profile-{i}'),headless=True,viewport={'width':1366 if i==0 else 1024,'height':900},has_touch=i==1))
                    pages=[await context.new_page() for context in contexts]
                    errors=[];requests=[[],[]]
                    for i,page in enumerate(pages):
                        page.on('pageerror',lambda error:errors.append(str(error)))
                        page.on('request',lambda request,i=i:requests[i].append({'method':request.method,'url':request.url}))
                        await page.goto(base+'/login')
                        await page.get_by_label('Student ID number',exact=True).fill(str(256299+i))
                        await page.get_by_role('button',name='Sign in',exact=True).click()
                        await expect(page.locator('#connection')).to_contain_text('Server reachable')
                        await page.get_by_role('button',name='Shift',exact=True).click()
                        await page.get_by_label('Shift opening reference',exact=False).fill('acceptance-opening')
                        await page.get_by_role('button',name='Open shift',exact=True).click()
                        await expect(page.locator('#notice')).to_contain_text('Shift opened')
                    report['configuration']['browser']=await pages[0].evaluate('navigator.userAgent')
                    bindings=[await page.evaluate("async()=>await Outbox.read('meta','device:'+document.body.dataset.installation)") for page in pages]
                    check('independent_browser_device_credentials',bindings[0]['secret']!=bindings[1]['secret'])
                    admin=application.test_client()
                    admin.get('/login')
                    with admin.session_transaction() as session:token=session['csrf']
                    admin.post('/login',data={'csrf':token,'student_id':'256298'})
                    def admin_post(path,body):
                        with admin.session_transaction() as session:token=session['csrf']
                        return admin.post(path,json=dict(body,operation_id=str(uuid4())),headers={'X-CSRF-Token':token})
                    for product in [1,5,7]:assert admin_post('/api/stock/receive',{'product_id':product,'quantity':10000,'reason':'Acceptance synthetic stock'}).status_code==200
                    for page in pages:
                        shift=await page.evaluate("async()=>await api('/api/shift')")
                        assert admin_post('/api/offline-grants',{'shift_id':shift['id'],'allocation':{'1':999,'5':999,'7':999}}).status_code==200
                        await page.reload()
                        await expect(page.locator('#connection')).to_contain_text('Server reachable')
                    check('no_history_fetch_on_checkout_startup',all(not any(r['method']=='GET' and '/api/sales' in r['url'] for r in rows) for rows in requests))
                    check('no_third_party_checkout_requests',all(all(r['url'].startswith(base) for r in rows) for rows in requests))
                    # Tight red-capable probe: previously accepted negative stock consumption.
                    probe=await pages[0].evaluate("""async()=>{
                      const meta=(await Outbox.all('meta')).find(r=>r?.grant),body=document.body;
                      const record={id:crypto.randomUUID(),owner:Number(body.dataset.user),studentId:body.dataset.studentId,installation:body.dataset.installation,created:Date.now(),total:0,
                        payload:{transaction_id:'',device:meta.shift.device,shift_id:meta.shift.id,offline_grant:meta.grant.id,client_at:new Date().toISOString(),items:[{product_id:1,revision:meta.grant.catalog.find(p=>p.id===1).revision,quantity:-10}],method:'cash',received:0}};
                      record.payload.transaction_id=record.id;
                      try{await Outbox.recover([record],record.owner,record.installation);return false;}catch{return true;}
                    }""")
                    check('invalid_negative_quantity_recovery_rejected',probe)
                    if not probe:report['failures'].append('Malformed recovery record with negative quantity accepted; can distort local allocation accounting.')
                    if args.probe:
                        report['configuration']['probe_only']=True
                        return report
                    # Browser-side timestamps exclude Python/Playwright transport overhead.
                    for page in pages:
                        await page.evaluate("""()=>{
                          window.acceptanceMetrics={cart:[],local:[],server:[]};window.saleStart=0;
                          document.addEventListener('click',e=>{
                            if(e.target.closest('.product')||e.target.closest('.quantity button')){const start=performance.now();requestAnimationFrame(()=>window.acceptanceMetrics.cart.push(performance.now()-start));}
                            if(e.target.closest('#checkout'))window.saleStart=performance.now();
                          },true);
                          const dialog=document.querySelector('#success-dialog');
                          new MutationObserver(()=>{if(dialog.open&&window.saleStart){window.acceptanceMetrics.local.push(performance.now()-window.saleStart);}}).observe(dialog,{attributes:true,attributeFilter:['open']});
                          const update=Outbox.update;
                          Outbox.update=async(record,queue)=>{const value=await update(record,queue);if(record.state==='Confirmed by server'&&window.saleStart){window.acceptanceMetrics.server.push(performance.now()-window.saleStart);window.saleStart=0;}return value;};
                        }""")
                    async def cashier(page,index):
                        for n in range(args.ui_sales):
                            product=['Single red rose','Rose Sale tote bag','Message card'][n%3]
                            button=page.get_by_role('button',name='Add '+product+',',exact=False)
                            # Keyboard on profile 1; touch on profile 2.
                            if index==0:await button.focus();await page.keyboard.press('Enter')
                            else:await button.tap()
                            before=len(requests[index])
                            increment=page.get_by_role('button',name='Increase '+product,exact=True)
                            if index==0:await increment.focus();await page.keyboard.press('Enter')
                            else:await increment.tap()
                            assert not any('/api/' in r['url'] for r in requests[index][before:]),'Cart increment performed a network request'
                            await page.get_by_role('button',name='Exact amount',exact=True).click()
                            await page.get_by_label('Cash received and goods handed over',exact=True).check()
                            await page.get_by_role('button',name='Complete sale',exact=True).click()
                            await expect(page.locator('#success-dialog')).to_be_visible()
                            await page.evaluate("""async()=>{const deadline=performance.now()+15000;while(window.acceptanceMetrics.server.length<window.acceptanceMetrics.local.length){if(performance.now()>deadline)throw Error('No matching server acknowledgement');await new Promise(r=>setTimeout(r,10));}}""")
                            await page.get_by_role('button',name='Next sale',exact=True).click()
                    await asyncio.gather(cashier(pages[0],0),cashier(pages[1],1))
                    check('keyboard_and_emulated_touch_checkout',True)
                    with closing(sqlite3.connect(database)) as connection:
                        assert connection.execute('SELECT count(*) FROM sales').fetchone()[0]==2*args.ui_sales
                        assert connection.execute('SELECT count(DISTINCT transaction_id) FROM sales').fetchone()[0]==2*args.ui_sales
                    check('two_profile_simultaneous_ui_checkout_exact_counts',True)
                    metrics=[await page.evaluate('window.acceptanceMetrics') for page in pages]
                    for name in ['cart','local','server']:report['metrics'][name]=summary([x for profile in metrics for x in profile[name]])
                    check('cart_increments_without_api_calls',True)
                    # Real server termination/restart with both committed and not-yet-uploaded records.
                    saved=await pages[0].evaluate("async()=> (await Outbox.all('sales'))[0]")
                    recovery_checks=await pages[0].evaluate("""async()=>{
                      const original=(await Outbox.all('sales'))[0],before=(await Outbox.all('sales')).length;
                      const mutations=[r=>r.payload.items[0].quantity=-1,r=>r.payload.items[0].quantity=.5,r=>r.payload.items.push({...r.payload.items[0]}),r=>r.total++,r=>r.id='not-a-uuid',r=>r.owner++,r=>r.snapshots[0].price=-1,r=>r.payload.offline_grant=[r.payload.offline_grant]];
                      for(const mutate of mutations){const r=structuredClone(original);mutate(r);let rejected=false;try{await Outbox.recover([r],original.owner,original.installation);}catch{rejected=true;}if(!rejected)throw Error('Malformed recovery accepted');}
                      const reordered=structuredClone(original);reordered.payload=Object.fromEntries(Object.entries(reordered.payload).reverse());
                      await Outbox.recover([original,reordered,original],original.owner,original.installation);
                      return (await Outbox.all('sales')).length===before;
                    }""")
                    check('recovery_validation_atomic_and_key_order_idempotent',recovery_checks)
                    await contexts[0].set_offline(True)
                    await pages[0].get_by_role('button',name='Add Single red rose,',exact=False).click()
                    await pages[0].get_by_role('button',name='Exact amount',exact=True).click()
                    await pages[0].get_by_role('button',name='Complete sale',exact=True).click()
                    await expect(pages[0].locator('#success-dialog')).to_be_visible()
                    pending=await pages[0].evaluate("async()=> (await Outbox.all('sales')).find(r=>r.state!=='Confirmed by server')")
                    assert pending
                    process.terminate();process.wait(timeout=10);start();await ready()
                    await pages[0].reload()
                    assert (await pages[0].evaluate('async id=>await Outbox.read("sales",id)',pending['id']))['payload']==pending['payload']
                    await contexts[0].set_offline(False)
                    await pages[0].get_by_role('button',name='Sync',exact=True).click()
                    await pages[0].evaluate("async id=>{for(let n=0;n<200;n++){if((await Outbox.read('sales',id))?.state==='Confirmed by server')return;await new Promise(r=>setTimeout(r,50));}throw Error('Restarted queue did not sync');}",pending['id'])
                    assert (await pages[0].evaluate('async payload=>await api("/api/sales",payload)',saved['payload']))['transaction_id']==saved['id']
                    check('real_server_process_restart_retains_commits',True)
                    check('real_server_process_restart_preserves_pending_upload',True)
                    # Same-UUID changed payload must surface as Needs attention in the real UI.
                    altered=copy.deepcopy(saved);altered['payload']['received']+=100;altered['state']='Saved on this device — awaiting upload'
                    await pages[0].evaluate("async r=>await Outbox.update(r,{id:r.id,attempts:0,next:0})",altered)
                    await pages[0].get_by_role('button',name='Sync',exact=True).click()
                    await expect(pages[0].locator('#local-records')).to_contain_text('different contents')
                    await expect(pages[0].locator('#local-records')).to_contain_text('Needs attention')
                    await pages[0].evaluate("async r=>await Outbox.update(r,null)",saved)
                    check('changed_uuid_payload_visible_conflict',True)
                    # Load margin: four independent HTTP sessions, real auth/API/SQL, realistic mixed items.
                    clients=[];load_payloads=[]
                    for n,account in enumerate(['256299','256300','256301','256302']):
                        client=application.test_client();client.environ_base['HTTP_X_DEVICE_KEY']='acceptance-load-secret-00000000000000000'
                        client.get('/login')
                        with client.session_transaction() as session:token=session['csrf']
                        client.post('/login',data={'csrf':token,'student_id':account})
                        def direct(path,data):
                            with client.session_transaction() as session:csrf=session['csrf']
                            return client.post(path,json=dict(data,operation_id=str(uuid4())),headers={'X-CSRF-Token':csrf})
                        if n<2:
                            # Existing browser shifts stay intact. Margin accounts use separate accounts below.
                            pass
                        else:
                            shift=direct('/api/shifts',{'device':f'load-{n}','device_key':'acceptance-load-secret-00000000000000000'})
                            assert shift.status_code==200
                            assert admin_post('/api/offline-grants',{'shift_id':shift.json['id'],'allocation':{'1':999,'5':999,'7':999}}).status_code==200
                        context=await p.request.new_context(base_url=base)
                        await context.get('/login')
                        # Obtain CSRF through the actual rendered login form, never logged.
                        import re
                        csrf=re.search(r'name="csrf" value="([^"]+)"',await (await context.get('/login')).text())[1]
                        await context.post('/login',form={'csrf':csrf,'student_id':account})
                        if n<2:
                            binding=await pages[n].evaluate("async()=>await Outbox.read('meta','device:'+document.body.dataset.installation)")
                            device_key=binding['secret']
                        else:device_key='acceptance-load-secret-00000000000000000'
                        identity=await (await context.get('/api/session')).json()
                        state=await context.storage_state()
                        await context.dispose()
                        context=await p.request.new_context(base_url=base,storage_state=state,extra_http_headers={'X-CSRF-Token':identity['csrf'],'X-Device-Key':device_key})
                        shift_data=await (await context.get('/api/shift')).json()
                        grant_response=await context.get('/api/offline-grants/'+str(shift_data['id']));assert grant_response.ok
                        grant=await grant_response.json()
                        clients.append(context);load_payloads.append((shift_data,grant))
                    with closing(sqlite3.connect(database)) as connection:
                        before_money=dict(connection.execute('SELECT p.method,sum(s.total) FROM sales s JOIN payments p ON p.sale_id=s.id GROUP BY p.method'))
                        before_stock={(r[0],r[1]):r[2] for r in connection.execute("SELECT location,product_id,sum(quantity) FROM stock_ledger WHERE location LIKE 'grant:%' GROUP BY location,product_id")}
                    timings=[];load_ids=[];expected_money=dict(before_money);expected_stock=dict(before_stock)
                    async def load_client(client,n):
                        shift,grant=load_payloads[n]
                        for sale in range(args.load_sales):
                            product=grant['catalog'][sale%3]
                            uid=str(uuid4());gcash=sale%5==0
                            payload={'transaction_id':uid,'device':shift['device'],'shift_id':shift['id'],'offline_grant':grant['id'],'client_at':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),'items':[{'product_id':product['id'],'revision':product['revision'],'quantity':1}], 'method':'gcash' if gcash else 'cash','received':0 if gcash else product['price']}
                            start_time=time.perf_counter();response=await client.post('/api/sales',data=payload)
                            timings.append((time.perf_counter()-start_time)*1000)
                            assert response.ok,(response.status,await response.text())
                            result=await response.json();assert result['transaction_id']==uid
                            if gcash:assert result['payment']['status']=='pending_verification'
                            load_ids.append(uid)
                            expected_money[payload['method']]=expected_money.get(payload['method'],0)+product['price']
                            stock_key=('grant:'+grant['id'],product['id']);expected_stock[stock_key]-=1
                            if sale%25==0:
                                repeated=await client.post('/api/sales',data=payload)
                                assert (await repeated.json())['id']==result['id']
                    start_time=time.perf_counter()
                    await asyncio.gather(*(load_client(client,n) for n,client in enumerate(clients)))
                    elapsed=time.perf_counter()-start_time
                    report['metrics']['four_client_http_confirmation']=summary(timings)
                    report['metrics']['load_wall_seconds']=round(elapsed,2)
                    report['metrics']['load_sales_per_second']=round(len(load_ids)/elapsed,2)
                    with closing(sqlite3.connect(database)) as connection:
                        assert connection.execute('SELECT count(*) FROM sales').fetchone()[0]==2*args.ui_sales+1+4*args.load_sales
                        assert connection.execute('SELECT count(DISTINCT transaction_id) FROM sales').fetchone()[0]==2*args.ui_sales+1+4*args.load_sales
                        assert connection.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
                        totals=connection.execute("SELECT sum(s.total) FROM sales s JOIN payments p ON p.sale_id=s.id WHERE p.method='gcash' AND p.status='paid'").fetchone()[0]
                        assert totals is None
                        assert dict(connection.execute('SELECT p.method,sum(s.total) FROM sales s JOIN payments p ON p.sale_id=s.id GROUP BY p.method'))==expected_money
                        assert {(r[0],r[1]):r[2] for r in connection.execute("SELECT location,product_id,sum(quantity) FROM stock_ledger WHERE location LIKE 'grant:%' GROUP BY location,product_id")}==expected_stock
                    report['reconciled_totals_centavos']=expected_money
                    check('four_client_margin_exact_counts_with_retries',True)
                    check('load_money_and_allocation_effects_exactly_once',True)
                    check('pending_gcash_not_verified_revenue_under_load',True)
                    check('no_javascript_errors',not errors)
                    report['javascript_errors']=errors
                    # Large retained-device history cost, using real imported records and IDB writes.
                    retained=await pages[0].evaluate("async()=>{const base=(await Outbox.all('sales'))[0];const rows=[];for(let n=0;n<1000;n++){const r=structuredClone(base);r.id=crypto.randomUUID();r.payload.transaction_id=r.id;r.payload.offline_grant='archived-grant-'+n;rows.push(r);}await Outbox.recover(rows,base.owner,base.installation);for(const r of rows){r.state='Confirmed by server';await Outbox.update(r,null);}const r=structuredClone(base);r.id=crypto.randomUUID();r.payload.transaction_id=r.id;r.payload.items[0].quantity=1;r.snapshots[0].quantity=1;r.total=r.snapshots[0].price;r.payload.received=r.total;r.state='Saved on this device — awaiting upload';const start=performance.now();await Outbox.finalize(r,'benchmark-draft',{'1':999,'5':999,'7':999});return {retained:1000,local_transaction_ms:performance.now()-start};}")
                    report['metrics']['retained_history_probe']=retained
                    for client in clients:await client.dispose()
                finally:
                    for context in contexts:await context.close()
        finally:
            if process and process.poll() is None:process.terminate();process.wait(timeout=10)
            log.close()
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--probe',action='store_true');parser.add_argument('--ui-sales',type=int,default=30);parser.add_argument('--load-sales',type=int,default=500)
    args=parser.parse_args()
    result=asyncio.run(run(args))
    destination=Path('test-results')/('acceptance-probe.json' if args.probe else 'acceptance-results.json')
    destination.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,indent=2))
    if result['failures'] or not all(result['checks'].values()):sys.exit(1)
