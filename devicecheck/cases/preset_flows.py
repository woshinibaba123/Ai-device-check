"""Versioned, reviewable App/H5 flow recipes, separate from confirmed scripts."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]

def native_catalog(root=None):
    flows=[]
    for path in sorted((Path(root or ROOT)/'presets').glob('*.json')):
        document=json.loads(path.read_text())
        for flow in document['flows']:
            if not flow.get('id') or not flow.get('steps'):raise ValueError('预设流程格式无效')
            flows.append(dict(flow,module=document['module']))
    return flows


def catalog(root=None):
    from devicecheck.cloud import cloud_library
    from devicecheck.runtime import host_runtime
    root=Path(root or host_runtime.root())
    base={f['id']:f for f in native_catalog(root)}
    state=cloud_library.state(root)
    for ident in set(state.get('managed_presets',[]))-set(state.get('remote_presets',[]))-set(state.get('kept_presets',[])):base.pop(ident,None)
    cache=cloud_library.read(cloud_library.folder(root)/'presets.json',[]) if state.get('version') else []
    for flow in cache:
        native=base.get(flow['id']);baseline=state.get('base_presets',{}).get(flow['id'])
        if native and baseline and cloud_library.wire.digest(native)!=baseline:continue
        cfg=cloud_library.config(root)
        for param in flow.get('parameters',[]):
            if param.get('default')==cloud_library.PARAM:param['default']=cfg.get('target_store','')
            if param.get('default')==cloud_library.ROBOT_PARAM:param['default']=cfg.get('target_robot','')
        for marker,key,label in ((cloud_library.PARAM,'target_store','本机目标门店'),(cloud_library.ROBOT_PARAM,'target_robot','本机设备标识')):
            if marker in json.dumps(flow.get('steps',[]),ensure_ascii=False):
                param=next((p for p in flow.get('parameters',[]) if p.get('key')==key),None)
                if param is None:
                    param={'key':key,'label':label};flow.setdefault('parameters',[]).append(param)
                param['default']=cfg.get(key,'')
        # Cloud transport omits local source paths. Only restore evidence
        # for an unchanged recipe, never attribute changed steps to old code.
        if native and native.get('sources') and not flow.get('sources') and flow.get('steps')==native.get('steps'):
            flow['sources']=native['sources']
        elif not flow.get('sources'):
            flow['sources']=[f"cloud-library/presets.json@{state['version']}#{flow['id']}"]
        base[flow['id']]=flow
    return list(base.values())
