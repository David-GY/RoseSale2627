import json
import sqlite3
from pathlib import Path
import pytest
import recovery
from test_app import app, login, post, sale_payload


def test_consistent_snapshot_and_staged_verification(app,tmp_path):
    cashier=login(app);payload=sale_payload(cashier)
    post(cashier,'/api/sales',payload)
    destination=tmp_path/'snapshot.sqlite'
    report=recovery.backup(app.config['DATABASE'],destination,app.root_path,app.instance_path)
    assert report['ok'] and report['counts']['sales']==1 and report['counts']['operations']==2
    assert destination.with_suffix('.sqlite.recovery.zip').exists()
    # Production keeps accepting writes; verification only opens a separate backup read-only.
    from uuid import uuid4
    payload['transaction_id']=str(uuid4());post(cashier,'/api/sales',payload)
    assert recovery.verify(destination)['counts']['sales']==1
    result=app.test_cli_runner().invoke(args=['verify-backup',str(destination)])
    assert result.exit_code==0
    assert app.test_cli_runner().invoke(args=['verify-backup',app.config['DATABASE']]).exit_code!=0
    assert 'not independent' in report['independence'] or 'unknown' in report['independence']


def test_backup_failure_visible_and_previous_success_preserved(app,tmp_path):
    path=tmp_path/'good.sqlite'
    recovery.backup(app.config['DATABASE'],path,app.root_path,app.instance_path)
    with pytest.raises(Exception):recovery.backup(str(tmp_path/'unavailable'/'db.sqlite'),tmp_path/'fail.sqlite',app.root_path,app.instance_path)
    status=login(app,'admin').get('/api/backup-status').json
    assert status['last_success']['destination']==str(path) and status['last_failure']['error']


def test_restore_snapshot_replay_sale_and_operations_exactly_once(app,tmp_path):
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    backup=tmp_path/'older.sqlite'
    recovery.backup(app.config['DATABASE'],backup,app.root_path,app.instance_path)
    sale=post(cashier,'/api/sales',payload).json
    body={'operation_id':str(__import__('uuid').uuid4()),'kind':'refund','reason':'Recovery cash return R1'}
    assert post(admin,f"/api/sales/{sale['id']}/action",body).status_code==200
    from app import create_app
    staged=tmp_path/'spare.sqlite'
    staged.write_bytes(backup.read_bytes())  # Closed backup file, never an active WAL database.
    spare=create_app({'TESTING':True,'DATABASE':str(staged),'SECRET_KEY':'spare'})
    recovered_cashier,recovered_admin=login(spare),login(spare,'admin')
    assert post(recovered_cashier,'/api/sales',payload).status_code==200
    assert post(recovered_cashier,'/api/sales',payload).status_code==200
    path=f"/api/sales/{sale['id']}/action"
    assert post(recovered_admin,path,body).status_code==200
    assert post(recovered_admin,path,body).status_code==200
    with sqlite3.connect(staged) as conn:
        assert conn.execute('SELECT count(*) FROM sales').fetchone()[0]==1
        assert conn.execute('SELECT count(*) FROM cash_movements').fetchone()[0]==1
        assert conn.execute('SELECT quantity FROM stock_ledger WHERE kind=\'sale hold\' AND location LIKE \'sale:%\'').fetchone()[0]==2


def test_restore_grant_keeps_original_window_and_catalog_with_signed_proof(app,tmp_path):
    from app import create_app
    from uuid import uuid4
    cashier,admin=login(app),login(app,'admin')
    opening=post(cashier,'/api/shifts',{'device':'D','device_key':'test-device-secret-000000000000000000000000'}).json
    old=tmp_path/'before-grant.sqlite'
    recovery.backup(app.config['DATABASE'],old,app.root_path,app.instance_path)
    body={'operation_id':str(uuid4()),'shift_id':opening['id'],'allocation':{'1':3}}
    original=post(admin,'/api/offline-grants',body).json
    assert original['recovery_proof']
    spare=tmp_path/'staged.sqlite';spare.write_bytes(old.read_bytes())
    staged=create_app({'TESTING':True,'DATABASE':str(spare),'SECRET_KEY':'test-only'})
    recovered=login(staged,'admin')
    replay=post(recovered,'/api/offline-grants',dict(body,_recovery_proof=original['recovery_proof']))
    assert replay.status_code==200
    assert replay.json['id']==original['id'] and replay.json['expires_at']==original['expires_at'] and replay.json['catalog']==original['catalog']
    assert post(recovered,'/api/offline-grants',dict(body,_recovery_proof=original['recovery_proof'])).json['id']==original['id']
    forged=dict(body,operation_id=str(uuid4()),_recovery_proof=original['recovery_proof'])
    assert post(recovered,'/api/offline-grants',forged).status_code==409


def test_backup_worker_interval_and_immediate_snapshot(app,tmp_path,monkeypatch):
    calls=[]
    monkeypatch.setattr(recovery,'backup',lambda *args:calls.append(args))
    def stop_after_interval(seconds):
        assert seconds==60
        raise InterruptedError('Test stops scheduled worker')
    monkeypatch.setattr(recovery.time,'sleep',stop_after_interval)
    with pytest.raises(InterruptedError):recovery.watch(app.config['DATABASE'],tmp_path,60,app.root_path,app.instance_path)
    assert len(calls)==1
    with pytest.raises(ValueError):recovery.watch(app.config['DATABASE'],tmp_path,1,app.root_path,app.instance_path)


def test_restored_integer_sale_id_cannot_receive_another_uuid_action(app):
    from uuid import uuid4
    cashier,admin=login(app),login(app,'admin')
    payload=sale_payload(cashier)
    sale=post(cashier,'/api/sales',payload).json
    action={'operation_id':str(uuid4()),'transaction_id':str(uuid4()),'kind':'refund','reason':'Wrong original UUID after restore'}
    assert post(admin,f"/api/sales/{sale['id']}/action",action).status_code==409
    assert post(cashier,'/api/sales',payload).json['status']=='completed'
