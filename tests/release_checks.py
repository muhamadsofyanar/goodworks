import os
import sqlite3
import time
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import Mock, patch

# This smoke test always uses an isolated SQLite database and mock providers.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
test_directory = TemporaryDirectory()
os.environ.update(DATA_DIR=test_directory.name,
                  SECRET_KEY="local-test-only-0123456789abcdef",
                  ADMIN_PASSWORD="local-test-password",
                  SITE_URL="https://goodworks.biz.id")
db_path = Path(test_directory.name) / "goodworks.db"
with sqlite3.connect(db_path) as old:
    old.executescript("""
      CREATE TABLE inquiries(id INTEGER PRIMARY KEY, name TEXT, org TEXT, wa TEXT,
       need TEXT, message TEXT, created TEXT, handled INTEGER DEFAULT 0);
      INSERT INTO inquiries VALUES(1,'Calon Aktif','','628123456789','Lainnya','Pesan lama','2026-12-01',0);
      INSERT INTO inquiries VALUES(2,'Calon Selesai','','628123456789','Lainnya','Pesan lama','2026-12-01',1);
    """)
from app import app, db, init_db, INQUIRY_STAGES, moota_link_valid

app.testing = True
guest = app.test_client()
admin = app.test_client()
checks = []

def check(label, condition):
    assert condition, label
    checks.append(label)

def rows(query, params=()):
    with app.app_context():
        return [tuple(row) for row in db().execute(query, params)]

def submit(iid=1, **fields):
    return admin.post(f'/admin/inquiries/{iid}', data={'csrf':'admin-token', **fields})

def invoice(link, amount='150000', iid=1):
    return submit(iid, action='invoice_create', amount=amount, moota_url=link)

# 10 public routes and 10 response security checks.
for path in ('/', '/services', '/portfolio', '/about', '/insights', '/contact',
             '/robots.txt', '/sitemap.xml', '/healthz', '/admin/login'):
    response = guest.get(path)
    check(f'{path} responds', response.status_code == 200)
    check(f'{path} returns nosniff', response.headers['X-Content-Type-Options'] == 'nosniff')

with admin.session_transaction() as session:
    session['admin'] = 'admin'
    session['csrf'] = 'admin-token'

# 16 protected route checks.
for path in ('/admin', '/admin/', '/admin/inquiries', '/admin/inquiries/1',
             '/admin/articles', '/admin/projects', '/admin/settings', '/admin/services'):
    response = guest.get(path)
    check(f'{path} requires login', response.status_code == 302 and response.location == '/admin/login')
    response = admin.get(path)
    check(f'{path} serves admins without caching', response.status_code == 200
          and response.headers['Cache-Control'] == 'no-store')

# 12 stage checks.
for stage in INQUIRY_STAGES:
    check(f'{stage} saves', submit(action='stage', stage=stage).status_code == 302
          and rows('SELECT stage,handled FROM inquiries WHERE id=1') == [(stage, int(stage in ('done','lost')))])
    result = admin.get(f'/admin/inquiries?stage={stage}')
    check(f'{stage} filters', result.status_code == 200 and b'Calon Aktif' in result.data
          and (b'Calon Selesai' in result.data) == (stage == 'done'))

# 20 URL validation cases.
valid = ('https://moota.co/payment/a', 'https://app.moota.co/payment/a', 'https://mootapay.com/a',
         'https://pay.mootapay.com/a', 'https://moota.co:443/a', 'https://MOOTA.CO/a',
         'https://app.moota.co/a?ref=b', 'https://moota.co/a/b')
invalid = ('', 'http://moota.co/a', '//moota.co/a', 'javascript:alert(1)',
           'https://moota.co.evil.example/a', 'https://evilmoota.co/a', 'https://moota.co@evil.example/a',
           'https://user@moota.co/a', 'https://moota.co:81/a', 'https://moota.co/a#fragment',
           'https://moota.co/', 'https://moota.co/a b')
for link in valid:
    check(f'accept {link}', moota_link_valid(link))
for link in invalid:
    check(f'reject {link}', not moota_link_valid(link))

# 12 amount validation cases.
submit(action='stage', stage='won')
for value in ('0', '-1', '1.000', '1,000', '1e5', '1.50', '١٢٣', 'abc', '', '1000000000000', '001', '+500'):
    response = invoice('https://moota.co/a', amount=value)
    check(f'reject invalid nominal {value!r}', response.status_code == 302
          and rows('SELECT amount FROM dp_invoices') == [])

