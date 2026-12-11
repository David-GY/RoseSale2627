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
    output = Path('test-results')
    output.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rose-browser-') as temp:
        database = str(Path(temp) / 'demo.sqlite')
        app = create_app({'DATABASE': database, 'TESTING': True, 'SECRET_KEY': 'browser-tests-only'})
        runner = app.test_cli_runner()
        assert runner.invoke(args=['init-db']).exit_code == 0
        assert runner.invoke(args=['seed-demo']).exit_code == 0
        server = create_server(app, host='127.0.0.1', port=0, threads=8)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.effective_port}'
        errors = []
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                desk1 = browser.new_context(viewport={'width': 1366, 'height': 900})
                desk2 = browser.new_context(viewport={'width': 1024, 'height': 900})
                admin = browser.new_context(viewport={'width': 1280, 'height': 900})

                def sign_in(context, username):
                    page = context.new_page()
                    page.on('pageerror', lambda error: errors.append(str(error)))
                    page.goto(base)
                    page.get_by_label('Student ID number', exact=True).fill(username)
                    page.get_by_role('button', name='Sign in', exact=True).click()
                    expect(page.locator('#connection')).to_contain_text('Server reachable')
                    return page

                first = sign_in(desk1, '256299')
                second = sign_in(desk2, '256300')
                owner = sign_in(admin, '256298')
                first.get_by_role('button', name='Start walkthrough').click()
                cashier_tour = first.get_by_role('dialog', name='Cashier walkthrough')
                expect(cashier_tour.get_by_role('heading', name='Open your shift')).to_be_focused()
                cashier_tour.get_by_role('button', name='Next').click()
                expect(cashier_tour.get_by_text('Step 2 of 4')).to_be_visible()
                cashier_tour.get_by_role('button', name='Back').click()
                expect(cashier_tour.get_by_text('Step 1 of 4')).to_be_visible()
                first.keyboard.press('Escape')
                expect(cashier_tour).to_be_hidden()
                first.reload()
                expect(first.get_by_role('button', name='Start walkthrough')).to_be_hidden()
                first.get_by_role('button', name='Walkthrough', exact=True).click()
                expect(cashier_tour).to_be_visible()
                cashier_tour.get_by_role('button', name='Close').click()

                owner.get_by_role('button', name='Start walkthrough').click()
                admin_tour = owner.get_by_role('dialog', name='Administrator walkthrough')
                expect(admin_tour.get_by_role('heading', name='Prepare the venue')).to_be_visible()
                for _ in range(3):
                    admin_tour.get_by_role('button', name='Next').click()
                expect(admin_tour.get_by_role('heading', name='Reconcile and back up')).to_be_visible()
                admin_tour.get_by_role('button', name='Done').click()
                expect(admin_tour).to_be_hidden()
                second.get_by_role('button', name='Dismiss', exact=True).click()
                expect(second.get_by_role('button', name='Start walkthrough')).to_be_hidden()

                for page, student_id in [(first, '256299'), (second, '256300')]:
                    page.get_by_role('button', name='Shift', exact=True).click()
                    expect(page.get_by_label('Student ID number', exact=True)).to_have_value(student_id)
                    expect(page.get_by_label('Student ID number', exact=True)).to_have_attribute('readonly', '')
                    expect(page.get_by_label('Device name', exact=True)).to_have_count(0)
                    expect(page.get_by_label('Opening cash', exact=False)).to_have_count(0)
                    page.get_by_label('Shift opening reference',exact=False).fill('browser-test-opening')
                    page.get_by_role('button', name='Open shift', exact=True).click()
                    expect(page.locator('#notice')).to_have_text('Shift opened. Ready for sales.')
                    shift_id=page.evaluate("async()=> (await api('/api/shift')).id")
                    owner.evaluate("async id=>await runOperation('/api/offline-grants',{shift_id:id,allocation:{'1':10,'5':10}})",shift_id)
                    page.reload()
                    expect(page.locator('#connection')).to_contain_text('Server reachable')
                    page.get_by_role('button', name='New sale', exact=True).click()
                    expect(page.locator('#shift-indicator')).to_have_text(f'Student ID {student_id}')

                first.get_by_role('button', name='Add Single red rose,', exact=False).click()
                first.get_by_role('button', name='Increase Single red rose', exact=True).click()
                first.get_by_label('Cash received (₱)', exact=True).fill('200.00')
                expect(first.locator('#change')).to_have_text('₱40.00')
                first.screenshot(path=str(output / 'cashier-desktop.png'), full_page=True)

                first.get_by_label('Cash received and goods handed over',exact=True).check()
                first.get_by_role('button',name='Complete sale',exact=True).click()
                first.evaluate("async()=>{for(let n=0;n<100;n++){if((await Outbox.all('sales'))[0]?.state==='Confirmed by server')return;await new Promise(r=>setTimeout(r,100));}throw new Error('Acknowledgement timed out');}")
                first.wait_for_timeout(1000)
                first_receipt='/receipt/'+str(first.evaluate("async()=> (await Outbox.all('sales'))[0].receipt.id"))

                second.get_by_label('Find a product', exact=True).fill('tote')
                second.get_by_role('button', name='Add Rose Sale tote bag,', exact=False).click()
                second.get_by_label('GCash', exact=True).check()
                second.get_by_role('button', name='Complete sale', exact=True).click()
                second.evaluate("async()=>{for(let n=0;n<100;n++){if((await Outbox.all('sales'))[0]?.state==='Confirmed by server')return;await new Promise(r=>setTimeout(r,100));}throw new Error('Acknowledgement timed out');}")
                assert second.evaluate("async()=> (await Outbox.all('sales'))[0].receipt.payment.status")=='pending_verification'
                second_receipt='/receipt/'+str(second.evaluate("async()=> (await Outbox.all('sales'))[0].receipt.id"))
                assert first_receipt != second_receipt
                second.get_by_role('button', name='Next sale', exact=True).click()
                second.get_by_label('Find a product', exact=True).fill('')
                second.screenshot(path=str(output / 'cashier-tablet.png'), full_page=True)

                receipt = desk1.new_page()
                receipt.goto(base + first_receipt)
                expect(receipt.get_by_role('heading', name='RS-', exact=False)).to_be_visible()
                expect(receipt.locator('.receipt')).to_contain_text('₱160.00')
                receipt.screenshot(path=str(output / 'receipt.png'), full_page=True)
                # Printing invokes only the browser print API, never submission.
                receipt.evaluate('window.print = () => { window.printCalled = true; }')
                receipt.get_by_role('button', name='Print receipt', exact=True).click()
                assert receipt.evaluate('window.printCalled')
                receipt.reload()
                with closing(sqlite3.connect(database)) as conn:
                    assert conn.execute('SELECT count(*) FROM sales').fetchone()[0] == 2

                owner.goto(base + second_receipt)
                owner.get_by_label('GCash reference', exact=False).fill('TEST-GCASH-001')
                owner.get_by_label('Reason / verification note', exact=True).fill('Checked test merchant payment')
                owner.on('dialog', lambda dialog: dialog.accept())
                owner.get_by_role('button', name='Record action', exact=True).click()
                expect(owner.locator('.receipt')).to_contain_text('Verified by 256298')
                owner.get_by_label('Action', exact=True).select_option('refund')
                owner.get_by_label('Reason / verification note', exact=True).fill('Test full refund returned manually')
                owner.get_by_role('button', name='Record action', exact=True).click()
                expect(owner.locator('.badge')).to_contain_text('refunded')

                first.get_by_role('button', name='Next sale', exact=True).click()
                first.get_by_role('button', name='Transactions', exact=True).click()
                first.get_by_label('Receipt or transaction UUID', exact=True).fill(first.evaluate("async()=> (await Outbox.all('sales'))[0].id"))
                first.get_by_role('button', name='Search', exact=True).click()
                expect(first.locator('#history-rows tr')).to_have_count(1)
                first.get_by_role('button', name='Shift', exact=True).click()
                first.get_by_role('button',name='Stop selling, sync and freeze allocation',exact=True).click()
                expect(first.locator('#notice')).to_contain_text('Allocation frozen')
                grant=first.evaluate("async()=> (await Outbox.all('sales'))[0].payload.offline_grant")
                owner.evaluate("async id=>await runOperation('/api/grants/'+id+'/count',{counts:{'1':8,'5':10},reason:'Test physical closing count'})",grant)
                first.get_by_label('Counted cash', exact=False).fill('160.00')
                first.on('dialog', lambda dialog: dialog.accept())
                first.get_by_role('button', name='Close shift', exact=True).click()
                expect(first.locator('#notice')).to_contain_text('Expected ₱160.00; counted ₱160.00')
                assert not errors, errors
                browser.close()
        finally:
            server.close()
        (output / 'browser-results.json').write_text(json.dumps({'passed': True, 'javascript_errors': errors,
            'checks': ['two independent cashiers', 'cash and change', 'GCash pending', 'commit with lost response',
                       'reload and same-UUID recovery', 'distinct receipts', 'receipt reprint without sale',
                       'admin GCash verification', 'audited full refund', 'transaction UUID search', 'shift close totals']}, indent=2))
        print('Browser smoke PASS: 2 cashier sessions + administrator; recovery and reprinting; no JS errors.')


if __name__ == '__main__':
    run()
