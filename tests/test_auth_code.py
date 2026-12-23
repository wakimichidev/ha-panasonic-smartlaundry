"""貼り付けた文字列からの認証コード・state の取り出しと、対応機種の一覧の試験.

実行: python3 -B tests/test_auth_code.py custom_components/panasonic_washer(まとめて: python3 tests/run_all.py)
"""
import sys, json, runpy
from pathlib import Path
sys.argv = [sys.argv[0], sys.argv[1], '/dev/null']
runpy.run_path(sys.argv[0].replace('test_auth_code.py', '_harness.py'), run_name='x')
fails = 0
def check(name, cond, detail=''):
    global fails
    print(('ok  ' if cond else 'FAIL'), name, detail if not cond else '')
    if not cond: fails += 1

cat = json.loads((Path(__file__).parent / 'model_catalog.json').read_text(encoding='utf-8'))['models']
check('一覧 142 品番・60 機種', len(cat) == 142 and len({m['com_id'] for m in cat}) == 60)
api = __import__('importlib').import_module('pw.api')
for given, code, state in [('abc123', 'abc123', None), ('  abc123 ', 'abc123', None),
                    ('https://auth.digital.panasonic.com/android/com.panasonic.SmartLaundry/callback?code=XyZ-9_q&state=s1', 'XyZ-9_q', 's1'),
                    ("Failed to launch 'auth0://auth.digital.panasonic.com/android/com.panasonic.SmartLaundry/callback?code=Q%2Bw&state=s' because", 'Q+w', 's')]:
    check(f'認証コードの取り出し {given[:30]}', api.extract_authorization_code(given) == code, api.extract_authorization_code(given))
    check(f'state の取り出し {given[:30]}', api.extract_state(given) == state, str(api.extract_state(given)))
check('code のない URL の state は見ない', api.extract_state('https://x.invalid/resume?state=abc') is None)
print('FAILED', fails) if fails else print('ALL OK')
sys.exit(1 if fails else 0)
