"""遠隔操作(0.1.15)の試験. 実機には送らない: API を記録するだけの偽物に差し替える.

実行: python3 -B tests/test_remote.py custom_components/panasonic_washer(まとめて: python3 tests/run_all.py)
"""
import sys, asyncio, json
from datetime import datetime, time, timedelta, timezone

sys.argv = [sys.argv[0], sys.argv[1], '/dev/null']
import runpy
ns = runpy.run_path(sys.argv[0].replace('test_remote.py', '_harness.py'), run_name='x')
remote = __import__('importlib').import_module('pw.remote')
P = __import__('importlib').import_module('pw.profile').ModelProfile.bundled('NA-VX9800')
def C(v): return P.remote_course(v) or P.courses[v]
coord = sys.modules['pw.coordinator']; api = None
HAErr = sys.modules['homeassistant.exceptions'].HomeAssistantError

JST = timezone(timedelta(hours=9))
READY = {'0080': '30', '00B0': '42', '0100': '01', '0121': '00', '00D0': '21', '0132': '02', '0133': '02', '00F1': '01'}
fails = 0
def check(name, cond, detail=''):
    global fails
    print(('ok  ' if cond else 'FAIL'), name, detail)
    if not cond: fails += 1

# ── 純粋な組み立て ──
check('start おまかせ', remote.build_start(C(0x21), READY, P) == {'00B2': '41', '00D0': '21', '0132': 'FF', '0133': 'FF'})
check('start 手動投入なら 00', remote.build_start(C(0x61), {**READY, '0132': '00'}, P)['0132'] == '00')
check('start 乾燥のみは投入モードを送らない', remote.build_start(C(0xA1), READY, P) == {'00B2': '41', '00D0': 'A1'})
check('start わたし流プラスはサブモード', remote.build_start(C(0x4F), READY, P)['00F1'] == '01')
for bad, msg in [({'0080': '31'}, '電源'), ({'00B0': '41'}, '扉'), ({'0100': '02'}, '許可'), ({'0121': '05'}, 'コース')]:
    try:
        remote.build_start(C(0x21), {**READY, **bad}, P); check(f'start 拒否 {msg}', False)
    except remote.RemoteOperationError as e:
        check(f'start 拒否 {msg}', msg in str(e), str(e))
try:
    remote.build_start(C(0x81), READY, P); check('start 選べないコース', False)
except remote.RemoteOperationError as e:
    check('start 選べないコース', True, str(e))
check('一時停止・停止・再開の組み立てがない(0.3.5)', not any(hasattr(remote, n) for n in ('build_pause', 'build_stop', 'build_resume', 'OP_PAUSE', 'OP_STOP')))
check('cancel', remote.build_cancel_reservation({'0100': '01'}) == {'0090': '42'})
now = datetime(2026, 12, 17, 18, 3, 25, tzinfo=JST)
check('earliest おまかせ 420 分 → 10 分切り上げ', remote.earliest_finish(C(0x21), now) == datetime(2026, 12, 18, 1, 10, tzinfo=JST))
fin = datetime(2026, 12, 18, 7, 0, tzinfo=JST)
check('0092 = 12:57(秒は今の側を 0 にそろえる)→ 0C39', remote.relative_time_hex(fin, now) == '0C39', remote.relative_time_hex(fin, now))
check('reserve(0090 が最後)', list(remote.build_reserve(C(0x21), READY, fin, now, P).items()) == [('00D0', '21'), ('0132', 'FF'), ('0133', 'FF'), ('0092', '0C39'), ('0090', '41')])
check('start(00B2 が最後)', list(remote.build_start(C(0x4F), READY, P))[-1] == '00B2')
# 0.3.6: 送る値のもとが読めなければ、決め打ちで埋めずに断る
FULL = {**READY, '00F1': '03', '0132': '02', '0133': '00'}
check('わたし流プラスは本体の今のサブモードを送る', remote.build_start(C(0x4F), FULL, P)['00F1'] == '03')
check('投入モード 手動は 00・ほかは FF', [remote.build_start(C(0x21), FULL, P)[e] for e in ('0132', '0133')] == ['FF', '00'])
for epc, cid in (('00F1', 0x4F), ('0132', 0x21), ('0133', 0x21), ('00B0', 0x21)):
    for label, value in (('ない', None), ('空', '')):
        bad = {k: v for k, v in FULL.items() if k != epc}
        if value is not None: bad[epc] = value
        for name, build in (('start', lambda: remote.build_start(C(cid), bad, P)), ('reserve', lambda: remote.build_reserve(C(cid), bad, fin, now, P))):
            try:
                build(); check(f'{name} {epc} が{label}ときは断る', False)
            except remote.RemoteOperationError as e:
                check(f'{name} {epc} が{label}ときは断る', '読めなかった' in str(e), str(e))
