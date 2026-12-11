from uuid import uuid4
from datetime import datetime, timezone
from test_app import app, login, post, sale_payload
import pytest


def test_pending_history_is_bounded_and_pageable(app):
    cashier, admin=login(app),login(app,'admin')
    payload=sale_payload(cashier,allocate=False)
    grant=post(admin,'/api/offline-grants',{'shift_id':payload['shift_id'],'allocation':{'1':200}}).json
    payload.update(offline_grant=grant['id'],client_at=datetime.now(timezone.utc).isoformat(),method='gcash',received=0)
    payload['items'][0]['quantity']=1
    for _ in range(105):
        payload['transaction_id']=str(uuid4())
        assert post(cashier,'/api/sales',payload).status_code==200
    first=cashier.get('/api/sales?pending=1').json
    assert len(first)==100
    second=cashier.get('/api/sales?pending=1&before='+str(first[-1]['id'])).json
    assert len(second)==5
    assert not {r['id'] for r in first}.intersection(r['id'] for r in second)
    assert len(cashier.get('/api/sales').json)==100
    assert len(cashier.get('/api/sales?before='+str(first[-1]['id'])).json)==5
    assert cashier.get('/api/sales?before=-1').status_code==400


@pytest.mark.parametrize('kind',['verify','refund','stock'])
@pytest.mark.parametrize('identity',['anonymous','cashier'])
def test_unauthorized_financial_stock_actions(app,kind,identity):
    cashier=login(app)
    payload=sale_payload(cashier)
    sale=post(cashier,'/api/sales',payload).json
    client=app.test_client() if identity=='anonymous' else cashier
    if identity=='anonymous':client.get('/login')
    path='/api/stock/receive' if kind=='stock' else f"/api/sales/{sale['id']}/action"
    body={'kind':kind,'reason':'Denied acceptance probe','reference':'NO-VERIFY','product_id':1,'quantity':5}
    assert post(client,path,body).status_code==(401 if identity=='anonymous' else 403)


def test_spare_restore_reproduces_money_stock_and_payment_records(app,tmp_path):
    import recovery
    from app import create_app
    from test_operations import inventory
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    cash=post(cashier,'/api/sales',payload).json
    payload.update(transaction_id=str(uuid4()),method='gcash',received=0)
    gcash=post(cashier,'/api/sales',payload).json
    assert post(admin,f"/api/sales/{gcash['id']}/action",{'kind':'verify','reference':'MERCHANT-TEST-001','reason':'Simulated merchant evidence'}).status_code==200
    assert post(cashier,f"/api/sales/{gcash['id']}/fulfill",{'reason':'Test handover'}).status_code==200
    assert post(admin,f"/api/sales/{cash['id']}/action",{'kind':'refund','reason':'Test cash returned'}).status_code==200
    assert post(admin,f"/api/sales/{cash['id']}/restock",{'quantities':{'1':1},'reason':'One physical return'}).status_code==200
    assert post(admin,'/api/cash-movements',{'shift_id':payload['shift_id'],'kind':'float','amount':50000,'reason':'Test opening float'}).status_code==200
    expected=cashier.get(f"/api/shifts/{payload['shift_id']}").json['totals']
    assert expected['expected_cash']==50000 and expected['gcash']==16100 and expected['pending']==0
    stock=inventory(admin)
    snapshot=tmp_path/'accepted.sqlite'
    report=recovery.backup(app.config['DATABASE'],snapshot,app.root_path,app.instance_path)
    assert report['ok'] and report['counts']['sales']==2
    spare_path=tmp_path/'spare.sqlite';spare_path.write_bytes(snapshot.read_bytes())
    spare=create_app({'TESTING':True,'DATABASE':str(spare_path),'SECRET_KEY':'isolated-spare'})
    spare_cashier,spare_admin=login(spare),login(spare,'admin')
    assert spare_cashier.get(f"/api/shifts/{payload['shift_id']}").json['totals']==expected
    assert inventory(spare_admin)==stock
    assert post(spare_cashier,'/api/sales',payload).json['id']==gcash['id']
    assert recovery.verify(spare_path)['counts']==report['counts']


@pytest.mark.parametrize('bad_grant',[['not-a-scalar'],{'id':'not-a-scalar'}])
def test_malformed_grant_is_actionable_validation_error(app,bad_grant):
    cashier=login(app)
    payload=sale_payload(cashier)
    payload['offline_grant']=bad_grant
    assert post(cashier,'/api/sales',payload).status_code==400
    assert cashier.get('/api/sales').json==[]
