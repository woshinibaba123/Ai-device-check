"""Read-only visible video playback evidence; never exports media URLs."""
import math
JS="""(()=>({route:location.pathname+location.hash.split('?')[0],visibility:document.visibilityState,videos:[...document.querySelectorAll('video')].filter(e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&r.bottom>0&&r.top<innerHeight&&s.display!=='none'&&s.visibility!=='hidden'}).slice(0,4).map(e=>({paused:e.paused,ended:e.ended,current_time:e.currentTime,duration:Number.isFinite(e.duration)?e.duration:null,ready_state:e.readyState}))}))()"""
def clean(value):
    if not isinstance(value,dict) or value.get('visibility')!='visible':return None
    rows=[];videos=value.get('videos',[])
    if not isinstance(videos,list):return None
    for v in videos[:4]:
        if not isinstance(v,dict) or type(v.get('paused')) is not bool or type(v.get('ended')) is not bool:continue
        row={k:v[k] for k in ('paused','ended')}
        for key in ('current_time','duration'):
            n=v.get(key);row[key]=n if type(n) in (int,float) and math.isfinite(n) and 0<=n<=10**8 else None
        row['ready_state']=v.get('ready_state') if type(v.get('ready_state')) is int and 0<=v['ready_state']<=4 else None
        rows.append(row)
    route=value.get('route','')
    return {'route':route.split('?')[0][:200] if isinstance(route,str) else '', 'visibility':'visible','videos':rows}