check('サブモードのないコースは 00F1 がなくても送れる', '00F1' not in remote.build_start(C(0x21), {k: v for k, v in FULL.items() if k != '00F1'}, P))
for resp, msg in [({'results': [{'cmd_result': True}]}, None), ({'results': [{'cmd_result': False}]}, '受け付けません'), ({'results': [{}]}, '分かりません'), ({}, '分かりません')]:
    try:
        remote.check_write_result(resp); check(f'result {resp}', msg is None)
    except remote.RemoteOperationError as e:
        check(f'result {resp}', msg is not None and msg in str(e), str(e))
for f, c, msg in [(datetime(2026, 12, 18, 1, 0, tzinfo=JST), 0x21, '以降'), (fin, 0xA1, '予約できません'), (now + timedelta(hours=25), 0x21, '24 時間')]:
    try:
        remote.build_reserve(C(c), READY, f, now, P); check(f'reserve 拒否 {msg}', False)
    except remote.RemoteOperationError as e:
        check(f'reserve 拒否 {msg}', msg in str(e), str(e))
check('next_finish 過ぎていれば翌日', remote.next_finish_datetime(time(7, 0), now) == fin)
check('next_finish 今日', remote.next_finish_datetime(time(23, 0), now).day == 17)
check('to_request_cmds', remote.to_request_cmds({'00B2': '41'}) == [{'id': '00B2', 'params': [{'value': '41'}]}])
check('選択肢 28', len(remote.remote_course_options(P)) == 28 and remote.remote_course_options(P)['洗濯〜乾燥 おまかせ'] == 0x21)

# ── coordinator.async_remote(偽の API) ──
class ApiErr(Exception): pass
coord.PanasonicApiError = ApiErr
coord.PanasonicUnknownResultError = type('UnknownErr', (Exception,), {})
class Fake:
    access_token = refresh_token = None; token_expires_at = None
    def __init__(self, epcs, resp=None, err=None): self.epcs = epcs; self.resp = resp; self.err = err; self.sent = []; self.fresh = 0
    async def get_status(self, a): return self.epcs
    async def get_status_force_fresh(self, a, keys=None): self.fresh += 1; self.keys = keys; return self.epcs
    async def get_status_live(self, a, keys=None): return await self.get_status_force_fresh(a, keys)
    async def send_write(self, a, cmds):
        self.sent.append(cmds)
        if self.err: raise self.err
        return self.resp
class Entry: data = {}
OK = {'results': [{'appliance_id': 'x', 'cmd_result': True, 'status_code': '200', 'cmd_type': '02', 'cmds': []}]}
def make(epcs, profile=None, **kw):
    c = coord.PanasonicWasherCoordinator(None, Entry(), Fake(epcs, **kw), 'x', profile=profile or P)
    async def _r(): c.refreshed = True
    c.async_request_refresh = _r; c.refreshed = False
    return c
