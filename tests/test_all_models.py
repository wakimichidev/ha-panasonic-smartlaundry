"""全 60 機種の機種情報(fixtures_model_infos_20261217.json.gz)で、統合の表・状態の判定・エンティティを試す(0.2.2).

実行: python3 -B tests/test_all_models.py custom_components/panasonic_washer(まとめて: python3 tests/run_all.py)
"""
import sys, types, json, gzip, asyncio, enum, collections
from pathlib import Path
FIX = Path(__file__).parent / 'fixtures_model_infos_20261217.json.gz'
sys.argv = [sys.argv[0], sys.argv[1], '/dev/null']
import runpy
runpy.run_path(sys.argv[0].replace('test_all_models.py', '_harness.py'), run_name='x')
def mod(name, **kw):
    m = sys.modules.get(name) or types.ModuleType(name); m.__dict__.update(kw); sys.modules[name] = m; return m
class Desc:
    def __init__(self, **kw): self.__dict__.update(kw); self.__dict__.setdefault('translation_key', None)
class DC:
    def __getattr__(self, n): return n
class CE:
    def __init__(self, coordinator): self.coordinator = coordinator
    def __class_getitem__(cls, i): return cls
mod('homeassistant.components')
mod('homeassistant.components.sensor', SensorDeviceClass=DC(), SensorEntity=object, SensorEntityDescription=Desc, SensorStateClass=DC())
mod('homeassistant.components.binary_sensor', BinarySensorDeviceClass=DC(), BinarySensorEntity=object, BinarySensorEntityDescription=Desc)
mod('homeassistant.const', UnitOfTime=DC())
mod('homeassistant.helpers.device_registry', DeviceInfo=dict)
mod('homeassistant.helpers.entity', EntityCategory=DC())
mod('homeassistant.helpers.entity_platform', AddEntitiesCallback=object)
sys.modules['homeassistant.helpers.update_coordinator'].CoordinatorEntity = CE
import importlib
sensor = importlib.import_module('pw.sensor'); bs = importlib.import_module('pw.binary_sensor')
coord = sys.modules['pw.coordinator']; const = sys.modules['pw.const']; profile = importlib.import_module('pw.profile')

fails = 0
def check(name, cond, detail=''):
    global fails
    print(('ok  ' if cond else 'FAIL'), name, detail if not cond else '')
    if not cond: fails += 1

infos = json.loads(gzip.open(FIX).read())['device_info']
check('60 機種', len(infos) == 60)
class Client:
    access_token = refresh_token = None; token_expires_at = None; epcs = {}
    async def get_status(self, a): return self.epcs
    async def get_status_force_fresh(self, a, keys=None): return self.epcs
    async def is_appliance_alive(self, a): return True
class Entry: data = {'appliance_id': 'x'}
unknown_states = collections.Counter(); crashes = []
async def run():
    for cid, dev in sorted(infos.items()):
        p = profile.ModelProfile.from_server(dev, None)
        c = coord.PanasonicWasherCoordinator(None, Entry(), Client(), 'x', profile=p)
        async def _p(): return None
        c._maybe_persist_tokens = _p
        # その機種の表の最初の値で全 EPC を埋めた応答(値のない EPC は 00)
        base = {}
        for e in p.get_keys:
            vals = [v for v in p.server_names.get(e, {}) if v]
            base[e] = vals[0] if vals else '00'
        base.update({'0080': '30', '00D0': next((f'{v:02X}' for v in p.courses), '21')})
        sensors = [sensor.PanasonicWasherSensor(c, Entry(), d) for d in sensor.SENSOR_DESCRIPTIONS if profile.entity_supported(p, d.key)]
        binaries = [bs.PanasonicWasherBinarySensor(c, Entry(), d) for d in bs.BINARY_DESCRIPTIONS if profile.entity_supported(p, d.key)]
        for phase in list(p.server_names.get('0121', {})) or ['00']:
            c.client.epcs = {**base, '0121': phase}
            try:
                c.data = await c._async_update_data()
                for ent in sensors: ent.native_value; ent.extra_state_attributes
                for ent in binaries: ent.is_on; ent.extra_state_attributes
            except Exception as err:  # noqa: BLE001
                crashes.append((cid, phase, repr(err)))
                continue
            if c.data['state'] == 'unknown':
                unknown_states[phase] += 1
            name = next(ent.native_value for ent in sensors if ent.entity_description.key == 'phase')
            if name.startswith('unknown'):
                crashes.append((cid, phase, 'phase name unknown'))
asyncio.run(run())
check('全機種・全工程の値で落ちない・工程の名前が出る', not crashes, str(crashes[:5]))
# 1C(停止)は実機では電源オフ(0x0080 = 31)と必ず同時に出る. この試験は電源オンで埋めているので unknown になる
check('状態が unknown になる工程の値は 13・1C・20・28 だけ', set(unknown_states) <= {'13', '1C', '20', '28'}, str(dict(unknown_states)))
lx = profile.ModelProfile.from_server(infos['NA-LX129E'], None)
vx = profile.ModelProfile.from_server(infos['NA-VX9800'], None)
fw = profile.ModelProfile.from_server(infos['NA-FW10K2'], None)
check('意味の違う名前は機種のサーバーの名前(LX129 のナノイー 03)', lx.value_name('00F0', '03') == '衛生ケア(35分)', lx.value_name('00F0', '03'))
check('意味の違う名前(FW10K の乾燥方法 01)', fw.value_name('00F4', '01') == '自動', fw.value_name('00F4', '01'))
check('VX9800 は共通の名前のまま', vx.value_name('00F0', '03') == '除菌・消臭(槽静止)' and vx.value_name('00F4', '01') == '標準' and vx.value_name('00F4', '00') == '指定なし' and vx.value_name('00EC', '41') == '入')
check('同じ意味なら共通の名前(LX129 のふんわりキープ)', lx.value_name('00EC', '41') == '入')
top = [cid for cid, d in infos.items() if d['laundry_setting'].get('laundry_type') == 'TOP']
check('縦型も洗剤・柔軟剤のセンサーは作り、残量少は作らない', all(profile.entity_supported(profile.ModelProfile.from_server(infos[t], None), k) for t in top for k in ('detergent', 'softener')) and not any(profile.entity_supported(profile.ModelProfile.from_server(infos[t], None), k) for t in top for k in ('detergent_low', 'softener_low')))
check('VX9800 のサーバーの表は同梱と同じ', vx.get_keys == profile.ModelProfile.bundled('NA-VX9800').get_keys)
check('コース情報がない機種は遠隔で選べるコースなし', lx.remote_courses() == [] and lx.course_name(0x21) is not None)
print('FAILED', fails) if fails else print('ALL OK')
sys.exit(1 if fails else 0)
