"""サービス fetch_model_profiles(0.2.1)の試験. 偽の API と偽の hass で、書くファイルと間隔を確かめる.

実行: python3 -B tests/test_services.py custom_components/panasonic_washer(まとめて: python3 tests/run_all.py)
"""
import sys, types, asyncio, json, tempfile
from pathlib import Path
sys.argv = [sys.argv[0], sys.argv[1], '/dev/null']
import runpy
runpy.run_path(sys.argv[0].replace('test_services.py', '_harness.py'), run_name='x')
def mod(name, **kw):
    m = sys.modules.get(name) or types.ModuleType(name); m.__dict__.update(kw); sys.modules[name] = m; return m
try:
    import voluptuous  # noqa
except ImportError:
    class _S:
        def __init__(self, *a, **k): pass
        def __call__(self, d): return d
    mod('voluptuous', Schema=_S, Optional=lambda k, default=None: k, All=lambda *a: None)
mod('homeassistant.core', HomeAssistant=object, ServiceCall=object, callback=lambda f: f)
mod('homeassistant.helpers.config_validation', ensure_list=lambda v: v if isinstance(v, list) else [v], string=str, boolean=bool)
svc = __import__('importlib').import_module('pw.services')
fails = 0
def check(name, cond, detail=''):
    global fails
    print(('ok  ' if cond else 'FAIL'), name, detail if not cond else '')
    if not cond: fails += 1

cat = svc.load_catalog()
check('一覧 142 品番・60 機種', len(cat) == 142 and len({m['com_id'] for m in cat}) == 60)
t, u = svc.pick_targets(cat, ['NA-LX129EL-W', 'NA-NOPE'], False)
check('品番を 1 つ・知らない品番は除く', [m['product_number'] for m in t] == ['NA-LX129EL-W'] and u == ['NA-NOPE'])
t, u = svc.pick_targets(cat, [], True)
check('全機種は機種ごとに 1 品番', len(t) == 60 and len({m['com_id'] for m in t}) == 60)

P = json.loads((Path(sys.argv[1]) / 'profiles' / 'NA-VX9800.json').read_text())
class Client:
    def __init__(self): self.calls = []
    async def get_device_info(self, pn, cid):
        self.calls.append(('info', pn, cid))
        if pn == 'NA-FW10K1-N': raise RuntimeError('HTTP 400 Bad Request')
        dev = dict(P['device_info'], product_number=pn, com_id=cid)
        return {'devices': [dev]}
    async def get_laundry_command(self, pn, cid, vals):
        self.calls.append(('command', pn, cid, len(vals))); return P['laundry_command']
class Services:
    def __init__(self): self.reg = {}
    def has_service(self, d, n): return (d, n) in self.reg
    def async_register(self, d, n, f, schema=None): self.reg[(d, n)] = f
tmp = Path(tempfile.mkdtemp())
class Hass:
    def __init__(self):
        self.services = Services(); self.data = {'panasonic_washer': {'e1': types.SimpleNamespace(client=Client())}}
        self.config = types.SimpleNamespace(path=lambda n: str(tmp / n))
    async def async_add_executor_job(self, f, *a): return f(*a)
sleeps = []
async def fake_sleep(s): sleeps.append(s)
svc.asyncio.sleep = fake_sleep
h = Hass(); svc.async_register_services(h)
f = h.services.reg[('panasonic_washer', 'fetch_model_profiles')]
async def run():
    await f(types.SimpleNamespace(data={'product_numbers': ['NA-LX129EL-W', 'NA-FW10K1-N', 'NA-NOPE'], 'all_models': False}))
asyncio.run(run())
out = tmp / 'panasonic_washer_profiles'
summary = json.loads((out / 'summary.json').read_text())
check('書いたファイル', sorted(p.name for p in out.iterdir()) == ['NA-LX129E.json', 'summary.json'])
check('summary', [r['ok'] for r in summary['results']] == [True, False] and summary['unknown_product_numbers'] == ['NA-NOPE'] and 'HTTP 400' in summary['results'][1]['error'])
d = json.loads((out / 'NA-LX129E.json').read_text())
check('書いた中身は同梱と同じ形', set(d) == {'_source', 'device_info', 'laundry_command'} and d['device_info']['com_id'] == 'NA-LX129E')
calls = h.data['panasonic_washer']['e1'].client.calls
check('呼んだのは読み取りだけ・順', [c[0] for c in calls] == ['info', 'command', 'info'], str(calls))
check('間隔 2 秒', sleeps == [2.0, 2.0], str(sleeps))
prof = __import__('importlib').import_module('pw.profile').ModelProfile.from_stored(d)
check('書いたファイルから表を作れる', prof.com_id == 'NA-LX129E' and len(prof.remote_courses()) == 28)
api = importlib_api = __import__('importlib').import_module('pw.api')
for given, want in [('abc123', 'abc123'), ('  abc123 ', 'abc123'),
                    ('https://auth.digital.panasonic.com/android/com.panasonic.SmartLaundry/callback?code=XyZ-9_q&state=s1', 'XyZ-9_q'),
                    ("Failed to launch 'auth0://auth.digital.panasonic.com/android/com.panasonic.SmartLaundry/callback?code=Q%2Bw&state=s' because", 'Q+w')]:
    check(f'認証コードの取り出し {given[:30]}', api.extract_authorization_code(given) == want, api.extract_authorization_code(given))
print('FAILED', fails) if fails else print('ALL OK')
sys.exit(1 if fails else 0)
