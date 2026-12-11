import csv
import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from app import create_app, safe_csv


@pytest.fixture
def app(tmp_path):
    database = str(tmp_path / 'test.sqlite')
    application = create_app({'TESTING': True, 'DATABASE': database, 'SECRET_KEY': 'test-only'})
    with sqlite3.connect(database) as conn:
        conn.executescript(Path('schema.sql').read_text())
        conn.executemany('INSERT INTO users(id,username,password_hash,role) VALUES (?,?,?,?)', [(1, '256298', '', 'admin'), (2, '256299', '', 'cashier'), (3, '256300', '', 'cashier')])
        conn.execute("INSERT INTO products(id,sku,current_revision) VALUES (1,'ROSE',1)")
        conn.execute("INSERT INTO product_versions(id,product_id,name,category,price,active,created_at) VALUES (1,1,'Red rose','Flowers',8050,1,'2026-10-22')")
        conn.execute("INSERT INTO stock_ledger(operation_id,location,product_id,quantity,kind,created_at) VALUES ('fixture','warehouse',1,1000,'opening','2026-10-22')")
    return application


def login(app, username='cashier'):
    client = app.test_client()
    client.environ_base['HTTP_X_DEVICE_KEY']='test-device-secret-000000000000000000000000'
    client.get('/login')
    with client.session_transaction() as session:
        token = session['csrf']
    response = client.post('/login', data={'student_id': {'admin': '256298', 'cashier': '256299', 'cashier2': '256300'}.get(username, username), 'csrf': token})
    assert response.status_code == 302
    return client


def post(client, path, data):
    with client.session_transaction() as session:
        token = session['csrf']
    if isinstance(data,dict) and path.startswith('/api/sales/'):
        with sqlite3.connect(client.application.config['DATABASE']) as conn:
            row=conn.execute('SELECT transaction_id FROM sales WHERE id=?',(int(path.split('/')[3]),)).fetchone()
        if row:data=dict(data,transaction_id=data.get('transaction_id',row[0]))
    if isinstance(data,dict) and path != '/api/sales':
        data=dict(data);data.setdefault('operation_id',str(uuid4()))
    return client.post(path, json=data, headers={'X-CSRF-Token': token})


def sale_payload(client, device='Desk 1', allocate=True):
    shift = post(client, '/api/shifts', {'device': device, 'device_key':'test-device-secret-000000000000000000000000', 'opening_cash': 0})
    assert shift.status_code == 200
    grant=post(login(client.application,'admin'),'/api/offline-grants',{'shift_id':shift.json['id'],'allocation':{'1':100}}).json if allocate else None
    return {'offline_grant':grant['id'] if grant else None,'transaction_id': str(uuid4()), 'device': device, 'shift_id': shift.json['id'],
            'client_at': datetime.now(timezone.utc).isoformat(), 'items': [{'product_id': 1, 'revision': 1, 'quantity': 2}],
            'method': 'cash', 'received': 20000}


def counts(app):
    with sqlite3.connect(app.config['DATABASE']) as conn:
        return [conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] for table in ['sales', 'sale_items', 'payments']]


def test_money_snapshots_and_idempotency(app):
    client = login(app)
    payload = sale_payload(client)
    payload['total'] = 1  # Totals and arbitrary client prices have no authority.
    payload['items'][0]['price'] = 1
    response = post(client, '/api/sales', payload)
    assert response.status_code == 200
    assert response.json['total'] == 16100
    assert response.json['payment']['change_due'] == 3900
    assert response.json['sync_status'] == 'synced'
    assert response.json['items'][0]['price'] == 8050
    duplicate = post(client, '/api/sales', payload)
    assert duplicate.json['receipt'] == response.json['receipt']
    assert counts(app) == [1, 1, 1]
    changed = dict(payload, received=30000)
    assert post(client, '/api/sales', changed).status_code == 409
    assert counts(app) == [1, 1, 1]


def test_simultaneous_retries_and_devices(app):
    first, second = login(app), login(app, 'cashier2')
    payload1, payload2 = sale_payload(first), sale_payload(second, 'Desk 2')
    clients = [login(app) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = [pool.submit(post, c, '/api/sales', payload1) for c in clients]
        futures.append(pool.submit(post, second, '/api/sales', payload2))
        results = [future.result() for future in futures]
    assert all(r.status_code == 200 for r in results)
    assert len({r.json['receipt'] for r in results[:4]}) == 1
    assert results[0].json['receipt'] != results[4].json['receipt']
    assert counts(app) == [2, 2, 2]


def test_simultaneous_changed_payload_conflicts(app):
    first, second = login(app), login(app)
    payload = sale_payload(first)
    altered = dict(payload, received=25000)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(post, first, '/api/sales', payload), pool.submit(post, second, '/api/sales', altered)]
        results = [job.result() for job in jobs]
    assert sorted(result.status_code for result in results) == [200, 409]
    assert counts(app) == [1, 1, 1]


