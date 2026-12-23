"""Portable JSON wire format for the shared library; never executes cloud content."""
import hashlib
import json
import re

SCHEMA=1
MAX_BYTES=8*1024*1024
SUITE_KEYS=('id','name','cases')
CASE_KEYS=('id','title','module','priority','precondition','steps','expected','test_data','business_steps','plan','partial_reason','needs_reanalysis','user_edited')
FLOW_KEYS=('id','name','module','scope','steps','parameters','readonly','status','platforms','review','no_form_submit')

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def empty():return {'schema':SCHEMA,'presets':[],'quick_scripts':{},'suites':[]}

def validate(value):
    if not isinstance(value,dict) or value.get('schema')!=SCHEMA:raise ValueError('云端数据格式版本不兼容，请先更新工具')
    if set(value)-set(empty())-{"module_scripts"}:raise ValueError('云端数据包含非用例库字段')
    if len(json.dumps(value,ensure_ascii=False,allow_nan=False).encode())>MAX_BYTES:raise ValueError('用例库超过8MB限制')
    for key in ('presets','suites'):
        if not isinstance(value.get(key),list) or len(value[key])>2000:raise ValueError('用例库列表格式无效')
        ids=set()
        for item in value[key]:
            allowed=FLOW_KEYS if key=='presets' else SUITE_KEYS
            if not isinstance(item,dict) or set(item)-set(allowed):raise ValueError('云端条目包含未支持字段')
            ident=item.get('id','')
            if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',ident) or ident in ids:raise ValueError('云端条目编号重复或无效')
            ids.add(ident)
            if not isinstance(item.get('name'),str) or not item['name'].strip():raise ValueError('云端条目名称为空')
            if key=='suites':
                if not re.fullmatch(r'[a-f0-9]{32}',ident):raise ValueError('云端用例组编号无效')
                cases=item.get('cases')
                if not isinstance(cases,list) or not 1<=len(cases)<=10000:raise ValueError('云端用例组为空或过大')
                case_ids=set()
                for case in cases:
                    if not isinstance(case,dict) or set(case)-set(CASE_KEYS):raise ValueError('云端用例字段无效')
                    if not isinstance(case.get('id'),str) or case['id'] in case_ids:raise ValueError('用例编号重复或无效')
                    case_ids.add(case['id'])
                    if any(not isinstance(case.get(k,''),str) for k in ('title','module','steps','expected')):raise ValueError('云端用例文案格式无效')
                    plan=case.get('plan')
                    if plan is not None:
                        if not isinstance(plan,dict):raise ValueError('运行计划格式无效')
                        if set(plan)-{'requires','steps','execution_policy','start_state'}:raise ValueError('运行计划包含未支持字段')
                        for step in plan.get('requires',[])+plan.get('steps',[]):
                            if not isinstance(step,dict):raise ValueError('运行步骤格式无效')
                            if set(step)-{'action','by','value','text','seconds','api','enabled','count','times','click_mode','dx','dy','pick_end','messages','allow_maxlength_truncation'}:raise ValueError('运行步骤包含未支持字段')
                            if step.get('api') and (not isinstance(step['api'],dict) or set(step['api'])-{'method','path','codes','equals','timeout'}):raise ValueError('接口断言不能包含请求凭据或额外配置')
                            if step.get('action')=='input_secret' or step.get('action') in ('input','web_input') and (step.get('value') in ('account','password') or re.search(r'password|密码',step.get('value',''),re.I)):
                                raise ValueError('登录凭据必须使用input_local本机引用，不可发布明文输入')
            elif not isinstance(item.get('steps'),list) or not item['steps'] or any(not isinstance(s,str) for s in item['steps']):raise ValueError('测试脚本步骤无效')
            if key=='presets' and (not isinstance(item.get('parameters'),list) or not isinstance(item.get('platforms'),list) or not isinstance(item.get('module'),str)):raise ValueError('测试脚本参数、平台或分组格式无效')
    from devicecheck.cloud import module_scripts
    modules = value.get('module_scripts', [])
    if not isinstance(modules, list) or len(modules) > 2000:
        raise ValueError('标准脚本列表无效')
    identifiers = set()
    for record in modules:
        identifier = module_scripts.shared_document(record)['id']
        if identifier in identifiers:
            raise ValueError('标准脚本编号重复')
        identifiers.add(identifier)
    quick=value.get('quick_scripts')
    if not isinstance(quick,dict) or set(quick)-{'cleanRobotDraft','callTaskDraft'} or any(not isinstance(v,str) or len(v)>100000 for v in quick.values()):raise ValueError('快捷脚本格式无效')
    return value
