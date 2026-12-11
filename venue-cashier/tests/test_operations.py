import json
import sqlite3
from uuid import uuid4

from test_app import app, login, post, sale_payload


def inventory(client):
    rows=client.get('/api/stock').json['balances']
    return {(r['location'],r['product_id']):r['quantity'] for r in rows}


def test_opening_stock_reserved_once_and_reallocation_blocked(app):
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    assert inventory(admin)[('warehouse',1)]==900
    result=post(admin,'/api/offline-grants',{'shift_id':payload['shift_id'],'allocation':{'1':999}})
    assert result.status_code==409
    assert inventory(admin)[('warehouse',1)]==900
    assert post(cashier,'/api/sales',payload).status_code==200
    assert post(cashier,'/api/sales',payload).status_code==200
    assert inventory(admin)[('grant:'+payload['offline_grant'],1)]==98
    assert inventory(admin)[('sale:1',1)]==2


def test_receive_retry_conflict_and_authorization(app):
    admin,cashier=login(app,'admin'),login(app)
    body={'operation_id':str(uuid4()),'product_id':1,'quantity':5,'reason':'delivery D-001'}
    first=post(admin,'/api/stock/receive',body)
    assert first.status_code==200
    assert post(admin,'/api/stock/receive',body).json==first.json
    assert post(admin,'/api/stock/receive',dict(body,quantity=6)).status_code==409
    assert post(cashier,'/api/stock/receive',body).status_code==403
    assert inventory(admin)[('warehouse',1)]==1005


def test_wrong_device_cannot_fetch_allocate_or_upload(app):
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    other=login(app)
    other.environ_base['HTTP_X_DEVICE_KEY']='different-device-secret-0000000000'
    assert other.get(f"/api/offline-grants/{payload['shift_id']}").status_code==403
    assert post(other,'/api/sales',payload).status_code==403
    assert post(cashier,'/api/sales',payload).status_code==200
    assert post(other,'/api/sales',payload).status_code==403


def test_manifest_prevents_stale_transfer_and_frozen_sale(app):
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    grant=payload['offline_grant']
    transfer={'operation_id':str(uuid4()),'source':grant,'product_id':1,'quantity':98,'reason':'Physical return to stock desk'}
    assert post(admin,'/api/stock/transfer',transfer).status_code==409
    assert post(cashier,f'/api/grants/{grant}/freeze',{'manifest':[payload['transaction_id']]}).status_code==409
    assert post(cashier,'/api/sales',payload).status_code==200
    freeze={'operation_id':str(uuid4()),'manifest':[payload['transaction_id']]}
    assert post(cashier,f'/api/grants/{grant}/freeze',freeze).status_code==200
    assert post(cashier,f'/api/grants/{grant}/freeze',freeze).status_code==200
    new=dict(payload,transaction_id=str(uuid4()))
    assert post(cashier,'/api/sales',new).status_code==409
    assert post(admin,f'/api/grants/{grant}/count',{'counts':{'1':98},'reason':'Physical count before transfer'}).status_code==200
    assert post(admin,'/api/stock/transfer',transfer).status_code==200
    assert post(admin,'/api/stock/transfer',transfer).status_code==200
    assert inventory(admin)[('warehouse',1)]==998


def test_lost_device_never_reissues_balance(app):
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    grant=payload['offline_grant']
    assert post(admin,f'/api/grants/{grant}/lost',{'reason':'Missing device incident L-1'}).status_code==200
    assert post(admin,'/api/stock/transfer',{'source':grant,'product_id':1,'quantity':100,'reason':'Unsafe'}).status_code==409
    assert post(admin,'/api/offline-grants',{'shift_id':payload['shift_id'],'allocation':{'1':100}}).status_code==409
    assert post(admin,f'/api/grants/{grant}/count',{'counts':{'1':100},'reason':'Physical count recovered'}).status_code==200
    assert inventory(admin)[('warehouse',1)]==900
    assert post(admin,f'/api/grants/{grant}/recover',{'reason':'Too early','new_device_key':'x'*64}).status_code==409


def test_pending_gcash_hold_verify_fulfill_refund_explicit_restock(app):
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier);payload.update(method='gcash',received=0)
    sale=post(cashier,'/api/sales',payload).json
    assert post(cashier,f"/api/sales/{sale['id']}/fulfill",{'reason':'Unsafe'}).status_code==409
    assert inventory(admin)[('sale:1',1)]==2
    confirm={'operation_id':str(uuid4()),'kind':'verify','reason':'Merchant checked','reference':'GC001'}
    assert post(admin,'/api/sales/1/action',confirm).status_code==200
    assert post(admin,'/api/sales/1/action',confirm).status_code==200
    release={'operation_id':str(uuid4()),'reason':'Handed over'}
    assert post(cashier,'/api/sales/1/fulfill',release).status_code==200
    assert post(cashier,'/api/sales/1/fulfill',release).status_code==200
    assert inventory(admin)[('released',1)]==2
    refund={'operation_id':str(uuid4()),'kind':'refund','reason':'Refund sent manually'}
    assert post(admin,'/api/sales/1/action',refund).status_code==200
    assert post(admin,'/api/sales/1/action',refund).status_code==200
    assert inventory(admin)[('warehouse',1)]==900
    restock={'operation_id':str(uuid4()),'quantities':{'1':1},'reason':'One undamaged rose received'}
    assert post(admin,'/api/sales/1/restock',restock).status_code==200
    assert post(admin,'/api/sales/1/restock',restock).status_code==200
    assert inventory(admin)[('warehouse',1)]==901
    assert post(admin,'/api/sales/1/restock',dict(restock,operation_id=str(uuid4()),quantities={'1':2})).status_code==409


def test_cash_float_receipts_movements_refund_and_count(app):
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    float_body={'operation_id':str(uuid4()),'shift_id':payload['shift_id'],'kind':'float','amount':50000,'reason':'Float F1'}
    assert post(admin,'/api/cash-movements',float_body).status_code==200
    assert post(admin,'/api/cash-movements',float_body).status_code==200
    post(cashier,'/api/sales',payload)
    assert cashier.get('/api/shifts/1').json['totals']['expected_cash']==66100
    post(admin,'/api/cash-movements',{'shift_id':1,'kind':'out','amount':10000,'reason':'Banked B1'})
    refund={'operation_id':str(uuid4()),'kind':'refund','reason':'Cash handed back'}
    post(admin,'/api/sales/1/action',refund);post(admin,'/api/sales/1/action',refund)
    totals=cashier.get('/api/shifts/1').json['totals']
    assert totals['cash_receipts']==16100 and totals['cash_refunds']==16100 and totals['expected_cash']==40000


def test_original_paper_reference_is_unique(app):
    cashier,admin=login(app),login(app,'admin')
    post(admin,'/api/paper-ranges',{'prefix':'C1','cashier_id':2,'first':1,'last':99})
    payload=sale_payload(cashier);payload['paper_reference']='C1-001'
    assert post(cashier,'/api/sales',payload).status_code==200
    payload['transaction_id']=str(uuid4())
    assert post(cashier,'/api/sales',payload).status_code==409


def test_all_operations_are_retained_with_payload_and_actor(app):
    admin=login(app,'admin')
    body={'operation_id':str(uuid4()),'product_id':1,'quantity':1,'reason':'Delivery audit'}
    post(admin,'/api/stock/receive',body)
    journal=admin.get('/api/operations').json
    assert len(journal)==1 and journal[0]['actor_id']==1 and json.loads(journal[0]['payload'])==body