def test_inactive_and_stale_catalog(app):
    client, admin = login(app), login(app, 'admin')
    payload = sale_payload(client)
    result = post(admin, '/api/products', {'id': 1, 'sku': 'ROSE', 'name': 'Red rose', 'category': 'Flowers', 'price': 8050, 'active': False})
    assert result.status_code == 200
    assert post(client, '/api/sales', payload).status_code == 200
    payload['transaction_id']=str(uuid4())
    payload['items'][0]['revision'] = result.json['revision']
    assert post(client, '/api/sales', payload).status_code == 409
    assert counts(app) == [1, 1, 1]


def test_free_product_and_integer_limits(app):
    client, admin = login(app), login(app, 'admin')
    result = post(admin, '/api/products', {'id': 1, 'sku': 'ROSE', 'name': 'Free card', 'category': 'Extras', 'price': 0, 'active': True})
    payload = sale_payload(client)
    payload['items'][0]['revision'] = result.json['revision']
    payload['received'] = 0
    sale = post(client, '/api/sales', payload)
    assert sale.status_code == 200 and sale.json['total'] == 0
    payload.update(transaction_id=str(uuid4()), received=100000001)
    assert post(client, '/api/sales', payload).status_code == 400


@pytest.mark.parametrize('mutation', [
    {'received': 16099}, {'received': 20000.0}, {'received': True}, {'method': 'credit'},
    {'items': []}, {'items': [{'product_id': 1, 'revision': 1, 'quantity': -1}]},
    {'items': [{'product_id': 1, 'revision': 1, 'quantity': 1}, {'product_id': 99, 'revision': 1, 'quantity': 1}]},
    {'device': 'other'}, {'client_at': '2026-10-22'},
])
def test_invalid_sale_has_no_partial_records(app, mutation):
    client = login(app)
    payload = dict(sale_payload(client), **mutation)
    assert post(client, '/api/sales', payload).status_code in (400, 403, 409)
    assert counts(app) == [0, 0, 0]


def test_database_failure_after_sale_insert_rolls_back(app):
    client = login(app)
    payload = sale_payload(client)
    with sqlite3.connect(app.config['DATABASE']) as conn:
        conn.execute("CREATE TRIGGER fail_payment BEFORE INSERT ON payments BEGIN SELECT RAISE(ABORT,'simulated disk failure'); END")
    assert post(client, '/api/sales', payload).status_code == 409
    assert counts(app) == [0, 0, 0]


def test_retry_after_close_and_repricing(app):
    client, admin = login(app), login(app, 'admin')
    payload = sale_payload(client)
    payload['fulfill_cash']=True
    original = post(client, '/api/sales', payload).json
    assert post(admin, '/api/products', {'id': 1, 'sku': 'ROSE2', 'name': 'New rose', 'category': 'Flowers', 'price': 9000, 'active': True}).status_code == 200
    freeze=post(client,f"/api/grants/{payload['offline_grant']}/freeze",{'manifest':[payload['transaction_id']]});assert freeze.status_code==200
    assert post(admin,f"/api/grants/{payload['offline_grant']}/count",{'counts':{'1':98},'reason':'Physical closing count'}).status_code==200
    assert post(client, f"/api/shifts/{payload['shift_id']}/close", {'closing_cash': 26100}).status_code == 200
    recovered = post(client, '/api/sales', payload)
    assert recovered.status_code == 200
    assert recovered.json['id'] == original['id']
    assert recovered.json['items'][0]['name'] == 'Red rose'
    assert recovered.json['items'][0]['sku'] == 'ROSE'
    new_payload = sale_payload(client)
    assert post(client, '/api/sales', new_payload).status_code == 409


def test_authorization_csrf_and_no_delete(app):
    anonymous = app.test_client()
    assert anonymous.get('/api/sales').status_code == 401
    client = login(app)
    payload = sale_payload(client)
    sale = post(client, '/api/sales', payload).json
    assert client.post('/api/sales', json=payload).status_code == 400
    assert post(client, '/api/products', {}).status_code == 403
    assert post(client, f"/api/sales/{sale['id']}/action", {'kind': 'void', 'reason': 'Wrong item'}).status_code == 403
    assert client.get('/api/export.csv').status_code == 403
    other = login(app, 'cashier2')
    assert post(other, '/api/sales', payload).status_code == 403
    assert post(other, f"/api/shifts/{payload['shift_id']}/close", {'closing_cash': 0}).status_code == 403
    with sqlite3.connect(app.config['DATABASE']) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('DELETE FROM sales')


