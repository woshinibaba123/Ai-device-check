"""Whitelist attachment observations; never persist file names, paths or content."""
import math,re

def clean(event):
    if not isinstance(event,dict):return None
    kind=event.get('kind');route=event.get('route','')
    if kind not in ('file_selection','media_snapshot','media_feedback') or not isinstance(route,str) or not route.split('?')[0].endswith('#/repairForm'):return None
    epoch=event.get('epoch_ms')
    if isinstance(epoch,bool) or not isinstance(epoch,(int,float)) or not math.isfinite(epoch) or epoch<0:return None
    row={'kind':kind,'route':'#/repairForm','epoch_ms':epoch}
    if kind=='media_feedback':
        from devicecheck.reports import diagnostic_privacy as privacy
        row['message']=privacy.clean(str(event.get('message',''))[:160])
    else:
        files=event.get('files')
        if not isinstance(files,list):return None
        row['files']=[]
        for f in files[:10]:
            if not isinstance(f,dict):continue
            mime=f.get('type','');size=f.get('size')
            x={'type':mime if isinstance(mime,str) and re.fullmatch(r'[a-zA-Z0-9.+-]+/[a-zA-Z0-9.+-]+',mime) else '',
               'size':size if isinstance(size,int) and not isinstance(size,bool) and 0<=size<=2**40 else None}
            limit=200*1024*1024 if x['type'].startswith('video/') else 30*1024*1024 if x['type'].startswith('image/') else None
            if limit is not None and x['size'] is not None:
                x.update(limit_bytes=limit,limit_relation='above' if x['size']>limit else 'at' if x['size']==limit else 'below')
            if kind=='media_snapshot':x['status']=f.get('status') if f.get('status') in ('uploading','failed','done','other') else 'other'
            row['files'].append(x)
    return row

def missing_size_rejections(events):
    """A server failure for an accepted under-limit file is never a size rejection."""
    missing=[]
    for category,limit in [('image',30*1024*1024),('video',200*1024*1024)]:
        proven=False
        for index,event in enumerate(events):
            if event.get('kind')!='file_selection':continue
            candidates=[f for f in event.get('files',[]) if f.get('type','').startswith(category+'/') and isinstance(f.get('size'),int) and f['size']>limit]
            for f in candidates:
                later=[e for e in events[index+1:] if isinstance(e.get('epoch_ms'),(int,float)) and 0<=e['epoch_ms']-event['epoch_ms']<=10000]
                feedback=any(e.get('kind')=='media_feedback' and re.search(r'超过|超出|大小|oversize|exceed',e.get('message',''),re.I) and str(limit//1024//1024) in e.get('message','') for e in later)
                accepted=any(e.get('kind')=='media_snapshot' and any(x.get('size')==f['size'] and x.get('type')==f['type'] for x in e.get('files',[])) for e in later)
                if feedback and not accepted:proven=True
        if not proven:missing.append(category)
    return missing
