'use strict';
// Version upgrades only add stores; finalized payloads are never rewritten.
window.Outbox = (() => {
  const open = new Promise((resolve, reject) => {
    const request = indexedDB.open('rose-offline', 2);
    request.onupgradeneeded = () => { for (const name of ['sales','queue','drafts','meta','operations']) if(!request.result.objectStoreNames.contains(name))request.result.createObjectStore(name); };
    request.onsuccess = () => { request.result.onversionchange = () => request.result.close(); resolve(request.result); };
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error('Close older app tabs to open local storage.'));
  });
  async function transaction(names, mode, work) {
    const db = await open;
    return new Promise((resolve,reject) => {
      const tx = db.transaction(names,mode, {durability:'strict'});
      let result;
      tx.oncomplete = () => resolve(result);
      tx.onerror = tx.onabort = () => reject(tx.error || new Error('Local write aborted. Use numbered paper fallback.'));
      try { result = work(tx); } catch(error) { tx.abort(); reject(error); }
    });
  }
  async function read(store,key) {
    let value;
    await transaction([store],'readonly',tx => { tx.objectStore(store).get(key).onsuccess=e=>{value=e.target.result;}; });
    return value;
  }
  async function all(store) {
    let values;
    await transaction([store],'readonly',tx=>{tx.objectStore(store).getAll().onsuccess=e=>{values=e.target.result;};});
    return values;
  }
  const put = (store,key,value) => transaction([store],'readwrite',tx=>tx.objectStore(store).put(value,key));
  const canonical = value => JSON.stringify(value, function(key, item) {
    return item && typeof item==='object' && !Array.isArray(item) ? Object.fromEntries(Object.keys(item).sort().map(k=>[k,item[k]])) : item;
  });
  function validate(record) {
    const p=record?.payload, positive=n=>Number.isSafeInteger(n)&&n>0, money=n=>Number.isSafeInteger(n)&&n>=0;
    if(!p || typeof record.id!=='string' || !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(record.id) || record.id!==p.transaction_id ||
       !positive(record.owner) || typeof record.installation!=='string' || !record.installation ||
       !positive(record.created) || !money(record.total) || !positive(p.shift_id) || typeof p.device!=='string' || !p.device ||
       !Number.isFinite(Date.parse(p.client_at)) || !['cash','gcash'].includes(p.method) ||
       (p.offline_grant!=null&&(typeof p.offline_grant!=='string'||!p.offline_grant||p.offline_grant.length>120)) ||
       !money(p.received) || p.received>100000000 || (p.method==='cash'?p.received<record.total:p.received!==0) ||
       !Array.isArray(p.items) || !p.items.length || p.items.length>100 || !Array.isArray(record.snapshots) || record.snapshots.length!==p.items.length)
      throw new Error('Invalid sale recovery contents. Keep the file for administrator review.');
    const products=new Set();let total=0;
    for(const line of p.items) {
      const snapshot=record.snapshots.find(s=>s.id===line.product_id);
      if(!positive(line.product_id)||!positive(line.revision)||!positive(line.quantity)||line.quantity>999||products.has(line.product_id)||
         !snapshot||snapshot.quantity!==line.quantity||snapshot.revision!==line.revision||!money(snapshot.price))
        throw new Error('Invalid recovery item quantity, price or revision.');
      products.add(line.product_id);total+=snapshot.price*line.quantity;
    }
    if(!Number.isSafeInteger(total)||total!==record.total)throw new Error('Recovery total does not match its items.');
  }
  async function finalize(record, draftKey, allocation) {
    validate(record);
    await transaction(['sales','queue','drafts','meta'],'readwrite',tx=>{
      if(record.payload.offline_grant)tx.objectStore('meta').get('frozen:'+record.payload.offline_grant).onsuccess=e=>{if(e.target.result)tx.abort();};
      const sales=tx.objectStore('sales');
      sales.getAll().onsuccess=e=>{
        const rows=e.target.result;
        if(rows.some(r=>r.id===record.id)) { tx.abort(); return; }
        if(allocation) for(const line of record.payload.items) {
          const spent=rows.filter(r=>r.payload.offline_grant===record.payload.offline_grant).reduce((n,r)=>n+(r.payload.items.find(i=>i.product_id===line.product_id)?.quantity||0),0);
          if(spent+line.quantity>(allocation[String(line.product_id)]||0)) {tx.abort();return;}
        }
        sales.add(record,record.id);
        tx.objectStore('queue').add({id:record.id,attempts:0,next:0},record.id);
        tx.objectStore('drafts').delete(draftKey);
      };
    });
  }
  async function update(record, queue) {
    return transaction(['sales','queue'],'readwrite',tx=>{
      tx.objectStore('sales').put(record,record.id);
      if(queue) tx.objectStore('queue').put(queue,record.id); else tx.objectStore('queue').delete(record.id);
    });
  }
  async function recover(records, owner, installation, operations=[]) {
    if(!Array.isArray(records)||records.length>1000||!Array.isArray(operations)||operations.length>1000) throw new Error('Invalid recovery file.');
    for(const r of records) {
      validate(r);
      if(r.owner!==owner||r.installation!==installation||r.id!==r.payload?.transaction_id||!Array.isArray(r.payload.items)||!r.payload.device||!Number.isInteger(r.total)||!r.created) throw new Error('Recovery identity or contents invalid. Sign in as the original cashier at the original server.');
    }
    const unique=new Map();
    for(const r of records) {
      if(unique.has(r.id)&&canonical(unique.get(r.id).payload)!==canonical(r.payload))throw new Error('Conflicting recovery transaction ID.');
      unique.set(r.id,r);
    }
    const intents=new Map(), intent=op=>canonical({id:op.id,owner:op.owner,installation:op.installation,path:op.path,body:op.body});
    for(const op of operations) {
      if(!op||op.owner!==owner||op.installation!==installation||!Number.isSafeInteger(op.created)||op.created<=0||
         typeof op.id!=='string'||typeof op.path!=='string'||
         !/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(op.id)||
         !/^\/api\/(products|shifts|offline-grants|cash-movements|paper-ranges|stock\/(receive|transfer)|shifts\/[1-9][0-9]*\/(close|quarantine-close)|sales\/[1-9][0-9]*\/(action|fulfill|restock)|grants\/[0-9a-f-]+\/(freeze|lost|count|recover))$/.test(op.path)||
         !op.body||typeof op.body!=='object'||Array.isArray(op.body))throw new Error('Invalid operation recovery identity or contents.');
      if(intents.has(op.id)&&intent(intents.get(op.id))!==intent(op))throw new Error('Operation recovery conflict.');
      intents.set(op.id,op);
    }
    await transaction(['sales','queue','operations'],'readwrite',tx=>{
      for(const incoming of unique.values()) {
        tx.objectStore('sales').get(incoming.id).onsuccess=e=>{
          const old=e.target.result;
          if(old && canonical(old.payload)!==canonical(incoming.payload)) {tx.abort();return;}
          if(!old) {
            const record={...incoming,state:'Saved on this device — awaiting upload',error:'Imported recovery; server must validate original payload.'};
            tx.objectStore('sales').add(record,record.id);
            tx.objectStore('queue').put({id:record.id,attempts:0,next:0},record.id);
          }
        };
      }
      for(const incoming of intents.values())tx.objectStore('operations').get(incoming.id).onsuccess=e=>{
        const old=e.target.result;
        if(old&&intent(old)!==intent(incoming)){tx.abort();return;}
        if(!old)tx.objectStore('operations').add({...incoming,state:'awaiting confirmation'},incoming.id);
      };
    });
  }
  async function freeze(grant) {
    let manifest;
    await transaction(['sales','meta'],'readwrite',tx=>{
      tx.objectStore('meta').put(true,'frozen:'+grant);
      tx.objectStore('sales').getAll().onsuccess=e=>{
        const rows=e.target.result.filter(r=>r.payload.offline_grant===grant);
        if(rows.some(r=>r.state!=='Confirmed by server')){tx.abort();return;}
        manifest=rows.map(r=>r.id);
      };
    });
    return manifest;
  }
  return {read,all,put,finalize,update,recover,freeze};
})();
