from test_app import app, login, post, sale_payload


def test_authorized_revision_and_stock_are_atomic(app):
    cashier, admin = login(app), login(app, 'admin')
    payload = sale_payload(cashier,allocate=False)
    grant = post(admin, '/api/offline-grants', {'shift_id':payload['shift_id'], 'allocation':{'1':2}})
    assert grant.status_code == 200
    payload['offline_grant'] = grant.json['id']
    from datetime import datetime, timezone
    payload['client_at'] = datetime.now(timezone.utc).isoformat()
    post(admin, '/api/products', {'id':1,'sku':'ROSE','name':'Changed','category':'Flowers','price':9000,'active':False})
    result = post(cashier, '/api/sales', payload)
    assert result.status_code == 200 and result.json['total'] == 16100
    assert post(cashier, '/api/sales', payload).status_code == 200
    from uuid import uuid4
    payload['transaction_id'] = str(uuid4())
    assert post(cashier, '/api/sales', payload).status_code == 409


def test_offline_grant_permissions_and_window(app):
    cashier, admin = login(app), login(app, 'admin')
    payload = sale_payload(cashier,allocate=False)
    assert post(cashier, '/api/offline-grants', {'shift_id':payload['shift_id'],'allocation':{'1':10}}).status_code == 403
    grant = post(admin, '/api/offline-grants', {'shift_id':payload['shift_id'],'allocation':{'1':10}}).json
    payload.update(offline_grant=grant['id'],client_at='2020-01-01T00:00:00+00:00')
    assert post(cashier, '/api/sales', payload).status_code == 409