async def run():
    c = make(READY, resp=OK)
    await c.async_remote('start')
    check('coord start 本体のコースで送る・00B2 が最後', c.client.sent == [remote.to_request_cmds({'00D0': '21', '0132': 'FF', '0133': 'FF', '00B2': '41'})], json.dumps(c.client.sent))
    check('coord start 前に取り直し・後に更新', c.client.fresh == 1 and c.refreshed and c._force_next_fetch)
    c = make(READY, resp=OK); c.remote_course = 0x61
    await c.async_remote('start')
    check('coord start HA で選んだコース', c.client.sent[0][0] == {'id': '00D0', 'params': [{'value': '61'}]} and c.remote_course is None)
    c = make({**READY, '0121': '0C'}, resp=OK)
    try:
        await c.async_remote('start'); check('coord 一時停止中のスタートは送らない', False)
    except HAErr as e:
        check('coord 一時停止中のスタートは送らない', c.client.sent == [] and '一時停止中' in str(e), str(e))
    c = make({**READY, '0100': '02'}, resp=OK)
    try:
        await c.async_remote('start'); check('coord 許可なしは送らない', False)
    except HAErr as e:
        check('coord 許可なしは送らない', c.client.sent == [], str(e))
    c = make(READY, err=ApiErr('write rejected: HTTP 400 Bad Request'))
    try:
        await c.async_remote('start'); check('coord 400 は失敗', False)
    except HAErr as e:
        check('coord 400 は失敗・再試行なし', len(c.client.sent) == 1 and c.refreshed, str(e))
    c = make(READY, resp={'results': [{'cmd_result': False, 'status_code': '200'}]})
    try:
        await c.async_remote('start'); check('coord cmd_result false は失敗', False)
    except HAErr as e:
        check('coord cmd_result false は失敗', True, str(e))
    c = make(READY, resp=OK)
    try:
        await c.async_remote('reserve'); check('coord 予約 時刻なし', False)
    except HAErr as e:
        check('coord 予約 時刻なしは送らない', c.client.sent == [], str(e))
    c = make({**READY, '00D0': '81'}, resp=OK)
    try:
        await c.async_remote('start'); check('coord 本体が選べないコースならコースを選べと言う', False)
    except HAErr as e:
        check('coord 本体が選べないコース', 'コースを選んで' in str(e) and c.client.sent == [], str(e))
    c = make({'0080': '30', '0121': '05', '0100': '01'}, resp=OK)
    for action in ('pause', 'stop', 'resume'):
        try:
            await c.async_remote(action); check(f'coord {action} は送らない', False)
        except HAErr as e:
            check(f'coord {action} は送らない', c.client.sent == [], str(e))
    await c.async_remote('cancel_reservation')
    check('coord cancel', [x[0] for x in c.client.sent] == [{'id': '0090', 'params': [{'value': '42'}]}])
    # 古い HA の選択を捨てる
    c = make(READY, resp=OK); c.remote_course = 0x61
    c.client.epcs = READY; c.data = await c._async_update_data()
    check('選択は コース選択中・同じパネルなら残る', c.remote_course == 0x61)
    c.client.epcs = {**READY, '00D0': '22'}; c.data = await c._async_update_data()
    check('パネルのコースが変わったら捨てる', c.remote_course is None)
    c.remote_course = 0x61; c.client.epcs = {**READY, '0080': '31', '0121': '1C'}; c.data = await c._async_update_data()
    check('電源オフで捨てる', c.remote_course is None)
    c.client.epcs = READY; await c._async_update_data()
    check('コース選択中は 30 秒ごと', c.update_interval.total_seconds() == 30, str(c.update_interval))
    c.client.epcs = {**READY, '0080': '31', '0121': '1C'}; await c._async_update_data()
    check('電源オフは 5 分ごと', c.update_interval.total_seconds() == 300, str(c.update_interval))
asyncio.run(run())

# ── api.send_write の本文と、断られたときの理由 ──
api = __import__('importlib').import_module('pw.api')
class Resp:
    def __init__(self, status, body): self.status = status; self._b = body
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    async def text(self): return json.dumps(self._b)
    async def json(self): return self._b
