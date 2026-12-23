"""Read only the current account's local home-store filter and restoration proof."""
import hashlib,json,re,time
from pathlib import Path
from xml.etree import ElementTree as ET
from devicecheck.devices.android_visual import AndroidVisual

JOURNAL=Path(__file__).resolve().parents[2]/'output/full-device-suite/entry-03/store-config-observations.json'
PREFIX='VGhpcyBpcyB0aGUgcHJlZml4IGZvciBhIGxpc3Qu!'

def parse(xml):
    try:
        nodes={n.get('name',''):n for n in ET.fromstring(xml)}
        user=json.loads(nodes['flutter.user_info'].text or '{}');uid=str(user['userId'])
        if not re.fullmatch(r'\d+',uid):return None
        key='flutter.store_Id_list:'+uid;node=nodes.get(key)
        if node is None:ids=[]
        elif node.tag=='set':ids=[n.text or '' for n in node]
        else:
            raw=node.text or ''
            if not raw.startswith(PREFIX):return None
            ids=json.loads(raw[len(PREFIX):])
        if not isinstance(ids,list) or not all(isinstance(s,str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}',s) for s in ids):return None
        return {'scope_key_hash':hashlib.sha256(key.encode()).hexdigest(),'selected_ids':ids,'configured':node is not None,
                'store_context':{k:(nodes['flutter.'+k].text or '') if 'flutter.'+k in nodes else '' for k in ('deploymentStoreId','deploymentStoreName')}}
    except (ET.ParseError,KeyError,ValueError,TypeError):return None

def observe(explorer,baseline,path=None):
    state=parse(AndroidVisual(explorer).run(['shell','run-as',explorer.app_package,'cat','shared_prefs/FlutterSharedPreferences.xml']))
    if not isinstance(baseline,dict) or state is None:return None
    result={'current':state,'original_ids':baseline.get('selected_ids'),
            'scope_matches':state['scope_key_hash']==baseline.get('scope_key_hash')}
    if not result['scope_matches']:return result
    path=Path(path or JOURNAL);events=json.loads(path.read_text()) if path.exists() else []
    epoch=baseline.get('epoch');events=[e for e in events if e.get('baseline_epoch')==epoch]
    if not events or events[-1].get('state')!=state:
        events.append({'baseline_epoch':epoch,'epoch':time.time(),'state':state})
        path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix('.tmp');temp.write_text(json.dumps(events,ensure_ascii=False,indent=2));temp.replace(path)
    original=set(baseline.get('selected_ids',[]))
    result['changed_once']=any(set(e['state']['selected_ids'])!=original for e in events)
    result['store_context_unchanged']=state['store_context']==baseline.get('store_context',state['store_context'])
    result['restored']=result['changed_once'] and set(state['selected_ids'])==original and result['store_context_unchanged']
    return result