# 20 lifecycle, migration and notification checks.
check('migration preserves completed inquiry', rows('SELECT stage FROM inquiries WHERE id=2') == [('done',)])
init_db()
check('migration is rerunnable', rows('SELECT id,stage FROM inquiries ORDER BY id') == [(1,'won'),(2,'done')])
check('payment changes require csrf', admin.post('/admin/inquiries/1', data={'action':'invoice_create'}).status_code == 400)
check('unknown inquiry 404', admin.get('/admin/inquiries/999').status_code == 404)
check('unknown stage rejected', submit(action='stage', stage='invalid').status_code == 400)
check('unknown action rejected', submit(action='invalid').status_code == 400)
invoice('https://moota.co/two', iid=2)
check('only Deal can create DP', not rows('SELECT id FROM dp_invoices'))
invoice('https://moota.co/a')
check('records pending amount and link', rows('SELECT amount,moota_url,status FROM dp_invoices') ==
      [(150000,'https://moota.co/a','pending')])
invoice('https://moota.co/b')
check('second DP blocked', len(rows('SELECT id FROM dp_invoices')) == 1)
submit(action='delete')
check('delete restricted after invoice', bool(rows('SELECT id FROM inquiries WHERE id=1')))
submit(action='invoice_paid', invoice_id=1)
check('payment reference required', rows('SELECT status FROM dp_invoices') == [('pending',)])
submit(2, action='invoice_void', invoice_id=1)
check('cross-inquiry change blocked', rows('SELECT status FROM dp_invoices') == [('pending',)])
submit(action='invoice_void', invoice_id=1)
check('pending invoice can be voided', rows('SELECT status FROM dp_invoices') == [('void',)])
invoice('https://moota.co/a')
check('old payment link cannot be reused', len(rows('SELECT id FROM dp_invoices')) == 1)
invoice('https://moota.co/b')
check('replacement after void', rows('SELECT status FROM dp_invoices ORDER BY id') == [('void',),('pending',)])
submit(action='invoice_paid', invoice_id=2, payment_ref='MOOTA-1')
check('payment records operator and reference', rows('SELECT status,resolved_by,payment_ref FROM dp_invoices WHERE id=2') ==
      [('paid','admin','MOOTA-1')])
submit(action='invoice_void', invoice_id=2)
check('paid invoice is immutable', rows('SELECT status FROM dp_invoices WHERE id=2') == [('paid',)])
submit(2, action='stage', stage='won')
invoice('https://moota.co/two', iid=2)
submit(2, action='invoice_paid', invoice_id=3, payment_ref='MOOTA-1')
check('duplicate payment reference blocked', rows('SELECT status FROM dp_invoices WHERE id=3') == [('pending',)])
check('payment link is not public', b'https://moota.co/b' not in guest.get('/admin/inquiries/1').data and
      b'https://moota.co/b' not in guest.get('/').data)

for channel, data in (
    ('starsender', {'starsender_to':'628123456789'}),
    ('mailketing', {'mailketing_from':'from@example.com','mailketing_to':'to@example.com'}),
    ('telegram', {'telegram_chat_id':'-23'}),
):
    admin.post('/admin/settings', data={'csrf':'admin-token','action':'notifications','channel':channel,**data})
with guest.session_transaction() as session:
    session['csrf'] = 'guest-token'
tokens = {'STARSENDER_API_KEY':'wa-fake','MAILKETING_API_TOKEN':'mail-fake','TELEGRAM_BOT_TOKEN':'123:fake'}
with patch.dict(os.environ, tokens), patch('app.http.post') as post:
    post.return_value = Mock(ok=True)
    post.return_value.json.return_value = {'success':True,'ok':True}
    response = guest.post('/contact', data={'csrf':'guest-token','ts':str(time.time()-10),'name':'Private Sender',
                          'wa':'6288888888','need':'Lainnya','message':'Private message from inquiry.'})
    check('all channels target new inquiry without contact details', response.status_code == 200
          and post.call_count == 3 and all('/admin/inquiries/3' in str(call.kwargs['json'])
          and 'Private' not in str(call.kwargs['json']) for call in post.call_args_list))

assert len(checks) == 100, len(checks)
print(f'{len(checks)} release checks passed')
test_directory.cleanup()