class Sess:
    def __init__(self, replies): self.replies = list(replies); self.posts = []
    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append((url, json)); return Resp(*self.replies.pop(0))
async def run_api():
    cl = api.PanasonicLaundryClient.__new__(api.PanasonicLaundryClient)
    cl._access_token = 't'; cl._refresh_token = 'r'
    async def _ok(): return None
    cl.ensure_valid_token = _ok
    cl._session = Sess([(200, OK)])
    out = await cl.send_write('APP', [{'id': '00B2', 'params': [{'value': '41'}]}])
    url, body = cl._session.posts[0]
    check('send_write 本文', url.endswith('/device/control') and body == {'requests': [{'appliance_id': 'APP', 'cmd_type': '02', 'cmds': [{'id': '00B2', 'params': [{'value': '41'}]}], 'protocol': 'echonetlite', 'seq_no': 1}]}, json.dumps(body))
    cl._session = Sess([(400, {'code': 'L2E06-018-1306', 'message': '通信エラー'})])
    try:
        await cl.send_write('APP', []); check('send_write 400', False)
    except api.PanasonicApiError as e:
        check('send_write 400 は理由つきで失敗・1 回だけ', 'L2E06-018-1306' in str(e) and len(cl._session.posts) == 1, str(e))
asyncio.run(run_api())

# ── 0.3.5: 実機で確かめていない操作(一時停止・停止)は、どの機種でも作らない ──
_pf = __import__('importlib').import_module('pw.profile')
_vx = _pf.ModelProfile.bundled('NA-VX9800')
check('NA-VX9800 はスタート・予約・キャンセルを作る', all(_pf.entity_supported(_vx, k) for k in ('remote_start', 'remote_reserve', 'remote_cancel_reservation')))
check('書き込みの表に一時停止・停止がない', not {'remote_pause', 'remote_stop'} & set(_pf.ENTITY_SET_EPCS))

# ── button・select・time の読み込みと値 ──
import types, enum
def mod(name, **kw):
    m = sys.modules.get(name) or types.ModuleType(name); m.__dict__.update(kw); sys.modules[name] = m; return m
class Desc:
    def __init__(self, **kw): self.__dict__.update(kw)
class CE:
    available = True
    def __init__(self, coordinator): self.coordinator = coordinator
    def __class_getitem__(cls, i): return cls
    def async_write_ha_state(self): self.written = True
class RE:
    async def async_added_to_hass(self): pass
    async def async_get_last_state(self): return types.SimpleNamespace(state='07:30:00')
