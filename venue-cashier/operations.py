"""Device-bound stock and an immutable UUID journal for all operator actions."""
import hashlib
import json
import re
from functools import wraps
from uuid import UUID
from flask import abort, jsonify, request, g
from flask_login import current_user, login_required
from itsdangerous import URLSafeSerializer, BadSignature


def key_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def check_device(conn, device):
    import secrets
    row = conn.execute('SELECT key_hash FROM devices WHERE device=?', (device,)).fetchone()
    key = request.headers.get('X-Device-Key', '')
    if not row or not key or not secrets.compare_digest(row['key_hash'], key_hash(key)):
        abort(403, 'Original registered device credential required. Quarantine lost-device stock; administrator reconciliation is required.')


def balance(conn, location, product):
    return conn.execute('SELECT coalesce(sum(quantity),0) FROM stock_ledger WHERE location=? AND product_id=?', (location,product)).fetchone()[0]


def entry(conn, op, location, product, quantity, kind, now):
    conn.execute('INSERT INTO stock_ledger(operation_id,location,product_id,quantity,kind,created_at) VALUES (?,?,?,?,?,?)', (op,location,product,quantity,kind,now()))


def move(conn, op, source, target, product, quantity, kind, now):
    if balance(conn,source,product)<quantity:
        abort(409,'Insufficient reconciled stock. Unsynced/lost allocations remain reserved.')
    entry(conn,op,source,product,-quantity,kind,now)
    entry(conn,op,target,product,quantity,kind,now)