def test_gcash_verification_reversal_and_totals(app):
    client, admin = login(app), login(app, 'admin')
    payload = sale_payload(client)
    payload.update(method='gcash', received=0)
    sale = post(client, '/api/sales', payload).json
    assert sale['payment']['status'] == 'pending_verification'
    summary_url = f"/api/shifts/{payload['shift_id']}"
    assert client.get(summary_url).json['totals']['pending'] == 16100
    action_url = f"/api/sales/{sale['id']}/action"
    assert post(admin, action_url, {'kind': 'refund', 'reason': 'Cancel'}).status_code == 409
    verified = post(admin, action_url, {'kind': 'verify', 'reason': 'Merchant receipt checked', 'reference': '=12345'})
    assert verified.status_code == 200
    assert verified.json['payment']['verifier'] == '256298'
    assert verified.json['payment']['verified_at']
    assert client.get(summary_url).json['totals']['gcash'] == 16100
    export = admin.get('/api/export.csv')
    rows = list(csv.reader(io.StringIO(export.text)))
    assert "'=12345" in rows[1]
    assert post(admin, action_url, {'kind': 'refund', 'reason': 'Returned in full'}).status_code == 200
    assert post(admin, action_url, {'kind': 'refund', 'reason': 'Again'}).status_code == 409
    summary = client.get(summary_url).json['totals']
    assert summary['refunds'] == 16100 and summary['gcash'] == 0
    assert len(post(client, '/api/sales', payload).json['actions']) == 2


def test_void_and_duplicate_reference(app):
    client, admin = login(app), login(app, 'admin')
    payload = sale_payload(client)
    first = post(client, '/api/sales', payload).json
    post(admin, f"/api/sales/{first['id']}/action", {'kind': 'void', 'reason': 'Cash returned'})
    totals = client.get(f"/api/shifts/{payload['shift_id']}").json['totals']
    assert totals['voids'] == 16100 and totals['expected_cash'] == 0
    payload.update(transaction_id=str(uuid4()), method='gcash', received=0)
    second = post(client, '/api/sales', payload).json
    action = {'kind': 'verify', 'reason': 'Checked', 'reference': 'GC-123'}
    assert post(admin, f"/api/sales/{second['id']}/action", action).status_code == 200
    payload['transaction_id'] = str(uuid4())
    third = post(client, '/api/sales', payload).json
    assert post(admin, f"/api/sales/{third['id']}/action", action).json['needs_review']
    assert post(client, '/api/sales', payload).json['payment']['status'] == 'pending_verification'


@pytest.mark.parametrize('value', ['=1+2', ' +cmd', '-1', '@SUM(A1)', '\tvalue', '\rvalue', '\nvalue', '  =1'])
def test_formula_escape(value):
    assert safe_csv(value) == "'" + value


def test_malformed_json_and_csv_quoting(app):
    client = login(app, 'admin')
    assert post(client, '/api/products', []).status_code == 400
    assert safe_csv('rose, "red"\nline') == 'rose, "red"\nline'


def test_student_id_login_without_password(app):
    client = app.test_client()
    page = client.get('/login')
    assert b'name="student_id"' in page.data
    assert b'type="password"' not in page.data
    with client.session_transaction() as session:
        token = session['csrf']
    for invalid in ['999999', 'demo-admin', '256298 OR 1=1', '２５６２９８', '']:
        response = client.post('/login', data={'student_id': invalid, 'csrf': token})
        assert b'Student ID is not registered' in response.data
        assert client.get('/api/catalog').status_code == 401
    response = client.post('/login', data={'student_id': '256298', 'csrf': token})
    assert response.status_code == 302
    assert client.get('/api/catalog').status_code == 200


def test_student_id_assignment_preserves_identity(app):
    runner = app.test_cli_runner()
    assert runner.invoke(args=['set-student-id', '256299', '001234']).exit_code == 0
    assert login(app, '001234').get('/api/catalog').status_code == 200
    assert runner.invoke(args=['add-user', '001235']).exit_code == 0
    assert runner.invoke(args=['add-user', 'not-digits']).exit_code != 0
    assert runner.invoke(args=['set-student-id', 'missing', '123']).exit_code != 0


def test_public_demo_isolates_visitors_and_seeds_samples(monkeypatch):
    monkeypatch.setenv('ROSE_PUBLIC_DEMO', '1')
    application = create_app({'TESTING': True, 'SECRET_KEY': 'demo-test-only'})
    first, second = login(application, 'admin'), login(application, 'admin')
    assert b'Sample only' in first.get('/').data
    assert len(first.get('/api/catalog').json) == 8
    assert post(first, '/api/shifts', {'device': 'demo','device_key':'test-device-secret-000000000000000000000000'}).status_code == 200
    assert first.get('/api/shift').json is not None
    assert second.get('/api/shift').json is None


def test_demo_state_survives_another_server_instance(monkeypatch):
    monkeypatch.setenv('ROSE_PUBLIC_DEMO', '1')
    config = {'TESTING': True, 'SECRET_KEY': 'shared-demo-test-only'}
    first_app, second_app = create_app(config), create_app(config)
    first = login(first_app, 'admin')
    shift=post(first,'/api/shifts',{'device':'demo','device_key':'test-device-secret-000000000000000000000000'})
    assert shift.status_code==200
    payload={'shift_id':shift.json['id']}
    second = second_app.test_client()
    second.set_cookie('session', first.get_cookie('session').value)
    assert second.get('/api/shift').json['id'] == payload['shift_id']
    assert second.get('/api/shift').json['device']=='demo'