class _BE: pass
mod('homeassistant.components'); mod('homeassistant.components.button', ButtonEntity=_BE, ButtonEntityDescription=Desc)
class _SE: pass
class _TE: pass
class _BE: pass
mod('homeassistant.components.select', SelectEntity=_SE); mod('homeassistant.components.time', TimeEntity=_TE)
_er = mod('homeassistant.helpers.entity_registry', async_get=lambda h: None); mod('homeassistant.helpers', entity_registry=_er); mod('homeassistant.helpers.device_registry', DeviceInfo=dict); mod('homeassistant.helpers.entity_platform', AddEntitiesCallback=object)
mod('homeassistant.helpers.restore_state', RestoreEntity=RE)
sys.modules['homeassistant.helpers.update_coordinator'].CoordinatorEntity = CE
mod('homeassistant.const', Platform=types.SimpleNamespace(SENSOR='sensor', BINARY_SENSOR='binary_sensor', BUTTON='button', SELECT='select', TIME='time'))
btn = __import__('importlib').import_module('pw.button'); sel = __import__('importlib').import_module('pw.select'); tm = __import__('importlib').import_module('pw.time')
class Entry2: data = {'appliance_id': 'APP'}
async def run_ent():
    c = make(READY, resp=OK); c.data = {'raw_epcs': READY}
    pressed = []
    async def _remote(a): pressed.append(a)
    async def _force(): pressed.append('force')
    c.async_remote = _remote; c.async_request_force_refresh = _force
    for d in btn.BUTTON_DESCRIPTIONS:
        await btn.PanasonicWasherButton(c, Entry2(), d).async_press()
    check('button の振り分け', pressed == ['force', 'start', 'reserve', 'cancel_reservation'], str(pressed))
    for allowed in (True, False, None):
        c.data = {'raw_epcs': READY, 'remote_enabled': allowed}
        av = {d.key: btn.PanasonicWasherButton(c, Entry2(), d).available for d in btn.BUTTON_DESCRIPTIONS}
        check(f'button 押せる/押せない 許可={allowed}', av['force_refresh'] and all(v == bool(allowed) for k, v in av.items() if k != 'force_refresh'), str(av))
    c.data = {'raw_epcs': READY}
    s = sel.RemoteCourseSelect(c, Entry2())
    check('select 既定は本体のコース', s.current_option == '洗濯〜乾燥 おまかせ' and len(s._attr_options) == 28)
    await s.async_select_option('洗濯 おまかせ')
    check('select HA で選ぶ', c.remote_course == 0x61 and s.current_option == '洗濯 おまかせ' and s.extra_state_attributes['chosen_in_ha'])
    t = tm.ReservationFinishTime(c, Entry2())
    await t.async_added_to_hass()
    check('time 再起動後に戻す', t.native_value == time(7, 30))
    await t.async_set_value(time(6, 15, 42))
    check('time 秒は捨てる', c.reservation_finish == time(6, 15))
asyncio.run(run_ent())

# ── 0.2.0: 機種の表 ──
profile_mod = sys.modules['pw.profile']
G = profile_mod.ModelProfile.generic('NA-XX1', 'NA-XX')
async def run_generic():
    c = make(READY, profile=G, resp=OK)
    try:
        await c.async_remote('start'); check('generic は遠隔操作を送らない', False)
    except HAErr as e:
        check('generic は遠隔操作を送らない', c.client.sent == [], str(e))
    c = make(READY, resp=OK)
    await c.async_remote('cancel_reservation')
    check('取り直しは機種の get の表で', c.client.keys == P.get_keys)
asyncio.run(run_generic())
check('VX9800 はエンティティを全部作る', all(profile_mod.entity_supported(P, k) for k in list(profile_mod.ENTITY_GET_EPCS) + list(profile_mod.ENTITY_SET_EPCS) + ['state', 'force_refresh']))
check('generic は読み取りは作り、遠隔操作は作らない', all(profile_mod.entity_supported(G, k) for k in profile_mod.ENTITY_GET_EPCS) and not any(profile_mod.entity_supported(G, k) for k in profile_mod.ENTITY_SET_EPCS))
check('generic は select の選択肢なし', remote.remote_course_options(G) == {})
# 合成: 縦型・乾燥なし・扉と予約の項目がない機種
dev = json.loads(json.dumps(P.raw['device_info'])); sc = dev['supported_cmds'][0]
sc['get'] = [k for k in sc['get'] if k not in ('00ED', '00DC', '00B0', '0090', '0092')]
sc['set'] = [k for k in sc['set'] if k not in ('0090', '0092', '0132', '0133')]
T = profile_mod.ModelProfile.from_server(dev, P.raw['laundry_command'])
check('項目のない機種は扉・予約を作らない', not profile_mod.entity_supported(T, 'door_open') and not profile_mod.entity_supported(T, 'reservation') and not profile_mod.entity_supported(T, 'remote_reserve') and profile_mod.entity_supported(T, 'remote_start'))
check('扉の項目がない機種は 00B0 がなくても送れる', remote.build_start(T.remote_course(0x21), {k: v for k, v in READY.items() if k != '00B0'}, T)['00B2'] == '41')
check('投入モードを書き込めない機種は送らない', remote.build_start(T.remote_course(0x21), READY, T) == {'00D0': '21', '00B2': '41'})
try:
    remote.build_reserve(T.remote_course(0x21), READY, fin, now, T); check('予約を書き込めない機種', False)
