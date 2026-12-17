"""試験の土台: Home Assistant を代わりの部品で置き換え、統合のパッケージを pw として読み込む.

引数: <custom_components/panasonic_washer のパス> [<1 行 1 つの EPC の dict の JSONL> [restrict]]
JSONL を渡すと、_async_update_data を全行で回して値の組み合わせを数える(公開版には応答の記録は含めていない).
"""
import sys, types, json, asyncio, collections, importlib
# ── homeassistant の代わり ──
def mod(name, **kw):
    m=types.ModuleType(name); m.__dict__.update(kw); sys.modules[name]=m; return m
class _Any:
    def __init__(self,*a,**k): pass
    def __call__(self,*a,**k): return self
    def __getattr__(self,n): return _Any()
class DUC:
    def __init__(self,hass,logger,name=None,update_interval=None): self.hass=hass; self.update_interval=update_interval; self.data=None
    def __class_getitem__(cls,item): return cls
    def async_update_listeners(self): pass
mod('homeassistant'); mod('homeassistant.config_entries',ConfigEntry=object)
mod('homeassistant.core',HomeAssistant=object,callback=lambda f:f)
class HomeAssistantError(Exception): pass
class ConfigEntryAuthFailed(Exception): pass
mod('homeassistant.exceptions',ConfigEntryAuthFailed=ConfigEntryAuthFailed,HomeAssistantError=HomeAssistantError)
import datetime as _dt
mod('homeassistant.util'); mod('homeassistant.util.dt',now=lambda: _dt.datetime.now().astimezone())
mod('homeassistant.helpers'); mod('homeassistant.helpers.event',async_track_time_interval=lambda *a,**k:(lambda:None))
mod('homeassistant.helpers.update_coordinator',DataUpdateCoordinator=DUC,UpdateFailed=Exception)
mod('homeassistant.helpers.aiohttp_client',async_get_clientsession=lambda *a:None)
pkg=types.ModuleType('pw'); pkg.__path__=[sys.argv[1]]; sys.modules['pw']=pkg
try:
    import aiohttp  # noqa
except ImportError:
    mod('aiohttp',ClientSession=object,ClientResponseError=Exception,ClientError=Exception,ClientTimeout=_Any)
const=importlib.import_module('pw.const'); coord=importlib.import_module('pw.coordinator')
PROFILE=importlib.import_module('pw.profile').ModelProfile.bundled('NA-VX9800')
class FakeClient:
    access_token=refresh_token=None; token_expires_at=None
    def __init__(self): self.epcs={}
    async def get_status(self,aid): return self.epcs
    async def get_status_force_fresh(self,aid,keys=None): return self.epcs
    async def is_appliance_alive(self,aid): return True
class Entry: data={}
c=coord.PanasonicWasherCoordinator(None,Entry(),FakeClient(),'x',profile=PROFILE)
async def _p(): return None
c._maybe_persist_tokens=_p
rows=[json.loads(l) for l in open(sys.argv[2])] if len(sys.argv)>2 and sys.argv[2]!='/dev/null' else []
restrict = len(sys.argv)>3 and sys.argv[3]=='restrict'
keys=('state','phase_raw','course_id','remaining_minutes','remaining_source_epc','door_open','abnormal','error_code','detergent_low','softener_low','child_lock','reservation','transition','operation_mode','firmware','detergent_mode','detergent_auto_amount','filter_alarm')
seen=collections.Counter(); settings=collections.Counter()
async def main():
    for r in rows:
        e={k:v for k,v in r.items() if (not restrict or k in const.EPC_GET_KEYS)}
        c.client.epcs=e
        d=await c._async_update_data()
        seen[tuple((k,d.get(k)) for k in keys if k not in ('remaining_minutes',))]+=1
        settings[json.dumps(d['course_settings'],ensure_ascii=False)]+=1
asyncio.run(main())
for t,n in seen.most_common(40): print(n, dict(t))
print('--- course_settings')
for t,n in settings.most_common(): print(n,t)
