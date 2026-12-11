'use strict';
const $ = (selector) => document.querySelector(selector);
const canonical = value => JSON.stringify(value, (_,v)=>v && typeof v==='object' && !Array.isArray(v) ? Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])) : v);
const money = (centavos) => new Intl.NumberFormat('en-PH', {style: 'currency', currency: 'PHP'}).format(centavos / 100);
function cents(value) {
  if (!/^\d{1,7}(\.\d{1,2})?$/.test(value.trim())) throw new Error('Enter a peso amount with at most two decimal places.');
  const [whole, fraction = ''] = value.trim().split('.');
  const amount = Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
  if (amount > 100000000) throw new Error('Amount exceeds the allowed limit.');
  return amount;
}
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}
const deviceReady=Outbox.read('meta','device:'+document.body.dataset.installation).then(value=>{window.roseDeviceKey=value?.secret||'';return value;}).catch(()=>null);
async function runOperation(path,body) {
  if(/^\/api\/sales\/\d+\//.test(path)&&!body.transaction_id){const receipt=$('.receipt');if(!receipt)throw new Error('Open original receipt before this action.');body={...body,transaction_id:receipt.dataset.transactionId};}
  const owner=Number(document.body.dataset.user), installation=document.body.dataset.installation;
  return navigator.locks.request('rose-operator-actions',async()=>{
    const previous=(await Outbox.all('operations')).find(r=>r.owner===owner&&r.installation===installation&&r.path===path&&canonical(r.body)===canonical(body));
    const record=previous||{id:crypto.randomUUID(),owner,studentId:document.body.dataset.studentId,installation,path,body,state:'awaiting confirmation',created:Date.now()};
    await Outbox.put('operations',record.id,record);
    try {
      const identity=await api('/api/session');if(identity.cashier_id!==owner)throw new Error('Original operator must sign in.');
      $('meta[name=csrf-token]').content=identity.csrf;
      const result=await api(path,{...body,operation_id:record.id,...(record.result?.recovery_proof?{_recovery_proof:record.result.recovery_proof}:{})});
      record.state='Confirmed by server';record.result=result;await Outbox.put('operations',record.id,record);
      if(result.needs_review)throw new Error(result.error);
      return result;
    }catch(error){record.error=error.message;await Outbox.put('operations',record.id,record);throw error;}
  });
}
async function api(path, body) {
  await deviceReady;
  const response = await fetch(path, {signal:AbortSignal.timeout(10000),method: body === undefined ? 'GET' : 'POST',
    headers: {'Content-Type': 'application/json', 'X-Device-Key':window.roseDeviceKey||'', 'X-CSRF-Token': $('meta[name=csrf-token]').content},
    body: body === undefined ? undefined : JSON.stringify(body)});
  const data = await response.json().catch(() => ({error: 'Unexpected server response. Keep the saved checkout and retry.'}));
  if (!response.ok) { const error = new Error(data.error || 'Request failed.'); error.status = response.status; throw error; }
  return data;
}
function notice(message, success = false) {
  const target = $('#notice') || $('#receipt-notice');
  if (!target) return;
  target.textContent = message; target.hidden = false; target.classList.toggle('success', success);
}
function handle(action) { return async (event) => { event?.preventDefault(); try { await action(event); } catch (error) { notice(error.message); } }; }

if($('#release-goods'))$('#release-goods').onclick=handle(async()=>{if(!confirm('Confirm goods are physically handed over and payment has been checked.'))return;await runOperation(`/api/sales/${$('.receipt').dataset.saleId}/fulfill`,{reason:'Goods handed over'});location.reload();});
if($('#restock'))$('#restock').onclick=handle(async()=>{await runOperation(`/api/sales/${$('.receipt').dataset.saleId}/restock`,{quantities:JSON.parse($('#restock-quantities').value),reason:$('#restock-reason').value});location.reload();});
if ($('#print')) $('#print').onclick = () => window.print();
if ($('#action-form')) $('#action-form').onsubmit = handle(async () => {
  const kind = $('#action-kind').value;
  if (!window.confirm(`Record ${kind} for this sale? ${kind==='refund'?'Confirm money was actually returned manually; this action does not transfer money.':''} This action is permanent.`)) return;
  await runOperation(`/api/sales/${$('.receipt').dataset.saleId}/action`, {kind, reason: $('#action-reason').value, reference: $('#action-reference').value});
  location.reload();
});

if ($('#cashier-app')) {
  const user = document.body.dataset.user;
  const key = `rose-sale:${document.body.dataset.installation}:${user}`;
  let products = [], cart = [], shift = null, pending = null, category = 'All', busy = false, storageReady = true;
  let device = '';
  let grant = null, lastSync = null, reachable = false, retryTimer;
  const owner = Number(user), installation = document.body.dataset.installation;
  const uuid = () => crypto.randomUUID();
  function save() { return Outbox.put('drafts',key,{cart,device}); }
  async function restore() {
    try {
      if(!window.isSecureContext || !navigator.serviceWorker || !navigator.locks) throw new Error('Trusted HTTPS, service workers and Web Locks are required.');
      const stored=await Outbox.read('drafts',key)||{};
      let binding=await Outbox.read('meta','device:'+installation);
      if(!binding){binding={device:stored.device||`Desk-${uuid().slice(0,8)}`,secret:uuid()+uuid()};await Outbox.put('meta','device:'+installation,binding);}
      window.roseDeviceKey=binding.secret;device=binding.device;cart=stored.cart||[];
      await save();
      const cached=await Outbox.read('meta',key);
      if(cached) {products=cached.products;shift=cached.shift;grant=cached.grant;}
      if(await Outbox.read('meta',key+':signed-out'))grant=null;
      const legacy=localStorage.getItem(key);
      if(legacy) {
        const old=JSON.parse(legacy);
        if(old.pending) throw new Error('Legacy uncertain checkout exists. Export the old browser data and reconcile its UUID before offline use.');
      }
      const persistent=navigator.storage?.persist ? await navigator.storage.persist() : false;
      await navigator.serviceWorker.register('/sw.js');
      await navigator.serviceWorker.ready;
      try {const response=await fetch('/');if(response.ok&&!response.redirected)await (await caches.open('rose-shell-4')).put('/',response);}catch{if(!await caches.match('/'))throw new Error('Offline shell was not cached. Connect for first-time setup.');}
      lastSync=await Outbox.read('meta',key+':last-sync');
      $('#offline-status').textContent=`Storage persistence ${persistent?'granted':'not granted; eviction remains possible'}. Acknowledged records retained at least 30 days; no automatic deletion.`;
      storageReady=true;
    } catch(error) {storageReady=false; notice(`${error.message} Durable recording unavailable: use the numbered paper receipt book; do not collect payment on an unsaved electronic sale.`);}
    renderCatalog();renderCart();
  }
  let localLock = false;
  // A second tab for the same cashier must not overwrite an uncertain submission.
  const channel = 'BroadcastChannel' in window ? new BroadcastChannel(key) : null;
  if (channel) {
    channel.onmessage = event => { if (event.data === 'changed') { localLock = true; notice('This cashier is active in another tab. Reload this tab before continuing.'); renderCart(); } };
  }
  function storeChange() { save().catch(error=>{storageReady=false;notice(`Local write failed: ${error.message}. Use numbered paper fallback.`);renderCart();}); }
  function total() { return cart.reduce((sum, item) => sum + item.price * item.quantity, 0); }
  function method() { return $('input[name=method]:checked').value; }
  function renderCatalog() {
    const categories = ['All', ...new Set(products.filter(p => p.active).map(p => p.category))];
    $('#categories').replaceChildren(...categories.map(name => {
      const button = el('button', name, name === category ? 'selected' : '');
      button.setAttribute('aria-pressed', String(name === category));
      button.onclick = () => { category = name; renderCatalog(); }; return button;
    }));
    const query = $('#search').value.toLowerCase();
    const matches = products.filter(p => p.active && (category === 'All' || p.category === category) && `${p.name} ${p.sku}`.toLowerCase().includes(query));
    $('#products').replaceChildren(...matches.map(product => {
      const button = el('button', undefined, 'product'); button.dataset.category = product.category;
      button.setAttribute('aria-label', `Add ${product.name}, ${money(product.price)}`);
      button.append(el('span', product.sku, 'sku'), el('strong', product.name), el('span', money(product.price), 'price'));
      button.disabled = Boolean(pending || busy || localLock);
      button.onclick = handle(async () => {
        const line = cart.find(item => item.id === product.id);
        if (line && line.revision !== product.revision) throw new Error('This cart has an older price. Clear the cart and review current prices.');
        if (line) { if (line.quantity >= 999) throw new Error('Maximum 999 per item.'); line.quantity++; }
        else cart.push({...product, quantity: 1});
        $('#notice').hidden = true;
        storeChange(); renderCart();
      }); return button;
    }));
    if (!matches.length) $('#products').append(el('p', 'No matching products. Try another search or ask an administrator to add products.', 'muted'));
    if ($('#admin-products')) renderAdmin();
  }
  function renderCart() {
    const locked = Boolean(pending || busy || localLock);
    $('#cart').replaceChildren(...cart.map(item => {
      const line = el('div', undefined, 'cart-line');
      const heading = el('div', undefined, 'cart-line-heading');
      heading.append(el('strong', item.name), el('span', money(item.price * item.quantity)));
      const controls = el('div', undefined, 'quantity');
      for (const [label, delta] of [['−', -1], ['+', 1]]) {
        const button = el('button', label); button.disabled = locked;
        button.setAttribute('aria-label', `${delta < 0 ? 'Decrease' : 'Increase'} ${item.name}`);
        button.onclick = handle(async () => { item.quantity = Math.max(1, Math.min(999, item.quantity + delta)); storeChange(); renderCart(); });
        controls.append(button);
        if (delta < 0) {
          const input = el('input'); input.type = 'number'; input.min = 1; input.max = 999; input.value = item.quantity; input.disabled = locked; input.setAttribute('aria-label', `Quantity of ${item.name}`);
          input.onchange = handle(async () => { const qty = Number(input.value); if (!Number.isInteger(qty) || qty < 1 || qty > 999) { input.value = item.quantity; throw new Error('Quantity must be 1 to 999.'); } item.quantity = qty; storeChange(); renderCart(); });
          controls.append(input);
        }
      }
      const remove = el('button', 'Remove', 'remove subtle'); remove.disabled = locked;
      remove.setAttribute('aria-label', `Remove ${item.name}`);
      remove.onclick = handle(async () => { cart = cart.filter(p => p.id !== item.id); storeChange(); renderCart(); });
      controls.append(remove); line.append(heading, controls); return line;
    }));
    if (!cart.length) $('#cart').append(el('p', 'Your cart is ready.\nChoose a product to start a sale.', 'empty'));
    $('#total').textContent = money(total());
    let received = 0; try { received = cents($('#received').value || '0'); } catch { /* Label remains useful during entry. */ }
    $('#change').textContent = received >= total() ? money(received - total()) : `Short ${money(total() - received)}`;
    $('#cash-fields').hidden = method() !== 'cash'; $('#gcash-note').hidden = method() !== 'gcash';
    $('#clear').disabled = locked; $('#exact').disabled = locked; $('#received').disabled = locked;
    $('#payment-options').disabled = locked;
    $('#checkout').disabled = busy || localLock || !storageReady || (!pending && (!cart.length || !shift));
    $('#checkout').textContent = busy ? 'Saving sale…' : pending ? 'Retry saved checkout' : 'Complete sale';
    $('#checkout-note').textContent = pending ? `Awaiting confirmation: ${pending.transaction_id}. Keep this browser data and retry. Editing is locked.` : 'Draft. Finalized sales are saved locally before upload.';
    $('#shift-indicator').textContent = shift ? `Student ID ${document.body.dataset.studentId}` : 'Open a shift in the Shift tab to begin.';
    document.querySelectorAll('.product').forEach(button => { button.disabled = locked; });
  }
  async function load() {
    await restore();
    if(!storageReady)return;
    try {
      const identity=await api('/api/session');
      if(identity.cashier_id!==owner) throw new Error('Sign in as the original cashier to resume uploads.');
      await Outbox.put('meta',key+':signed-out',false);
      $('meta[name=csrf-token]').content=identity.csrf;
      [products,shift]=await Promise.all([api('/api/catalog'),api('/api/shift')]);
      if(shift) try {grant=await api(`/api/offline-grants/${shift.id}`);} catch {grant=null;}
      if(grant&&Date.now()<=Date.parse(grant.expires_at))products=grant.catalog;
      await Outbox.put('meta',key,{products,shift,grant});
      reachable=true;$('#connection').textContent='Server reachable';renderCatalog();renderCart();await renderShift();
    } catch(error) {reachable=false;$('#connection').textContent='Server not reachable / sign-in required';notice(error.message);}
    if(storageReady){await status();sync();}
  }
  async function status() {
    const rows=(await Outbox.all('sales')).filter(r=>r.owner===owner&&r.installation===installation);
    const waiting=rows.filter(r=>r.state!=='Confirmed by server');
    $('#connection').textContent=`${reachable?'Server reachable':'Server unreachable or authentication required'} | Pending ${waiting.length} | Oldest ${waiting.length?Math.floor((Date.now()-Math.min(...waiting.map(r=>r.created)))/60000)+' min':'none'} | Last sync ${lastSync||'none'}`;
    $('#local-records').replaceChildren(...rows.map(r=>el('p',`${r.id}: ${r.state}. Payment: ${r.receipt ? 'last server report '+r.receipt.payment.status : r.payload.method==='gcash'?'PENDING GCash — hold goods':'cash receipt recorded'}${r.error?' — '+r.error:''}`)));
    $('#close-shift button').disabled=waiting.length>0;
  }
  async function sync(manual=false) {
    if(!storageReady)return;
    if(!manual&&await Outbox.read('meta',key+':recovery-mode'))return;
    await navigator.locks.request('rose-outbox-sync',{ifAvailable:true},async lock=>{
      if(!lock)return;
      const queues=await Outbox.all('queue');
      for(const q of queues) {
        const record=await Outbox.read('sales',q.id);
        if(!record||record.owner!==owner||record.installation!==installation||record.state==='Needs attention'||(!manual&&q.next>Date.now()))continue;
        try {
          const identity=await api('/api/session');
          reachable=true;
          if(identity.cashier_id!==record.owner) throw Object.assign(new Error('Original cashier must sign in; uploads paused.'),{status:401});
          if(!identity.durable) throw Object.assign(new Error('Public sample is not a durable server. Use event server; local record retained.'),{status:409});
          $('meta[name=csrf-token]').content=identity.csrf;
          const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),15000);
          let response;
          try {response=await fetch('/api/sales',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':identity.csrf,'X-Device-Key':window.roseDeviceKey},body:JSON.stringify(record.payload),signal:controller.signal});} finally {clearTimeout(timer);}
          const result=await response.json();
          if(!response.ok)throw Object.assign(new Error(result.error),{status:response.status});
          if(!result.payment||result.payment.method!==record.payload.method||result.payment.received!==record.payload.received||!['paid','pending_verification'].includes(result.payment.status)||!result.durable||result.transaction_id!==record.id||result.cashier_id!==owner||result.device!==record.payload.device||result.total!==record.total||canonical(result.committed_payload)!==canonical(record.payload)||!result.receipt||result.sync_status!=='synced') throw Object.assign(new Error('Server acknowledgement mismatch. Reconcile by UUID.'),{status:409});
          record.state='Confirmed by server';record.acknowledgedAt=Date.now();record.receipt=result;record.error=null;
          await Outbox.update(record,null);lastSync=new Date().toLocaleString();await Outbox.put('meta',key+':last-sync',lastSync);
        } catch(error) {
          record.error=error.message;
          if(error.status===401||error.status===403) {record.error='Authentication required. Sign in as original student ID; queue retained.';await Outbox.update(record,q);break;}
          if(error.status>=400&&error.status<500&&![408,429].includes(error.status))record.state='Needs attention';
          else {reachable=false;q.attempts++;q.next=Date.now()+Math.min(300000,1000*2**Math.min(q.attempts,9))*(0.75+Math.random()/2);}
          await Outbox.update(record,q);
        }
      }
    });
    await status();clearTimeout(retryTimer);retryTimer=setTimeout(()=>sync().catch(e=>notice(e.message)),15000);
  }
  $('#restore-replay').onclick=handle(async()=>{
    if(!confirm('Only use against an isolated restored spare after administrator reconciliation. This revalidates retained sales and operations with original UUIDs. Do not reconnect old primary or start selling until every dependency and balance has been verified.'))return;
    await Outbox.put('meta',key+':recovery-mode',true);
    for(const r of await Outbox.all('sales'))if(r.owner===owner&&r.installation===installation){r.state='Saved on this device — awaiting upload';await Outbox.update(r,{id:r.id,attempts:0,next:0});}
    for(const op of await Outbox.all('operations'))if(op.owner===owner&&op.installation===installation)await Outbox.put('operations',op.id,{...op,state:'awaiting confirmation'});
    notice('Retained records marked for explicit recovery. Reconcile and replay dependencies through the administrator recovery plan; automatic new sales must remain stopped.');await status();
  });
  $('#sync-now').onclick=handle(async()=>{
    for(let pass=0;pass<2;pass++) {
      for(const op of (await Outbox.all('operations')).sort((a,b)=>a.created-b.created))if(op.owner===owner&&op.installation===installation&&op.state!=='Confirmed by server') {
        try{await runOperation(op.path,op.body);}catch(error){notice(`Operation retained: ${op.id}: ${error.message}`);}
      }
      await sync(true);
    }
  });
  $('#recovery-finish').onclick=handle(async()=>{
    const pending=(await Outbox.all('sales')).some(r=>r.owner===owner&&r.installation===installation&&r.state!=='Confirmed by server')||(await Outbox.all('operations')).some(r=>r.owner===owner&&r.installation===installation&&r.state!=='Confirmed by server');
    if(pending)throw new Error('Resolve every retained sale and operation before completing recovery.');
    if(!confirm('Named administrator has verified stock counts, payment/refund evidence, original UUIDs, backups and all affected devices. Finish this device recovery?'))return;
    await Outbox.put('meta',key+':recovery-mode',false);notice('Device recovery reconciled. Obtain a new physical allocation before selling.',true);
  });
  $('#export-local').onclick=handle(async()=>{
    if(!confirm('Recovery files contain sensitive payment and cashier data. Save to an encrypted operator-controlled drive; do not share publicly.'))return;
    const operations=(await Outbox.all('operations')).filter(r=>r.owner===owner&&r.installation===installation);
    const records=(await Outbox.all('sales')).filter(r=>r.owner===owner&&r.installation===installation);
    const url=URL.createObjectURL(new Blob([JSON.stringify({format:'rose-recovery-1',records,operations})],{type:'application/json'}));
    const link=el('a');link.href=url;link.download='rose-sensitive-recovery.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
  $('#import-local').onchange=handle(async e=>{
    const file=e.target.files[0];if(!file||file.size>5000000)throw new Error('Recovery file too large.');
    const data=JSON.parse(await file.text());if(data.format!=='rose-recovery-1')throw new Error('Unknown recovery format.');
    await Outbox.recover(data.records,owner,installation,data.operations??[]);
    await status();await sync(true);
  });
  $('#search').oninput = renderCatalog;
  document.querySelectorAll('input[name=method]').forEach(input => { input.onchange = renderCart; });
  $('#received').oninput = renderCart;
  $('#exact').onclick = () => { $('#received').value = (total() / 100).toFixed(2); renderCart(); };
  $('#clear').onclick = handle(async () => { if (cart.length && confirm('Clear all items from this cart?')) { cart = []; storeChange(); renderCart(); } });
  $('#checkout').onclick = handle(async () => {
    if(busy||localLock||!storageReady)return;
    busy=true;renderCart();$('#checkout-note').textContent='Saving on this device';
    try {
      if(await Outbox.read('meta',key+':recovery-mode'))throw new Error('Recovery reconciliation in progress. New selling is blocked.');
      if(!shift||!cart.length)throw new Error('Open an authorized shift first.');
      if(!grant||Date.now()>Date.parse(grant.expires_at))throw new Error('Offline authorization expired or absent. Use numbered paper fallback.');
      if(grant&&Date.now()>Date.parse(grant.expires_at)&&!reachable)throw new Error('Offline authorization expired.');
      const received=method()==='cash'?cents($('#received').value):0;
      if(method()==='cash'&&received<total())throw new Error('Cash received is below total.');
      const payload={transaction_id:uuid(),device:shift.device,shift_id:shift.id,client_at:new Date().toISOString(),items:cart.map(i=>({product_id:i.id,revision:i.revision,quantity:i.quantity})),method:method(),received};
      if(grant&&Date.now()<=Date.parse(grant.expires_at))payload.offline_grant=grant.id;
      const record={id:payload.transaction_id,payload,owner,studentId:document.body.dataset.studentId,installation,created:Date.now(),total:total(),snapshots:cart.map(i=>({...i})),state:'Saved on this device — awaiting upload'};
      const paper=$('#paper-reference').value.trim();if(paper)payload.paper_reference=paper;
      payload.fulfill_cash=method()==='cash'&&$('#cash-handed-over').checked;
      await Outbox.finalize(record,key,payload.offline_grant?grant.allocation:null);
      cart=[];$('#received').value='';$('#paper-reference').value='';$('#cash-handed-over').checked=false;$('#success-text').textContent=`${record.id}: Saved on this device — awaiting upload. ${payload.method==='gcash'?'PAYMENT PENDING — hold goods. Verification and recorded fulfillment required before release.':'Cash receipt recorded. Retain local record; record fulfillment online.'}`;
      $('#receipt-link').hidden=true;$('#success-dialog').showModal();
      if(storageReady)try {
        await status();sync().catch(error=>notice(`Upload unavailable; local record retained: ${error.message}`));
      } catch(error) {notice(`Saved on this device. Status refresh unavailable: ${error.message}. Retain this UUID and retry Sync.`);}
    } catch(error) {notice(`Not saved: ${error.message}. Keep the cart and use numbered paper fallback if local storage failed.`);}
    finally {busy=false;renderCart();}
  });
  $('#discard').hidden=true;
  $('#next-sale').onclick = () => { $('#success-dialog').close(); $('#search').focus(); };
  document.querySelectorAll('[data-tab]').forEach(button => { button.onclick = handle(async () => {
    document.querySelectorAll('[data-tab]').forEach(b => b.classList.toggle('selected', b === button));
    for (const name of ['sale', 'history', 'shift', 'admin']) { const target = $(`#${name}-tab`); if (target) target.hidden = name !== button.dataset.tab; }
    if (button.dataset.tab === 'history') await history();
    if (button.dataset.tab === 'shift') await renderShift();
    if (button.dataset.tab === 'admin') { products = await api('/api/catalog'); renderAdmin(); }
  }); });
  let historyCursor=null;
  async function history(older=false) {
    const rows = await api(`/api/sales?q=${encodeURIComponent($('#history-query').value)}${$('#pending-only').checked?'&pending=1':''}${older&&historyCursor?'&before='+historyCursor:''}`);
    if(!older)$('#history-rows').replaceChildren();
    $('#history-rows').append(...rows.map(sale => {
      const row = el('tr'); const cell = el('td'); const link = el('a', sale.receipt); link.href = `/receipt/${sale.id}`; link.target = '_blank'; link.rel = 'noopener'; cell.append(link); row.append(cell);
      for (const value of [new Date(sale.created_at).toLocaleString(), sale.cashier, money(sale.total), `${sale.method} · ${sale.payment_status.replaceAll('_', ' ')}`, sale.status]) row.append(el('td', value));
      return row;
    }));
    if (!older&&!rows.length) { const row = el('tr'); const cell = el('td', 'No matching transactions.'); cell.colSpan = 6; row.append(cell); $('#history-rows').append(row); }
    historyCursor=rows.at(-1)?.id;$('#history-older').hidden=rows.length<100;
  }
  $('#pending-only').onchange=handle(()=>history());
  $('#history-search').onsubmit = handle(()=>history());
  $('#history-older').onclick=handle(()=>history(true));
  async function renderShift() {
    $('#open-shift').hidden = Boolean(shift); $('#close-shift').hidden = !shift;
    $('#close-shift button').disabled = Boolean(pending || busy || localLock);
    if (!shift) return;
    $('#offline-authorization').textContent=grant?`Offline authorization expires ${new Date(grant.expires_at).toLocaleString()}. Reserved stock limits enforced locally and by server.`:'No offline authorization. Ask administrator to reserve stock; use numbered paper fallback during outages.';
    if(!reachable)return;
    const result = await api(`/api/shifts/${shift.id}`);
    const grid = el('div', undefined, 'summary-grid');
    const labels = {cash: 'Cash sales (net)', gcash: 'Verified GCash (net)', pending: 'Pending GCash', refunds: 'Full refunds', voids: 'Voided sales', expected_cash: 'Expected drawer cash',cash_receipts:'Cash receipts (gross)',cash_refunds:'Cash returned',gcash_confirmed_gross:'Confirmed GCash (gross)',gcash_refunds:'GCash refunds',cash_movements:'Other cash movements',variance:'Count variance'};
    for (const [key, label] of Object.entries(labels)) { const cell = el('div', label); cell.append(el('strong', money(result.totals[key]))); grid.append(cell); }
    $('#shift-summary').replaceChildren(el('p', `Shift ${shift.id} opened ${new Date(shift.opened_at).toLocaleString()}`), grid);
  }
  if($('#authorize-offline'))$('#authorize-offline').onclick=handle(async()=>{
    const shiftId=Number($('#allocation-shift').value);const allocation=JSON.parse($('#allocation-json').value);
    if(!confirm('Confirm these quantities have been physically reserved for this shift. Do not allocate the same physical stock twice.'))return;
    await runOperation('/api/offline-grants',{shift_id:shiftId,allocation});await load();notice('Offline shift authorized for eight hours.',true);
  });
  $('#open-shift').onsubmit = handle(async () => {
    if (pending || localLock) throw new Error('Resolve the saved checkout first.');
    storeChange(); const opened=await runOperation('/api/shifts', {device,device_key:window.roseDeviceKey,opening_reference:$('#opening-reference').value}); await load(); if(!shift||shift.id!==opened.id)throw new Error('This opening reference belongs to a closed shift. Enter a new unique reference for a new shift.');notice('Shift opened. Ready for sales.', true);
  });
  $('#freeze-shift').onclick=handle(async()=>{
    if(!grant)throw new Error('No active grant.');await sync(true);
    const manifest=await Outbox.freeze(grant.id);
    await runOperation(`/api/grants/${grant.id}/freeze`,{manifest});
    notice('Allocation frozen and full manifest confirmed. No more selling on this allocation; administrator may transfer returned units and record closing counts.',true);
  });
  $('#close-shift').onsubmit = handle(async () => {
    if (pending || busy || localLock) throw new Error('Resolve the saved checkout before closing.');
    if (!confirm('Close this shift after counting the drawer?')) return;
    const result = await runOperation(`/api/shifts/${shift.id}/close`, {closing_cash: cents($('#closing-cash').value)});
    shift = null; renderCart(); $('#open-shift').hidden = false; $('#close-shift').hidden = true;
    notice(`Shift ${result.shift.id} closed. Expected ${money(result.totals.expected_cash)}; counted ${money(result.shift.closing_cash)}.`, true);
  });
  function renderAdmin() {
    $('#admin-products').replaceChildren(...products.map(product => {
      const row = el('tr'); for (const value of [product.id, product.sku, product.name, product.category, money(product.price), product.active ? 'Active' : 'Inactive']) row.append(el('td', value));
      const cell = el('td'); const button = el('button', 'Edit'); button.setAttribute('aria-label', `Edit ${product.name}`);
      button.onclick = () => { $('#product-id').value = product.id; $('#product-sku').value = product.sku; $('#product-name').value = product.name; $('#product-category').value = product.category; $('#product-price').value = (product.price / 100).toFixed(2); $('#product-active').checked = Boolean(product.active); $('#product-name').focus(); };
      cell.append(button); row.append(cell); return row;
    }));
  }
  if($('#operator-submit')) {
    $('#operator-submit').onclick=handle(async()=>{
      const kind=$('#operator-kind').value, reason=$('#operator-reason').value, product_id=Number($('#operator-product').value),quantity=Number($('#operator-quantity').value),id=$('#operator-grant').value;
      let path,body;
      if(kind==='receive'){path='/api/stock/receive';body={product_id,quantity,reason};}
      if(kind==='transfer'){path='/api/stock/transfer';body={source:id,product_id,quantity,reason};}
      if(kind==='writeoff'){path='/api/stock/transfer';body={source:id,product_id,quantity,disposition:'written-off',reason};}
      if(kind==='cash'){path='/api/cash-movements';body={shift_id:Number($('#operator-shift').value),amount:cents($('#operator-amount').value),kind:$('#operator-cash-kind').value,reason};}
      if(kind==='count'){path=`/api/grants/${id}/count`;body={counts:JSON.parse($('#operator-counts').value),reason};}
      if(kind==='lost'){path=`/api/grants/${id}/lost`;body={reason};}
      if(kind==='recover'){path=`/api/grants/${id}/recover`;body={new_device_key:window.roseDeviceKey,reason};}
      if(kind==='quarantine'){path=`/api/shifts/${Number($('#operator-shift').value)}/quarantine-close`;body={reason};}
      if(kind==='paper'){path='/api/paper-ranges';body={prefix:$('#operator-prefix').value,cashier_id:Number($('#operator-cashier').value),first:Number($('#operator-first').value),last:Number($('#operator-last').value)};}
      const result=await runOperation(path,body);$('#operator-report').textContent=JSON.stringify(result,null,2);
    });
    $('#operator-status').onclick=handle(async()=>{$('#operator-report').textContent=JSON.stringify({stock:await api('/api/stock'),backup:await api('/api/backup-status')},null,2);});
  }
  if ($('#product-form')) {
    $('#product-form').onsubmit = handle(async () => {
      await runOperation('/api/products', {id: $('#product-id').value ? Number($('#product-id').value) : null, sku: $('#product-sku').value, name: $('#product-name').value, category: $('#product-category').value, price: cents($('#product-price').value), active: $('#product-active').checked});
      $('#product-form').reset(); $('#product-id').value = ''; await load(); notice('Product saved. Current prices are available for new checkouts.', true);
    });
    $('#reset-product').onclick = () => { $('#product-form').reset(); $('#product-id').value = ''; };
  }
  window.addEventListener('offline', () => { $('#connection').textContent = 'Network offline · keep this tab open'; });
  window.addEventListener('online', () => sync(true).catch(e=>notice(e.message)));
  window.addEventListener('beforeunload', event => { if (busy) { event.preventDefault(); event.returnValue = ''; } });
  handle(load)();
}

// Login/logout guards span all cashier identities, and never delete finalized records.
window.addEventListener('DOMContentLoaded',()=>{
  document.querySelectorAll('form[action="/logout"],.login form').forEach(form=>{
    let allowed=false;
    form.addEventListener('submit',async event=>{
      if(allowed)return;event.preventDefault();
      try {
        const rows=[...await Outbox.all('sales'),...await Outbox.all('operations')];const pending=rows.filter(r=>r.state!=='Confirmed by server');
        const wanted=form.querySelector('[name=student_id]')?.value.trim();
        if(pending.length&&(!wanted||pending.some(r=>r.studentId!==wanted))) {alert('Pending records exist. Sync or export and reconcile them before switching cashier. Original cashier may sign in to resume.');return;}
        if(!wanted){const k=`rose-sale:${document.body.dataset.installation}:${document.body.dataset.user}`;await Outbox.put('meta',k+':signed-out',true);}
        allowed=true;form.requestSubmit();
      }catch{alert('Local recovery storage unavailable. Do not switch cashier until pending records are recovered.');}
    });
  });
});