except remote.RemoteOperationError as e:
    check('予約を書き込めない機種', '予約を書き込めません' in str(e), str(e))

# ── 0.2.0: 起動のときの表の選び方(__init__._async_load_profile) ──
class _Store:
    saved = {}
    def __init__(self, hass, ver, key): self.key = key
    async def async_save(self, data): _Store.saved[self.key] = data
    async def async_load(self): return _Store.saved.get(self.key)
mod('homeassistant.helpers.storage', Store=_Store)
class _VS:
    def __init__(self, *a, **k): pass
mod('voluptuous', Schema=_VS, Optional=lambda k, default=None: k, All=lambda *a: None)
mod('homeassistant.helpers.config_validation', ensure_list=list, string=str, boolean=bool)
mod('homeassistant.core', HomeAssistant=object, ServiceCall=object, callback=lambda f: f)
mod('homeassistant.helpers.aiohttp_client', async_get_clientsession=lambda *a: None)
init = __import__('importlib').import_module('pw')
spec = __import__('importlib.util').util.spec_from_file_location('pw.__init__', sys.argv[1] + '/__init__.py', submodule_search_locations=[sys.argv[1]])
init = __import__('importlib.util').util.module_from_spec(spec); init.__package__ = 'pw'; spec.loader.exec_module(init)
class Hass:
    async def async_add_executor_job(self, f, *a): return f(*a)
class E:
    def __init__(self, pn, cid, eid='e1'): self.data = {'product_code': pn, 'com_id': cid}; self.entry_id = eid
class Cl:
    def __init__(self, fail=False, cmd_fail=False): self.fail = fail; self.cmd_fail = cmd_fail; self.calls = []
    async def get_device_info(self, pn, cid):
        self.calls.append(('info', pn, cid))
        if self.fail: raise RuntimeError('HTTP 400')
        return {'devices': [P.raw['device_info']]}
    async def get_laundry_command(self, pn, cid, vals):
        self.calls.append(('command', pn, cid, len(vals)))
        if self.cmd_fail: raise RuntimeError('HTTP 500')
        return P.raw['laundry_command']
async def run_load():
    cl = Cl(); prof = await init._async_load_profile(Hass(), E('NA-VX9800L-W', 'NA-VX9800'), cl)
    check('起動: サーバーから作って保存', prof.source == 'server' and cl.calls[0] == ('info', 'NA-VX9800L-W', 'NA-VX9800') and cl.calls[1][3] == 38 and 'panasonic_washer.profile.e1' in _Store.saved)
    check('起動: サーバーから作った表も 0.1.16 と同じ', [c.name for c in prof.remote_courses()] == [c.name for c in P.remote_courses()] and set(prof.get_keys) == set(P.get_keys))
    prof = await init._async_load_profile(Hass(), E('NA-VX9800L-W', 'NA-VX9800'), Cl(fail=True))
    check('起動: 取れなければ前回の保存', prof.source == 'stored' and len(prof.remote_courses()) == 28)
    prof = await init._async_load_profile(Hass(), E('NA-VX9800L-W', 'NA-VX9800', 'e2'), Cl(fail=True))
    check('起動: 保存もなければ同梱', prof.source == 'bundled' and prof.can_write)
    prof = await init._async_load_profile(Hass(), E('NA-ZZ1', 'NA-ZZ', 'e3'), Cl(fail=True))
    check('起動: 同梱もなければ generic', prof.source == 'generic' and not prof.can_write)
    prof = await init._async_load_profile(Hass(), E('NA-VX9800L-W', 'NA-VX9800', 'e4'), Cl(cmd_fail=True))
    check('起動: laundry/command だけ失敗なら同梱のコースを使う', prof.source == 'server' and len(prof.remote_courses()) == 28)
asyncio.run(run_load())
print('FAILED', fails) if fails else print('ALL OK')
sys.exit(1 if fails else 0)