def register_operations(app, db, write, integer, text_value, now):
    def journal(admin=True):
        def decorate(fn):
            @wraps(fn)
            @login_required
            def wrapped(*args,**kwargs):
                if admin and current_user.role!='admin': abort(403,'Administrator required.')
                data=request.get_json()
                proof=data.pop('_recovery_proof',None)
                try: op=str(UUID(data.get('operation_id','')))
                except (ValueError,TypeError,AttributeError): abort(400,'Stable operation UUID required.')
                payload=json.dumps(data,sort_keys=True,separators=(',',':'))
                signer=URLSafeSerializer(app.secret_key,salt='rose-operation-recovery-v1')
                g.recovery_result=None
                if proof:
                    try: original=signer.loads(proof)
                    except BadSignature:abort(409,'Recovery proof invalid. Restore original session-secret from protected backup bundle.')
                    if original['operation_id']!=op or original['actor_id']!=int(current_user.id) or original['path']!=request.path or original['payload']!=payload:abort(409,'Recovery proof identity/payload mismatch.')
                    g.recovery_result=original['result']
                def acknowledged(result):
                    claim={'operation_id':op,'actor_id':int(current_user.id),'path':request.path,'payload':payload,'result':result}
                    return jsonify(dict(result,recovery_proof=signer.dumps(claim)))
                with write() as conn:
                    target=re.fullmatch(r'/api/sales/(\d+)/(action|fulfill|restock)',request.path)
                    if target:
                        sale=conn.execute('SELECT transaction_id FROM sales WHERE id=?',(int(target[1]),)).fetchone()
                        if not sale or data.get('transaction_id')!=sale['transaction_id']:
                            abort(409,'Original transaction UUID does not match this sale ID. Reconcile restored IDs before replaying any financial or stock action.')
                    old=conn.execute('SELECT * FROM operations WHERE id=?',(op,)).fetchone()
                    if old:
                        if old['payload']!=payload or old['path']!=request.path or old['actor_id']!=int(current_user.id): abort(409,'Operation UUID conflict. Recover the original operation; do not replace it.')
                        return acknowledged(json.loads(old['result']))
                    result=fn(conn,data,op,*args,**kwargs)
                    if g.recovery_result:
                        for key in ('id','revision','grant_id','sale_id'):
                            if key in g.recovery_result and result.get(key)!=g.recovery_result[key]:abort(409,'Restored object IDs conflict with original result. Stop recovery and reconcile dependencies.')
                    conn.execute('INSERT INTO operations VALUES (?,?,?,?,?,?)',(op,current_user.id,request.path,payload,json.dumps(result),now()))
                return acknowledged(result)
            return wrapped
        return decorate

    app.extensions['operation_journal']=journal

    @app.post('/api/stock/receive')
    @journal()
    def receive(conn,data,op):
        product=integer(data.get('product_id'),'Product',1)
        qty=integer(data.get('quantity'),'Quantity',1)
        text_value(data.get('reason'),'Reason',500)
        entry(conn,op,'warehouse',product,qty,'opening/receipt',now)
        return {'operation_id':op,'balance':balance(conn,'warehouse',product)}

    @app.get('/api/stock')
    @login_required
    def stock():
        if current_user.role!='admin':abort(403)
        return jsonify(balances=[dict(r) for r in db().execute('SELECT location,product_id,sum(quantity) quantity FROM stock_ledger GROUP BY location,product_id')],
                       grants=[dict(r) for r in db().execute('SELECT g.*,c.state,c.closing_count,c.reconciled_at FROM offline_grants g LEFT JOIN grant_control c ON c.grant_id=g.id')])

    @app.post('/api/grants/<grant_id>/freeze')
    @journal(False)
    def freeze(conn,data,op,grant_id):
        grant=conn.execute('SELECT * FROM offline_grants WHERE id=?',(grant_id,)).fetchone()
        if not grant or grant['cashier_id']!=int(current_user.id):abort(403)
        check_device(conn,grant['device'])
        control=conn.execute('SELECT * FROM grant_control WHERE grant_id=?',(grant_id,)).fetchone()
        if not control or control['state']!='active':abort(409,'Grant is not active.')
        manifest=data.get('manifest')
        if not isinstance(manifest,list) or any(not isinstance(x,str) for x in manifest):abort(400,'Full finalized UUID manifest required.')
        actual=[r['transaction_id'] for r in conn.execute('SELECT transaction_id,payload FROM sales WHERE shift_id=?',(grant['shift_id'],)) if json.loads(r['payload']).get('offline_grant')==grant_id]
        if sorted(manifest)!=sorted(actual):abort(409,'Manifest differs from server. Sync every retained sale before freezing.')
        conn.execute("UPDATE grant_control SET state='frozen',manifest=?,reconciled_by=?,reconciled_at=? WHERE grant_id=?",(json.dumps(manifest),current_user.id,now(),grant_id))
        return {'operation_id':op,'grant_id':grant_id,'state':'frozen','manifest':manifest}

    @app.post('/api/stock/transfer')
    @journal()
    def transfer(conn,data,op):
        source=text_value(data.get('source'),'Source grant')
        control=conn.execute('SELECT * FROM grant_control WHERE grant_id=?',(source,)).fetchone()
        if not control or control['state']!='frozen':abort(409,'Source must be device-frozen with a confirmed complete manifest. Lost/active devices cannot transfer.')
        product=integer(data.get('product_id'),'Product',1)
        qty=integer(data.get('quantity'),'Quantity',1)
        text_value(data.get('reason'),'Reason',500)
        # Return to central custody first. A target shift receives a NEW immutable allocation.
        target=data.get('disposition','warehouse')
        if target not in ('warehouse','written-off'):abort(400,'Disposition must be warehouse or written-off.')
        counts=json.loads(control['closing_count']) if control['closing_count'] else None
        if counts is None:abort(409,'Record physical counts for every allocated product before transfers or loss write-offs.')
        if target=='warehouse' and counts.get(str(product))!=balance(conn,'grant:'+source,product):abort(409,'Physical count differs from source ledger. Reconcile loss/damage before moving stock into warehouse.')
        move(conn,op,'grant:'+source,target,product,qty,'transfer/return' if target=='warehouse' else 'physical loss write-off',now)
        if target=='warehouse':
            counts[str(product)]-=qty
            conn.execute('UPDATE grant_control SET closing_count=? WHERE grant_id=?',(json.dumps(counts),source))
        return {'operation_id':op,'source':source,'disposition':target,'warehouse_balance':balance(conn,'warehouse',product)}

    @app.post('/api/grants/<grant_id>/lost')
    @journal()
    def lost(conn,data,op,grant_id):
        text_value(data.get('reason'),'Incident reason',500)
        if not conn.execute("UPDATE grant_control SET state='lost' WHERE grant_id=?",(grant_id,)).rowcount:abort(404)
        return {'operation_id':op,'state':'lost','stock':'quarantined; not reissued'}

    @app.post('/api/grants/<grant_id>/count')
    @journal()
    def count(conn,data,op,grant_id):
        row=conn.execute('SELECT * FROM grant_control WHERE grant_id=?',(grant_id,)).fetchone()
        if not row or row['state'] not in ('frozen','lost','legacy'):abort(409,'Freeze or quarantine before closing count.')
        quantities=data.get('counts')
        if not isinstance(quantities,dict):abort(400,'Physical closing counts required.')
        allocation=json.loads(conn.execute('SELECT allocation FROM offline_grants WHERE id=?',(grant_id,)).fetchone()[0])
        if set(quantities)!=set(allocation):abort(400,'Count every product in the original allocation, including zero balances.')
        for qty in quantities.values():integer(qty,'Count')
        text_value(data.get('reason'),'Reconciliation report',2000)
        conn.execute('UPDATE grant_control SET closing_count=?,reconciled_by=?,reconciled_at=? WHERE grant_id=?',(json.dumps(quantities),current_user.id,now(),grant_id))
        # Counts never create available stock. Lost/legacy stock stays quarantined.
        return {'operation_id':op,'counts':quantities,'discrepancies':{p:qty-balance(conn,'grant:'+grant_id,int(p)) for p,qty in quantities.items()}}

    @app.post('/api/sales/<int:sale_id>/fulfill')
    @journal(False)
    def fulfill(conn,data,op,sale_id):
        sale=conn.execute('SELECT s.*,p.status payment_status FROM sales s JOIN payments p ON p.sale_id=s.id WHERE s.id=?',(sale_id,)).fetchone()
        if not sale:abort(404)
        if sale['cashier_id']!=int(current_user.id) and current_user.role!='admin':abort(403)
        if sale['status']!='completed' or sale['payment_status']!='paid':abort(409,'Do not release goods: payment is pending or sale was reversed.')
        if conn.execute('SELECT 1 FROM fulfillment WHERE sale_id=?',(sale_id,)).fetchone():abort(409,'Already released.')
        for line in conn.execute('SELECT * FROM sale_items WHERE sale_id=?',(sale_id,)):
            move(conn,op,'sale:'+str(sale_id),'released',line['product_id'],line['quantity'],'fulfillment',now)
        conn.execute('INSERT INTO fulfillment VALUES (?,?,?,?)',(sale_id,now(),current_user.id,op))
        return {'operation_id':op,'sale_id':sale_id,'released':True}

    @app.post('/api/sales/<int:sale_id>/restock')
    @journal()
    def restock(conn,data,op,sale_id):
        sale=conn.execute('SELECT * FROM sales WHERE id=?',(sale_id,)).fetchone()
        if not sale or sale['status']=='completed':abort(409,'Cancel/refund before recording physical restock.')
        text_value(data.get('reason'),'Physical return condition/reason',500)
        if not isinstance(data.get('quantities'),dict) or not data['quantities']:abort(400,'Explicit physical return quantities required.')
        valid={str(r[0]) for r in conn.execute('SELECT product_id FROM sale_items WHERE sale_id=?',(sale_id,))}
        if not set(data['quantities']).issubset(valid):abort(400,'Returned product does not belong to original sale.')
        source='returned:'+str(sale_id)
        if conn.execute('SELECT 1 FROM fulfillment WHERE sale_id=?',(sale_id,)).fetchone():
            for line in conn.execute('SELECT * FROM sale_items WHERE sale_id=?',(sale_id,)):
                already=conn.execute('SELECT coalesce(sum(quantity),0) FROM physical_returns WHERE sale_id=? AND product_id=?',(sale_id,line['product_id'])).fetchone()[0]
                supplied=data.get('quantities',{}).get(str(line['product_id']))
                qty=0 if supplied is None else integer(supplied,'Returned quantity',1)
                if already+qty>line['quantity']:abort(409,'Return exceeds released quantity.')
                if qty:
                    move(conn,op,'released','warehouse',line['product_id'],qty,'physical restock',now)
                    conn.execute('INSERT INTO physical_returns VALUES (?,?,?,?)',(op,sale_id,line['product_id'],qty))
        else:
            for product,quantity in data.get('quantities',{}).items():
                move(conn,op,'sale:'+str(sale_id),'warehouse',int(product),integer(quantity,'Returned quantity',1),'unreleased restock',now)
        return {'operation_id':op,'sale_id':sale_id,'restocked':True}

    @app.post('/api/cash-movements')
    @journal()
    def cash_move(conn,data,op):
        shift=integer(data.get('shift_id'),'Shift',1)
        kind=data.get('kind')
        if kind not in ('float','in','out'):abort(400,'Cash movement must be float, in, or out.')
        amount=integer(data.get('amount'),'Centavos',1)
        reason=text_value(data.get('reason'),'Cash reason',500)
        conn.execute('INSERT INTO cash_movements VALUES (?,?,?,?,?,?,?)',(op,shift,-amount if kind=='out' else amount,kind,reason,current_user.id,now()))
        return {'operation_id':op,'recorded':True}

    @app.get('/api/operations')
    @login_required
    def journal_export():
        if current_user.role!='admin':abort(403)
        return jsonify([dict(r) for r in db().execute('SELECT * FROM operations ORDER BY rowid')])

    @app.post('/api/paper-ranges')
    @journal()
    def paper_range(conn,data,op):
        prefix=text_value(data.get('prefix'),'Unique cashier prefix',30)
        if not prefix.replace('_','').isalnum():abort(400,'Use only letters, digits and underscore in prefix.')
        cashier=integer(data.get('cashier_id'),'Cashier',1)
        first=integer(data.get('first'),'First number',1)
        last=integer(data.get('last'),'Last number',first)
        conn.execute('INSERT INTO paper_ranges VALUES (?,?,?,?)',(prefix,cashier,first,last))
        return {'operation_id':op,'prefix':prefix,'first':first,'last':last,'cashier_id':cashier}

    @app.post('/api/grants/<grant_id>/recover')
    @journal()
    def recover_device(conn,data,op,grant_id):
        from datetime import datetime, timezone
        grant=conn.execute('SELECT g.*,c.state FROM offline_grants g JOIN grant_control c ON c.grant_id=g.id WHERE g.id=?',(grant_id,)).fetchone()
        if not grant or grant['state']!='lost':abort(409,'Quarantine the lost allocation first.')
        if datetime.now(timezone.utc)<=datetime.fromisoformat(grant['expires_at']):abort(409,'Wait for original offline authorization to expire before replacing its credential.')
        text_value(data.get('reason'),'Recovery inventory/manifest report',2000)
        credential=text_value(data.get('new_device_key'),'New secure device credential',200)
        if len(credential)<32:abort(400,'Device credential too short.')
        conn.execute('INSERT INTO devices(device,key_hash) VALUES (?,?) ON CONFLICT(device) DO UPDATE SET key_hash=excluded.key_hash',(grant['device'],key_hash(credential)))
        conn.execute("UPDATE grant_control SET state='active' WHERE grant_id=?",(grant_id,))
        return {'operation_id':op,'recovery_only':True,'allocation_reissued':False,'device':grant['device']}

    @app.post('/api/shifts/<int:shift_id>/quarantine-close')
    @journal()
    def quarantine_close(conn,data,op,shift_id):
        text_value(data.get('reason'),'Named incident and reconciliation report',2000)
        rows=conn.execute('SELECT c.state FROM offline_grants g LEFT JOIN grant_control c ON c.grant_id=g.id WHERE g.shift_id=?',(shift_id,)).fetchall()
        if any(r['state'] not in ('lost','legacy') for r in rows):abort(409,'Quarantine every allocation first; this does not return any stock.')
        count=data.get('counted_cash')
        if count is not None:integer(count,'Known counted cash')
        if not conn.execute('UPDATE shifts SET closed_at=?,closing_cash=? WHERE id=? AND closed_at IS NULL',(now(),count,shift_id)).rowcount:abort(409,'Shift already closed or missing.')
        return {'operation_id':op,'shift_id':shift_id,'stock':'still quarantined','unresolved_orders':'retained for administrator reconciliation'}

    return journal
