"""プロファイル(0.2.0)の試験. 同梱の NA-VX9800 の機種情報から作った表が、0.1.16 の決め打ちの表と同じになるか.

実行: python3 -B tests/test_profile.py custom_components/panasonic_washer(まとめて: python3 tests/run_all.py)
"""
import sys, types, importlib, json
pkg = types.ModuleType('pw'); pkg.__path__ = [sys.argv[1]]; sys.modules['pw'] = pkg
const = importlib.import_module('pw.const'); profile = importlib.import_module('pw.profile')
fails = 0
def check(name, cond, detail=''):
    global fails
    print(('ok  ' if cond else 'FAIL'), name, detail if not cond else '')
    if not cond: fails += 1

p = profile.ModelProfile.bundled('NA-VX9800')
check('同梱を読める', p is not None and p.source == 'bundled' and p.com_id == 'NA-VX9800')
check('get の 50 項目(集合)', set(p.get_keys) == set(const.EPC_GET_KEYS) and len(p.get_keys) == 50)
check('set の 22 項目', len(p.set_keys) == 22 and '00B2' in p.set_keys)
names = {v: c.name for v, c in p.courses.items()}
diff = {f'{k:02X}': (names.get(k), v) for k, v in const.COURSE_NAMES_JA.items() if names.get(k) != v}
check('コース名 38 が同じ', not diff and len(names) == 38, json.dumps(diff, ensure_ascii=False))
kinds = {f'{v:02X}': (c.kind, const.course_type(v)) for v, c in p.courses.items() if c.kind != const.course_type(v)}
check('コースの種類が範囲の規則と同じ', not kinds, str(kinds))
# 0.1.16 の遠隔操作の表(remote.py の決め打ち)と比べる
OLD_REMOTE = {0x21: 420, 0x4F: 420, 0x4E: 420, 0x22: 420, 0x23: 360, 0x44: 360, 0x25: 600, 0x45: 360, 0x2D: 360, 0x32: 120, 0x26: 360, 0x42: 420,
              0x61: 120, 0x8F: 120, 0x62: 120, 0x63: 120, 0x84: 180, 0x65: 480, 0x85: 180, 0x6A: 180, 0x67: 120, 0x66: 120, 0x82: 300,
              0xA1: 0, 0xCF: 0, 0xCE: 0, 0xCD: 0, 0xA2: 0}
rc = p.remote_courses()
check('遠隔のコースと時間・順', [(c.value, c.specifiable_time) for c in rc] == list(OLD_REMOTE.items()))
check('サブモード', {c.value for c in rc if c.related_cmd_id} == {0x4F, 0x8F, 0xCF} and {c.related_cmd_id for c in rc if c.related_cmd_id} == {'00F1'})
for epc, table in list(const.SETTING_NAMES_JA.items()) + [('0132', const.INPUT_MODE_NAMES_JA), ('0133', const.INPUT_MODE_NAMES_JA), ('00E2', const.TRANSITION_NAMES_JA)]:
    bad = {k: (p.value_name(epc, k), v) for k, v in table.items() if p.value_name(epc, k) != v}
    check(f'値の名前 {epc}', not bad, json.dumps(bad, ensure_ascii=False))
check('表にない値はサーバーの名前', p.value_name('00E4', 'A0') == '高め' and p.value_name('0140', '22') is not None)
check('どこにもない値は値そのもの', p.value_name('00F4', '77') == '77' and p.known_value_name('00F4', '77') is None)
for cid, epc in [(0x21, '00ED'), (0x61, '00DB'), (0xA1, '00DC'), (None, '00DB')]:
    check(f'残り時間の EPC {cid}', p.remaining_epc(cid) == epc)
check('書き込みできる', p.can_write)
# 保存して読み戻す
q = profile.ModelProfile.from_stored(json.loads(json.dumps(p.raw)))
check('保存→読み戻しで同じ', q.get_keys == p.get_keys and q.courses == p.courses and q.set_keys == p.set_keys)
# 機種情報がない
g = profile.ModelProfile.generic('NA-XX', 'NA-XX')
check('generic は書き込まない・コースなし', not g.can_write and g.remote_courses() == [] and g.get_keys == const.EPC_GET_KEYS and g.course_name(0x21) is None)
check('generic でも共通の名前', g.value_name('00EC', '41') == '入')
# 乾燥のない機種(合成): 00ED・00DC を読めない
dev = json.loads(json.dumps(p.raw['device_info'])); sc = dev['supported_cmds'][0]
sc['get'] = [k for k in sc['get'] if k not in ('00ED', '00DC')]
w = profile.ModelProfile.from_server(dev, None)
check('乾燥のない機種は 00DB に落とす', w.remaining_epc(0x21) == '00DB')
check('/laundry/command がなければ遠隔のコースなし・名前は範囲で', w.remote_courses() == [] and w.course_name(0x21) == '洗濯〜乾燥 おまかせ')
print('FAILED', fails) if fails else print('ALL OK')
sys.exit(1 if fails else 0)
