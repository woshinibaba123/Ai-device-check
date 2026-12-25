"""Execute planned case steps and record execution and verification separately."""
import json
from collections import deque
from contextlib import ExitStack
import re
from devicecheck.cases.login_setup import LOGIN_MODES, EMPTY_ACCOUNT, prepare_plan
import time
from devicecheck.automation import automation
from devicecheck.auth import login_flow
from devicecheck.runtime import runtime_metrics
from devicecheck.automation import popup_handler
from devicecheck.webview import http_probe
from devicecheck.cases import flow_planner
from devicecheck.webview import hybrid_webview
from devicecheck.stores import location_probe
from devicecheck.cases import case_outcomes
from devicecheck.cases import excel_execution_policy as excel_policy
from devicecheck.cases import parsed_cases
from devicecheck.automation import save_outcomes
from devicecheck.stores import address_case_execution
from devicecheck.cases import data_variables
from devicecheck.stores import address_selectors

ALIASES={
    '首页':['Home','首页'],'门店':['Store','门店'],'消息':['Message','消息'],'我的':['Mine','我的'],
    '学习中心':['Learning Center','学习中心'],'解决方案':['Solutions','Solution','解决方案'],
    '课程中心':['Course Center','课程中心'],'附近门店':['Nearby Stores','附近门店'],
    '我的收藏':['My Favorites','我的收藏'],'我的学习':['My Learning','我的学习'],
    '关于':['About','关于'],'更多':['More','更多'],'隐私政策':['Privacy Policy','隐私政策'],
    '通用设置':['General Settings','通用设置'],'语言':['Language','语言'],
    '设备管理':['设备管理','設備管理','Device Management'],
    '审核店员登录':['审核店员登录','審核店員登入','審核店員登錄','Require approval for staff login'],
}
ALLOWED={'scroll','tap','input','clear','input_local','input_secret','save','dispatch','assert','assert_absent','assert_enabled','assert_count','assert_selected','assert_route','assert_input','assert_location_prompt','back','wait','screenshot','workflow_case','record'} | hybrid_webview.WEB_ACTIONS
ALLOWED.add('storefront_media')
REGISTRATION_ACTIONS={'input_robot_test_number','wait_robot_number','assert_registration_info',
                      'check_staff_agreement','assert_staff_nickname_required','assert_staff_machine_info','advance_registration_machine'}
ALLOWED.update(REGISTRATION_ACTIONS)

def compile_linear(steps_text,expected_text):
    """Strict small grammar for human-written click/back/check use cases."""
    split=lambda text:[s.strip().rstrip('。；;') for s in re.split(r'【\d+】|\n',text) if s.strip()]
    actions=split(steps_text);expectations=split(expected_text)
    if len(actions)!=len(expectations):return None
    steps=[]
    for action,expected in zip(actions,expectations):
        if action in ('返回','点击返回','点击返回按钮','点击左上角返回按钮'):
            steps.append({'action':'back'})
        else:
            click=re.fullmatch(r'点击[“"【\[](.+?)[”"】\]](?:按钮|入口|tab页)?',action)
            simple=re.fullmatch(r'点击(首页|门店|消息|我的)(?:入口|按钮|tab页)?',action)
            if click or simple:steps.append({'action':'tap','value':(click or simple)[1]})
            elif not re.fullmatch(r'查看(?:当前)?(?:页面|首页|搜索框(?:内文案)?)',action):return None
        visible=re.fullmatch(r'(?:页面|搜索框内)?(?:默认)?(?:显示|展示|存在)(?:文案)?[“"](.+?)[”"]',expected)
        absent=re.fullmatch(r'(?:页面)?(?:不显示|不存在)[“"](.+?)[”"]',expected)
        tab=re.fullmatch(r'(?:进入|跳转到|回到)(首页|门店|消息|我的)(?:页面|页)?',expected)
        if visible:steps.append({'action':'assert','value':visible[1]})
        elif absent:steps.append({'action':'assert_absent','value':absent[1]})
        elif tab:steps.append({'action':'assert_selected','value':tab[1]})
        else:return None
    return {'steps':steps} if steps else None

def validate_plan(plan, require_assertion=True, *, template=False):
    if not isinstance(plan,dict):raise ValueError('执行计划必须为 JSON 对象')
    start_state=plan.get('start_state','home')
    observing=plan.get('execution_policy')==excel_policy.POLICY
    if start_state not in ('home','login_config','login'):raise ValueError('未知用例起点')
    steps=plan.get('steps',[]);requires=plan.get('requires',[])
    if not isinstance(steps,list) or not 1<=len(steps)<=80 or not isinstance(requires,list) or len(requires)>20:raise ValueError('需有 1～80 个步骤，最多 20 个前置断言')
    if any(isinstance(s,dict) and s.get('action') in ('record','web_observe') for s in steps) and not observing:raise ValueError('观察记录步骤仅允许Excel观察模式')
    storefront_store_selected=False
    for index,step in enumerate(requires+steps):
        if isinstance(step,dict) and step.get('action') in ('assert_enabled','assert_location_prompt') and type(step.get('enabled')) is not bool:raise ValueError('enabled断言需要布尔值')
        if isinstance(step,dict) and step.get('action')=='assert_count' and (type(step.get('count')) is not int or not 0<=step['count']<=1000):raise ValueError('count断言需要0～1000整数')
        if not isinstance(step,dict) or step.get('action') not in ALLOWED:raise ValueError('未知用例操作')
        if step['action']=='web_select_storefront_store':
            if start_state!='home' or storefront_store_selected or not isinstance(step.get('text',''),str):
                raise ValueError('门头照测试仅支持选择一次候选门店')
            storefront_store_selected=True
        if step.get('text')=='${storefront_store}' and (not storefront_store_selected or step['action']!='web_input'):
            raise ValueError('须先随机选择门店，再搜索所选门店')
        if isinstance(step.get('value'),str) and '${storefront_store_id}' in step['value']:
            if not storefront_store_selected or step.get('by')!='xpath' or step['action'] not in ('web_assert','web_tap'):
                raise ValueError('须先随机选择门店，再通过 XPath 核对所选门店')
        if step['action']=='assert_staff_nickname_required':
            previous=steps[index-len(requires)-1] if index>len(requires) else {}
            if (previous.get('action'),previous.get('by'),previous.get('value'))!=('tap','id','staff-login-next'):
                raise ValueError('昵称提示断言必须紧跟店员登录下一步')
        if step['action'] in REGISTRATION_ACTIONS:
            if start_state!='login' or step.get('by','id')!='id':
                raise ValueError('注册机编操作仅支持登录起点和原生 ID')
            if (step['action'] in ('input_robot_test_number','wait_robot_number')
                    and step.get('value') not in ('register-robot-number','staff-login-robot-number')):
                raise ValueError('注册机编操作必须绑定机器人生产编号输入框')
            seconds=step.get('seconds',60 if step['action']=='wait_robot_number' else 15)
            if type(seconds) not in (float,int) or not 1<=seconds<=90:
                raise ValueError('注册等待时间须为 1～90 秒')
        if step['action']=='storefront_media' and (start_state!='home' or step.get('value') not in ('album','camera')):
            raise ValueError('门头照媒体步骤仅支持 album 或 camera')
        if step['action'] in ('tap','input','clear','input_local','input_secret','save','dispatch','assert','assert_absent','assert_enabled','assert_count','assert_selected','assert_route','assert_input','web_tap','web_assert','web_input','web_assert_input','web_save','workflow_case','record','web_observe','web_drag','web_address_confirm'):
            if not isinstance(step.get('value'),str) or not 0<len(step['value'])<=512:raise ValueError('操作需指定 value')
        if step['action'] in ('input','assert_input','web_input','web_assert_input') and (not isinstance(step.get('text'),str) or len(step['text'])>1024):raise ValueError('输入内容无效')
        if step['action'] in ('input_local','input_secret'):
            if start_state=='home':raise ValueError('凭据输入仅限明确的登录测试起点')
            if not isinstance(step.get('text'),str) or not 1<=len(step['text'])<=1024:raise ValueError('登录测试输入无效')
            if step['action']=='input_local' and step['text'] not in ('account','password'):raise ValueError('本机登录数据仅支持 account/password')
        if step['action']=='web_assert' and 'text' in step and (not isinstance(step['text'],str) or not 0<len(step['text'])<=1024):raise ValueError('H5 预期文字无效')
        if step['action']=='workflow_case' and step.get('value') not in ('configure','login','language_page','language_switch','language_all','language_all_full','language_all_restore','language_all_full_restore','language_persistence','language_persistence_zh','language_restore_logout','logout','logout_relogin'):raise ValueError('未知专用回归阶段')
        if step.get('action') in ('input','assert_input','web_input','web_assert_input') and re.search(r'\$\{(?:test_account|test_password|account|password)\}',step.get('text','')):raise ValueError('登录凭据占位符不能作为实际输入，请使用专用登录流程')
        if not template and step.get('action') in ('input','assert_input','web_input','web_assert_input') and step.get('text')!='${storefront_store}' and re.search(r'\$\{[^}]+\}',step.get('text','')):raise ValueError('测试数据占位符尚未绑定，不能把变量名称直接填入表单')
        if step['action']=='scroll' and (type(step.get('times',1)) is not int or not 1<=step.get('times',1)<=5):raise ValueError('scroll times must be 1..5')
        if step['action']=='wait' and not 0<=float(step.get('seconds',1))<=10:raise ValueError('单次等待不能超过 10 秒')
        allowed_by=('text','css','xpath') if step['action'] in hybrid_webview.WEB_ACTIONS else ('label','id','xpath','field','target')
        default_by='text' if step['action'] in hybrid_webview.WEB_ACTIONS else 'label'
        if step.get('by')=='target' and step['action'] not in ('tap','input','assert','assert_selected','assert_input','clear','input_local','input_secret'):raise ValueError('逻辑目标当前仅支持原生点击、输入和正向断言')
        if step.get('by')=='field' and (start_state=='home' or step.get('value') not in ('search','account','password') or step['action'] not in ('input','clear','input_local','input_secret','assert_input')):raise ValueError('运行时输入框角色仅限登录测试的search/account/password')
        if step.get('by',default_by) not in allowed_by:raise ValueError('控件定位方式不受支持')
        if step['action']=='web_address_confirm':
            if step.get('distance_choice','confirm') not in ('confirm','cancel'):raise ValueError('远距离弹窗动作必须是确认或取消')
            if 'required' in step and type(step['required']) is not bool:raise ValueError('弹窗是否必现须为布尔值')
            messages=step.get('messages')
            if not isinstance(messages,list) or not 1<=len(messages)<=4 or any(not isinstance(m,str) or not 1<=len(m)<=2000 for m in messages):raise ValueError('地址确认步骤需绑定预期弹窗文案')
        if step['action']=='web_drag':
            if 'pick_end' in step and type(step['pick_end']) is not bool:raise ValueError('地图落点点击选项需为布尔值')
            dx,dy=step.get('dx',0),step.get('dy',0)
            if any(type(v) not in (int,float) or not __import__('math').isfinite(v) or abs(v)>.4 for v in (dx,dy)) or (dx==0 and dy==0):raise ValueError('地图拖动偏移无效')
        if step['action']=='web_save' and step.get('click_mode','webdriver') not in ('webdriver','dom_checked'):raise ValueError('未知 H5 保存点击方式')
        if step['action'] in ('save','web_save','dispatch'):
            api=step.get('api',{})
            if not isinstance(api,dict) or api.get('method') not in ('POST','PUT','PATCH') or not re.fullmatch(r'/[\w/.-]+',api.get('path','')):raise ValueError('保存步骤必须绑定具体写接口及 method')
            if step['action']=='dispatch' and (api['method']!='POST' or api['path']!='/api/merchant/mobile/miniprogram/v2/call/task'):raise ValueError('呼叫下发仅允许源码确认的 POST 呼叫任务接口')
            if step['action']!='dispatch' and re.search(r'/auth/|/oauth/|password|account|/call/|/task|/delete|/remove|/logout',api['path'],re.I):raise ValueError('凭据变更、删除及机器人任务接口需要专用流程')
            if not isinstance(api.get('codes',[610000,0]),list) or not api.get('codes',[610000,0]) or any(type(code) is not int for code in api.get('codes',[610000,0])):raise ValueError('接口成功码必须为非空整数数组')
            if not isinstance(api.get('equals',{}),dict):raise ValueError('返回值断言 equals 必须为对象')
            http_probe.safe_fields(list(api.get('equals',{})))
            if not 1<=float(api.get('timeout',20))<=60:raise ValueError('保存接口等待时间需为 1～60 秒')
    if any(s['action'] not in ('assert','assert_absent','assert_enabled','assert_count','assert_selected','assert_route','assert_input','web_assert','web_assert_input') for s in requires):raise ValueError('前置检查只能使用断言')
    if require_assertion and not any(s['action'] in ('assert','assert_absent','assert_enabled','assert_count','assert_selected','assert_route','assert_input','assert_location_prompt','wait_robot_number','assert_registration_info','assert_staff_machine_info','advance_registration_machine','save','dispatch','web_assert','web_assert_input','web_save','workflow_case') or observing and s['action'] in ('record','web_observe') for s in steps):raise ValueError('缺少预期结果断言，不能判定 pass')
    policy=plan.get('execution_policy')
    if policy is not None and policy!=excel_policy.POLICY:raise ValueError('未知Excel执行规则')
    return {'requires':requires,'steps':steps,**({'execution_policy':policy} if policy else {}),**({'start_state':start_state} if start_state!='home' else {})}

def login_store_name(data):
    match=re.search(r'登录门店[ \t]*[：:=＝][ \t]*([^\r\n；;，。]+)',data)
    return match[1].strip() if match else ''


def compile_case(case,override=None,index=None):
    if not case['mobile']:return None,case['scope_reason']
    if not case['steps'].strip() or not case['expected'].strip():return None,'缺少操作步骤或预期结果'
    if override is None and case.get('address_ids_unbound'):return None,case['ai_pending']
    raw=override if override is not None else case.get('plan_text','')
    if raw or case.get('ai_pending'):
        try:
            template=json.loads(raw) if isinstance(raw,str) and raw else raw
            has_variables=any(data_variables.references(template))
            resolved=data_variables.resolve(template,case.get('test_data',''))
            plan=(validate_plan(resolved,
                                require_assertion=not bool(case.get('ai_incomplete'))) if raw else None)
            if address_selectors.uses_ids(plan):
                plan=address_selectors.map_plan(plan,address_selectors.for_workflow)
            replacement=address_case_execution.execution_plan(case,plan) if override is None and not has_variables else None
            if replacement:
                plan=validate_plan(replacement)
            elif plan is None:
                return None,case['ai_pending']
            elif override is None and not has_variables:
                plan=excel_policy.repair_saved_search(plan,case['steps'])
            plan=address_case_execution.scope_plan(plan)
            if case.get('sheet')=='已解析用例':
                plan=address_case_execution.bind_test_store(plan,case.get('test_data',''))
            plan=excel_policy.bind_distance_confirmation(plan,case['steps'],case['expected'],case.get('title',''))
            return prepare_plan(plan,case),''
        except data_variables.DataError as error:return None,'测试数据错误：'+str(error)
        except (ValueError,TypeError,KeyError) as error:return None,'执行计划无效：'+str(error)
    # Bind generated local plans after parsing the business text, never before.
    def local_plan(candidate):
        try:return validate_plan(data_variables.resolve(candidate,case.get('test_data',''))),''
        except data_variables.DataError as error:return None,'测试数据错误：'+str(error)
        except ValueError as error:return None,'表单流程需专用适配：'+str(error)
    form=flow_planner.compile_form(case,index)
    if form:return local_plan(form)
    pre=case.get('precondition','').strip()
    clean=lambda text:re.sub(r'【\d+】','',text).strip().rstrip('。')
    text=clean(case['steps']);expected=clean(case['expected'])
    contexts={
        '已进入解决方案页面':['学习中心','解决方案'],
        '已进入课程中心页面':['学习中心','课程中心'],
        '已在学习中心页':['学习中心'],
        '已在我的学习页面':['学习中心','我的'],
    }
    if pre in contexts:
        navigation=[{'action':'tap','value':label} for label in contexts[pre]]
        if text in ('在解决方案页点击左上角返回','在课程中心页点击左上角返回') and expected=='回到首页':
            return validate_plan({'steps':navigation+[{'action':'back'},{'action':'assert_selected','value':'首页'}]}),''
        placeholder=re.fullmatch(r'搜索框内默认显示文案["“](.+?)["”]',expected)
        if text=='查看搜索框内文案' and placeholder:
            return local_plan({'steps':navigation+[{'action':'assert','value':placeholder[1]}]})
        if text in ('点击"我的"','点击“我的”') and expected=='进入我的学习页面，包括我的收藏/我的学习':
            return validate_plan({'steps':navigation+[{'action':'tap','value':'我的'},{'action':'assert','value':'我的收藏'},{'action':'assert','value':'我的学习'}]}),''
    if pre=='账号有学习中心权限' and text=='在首页点击学习中心入口\n解决方案、课程中心、我的tab页相互切换' and expected=='默认进入"解决方案"tab页\n进入对应页面，且无异常':
        return validate_plan({'requires':[{'action':'assert','value':'学习中心'}],'steps':[{'action':'tap','value':'学习中心'},{'action':'assert_selected','value':'解决方案'},{'action':'tap','value':'课程中心'},{'action':'assert_selected','value':'课程中心'},{'action':'tap','value':'我的'},{'action':'assert','value':'我的收藏'},{'action':'assert','value':'我的学习'}]}),''
    # Only compile complete, unambiguous tab-switch cases automatically.
    # Longer business descriptions need explicit steps/assertions, not guessed clicks.
    if pre and not re.fullmatch(r'(?:某账号|账号|用户)?已登录[，,。\s]*|在首页|已在首页|已登录，在首页',pre):return None,'前置条件需转换为可验证的 requires 断言或准备测试数据'
    linear=compile_linear(case['steps'],case['expected'])
    if linear:return local_plan(linear)
    text=re.sub(r'【\d+】','',case['steps']).strip().rstrip('。')
    match=re.fullmatch(r'(?:在首页)?点击[“"【]?(首页|门店|消息|我的)[”"】]?(?:tab(?:键|页)?|Tab|入口|按钮)?(?:[，,]?进入(?:对应)?页面)?',text)
    if match:
        tab=match[1]
        if re.fullmatch(r'(?:【\d+】)?(?:进入|跳转(?:到)?)(?:对应|'+re.escape(tab)+r')(?:页面|页)[，,。\s]*(?:且无异常)?',case['expected'].strip()):
            return validate_plan({'steps':[{'action':'tap','value':tab},{'action':'assert_selected','value':tab}]}),''
    return None,'自然语言业务步骤尚未完整转换；请补充“自动化步骤”JSON（含断言），不会仅凭点击判 pass'

def selected_cases(book,options):
    sheet=options.get('sheet','');priority=options.get('priority','')
    ids=options.get('case_ids')
    if ids is not None:
        if not isinstance(ids,list) or not ids or len(ids)>10000 or any(not isinstance(i,str) for i in ids):raise ValueError('定向重测 case_ids 必须是非空用例编号数组')
        if set(ids)-{c['id'] for c in book['cases']}:raise ValueError('定向重测包含不存在的用例编号')
    return [c for c in book['cases'] if c['mobile'] and (not sheet or c['sheet']==sheet) and (not priority or c['priority']==priority) and (ids is None or c['id'] in ids)]

def preview(book,options,index=None,*,device_selectors=True):
    overrides=options.get('plans',{})
    if not isinstance(overrides,dict):raise ValueError('执行计划映射必须为 JSON 对象')
    if set(overrides)-{c['id'] for c in book['cases']}:raise ValueError('执行计划含有不存在的用例 ID，请按工作表名:原行号填写')
    cases=selected_cases(book,options);rows=[]
    for case in cases:
        plan,reason=compile_case(case,overrides.get(case['id']),index)
        if plan and case['id'] not in overrides and case['title']=='验证店员账户管理审核开关旁增加文字说明“审核店员登录”':
            selector='//*[@data-testid="store-audit-switch-area"][.//*[@data-testid="store-audit-switch"]]'
            steps=[{**step,'value':f'({selector})[1]'} if
                   step['action']=='web_assert' and step.get('value')==selector
                   else step for step in plan['steps']]
            plan={**plan,'steps':steps}
        partial_reason=case.get('ai_incomplete','')
        legacy_audit_assert={'action':'web_assert','by':'css','value':hybrid_webview.STORE_AUDIT_ENTRY}
        if (plan and case['id'] not in overrides and case['title']=='验证店员账号管理详情页的开关隐藏'
                and plan['steps'][-1]==legacy_audit_assert):
            plan=validate_plan({**plan,'steps':plan['steps'][:-1]+[
                {**legacy_audit_assert,'action':'web_tap'},
                {'action':'assert','value':'设备管理'},
                {'action':'assert_absent','value':'审核店员登录'},
            ]})
            partial_reason=''
        address_scenario=bool(overrides.get(case['id']) is None and plan and
                              address_case_execution.execution_plan(case,plan))
        if address_scenario:
            partial_reason=''
        elif partial_reason and plan and any(s['action']=='web_address_confirm' and s.get('required') for s in plan['steps']):
            partial_reason='已绑定远距离弹窗确认；仍需核验实际距离、保存接口和保存后的地址'
        raw=overrides.get(case['id'],case.get('plan_text'))
        raw=json.loads(raw) if plan and isinstance(raw,str) and raw else raw
        address_ids=bool(plan and isinstance(raw,dict) and address_selectors.uses_ids(raw))
        if address_ids and device_selectors:
            plan=address_selectors.map_plan(plan,address_selectors.for_device)
        rows.append({**{k:case[k] for k in ('id','sheet','row','title','group','priority','precondition','steps','expected')},'module':case.get('module') or parsed_cases.DEFAULT_MODULE,'ready':bool(plan),'reason':reason,'plan':plan,'partial_reason':partial_reason,'address_scenario':address_scenario,'test_data':case.get('test_data','')})
        if address_ids:rows[-1]['address_ids']=True
        if (partial_reason and plan and case['id'] not in overrides
                and plan.get('execution_policy')!=excel_policy.POLICY
                and re.search('上下位置|相对顺序|纵向排序',partial_reason)):
            order=()
            if case['title'].startswith('验证我的设置项顺序（部署设置-部署运营-门店信息管理-店长账号管理-店员账号管理-通用设置-联系客服-关于）'):
                order=('mine-deployment-settings','mine-deployment-operations','store-address-manage',
                       'mine-admin-account-manage','mine-staff-account-manage','mine-general-settings',
                       'mine-contact-customer','mine-about')
            elif case['title']=='验证退出登录移至账号管理页面且注销账号在修改密码下面':
                order=('account-change-password','account-delete')
            ids=[s.get('value') for s in plan['steps'] if s['action']=='assert' and s.get('by')=='id']
            if order and tuple(ids[-len(order):])==order and plan['steps'][-1].get('value')==order[-1] and (
                    len(order)>2 or 'account-logout' in ids and any(s.get('value')=='settings-account-management' for s in plan['steps'])):
                rows[-1].update(vertical_order=order,partial_reason='')
    return {'selected':len(rows),'ready':sum(r['ready'] for r in rows),'pending':sum(not r['ready'] for r in rows),'cases':rows,'excluded':[{'id':c['id'],'title':c['title'],'reason':c['scope_reason']} for c in book['cases'] if not c['mobile']]}

H5_FORM_STEPS={'web_input','web_assert_input','web_assert','web_observe'}
H5_READ_ONLY_STEPS=H5_FORM_STEPS-{'web_input'}

ISOLATED_LOGIN_REQUIRED='此用例需要 Android 源码测试副本。请勾选「重新编译并安装」后单独重跑。'


def requires_isolated_login(case):
    plan=case.get('plan')
    return bool(plan and plan.get('start_state','home')!='home')


def assign_module_accounts(cases,module_accounts):
    """把模块→账号映射落到用例上；同一账号的用例连续执行，默认账号最先。"""
    if not isinstance(module_accounts,dict):return
    for case in cases:
        account=module_accounts.get(case.get('module') or parsed_cases.DEFAULT_MODULE,'')
        if isinstance(account,str) and account:case['login_account']=account


def groupable_h5_step(step, address_scenario):
    if step['action'] in H5_FORM_STEPS:
        return True
    # Selecting a search suggestion only updates the map picker. Confirming the
    # address, opening the picker and saving still cross a native-check boundary.
    return (bool(address_scenario) and step['action']=='web_tap' and step.get('by')=='xpath'
            and step.get('value','').lstrip('(').startswith(
                '//*[contains(concat(" ",normalize-space(@class)," ")," lp-results ")]//li//button'))



class CaseBlocked(RuntimeError):pass

class RegistrationRejected(CaseBlocked):pass


def verify_vertical_order(nodes, identifiers):
    positions=[]
    for identifier in identifiers:
        matches=[n for n in nodes if n['id']==identifier]
        if len(matches)!=1:
            raise CaseBlocked('无法在同一页面唯一定位排序控件：'+identifier)
        bounds=re.fullmatch(r'\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]',matches[0]['bounds'])
        if not bounds or int(bounds[4])<=int(bounds[2]):
            raise CaseBlocked('缺少有效控件位置：'+identifier)
        positions.append((int(bounds[2])+int(bounds[4]))/2)
    for a,b,y1,y2 in zip(identifiers,identifiers[1:],positions,positions[1:]):
        if y1>=y2:
            raise AssertionError(f'控件顺序不符：{a} 应位于 {b} 上方')
    return positions


class CaseEntryMissing(CaseBlocked):pass


def shared_entry(plan_steps):
    entries={'home-advertising','home-task-record','home-cost-statistics','mine-deployment-settings'}
    for index,step in enumerate(plan_steps):
        if step.get('by')=='id' and step.get('value') in entries and step['action'] in ('tap','assert'):
            prefix=plan_steps[:index]
            if all(item['action'] in ('tap','assert') and replayable_entry_step(item) for item in prefix):
                return step['value'],json.dumps(prefix,sort_keys=True)
    return None


def replayable_entry_step(step):
    """Keep account fallback before any action that can change business data."""
    action,value=step['action'],step.get('value','')
    if action.startswith('assert') or action in H5_READ_ONLY_STEPS|{'wait','screenshot','record'}:
        return True
    if action=='tap':
        return value in {
            '首页','门店','消息','我的','门店管理','门店信息管理','门店地址管理',
            'home-tab','store-tab','message-tab','mine-tab','store-address-manage',
        }
    if action=='web_input':
        return value in (excel_policy.SEARCH_FIELD,address_selectors.CSS[excel_policy.SEARCH_FIELD])
    if action=='web_tap':
        return (value in {'门店地址管理','修改地址','修改历史','修改门头照','上传门头照',
                          '.store-address-edit__address-choice'}
                or 'store-address-page__card' in value
                or 'store-address-change-storefront-photo' in value
                or 'store-address-edit-button' in value
                or 'store-address-history-button' in value)
    return False


class CaseEnvironmentBlocked(CaseBlocked):pass

class CaseStartPageEmpty(CaseEnvironmentBlocked):pass

class CasePermissionEvidenceUnavailable(CaseEnvironmentBlocked):pass

class CaseStoreUnavailable(CaseBlocked):pass

def wait_robot_number(source,seconds,stopped,sleep,expected=None,field='register-robot-number'):
    deadline=time.monotonic()+seconds
    while not stopped() and time.monotonic()<deadline:
        nodes=automation.parse_ui(source())
        matches=[n for n in nodes if n['id']==field and n['editable'] and not n['secure']]
        if len(matches)==1:
            node=matches[0]
            number=(node['value'] or node['label']).strip()
            if number!=node['hint'] and re.fullmatch(r'(?=.*[0-9])[A-Za-z0-9][A-Za-z0-9_-]{3,63}',number):
                if expected and number!=expected:
                    raise AssertionError('输入框机编与本用例配置的机编不一致')
                return
        sleep(.4)
    if stopped():raise CaseBlocked('用户停止')
    raise CaseBlocked('未检测到机编回填，尚未点击下一步')


def assert_registration_info(explorer,seconds,stopped,sleep,progress=None):
    deadline=time.monotonic()+seconds
    with hybrid_webview.WebView(explorer,discovery_wait=seconds) as web:
        while not stopped() and time.monotonic()<deadline:
            state=web.js("""const root=location.hash.split('?')[0]==='#/register/info' &&
  document.querySelector('.register-info');
if(!root)return '';
if(!arguments[0])return 'ready';
if(root.querySelector('.af-blocked'))return 'blocked';
return root.querySelector('.machine-step')?.textContent.trim()===arguments[0]?'ready':'';""",
                         [progress],read_only=True)
            if state=='ready':
                return
            if state=='blocked':
                raise CaseBlocked('已进入注册信息页，但机编未通过注册资格检查，无法核对步骤进度')
            sleep(.4)
    if stopped():raise CaseBlocked('用户停止')
    raise AssertionError('注册机器人信息页未显示预期进度 '+progress if progress else '未进入注册机器人信息页')

def advance_registration_machine(explorer,seconds,stopped,sleep):
    deadline=time.monotonic()+seconds
    confirmed=False
    feedback=''
    with hybrid_webview.WebView(explorer,discovery_wait=seconds) as web:
        while not stopped() and time.monotonic()<deadline:
            state=web.js(r"""const path=location.hash.split('?')[0];
if(path==='#/register/account' && document.querySelector('[data-testid="report-register-account-form-account"]'))return 'account';
const root=path==='#/register/info' && document.querySelector('.register-info');
if(!root)return '';
if(root.querySelector('.af-blocked'))return 'blocked';
if(root.querySelector('.af-location-screen'))return 'location';
if(root.querySelector('.location-permission-dialog'))return 'location_permission';
if(arguments[0]){
  const alert=[...document.querySelectorAll('.van-toast__text,.af-error[role="alert"]')]
    .find(e=>e.getClientRects().length && e.textContent.trim());
  if(alert)return 'feedback:'+alert.textContent.trim().slice(0,160);
}
const button=root.querySelector('[data-testid="pages-activation-components-machine-info-confirm"]');
return button && !button.disabled ? 'machine' : '';""",[confirmed],read_only=True)
            if state in ('account','location','location_permission'):
                return state
            if state=='blocked':
                raise RegistrationRejected('已进入注册信息页，当前机编未通过 App 的注册资格检查')
            if isinstance(state,str) and state.startswith('feedback:'):
                feedback=automation.redact(state.split(':',1)[1],explorer.secrets)
                if feedback:
                    raise RegistrationRejected('注册未完成，App 提示：'+feedback)
            if state=='machine' and not confirmed:
                web.perform({'action':'web_tap','by':'css',
                             'value':'.register-info [data-testid="pages-activation-components-machine-info-confirm"]'})
                confirmed=True
            sleep(.4)
    if stopped():raise CaseBlocked('用户停止')
    if confirmed:
        raise CaseBlocked('已确认机器人信息，未观察到后续定位或账号表单页面'
                          +('；App 提示 '+feedback if feedback else ''))
    raise CaseBlocked('已进入注册信息页，但机器人详情未加载或确认按钮不可用')


def check_staff_agreement(explorer,nodes,observe):
    def checkbox(page):
        exact=[n for n in page if n['id']=='staff-login-agreement']
        if len(exact)==1:return exact[0]
        if not exact and any(n['id']=='staff-login-robot-number' for n in page):
            checkboxes=[n for n in page if 'checkbox' in n['kind'].casefold() and n['clickable']]
            if len(checkboxes)==1:return checkboxes[0]
        raise CaseBlocked('店员登录页未找到唯一的协议勾选框')
    node=checkbox(nodes)
    if not node['checked'] and not node['selected']:
        explorer.tap(node)
        checked=checkbox(observe())
        if not checked['checked'] and not checked['selected']:
            raise AssertionError('协议勾选后未读到已选中状态')


def input_matches(node, expected):
    # Android EditText exposes text, iOS generally exposes value. A missing
    # attribute must never act as a second, empty candidate.
    actual=node.get('input_text',node.get('value') or node.get('label',''))
    if node.get('hint') and actual==node['hint'] and not node.get('value'):
        return expected==''
    return actual==expected


def store_row(nodes, name):
    # A Flutter list can put several text children under one clickable
    # container. Aim at the exact name, never the container midpoint.
    matches=[n for n in nodes if not n['editable'] and
             name in [line.strip() for line in n['label'].splitlines()]]
    leaves=[n for n in matches if not any(m['path'].startswith(n['path']+'/') for m in matches)]
    if len(leaves)!=1:
        raise CaseEntryMissing('门店名称未唯一匹配，未点击：'+name)
    leaf=leaves[0]
    if len(re.findall(r'(?m)^\s*S[0-9]{5,}\s*$',leaf['label']))>1:
        raise CaseEntryMissing('门店控件包含多张卡片，未点击：'+name)
    if not any(n['clickable'] and (n is leaf or leaf['path'].startswith(n['path']+'/')) for n in nodes):
        raise CaseEntryMissing('未找到门店可点击区域：'+name)
    if not leaf.get('bounds') and not leaf['clickable']:
        raise CaseEntryMissing('门店名称缺少点击位置：'+name)
    return leaf


def locate_store(explorer,nodes,name,observe,sleep,stopped):
    hints={'请输入门店名称','请输入门店名','搜索门店','please enter the store name','請輸入門店名稱'}
    fields=[n for n in nodes if n['editable'] and not n['secure'] and n.get('bounds')
            and any(v.strip().lower() in hints for v in (n['label'],n['hint']))]
    if len(fields)>1:raise CaseEntryMissing('门店搜索框未唯一匹配')
    if fields and not input_matches(fields[0],name):
        explorer.type(None,name,fields[0])
        login_flow.dismiss_keyboard(explorer)
        sleep(.4)
        for attempt in range(3):
            if stopped():raise CaseBlocked('用户停止')
            _,nodes=observe()
            try:return store_row(nodes,name)
            except CaseEntryMissing:
                if attempt==2:raise
                sleep(.4)
    return store_row(nodes,name)


def store_opened(nodes,name):
    ids={n['id'] for n in nodes}
    return ('stores-tab' not in ids and
            any(i.startswith('home-') or i in ('robots-tab','current-task-tab') for i in ids)
            and any(not n['editable'] and n['label'].strip()==name for n in nodes))


def nickname_messages(nodes):
    from collections import Counter
    return Counter(n['label'] for n in nodes if not n['editable'] and
                   re.search(r'昵称(?:为必填项|必填|不能为空|不可为空)|请(?:先)?输入昵称',n['label']))


def assert_staff_nickname_required(source,seconds,stopped,sleep,before):
    deadline=time.monotonic()+seconds
    prompted=False
    while not stopped() and time.monotonic()<deadline:
        nodes=automation.parse_ui(source())
        ids={n['id'] for n in nodes}
        if any(i.startswith('staff-machine-') for i in ids):
            raise AssertionError('空昵称进入了机器信息页')
        prompted=prompted or bool(nickname_messages(nodes)-before)
        if prompted and {'staff-login-nickname','staff-login-next'}<=ids:return
        sleep(.2)
    if stopped():raise CaseBlocked('用户停止')
    raise AssertionError('未同时确认昵称必填提示和店员登录页')


def assert_staff_machine_info(source,seconds,stopped,sleep,scroll=None,expected_number=None):
    target={'staff-machine-image','staff-machine-number','staff-machine-model',
            'staff-machine-store','staff-machine-address','staff-machine-status'}
    deadline=time.monotonic()+seconds
    seen=set()
    scrolled=False
    while not stopped() and time.monotonic()<deadline:
        nodes=automation.parse_ui(source(),include_disabled=True)
        ids={n['id'] for n in nodes}
        if ids & target:
            if expected_number and any(n['label'].strip()==expected_number and not n['editable'] for n in nodes):
                ids.add('staff-machine-number')
            # Some Flutter builds merge the address title and value.
            if any(re.fullmatch(r'(?:门店地址|門店地址|Store Address)[:：\n]\s*[^—\s].*',n['label'].strip(),re.I)
                   for n in nodes if not n['editable']):
                ids.add('staff-machine-address')
            seen.update(ids & target)
            if target<=seen:return
            if scroll and not scrolled and len(seen)>=2 and time.monotonic()>=deadline-seconds+min(2,seconds/2):
                scroll()
                scrolled=True
        elif ids and not any(i.startswith('staff-machine-') for i in ids):
            seen.clear()
        sleep(.4)
    if stopped():raise CaseBlocked('用户停止')
    if not seen:raise CaseBlocked('点击下一步后未确认进入店员机器信息页')
    raise CaseBlocked('店员机器信息页未读到字段：'+'、'.join(sorted(target-seen)))


def api_note(event):
    """用例异常时若能对应到接口，标注 method/path/状态码/业务码，便于定位服务端问题。"""
    if not isinstance(event,dict):return ''
    parts=['最近接口：'+str(event.get('method') or '?')+' '+str(event.get('path') or '?')]
    if event.get('http_status') is not None:parts.append('HTTP '+str(event['http_status']))
    if event.get('code') is not None:parts.append('业务码 '+str(event['code']))
    if event.get('error'):parts.append('网络错误 '+str(event['error']))
    return '（'+('，'.join(parts)+'）')

def needs_password_setup(case, steps):
    """Only repair a reversed setup pair when password mode is explicitly required."""
    plan=case['plan']
    if plan.get('start_state')!='login' or plan.get('requires') or len(steps)<2:
        return False
    condition=case.get('precondition') or ''
    return (re.search(r'已输入[^，。\n]*账号.{0,12}当前为密码登录',condition) is not None
            and steps[0]=={'action':'assert','by':'id','value':'login-password'}
            and steps[1]=={'action':'input_local','by':'id','value':'login-account','text':'account'})





def login_mode_switch(nodes,target):
    """Only toggle a uniquely identified login form in the opposite mode."""
    ids=[n['id'] for n in nodes]
    other=next(key for key in LOGIN_MODES if key!=target)
    if target in ids or any(ids.count(key)!=1 for key in (other,'login-account','login-switch-mode')):
        return None
    button=next(n for n in nodes if n['id']=='login-switch-mode')
    if button['enabled'] and button['clickable']:
        return button


def find_node(nodes,step,aliases=None,adapter=None,first_match=False):
    value=step['value'];by=step.get('by','label')
    def choose(matches):
        if not first_match and len(matches)>1 and step['action'] in ('tap','input','clear','input_local','input_secret','save','dispatch','assert_input'):raise CaseBlocked('操作控件未唯一匹配：'+value+'（'+str(len(matches))+' 个），未选择第一个控件猜测执行')
        return matches[0] if matches else None
    if by=='target':
        from devicecheck.devices import app_adapter
        return app_adapter.resolve(nodes,value,adapter,first_match=first_match)
    if by=='field':
        fields=[n for n in nodes if n['editable']]
        if value=='password':fields=[n for n in fields if n['secure']]
        else:fields=[n for n in fields if not n['secure']]
        if not fields or len(fields)!=1 and not first_match:
            detail='：'+'、'.join(((n.get('hint','') or n['label'] or n['kind']).strip()[:20] or '未命名输入框') for n in fields[:3]) if fields else ''
            raise CaseBlocked('登录测试输入框角色未唯一确认：'+value+'（非密码输入框 '+str(len(fields))+' 个'+detail+'）')
        return fields[0]
    if by=='id':
        exact=[n for n in nodes if n['id']==value]
        if exact:return choose(exact)
        # Flutter shared controls carry a component scope. Only our reserved
        # identity namespace permits suffix resolution, still requiring uniqueness.
        return choose([n for n in nodes if value.startswith('flutter.') and n['id'].endswith('/'+value)])
    if by=='xpath':return next((n for n in nodes if n['path']==value),None)
    labels=list(dict.fromkeys(ALIASES.get(value,[value])+(aliases or {}).get(value,[])))
    def node_texts(n):
        texts=[]
        for line in n['label'].splitlines():
            texts.append(line.strip())
            if '·' in line:texts.extend(seg.strip() for seg in line.split('·') if seg.strip())
        return texts
    matches=[n for n in nodes if any(text in labels for text in node_texts(n)) or (step['action'] in ('input','clear','input_local','input_secret','assert_input') and n.get('hint','') in labels)]
    if step['action'] in ('input','clear','input_local','input_secret','assert_input'):matches=[n for n in matches if n['editable']]
    elif step['action'] in ('tap','save','dispatch'):
        clickable=[n for n in matches if n['clickable']]
        if not clickable:
            # Flutter 常见结构：文字在子节点，可点击属性在祖先容器；沿路径向上找最近的可点击祖先。
            by_path={n['path']:n for n in nodes}
            fallback={}
            for n in matches:
                parts=n['path'].split('/')
                for depth in range(len(parts)-1,0,-1):
                    ancestor=by_path.get('/'.join(parts[:depth]))
                    if ancestor and ancestor['clickable']:fallback.setdefault(ancestor['path'],ancestor);break
            clickable=list(fallback.values())
        matches=clickable
    if step['action']=='assert_selected':
        selected=[]
        for node in matches:
            if node.get('selected'):selected.append(node);continue
            parents=[p for p in nodes if p.get('selected') and re.fullmatch(r'devicecheck-language-[a-z]{2,3}-[A-Z]{2}',p['label']) and node['path'].startswith(p['path']+'/')]
            if parents:selected.append(dict(node,selected=True,selection_evidence=max(parents,key=lambda p:len(p['path']))['label']))
        matches=selected
    return choose(matches)

def prepare_case_start(prepare, state, account, previous, restart):
    """Retry only a failed login-page setup after a verified registration page."""
    from devicecheck.auth.auth_case_setup import LoginPageRecoveryBlocked
    args=(state,account) if account else (state,)
    try:
        prepare(*args)
    except LoginPageRecoveryBlocked:
        steps=previous.get('steps',[])
        if not (restart and state=='login' and previous.get('result')=='pass' and steps
                and steps[-1].get('action')=='assert_registration_info'
                and steps[-1].get('status')=='pass'):
            raise
        restart()
        invalidate=getattr(prepare,'invalidate',None)
        if callable(invalidate):invalidate()
        prepare(*args)


def run(explorer,book,options,log,capture,progress,stopped,sleep):
    sentinel=object();previous=getattr(explorer,'excel_observation_mode',sentinel)
    try:return _run(explorer,book,options,log,capture,progress,stopped,sleep)
    finally:
        if explorer is not None:
            if previous is sentinel:explorer.__dict__.pop('excel_observation_mode',None)
            else:explorer.excel_observation_mode=previous


def _run(explorer,book,options,log,capture,progress,stopped,sleep):
    if options.get('evidence_policy','screenshots') not in ('screenshots','assertions'):raise ValueError('未知用例证据策略')
    plans=preview(book,options,getattr(explorer,'flow_index',None),device_selectors=False);results=[]
    module_accounts=options.get('module_accounts') if isinstance(options.get('module_accounts'),dict) else None
    if module_accounts:assign_module_accounts(plans['cases'],module_accounts)
    if getattr(explorer,'home_cases_before_logout',False) is True or module_accounts:
        if module_accounts:
            orders={}
            for case in plans['cases']:
                orders.setdefault(case['module'],len(orders))
            plans['cases'].sort(key=lambda case:(orders[case['module']],requires_isolated_login(case)))
        else:
            plans['cases'].sort(key=requires_isolated_login)
    seconds=int(options.get('seconds',0))
    if seconds<0:raise ValueError('用例总时长不能为负数；0 表示不限')
    budget_deadline=time.monotonic()+min(max(seconds,30),7200) if seconds else float('inf')
    def back_saves():
        reader=getattr(explorer,'route_reader',None)
        return getattr(explorer,'page_policies',{}).get(reader.read() if reader else '',{}).get('may_save',False)
    empty_store_queries={}

    def reopen():
        empty_store_queries.clear()
        app=getattr(explorer,'app_package','') or getattr(explorer,'app_bundle','')
        if not app:raise CaseBlocked('返回会保存数据，且无法确认 App 边界')
        explorer.call('POST',explorer.base+'/appium/device/terminate_app',{'appId':app})
        explorer.call('POST',explorer.base+'/appium/device/activate_app',{'appId':app})
    def permission_denial_intent(case):
        text=case['title']+' '+case['precondition']+' '+json.dumps(case['plan'],ensure_ascii=False)
        return bool(re.search(r'拒绝|不允许|禁止|不开启|关闭权限|deny|don.t allow',text,re.I))
    denial={'explicit':False,'observe_location':False};auth={'active':False}
    def read_settled(h5_snapshot=None, *, reason='case_navigation', readonly=False,
                     defer_h5=False, previous_signature=None, snapshot_signature=None, native_target=None):
        target_token=runtime_metrics.native_step_target.set(native_target)
        token=runtime_metrics.settled_source_reason.set(reason)
        readonly_token=runtime_metrics.settled_source_readonly.set(readonly)
        signature_token=runtime_metrics.settled_source_previous_signature.set(previous_signature)
        try:
            monitor=getattr(explorer,'diagnostics_monitor',None)
            if monitor is None:return explorer.settled_source()
            return monitor.sample_settled_source(explorer.settled_source,h5_snapshot=h5_snapshot,
                                                 defer_h5=defer_h5,snapshot_signature=snapshot_signature)
        finally:
            runtime_metrics.settled_source_previous_signature.reset(signature_token)
            runtime_metrics.settled_source_readonly.reset(readonly_token)
            runtime_metrics.settled_source_reason.reset(token)
            runtime_metrics.native_step_target.reset(target_token)

    login_page_blocked=False
    def stable_source(allow_web_dialog=False,h5_snapshot=None,*,reason='case_navigation',
                      readonly=False,defer_h5=False,previous_signature=None,snapshot_signature=None,
                      allow_store_picker=False,native_target=None):
        nonlocal login_page_blocked
        source=read_settled(h5_snapshot,reason=reason,readonly=readonly,defer_h5=defer_h5,
                            previous_signature=previous_signature,snapshot_signature=snapshot_signature,
                            native_target=native_target);popup_taps={}
        for _ in range(4):
            nodes=automation.parse_ui(source)
            if denial['observe_location'] and popup_handler.location_permission_prompt(nodes):
                explorer._webview_context_cache=None
                return source,nodes
            if allow_store_picker and login_store_picker(nodes):
                explorer._webview_context_cache=None
                return source,nodes
            reader=getattr(explorer,'route_reader',None)
            if not auth['active'] and (any(n['secure'] for n in nodes) or
               module_accounts and login_flow.is_login_page(nodes,getattr(explorer,'app_package','')) or
               reader and re.match(r'^/(?:login|staffLogin)(?:/|$)',reader.read() or '')):
                login_page_blocked=True
                raise CaseBlocked('遇到登录页，当前业务用例未执行完')
            # Android permission dialogs own the foreground window; handle them
            # before checking app ownership, otherwise recovery backs out of H5.
            permission,permission_reason=popup_handler.permission_target(nodes,denial['explicit'])
            if permission and permission.get('package') in popup_handler.PERMISSION_PACKAGES:
                log(permission_reason)
                explorer._webview_context_cache=None
                explorer.tap(permission)
                source=read_settled(reason='popup_recovery');continue
            package=getattr(explorer,'app_package','')
            if package and not any(n['package']==package for n in nodes):raise CaseEnvironmentBlocked('当前页面不属于被测 App 或自动化连接已中断')
            if not any(n['label'] or n['id'] for n in nodes):
                reason='页面为空或尚未加载，不能据此判定预期结果成立'
                if allow_store_picker:raise CaseStartPageEmpty(reason)
                raise CaseBlocked(reason)
            bundle=getattr(explorer,'app_bundle','')
            if bundle and explorer.call('POST',explorer.base+'/execute/sync',{'script':'mobile: activeAppInfo','args':[]}).get('bundleId')!=bundle:raise CaseBlocked('当前页面不属于被测 App')
            if auth['active']:return source,nodes
            target,reason=popup_handler.permission_target(nodes,denial['explicit'])
            if target is None:target,reason=popup_handler.close_target(nodes)
            if target:
                explorer._webview_context_cache=None
                key=(target['path'],target['label'])
                if popup_taps.get(key,0)>=2:
                    # 弹窗（如打开外部程序确认）连点两次无反应，直接返回离开，不再反复点击。
                    log('弹窗两次点击未关闭，按返回键离开：'+(target['label'] or target['id'])[:60])
                    explorer.back(nodes)
                else:
                    popup_taps[key]=popup_taps.get(key,0)+1
                    log('处理遮挡控件：'+reason+' · '+target['label'][:60])
                    explorer.tap(target)
                source=read_settled(reason='popup_recovery');continue
            if popup_handler.modal_present(nodes) and not (allow_web_dialog and any('WebView' in n['kind'] for n in nodes) and not popup_handler.debug_panel_open(nodes)):raise CaseBlocked('弹窗无明确关闭按钮，当前用例未完成')
            return source,nodes
        raise CaseBlocked('弹窗多次关闭后仍存在')
    def start_tab(nodes, entry_tab):
        if popup_handler.modal_present(nodes):return None
        step=entry_tab if isinstance(entry_tab,dict) else {'action':'tap','value':entry_tab}
        return find_node(nodes,step)

    from devicecheck.auth.login_flow import login_store_picker, enter_login_store

    def login_store_options(case, plan_steps):
        search_store=next((step.get('text') for step in plan_steps if step['action']=='web_input'
                           and step.get('value')==excel_policy.SEARCH_FIELD
                           and step.get('text') not in (None,'','${storefront_store}')),None)
        named_store=re.search(r'(?:测试门店|目标门店|门店)[ \t]*[：:=＝][ \t]*([^\n；;，。]+)',case['test_data'])
        scoped_search=search_store and any(step['action']=='web_tap' and step.get('by')=='xpath'
                                          and 'store-address-page__card' in step['value']
                                          and automation.xpath_literal(search_store) in step['value']
                                          for step in plan_steps)
        preferred=search_store if scoped_search else (named_store[1].strip() if named_store else search_store)
        return preferred,case['test_data'].strip()

    def select_login_store(case, plan_steps, nodes):
        if stopped():raise CaseBlocked('用户停止')
        login=login_store_name(case['test_data'])
        targets={login} if login else address_case_execution.test_stores(case['test_data'])
        if len(targets)>1:raise CaseBlocked('测试门店不唯一，请核对测试数据')
        options=login_store_options(case,plan_steps)
        if targets:options=(next(iter(targets)),options[1])
        if not enter_login_store(explorer,nodes,options,strict=bool(targets)):
            raise CaseEnvironmentBlocked('登录门店选择页未找到可进入的门店')

    def restart_after_registration():
        if stopped() or time.monotonic()>=budget_deadline or back_saves():raise CaseBlocked('已停止、超时或当前页面可能保存数据，未重开 App')
        log('注册信息页未能返回登录页，重开 App 一次，仅重试登录页准备。')
        runtime_metrics.emit('app_reopen',reason='registration_login_recovery')
        reopen()
        explorer._webview_context_cache=None
        if stopped():raise CaseBlocked('用户停止')

    def wait_for_reopened_app(entry_tab, handle_store_picker):
        deadline=min(budget_deadline,time.monotonic()+12)
        for attempt in range(6):
            if stopped():raise CaseBlocked('用户停止')
            if time.monotonic()>=deadline:break
            try:
                _,nodes=stable_source(allow_web_dialog=True,allow_store_picker=True)
            except CaseEnvironmentBlocked:
                nodes=[]
            if login_store_picker(nodes):
                handle_store_picker(nodes)
            elif nodes and not automation.startup_screen(nodes) and (
                    start_tab(nodes,'首页') or entry_tab and start_tab(nodes,entry_tab)):
                return nodes
            if attempt<5:sleep(min(1,max(0,deadline-time.monotonic())))
        foreground=None
        if getattr(explorer,'app_package',''):
            try:
                value=explorer.call('GET',explorer.base+'/appium/device/current_package')
                if isinstance(value,str) and re.fullmatch(r'[\w.]+',value):foreground=value
            except Exception:
                if stopped():raise
        if foreground==getattr(explorer,'app_package','') and foreground:
            raise CaseEnvironmentBlocked('重开后被测 App 已在前台，但未找到用例入口或首页，当前用例未执行')
        detail='，当前前台为 '+foreground if foreground else '，无法取得当前前台应用标识'
        raise CaseEnvironmentBlocked('重开后未确认被测 App 页面就绪'+detail+'，当前用例未执行')

    def settled_h5_sample(web, action, form_before=None):
        monitor=getattr(explorer,'diagnostics_monitor',None)
        if (action not in H5_READ_ONLY_STEPS and not form_before) or monitor is None or not monitor.enabled():
            return None
        try:
            if form_before and web.form_page()!=form_before:return None
            data=web.diagnostic_snapshot()
        except Exception:
            if stopped():raise
            return None
        if isinstance(data,dict) and data.get('ready') and (data.get('sample') or {}).get('content'):
            return data
        return None

    def recover_address_list(nodes):
        if back_saves() or not any('WebView' in node['kind'] for node in nodes):
            return False
        if stopped():raise CaseBlocked('用户停止')
        try:
            with hybrid_webview.WebView(explorer) as web:
                recovered=web.return_to_address_list(stopped,sleep)
                if not recovered:log('App 内返回未到达可用的门店地址列表，将使用起点恢复')
                return recovered
        except Exception as error:
            if stopped():raise
            log('App 内地址列表恢复未完成：'+automation.redact(error,explorer.secrets)[:180])
            return False

    restart_unready=False
    blank_start_unready=False

    def reset(previous_incomplete_web, plan_steps, case):
        nonlocal restart_unready,blank_start_unready
        first_step=plan_steps[0]
        if case.get('address_ids'):first_step=address_selectors.for_device(first_step)
        entry_tab=(first_step if first_step['action']=='tap' and
                   (first_step.get('by','label'),first_step.get('value')) in
                   (('label','我的'),('id','mine-tab')) else None)
        selected_login_store=False
        # A batch can inherit an old Android WebView whose renderer still
        # advertises a DevTools page but no longer answers page commands.
        clean_initial_webview=(getattr(explorer,'platform',None)=='Android' and case.get('address_ids')
                               and entry_tab is not None and not any(row['steps'] for row in results))

        def handle_store_picker(nodes):
            nonlocal selected_login_store
            if not selected_login_store:
                select_login_store(case,plan_steps,nodes)
                selected_login_store=True

        def restart_to_entry(reason, event_reason):
            nonlocal restart_unready
            if restart_unready:
                raise CaseEnvironmentBlocked('上次重开后仍未找到用例入口，当前页面也无法恢复，跳过重复重开')
            log(reason)
            runtime_metrics.emit('app_reopen',reason=event_reason)
            restart_unready=True
            reopen()
            nodes=wait_for_reopened_app(entry_tab,handle_store_picker)
            restart_unready=False
            return nodes

        restarted=False
        tried_address_recovery=False
        previous_unready=None
        nodes=None
        for attempt in range(7):
            if stopped():raise CaseBlocked('用户停止')
            if nodes is None:
                try:_,nodes=stable_source(allow_web_dialog=True,defer_h5=clean_initial_webview,allow_store_picker=True,reason='case_start_recovery')
                except CaseStartPageEmpty as error:
                    if restarted:raise
                    try:
                        nodes=restart_to_entry('用例起点页面无可用控件，重开 App 并等待入口就绪',
                                               'case_start_page_empty')
                    except CaseBlocked as recovery_error:
                        blank_start_unready=True
                        raise CaseStartPageEmpty('空白起点恢复失败：'+str(recovery_error)) from error
                    restarted=True
                except CaseEnvironmentBlocked:
                    if restarted:raise
                    nodes=restart_to_entry('当前页面不属于被测 App，重新打开 App 并等待起点就绪',
                                           'app_not_foreground')
                    restarted=True
            if login_store_picker(nodes):
                handle_store_picker(nodes)
                nodes=wait_for_reopened_app(entry_tab,handle_store_picker)
            if entry_tab and start_tab(nodes,entry_tab):
                restart_unready=False
                return
            home=start_tab(nodes,'首页')
            if home:
                restart_unready=False
                explorer.tap(home)
                return stable_source()
            has_web=any('WebView' in node['kind'] for node in nodes)
            address_start=address_case_execution.can_resume_at_address_list(case['plan'])
            if has_web and not restarted and not tried_address_recovery and address_start:
                tried_address_recovery=True
                if recover_address_list(nodes):
                    restart_unready=False
                    log('已在 App 内回到门店地址列表，继续下一条用例')
                    return True
            if has_web and not restarted and clean_initial_webview:
                nodes=restart_to_entry('当前 WebView 无法恢复用例起点，重开 App 并等待原生入口',
                                       'native_entry_required')
                restarted=True
                continue
            unready=automation.signature(nodes) if not automation.page_ready(nodes) and not automation.startup_screen(nodes) else None
            stalled=unready is not None and unready==previous_unready
            previous_unready=unready
            if stalled:log('恢复起点时连续检测到相同的不可操作页面，提前结束等待。')
            if not restarted and (stalled or back_saves() or previous_incomplete_web or
                                  has_web and (address_start or popup_handler.modal_present(nodes)) or attempt==5):
                nodes=restart_to_entry('重新打开 App 并等待起点就绪',
                                       'address_list_unavailable' if tried_address_recovery else 'case_entry_unavailable')
                restarted=True
                continue
            if restarted or back_saves() or has_web and popup_handler.modal_present(nodes):
                break
            if automation.startup_screen(nodes):
                sleep(1)
            else:
                explorer.back(nodes)
            nodes=None
        raise CaseEnvironmentBlocked('未能恢复首页，当前用例未执行')
    def can_reuse_address_list(steps,allow_existing_keyword=False):
        try:
            stable_source(allow_web_dialog=True)
            with hybrid_webview.WebView(explorer) as web:
                state=web.js(hybrid_webview.DOM_TARGETS+'''
const fields=[...document.querySelectorAll(arguments[0])].filter(visible);
return {list:location.hash.split('?')[0]==='#/storeAddressManage',
        ready:!activeDialog && fields.length===1 && !fields[0].disabled && !fields[0].readOnly,
        keyword:fields.length===1?fields[0].value:null};
''',[excel_policy.SEARCH_FIELD],read_only=True)
            return (state.get('list') and state.get('ready') and
                    (allow_existing_keyword or state.get('keyword')=='' or
                     (steps[0]['action']=='web_input' and steps[0]['text']!=state.get('keyword'))))
        except Exception:
            return False

    previous_address_list=False
    recent_addresses={}
    incomplete_web=False
    previous_account=None
    unavailable_entries={}
    pending=deque((case,False) for case in plans['cases'])
    while pending:
        case,account_retry=pending.popleft()
        report_step=getattr(explorer,'report_case_step',None)
        if callable(report_step):report_step(case['id'],0,0)
        recover_registration=False
        if explorer is not None:explorer._webview_context_cache=None
        account=case.get('login_account')
        if module_accounts and account!=previous_account:
            empty_store_queries.clear()
            recent_addresses.clear()
            previous_address_list=False
            incomplete_web=False
            restart_unready=False
            blank_start_unready=False
            unavailable_entries.clear()
        previous_account=account
        reuse_candidate=previous_address_list
        previous_address_list=False
        observing=(case.get('plan') or {}).get('execution_policy')==excel_policy.POLICY
        if explorer is not None:explorer.excel_observation_mode=observing
        result={'id':case['id'],'sheet':case['sheet'],'row':case['row'],'title':case['title'],'result':'fail','status':'未执行','reason':'','screenshots':[],'steps':[]}
        if observing:result.update(observation_mode=True,account_source='当前配置或已登录账号',original_expected=case['expected'])
        if module_accounts:result['module']=case['module']
        result['verification_level']='ui_and_api' if case.get('plan') and any(s['action'] in ('save','dispatch','web_save') for s in case['plan']['steps']) else 'ui'
        result['evidence_policy']=options.get('evidence_policy','screenshots')
        driver_failure = getattr(explorer, 'driver_failure', None)
        if isinstance(driver_failure, str) and driver_failure:
            result.update(result='blocked',status='未执行',reason=driver_failure)
        elif stopped():result.update(result='skip',status='已停止',reason='用户停止，未执行用例')
        elif getattr(explorer,'webview_context_failure',None):
            result.update(result='blocked',status='未执行',reason=explorer.webview_context_failure)
        elif time.monotonic()>=budget_deadline:result.update(status='未执行',reason='达到用例批次时间上限')
        elif not case['ready']:result.update(result='skip',status='已跳过',reason=case['reason'])
        elif requires_isolated_login(case) and not callable(getattr(explorer,'prepare_test_case',None)):
            result.update(result='blocked',status='执行受阻',reason=ISOLATED_LOGIN_REQUIRED)
            log('用例 '+case['id']+' 未执行：'+ISOLATED_LOGIN_REQUIRED)
        else:
            log('执行用例 '+case['id']+'：'+case['title'][:100])
            login_page_blocked=False
            login_already_reported=False
            denial['explicit']=permission_denial_intent(case)
            denial['observe_location']=any(s['action']=='assert_location_prompt' for s in case['plan']['steps'])
            if getattr(explorer,'http_probe',None):explorer.http_probe.last_event=None
            plan_steps=case['plan']['requires']+case['plan']['steps']
            store_name=''
            if (len(plan_steps)>=3 and plan_steps[0].get('value')=='stores-tab'
                    and [s['action'] for s in plan_steps[:3]]==['tap','tap','assert']
                    and all(s.get('by')=='label' for s in plan_steps[1:3])
                    and plan_steps[1]['value']==plan_steps[2]['value']):
                store_name=plan_steps[1]['value']
            prepare_password=needs_password_setup(case,plan_steps)
            if prepare_password:
                plan_steps[0],plan_steps[1]=plan_steps[1],plan_steps[0]
                log('登录前置条件要求已输入账号并处于密码登录，先填写本机账号，再检查密码框')
            selected_store=next((s.get('text') for s in plan_steps if s['action']=='web_input'
                                 and s.get('value')==excel_policy.SEARCH_FIELD),'')
            diagnostics=getattr(explorer,'diagnostics_monitor',None)
            first_api_event=len(diagnostics.result['api_events']) if diagnostics is not None else 0
            saved_address_this_case=''
            web_group=ExitStack()
            media_cleanup=ExitStack()
            grouped_web=None
            grouped_page=None
            reused_empty=False
            auth['active']=case['plan'].get('start_state','home')!='home'
            if auth['active']:unavailable_entries.clear()
            entry=shared_entry(plan_steps) if not auth['active'] and not options.get('start_from_current') else None
            cached_entry=entry in unavailable_entries
            prepare=getattr(explorer,'prepare_test_case',None)
            defer_account=bool(module_accounts and not auth['active'] and callable(prepare))
            confirms_account=getattr(prepare,'account_confirmed',None)
            bound_account_confirmed=(bool(account) and callable(confirms_account)
                                     and confirms_account(account) is True)
            can_retry_account=defer_account and bool(account) and not account_retry and not options.get('start_from_current')
            step_number=0
            retry_account=False
            try:
                if cached_entry:
                    raise CaseEnvironmentBlocked('同一账号和会话已检查此入口：'+unavailable_entries[entry])
                if store_name and ('{{' in store_name or not store_name.strip()):
                    raise CaseEnvironmentBlocked('请先配置测试门店')
                robot_test_number=None
                robot_actions={s['action'] for s in plan_steps} & {
                    'input_robot_test_number','wait_robot_number'}
                if robot_actions:
                    from devicecheck.cases import parsed_cases
                    robot_test_number=parsed_cases.robot_test_number(case)
                    if not robot_test_number and 'input_robot_test_number' in robot_actions:
                        raise CaseEnvironmentBlocked('请在测试数据中填写唯一的机器人生产编号')
                    if robot_test_number:
                        explorer.secrets=list(dict.fromkeys([*explorer.secrets,robot_test_number]))
                login_terminal=getattr(explorer,'login_recovery_terminal',None)
                if not auth['active'] and isinstance(login_terminal,str) and login_terminal:
                    raise CaseEnvironmentBlocked(login_terminal)
                if auth['active'] or getattr(explorer,'prepare_test_case',None):
                    empty_store_queries.clear()
                empty_until=empty_store_queries.get(selected_store,0)
                if (case.get('address_scenario') and diagnostics is not None
                        and time.monotonic()<empty_until
                        and address_case_execution.store_query_was_empty(diagnostics.result['api_events'],selected_store)):
                    reused_empty=True
                    runtime_metrics.emit('store_query_reused',outcome='empty')
                    raise CaseStoreUnavailable('本轮已确认当前账号查询门店 '+selected_store+' 返回 0 条，复用查询结果')
                if not observing and any(s['action']=='assert_route' for s in plan_steps) and not getattr(explorer,'route_reader',None):raise CaseBlocked('当前运行没有源码路由观察器；此用例需要路由断言，未开始操作')
                if any(s['action'] in ('save','dispatch') for s in plan_steps) and not getattr(explorer,'http_probe',None):raise CaseBlocked('当前运行没有原生接口观察器；此用例要求接口结果，未开始操作')
                if any(s.get('by')=='target' for s in plan_steps) and not getattr(explorer,'adapter',None):raise CaseBlocked('此用例使用逻辑目标，请先选择定位适配包')
                if callable(prepare) and (not defer_account or account_retry):
                    previous_store_options=getattr(explorer,'login_store_options',())
                    previous_required=getattr(explorer,'required_login_store','')
                    login_store=login_store_name(case['test_data'])
                    explorer.required_login_store=login_store
                    explorer.login_store_options=(login_store,'') if login_store else ()
                    try:
                        account=case.get('login_account')
                        restart=(restart_after_registration if getattr(explorer,'platform',None)=='Android'
                                 and not options.get('start_from_current') else None)
                        prepare_case_start(prepare,case['plan'].get('start_state','home'),account,
                                           results[-1] if results else {},restart)
                        bound_account_confirmed=(bool(account) and callable(confirms_account)
                                                 and confirms_account(account) is True)
                    except automation.LoginBlocked as error:
                        from devicecheck.auth.auth_case_setup import ModuleLoginAlreadyBlocked
                        login_already_reported=isinstance(error,ModuleLoginAlreadyBlocked)
                        login_page_blocked=bool(module_accounts) and not login_already_reported
                        raise CaseEnvironmentBlocked(str(error)) from error
                    finally:
                        explorer.required_login_store=previous_required
                        explorer.login_store_options=previous_store_options
                if any(s['action']=='workflow_case' for s in case['plan']['steps']):raise CaseBlocked('该用例需要登录与语言专用回归执行器')
                if isinstance(explorer,automation.Explorer):
                    for item in plan_steps:
                        if item['action']=='input_local' and not getattr(explorer,'test_credentials',{}).get(item['text']):
                            raise CaseEnvironmentBlocked('本机测试账号或密码未配置')
                list_steps=[]
                if auth['active']:
                    stable_source()
                elif options.get('start_from_current'):
                    if not case['plan']['requires']:raise CaseBlocked('从当前页开始需要明确的前置断言')
                    stable_source()
                else:
                    list_steps=excel_policy.address_list_steps(case)
                    if ((reuse_candidate and list_steps and can_reuse_address_list(list_steps))
                            or address_case_execution.starts_at_address_list(case['plan'])
                            and can_reuse_address_list(plan_steps[2:],allow_existing_keyword=True)):
                        list_steps=plan_steps[2:]
                        log('复用当前门店地址管理列表，继续搜索并点击用例指定门店')
                    else:
                        list_steps=[]
                        try:
                            if blank_start_unready and not account_retry:
                                raise CaseEnvironmentBlocked('同一会话的空白起点已尝试恢复，沿用受阻结果')
                            if reset(incomplete_web,plan_steps,case) is True:
                                list_steps=plan_steps[2:]
                            blank_start_unready=False
                        except CaseEnvironmentBlocked:
                            raise
                        except Exception as error:
                            raise CaseEnvironmentBlocked('恢复用例起点失败：'+str(error)) from error
                h5_snapshot_ready=False
                h5_snapshot_page=None
                map_keyword=''
                searched_store=None
                storefront_store=None
                storefront_save_step=None
                storefront_researched=False
                address_validation_api_cursor=None
                permission_checkpoint=None
                location_call=None
                permission_reader=getattr(getattr(explorer,'route_reader',None),
                                          'location_permission_request',None)
                for number,step in enumerate(plan_steps,1):
                    step_number=number
                    if callable(report_step):report_step(case['id'],number,len(plan_steps))
                    if stopped():raise CaseBlocked('用户停止')
                    if time.monotonic()>=budget_deadline:raise CaseBlocked('达到用例批次时间上限')
                    if list_steps and number<=2:
                        result['steps'].append({'number':number,'action':step['action'],'status':'reused',
                                                'note':'已核对当前门店地址管理列表，复用导航'})
                        continue
                    observe_call=(step['action'] in ('tap','web_tap') and number<len(plan_steps)
                                  and plan_steps[number]['action']=='assert_location_prompt'
                                  and plan_steps[number]['enabled'])
                    if step['action']!='assert_location_prompt':
                        location_call=None
                        permission_checkpoint=permission_reader() if observe_call and callable(permission_reader) else None
                    step_started=time.monotonic()
                    native_id_timing=None
                    same_page_action=(step['action']=='web_input' or
                                      step['action']=='web_tap' and (
                                          step.get('value')=='.store-address-edit__address-choice'
                                          or 'lp-results' in step.get('value','')))
                    reuse_h5_snapshot=h5_snapshot_ready and same_page_action
                    h5_snapshot_ready=False
                    action=step['action']
                    if action not in H5_READ_ONLY_STEPS:
                        searched_store=None
                    cached_page=h5_snapshot_page if action in H5_READ_ONLY_STEPS else None
                    h5_snapshot_page=None
                    eligible_for_group=groupable_h5_step(step,case.get('address_scenario'))
                    reuse_context=(getattr(explorer,'platform',None)=='Android' and eligible_for_group)
                    # A read-only native assertion does not change the WebView.
                    # Keep the session-scoped context for diagnostics, never for navigation.
                    if not reuse_context and action not in ('assert','assert_enabled','assert_selected','assert_count','assert_absent'):
                        explorer._webview_context_cache=None
                    try:
                        if storefront_store:
                            if step.get('text')=='${storefront_store}':
                                step={**step,'text':storefront_store['store']}
                            if step.get('by')=='xpath' and '${storefront_store_id}' in step.get('value',''):
                                step={**step,'value':step['value'].replace('${storefront_store_id}',automation.xpath_literal(storefront_store['store_id']))}
                        groupable=(options.get('evidence_policy')=='assertions' and not auth['active']
                                   and eligible_for_group)
                        if grouped_web is not None and (not groupable or grouped_web.form_page()!=grouped_page):
                            runtime_metrics.emit('webview_group_closed',reason='page_changed' if groupable else 'step_boundary')
                            explorer._webview_context_cache=None
                            web_group.close()
                            grouped_web=grouped_page=None
                        if action=='storefront_media':
                            from devicecheck.stores import storefront_media
                            evidence=storefront_media.capture_media(explorer,step['value'],media_cleanup)
                            result['steps'].append({'number':number,'action':action,'status':'pass','media':evidence})
                            continue
                        if action=='assert_registration_info':
                            assert_registration_info(explorer,step.get('seconds',15),stopped,sleep,step.get('text'))
                            result['steps'].append({'number':number,'action':action,'status':'pass'})
                            continue
                        if action=='advance_registration_machine':
                            stage=advance_registration_machine(explorer,step.get('seconds',25),stopped,sleep)
                            result['steps'].append({'number':number,'action':action,'status':'pass','registration_stage':stage})
                            continue
                        if action=='assert_staff_nickname_required':
                            assert_staff_nickname_required(explorer.source,step.get('seconds',4),stopped,sleep,nickname_messages(nodes))
                            result['steps'].append({'number':number,'action':action,'status':'pass'})
                            continue
                        if action=='assert_staff_machine_info':
                            assert_staff_machine_info(explorer.source,step.get('seconds',20),stopped,sleep,explorer.scroll,robot_test_number)
                            result['steps'].append({'number':number,'action':action,'status':'pass'})
                            continue
                        if action=='wait_robot_number':
                            log('等待机编输入框有回填结果')
                            wait_robot_number(explorer.source,step.get('seconds',60),stopped,sleep,robot_test_number,step['value'])
                            result['steps'].append({'number':number,'action':action,'status':'pass'})
                            continue
                        if action=='input_robot_test_number':
                            step={**step,'action':'input','by':'id','text':robot_test_number}
                            action='input'
                        if action=='wait' and options.get('evidence_policy')=='assertions' and not auth['active']:
                            sleep(float(step.get('seconds',1)))
                            if stopped():raise CaseBlocked('用户停止')
                            result['steps'].append({'number':number,'action':action,'status':'pass'})
                            continue
                        if cached_page is not None:
                            monitor=getattr(explorer,'diagnostics_monitor',None)
                            if monitor is not None and explorer.platform=='Android':
                                current_source=monitor.sample_settled_source(explorer.source,defer_h5=True)
                            else:
                                current_source=explorer.source()
                            current_nodes=automation.parse_ui(current_source)
                            if (automation.signature(current_nodes)!=automation.signature(nodes)
                                    or any(n['secure'] for n in current_nodes)
                                    or popup_handler.modal_present(current_nodes)
                                    or popup_handler.close_target(current_nodes)[0]
                                    or popup_handler.permission_target(current_nodes,denial['explicit'])[0]):
                                cached_page=None
                        if prepare_password and number==2:
                            cached_page=None
                            explorer._account_focus_settled=False
                            try:
                                login_flow.ensure_password(explorer)
                            except automation.LoginBlocked as error:
                                raise CaseEnvironmentBlocked('未能准备密码登录前置条件：'+str(error)) from error
                        native_target=None
                        if (step.get('by')=='id' and step.get('value') and not observing
                                and (action in ('assert','tap') or
                                     action=='input_local' and step['value']=='login-account')):
                            native_target=(step['value'],auth['active'],action)
                        if (native_target is None and not observing and action in
                                ('assert','assert_input','assert_enabled','assert_count','assert_selected','tap','clear','input')):
                            native_target=('',False,'native_checkpoint')
                        if grouped_web is None and not reuse_h5_snapshot and cached_page is None:
                            h5_step=action in hybrid_webview.WEB_ACTIONS
                            defer_h5=(h5_step and explorer.platform=='Android'
                                      and options.get('evidence_policy')=='assertions' and not auth['active'])
                            if defer_h5 or (action=='assert_location_prompt' and explorer.platform=='Android'):
                                native_target=('',False,'web_checkpoint')
                            source,nodes=stable_source(allow_web_dialog=action in hybrid_webview.WEB_ACTIONS,
                                                       reason='before_step',native_target=native_target,
                                                       readonly=defer_h5 and action in H5_READ_ONLY_STEPS,
                                                       defer_h5=defer_h5)
                        if action=='check_staff_agreement':
                            if explorer.platform=='Android' and getattr(explorer,'device_id',''):
                                from devicecheck.devices.android_visual import AndroidVisual
                                if AndroidVisual(explorer).hide_keyboard_if_visible():
                                    _,nodes=stable_source()
                            check_staff_agreement(explorer,nodes,lambda:stable_source()[1])
                            result['steps'].append({'number':number,'action':action,'status':'pass'})
                            continue
                        if action=='assert_location_prompt':
                            present=popup_handler.location_permission_prompt(nodes)
                            evidence={}
                            if step['enabled'] and not present:
                                if location_call in location_probe.ACTIONS:
                                    evidence={'location_call':location_call,'evidence_source':'FlutterBridge'}
                                else:
                                    request=permission_reader() if permission_checkpoint else None
                                    if (not request or request[0]!=permission_checkpoint[0]
                                            or request[1]<=permission_checkpoint[1]):
                                        raise CasePermissionEvidenceUnavailable('本次点击后未观察到定位权限弹窗、权限申请或位置数据请求')
                                    evidence={'permission_request':'confirmed','permission_result':request[2],
                                              'evidence_source':'app_diagnostics'}
                                log('定位调用已确认：'+evidence.get('location_call','App 定位权限申请'))
                            elif present and not step['enabled']:
                                raise AssertionError('点击修改地址前已弹出系统定位授权申请')
                            result['steps'].append({'number':number,'action':action,'status':'pass',
                                                    'prompt_present':present,**evidence})
                            if step['enabled']:denial['observe_location']=False
                            continue
                        if observing and action=='record':
                            messages=[automation.redact(n['label'],explorer.secrets)[:160] for n in nodes if n.get('label') and not n.get('secure') and not n.get('editable') and re.search(r'未找到|暂无|没有|不能为空|错误|失败|成功|不正确|无效|invalid|no results|empty',n['label'],re.I)]
                            result['steps'].append({'number':number,'action':'record','status':'observed','note':automation.redact(step.get('value',''),explorer.secrets),'messages':list(dict.fromkeys(messages))[:12]})
                            log('观察记录：'+automation.redact(step.get('value',''),explorer.secrets))
                            continue
                        if observing and action=='back':
                            reader=getattr(explorer,'route_reader',None)
                            if reader and reader.read() in ('/loginConfig','/splash'):
                                result['steps'].append({'number':number,'action':'back','status':'observed','executed':False,'reason':'当前为启动或登录配置根页，跳过返回以免退出App'})
                                continue
                        if action in ('input_local','input_secret') and not auth['active']:raise CaseBlocked('登录测试输入不能用于普通业务页面')
                        if action in hybrid_webview.WEB_ACTIONS:
                            if auth['active']:raise CaseBlocked('登录测试不导出 WebView 内容，协议页需使用单独无凭据用例验证')
                            next_action=plan_steps[number]['action'] if number<len(plan_steps) else None
                            next_groupable=(groupable and action!='web_tap' and next_action is not None
                                            and groupable_h5_step(plan_steps[number],case.get('address_scenario')))
                            opens_store_card=(action=='web_tap' and case.get('address_scenario')
                                              and step.get('by')=='xpath'
                                              and 'store-address-page__card' in step.get('value',''))
                            read_only_pair=(options.get('evidence_policy')=='assertions'
                                            and (groupable or opens_store_card)
                                            and next_action in H5_READ_ONLY_STEPS)
                            search_event_start=(len(diagnostics.result['api_events']) if diagnostics is not None else 0)
                            if cached_page is not None:
                                candidate=web_group.enter_context(hybrid_webview.WebView(explorer, discovery_wait=5, reuse_context=reuse_context, origin='case_step'))
                                if candidate.form_page()==cached_page:
                                    grouped_web,grouped_page=candidate,cached_page
                                    runtime_metrics.emit('h5_snapshot_reused',action=action)
                                else:
                                    web_group.close()
                                    explorer._webview_context_cache=None
                                    source,nodes=stable_source(allow_web_dialog=True,reason='snapshot_invalidated')
                            if grouped_web is None and groupable and next_groupable:
                                candidate=web_group.enter_context(hybrid_webview.WebView(explorer, discovery_wait=5, reuse_context=reuse_context, origin='case_step'))
                                grouped_page=candidate.form_page()
                                if isinstance(grouped_page,str) and grouped_page:
                                    grouped_web=candidate
                                else:
                                    runtime_metrics.emit('webview_group_closed',reason='page_not_ready')
                                    web_group.close()
                                    grouped_page=None
                            operation=step
                            if (storefront_save_step is not None and action=='web_input' and
                                    step['value'] in (excel_policy.SEARCH_FIELD,address_selectors.CSS[excel_policy.SEARCH_FIELD])):
                                operation={**operation,'restore_storefront_search':True}
                            submits_address=(action=='web_tap' and step.get('value') in (
                                '确认使用该地址','.lp-manual button[type=submit]'))
                            if submits_address:
                                address_validation_api_cursor=search_event_start if diagnostics is not None else None
                            if action=='web_address_confirm' and address_validation_api_cursor is not None:
                                operation={**operation,'address_validation_api_cursor':address_validation_api_cursor}
                                address_validation_api_cursor=None
                            if action=='web_assert' and searched_store:
                                by,value=step.get('by','text'),step.get('value')
                                if ((by=='text' and value==searched_store[0])
                                        or (by=='css' and value=='.store-address-page__store-name')):
                                    operation={**operation,'search_assertion':searched_store}
                            if reuse_h5_snapshot and action=='web_tap':
                                operation={**operation,'require_address_editor':True}
                            if action=='web_tap' and diagnostics is not None and selected_store and 'store-address-page__card' in step['value']:
                                operation={**operation,'store_lookup':(selected_store,first_api_event)}
                            if action=='web_tap' and map_keyword and 'lp-results' in step['value']:
                                operation={**operation,'map_keyword':map_keyword}
                            if case.get('address_ids'):
                                operation={**operation,'address_test_ids':True}
                            h5_snapshot=None
                            snapshot_signature=None
                            snapshot_page=None
                            readonly_tail=(groupable and action in H5_READ_ONLY_STEPS)
                            reuse_input_sample=(groupable and diagnostics is not None and diagnostics.enabled()
                                                and explorer.platform=='Android'
                                                and action=='web_input' and step.get('value') in
                                                (excel_policy.SEARCH_FIELD,'.lp-search input','#store-address-detail',
                                                 'input[placeholder="请输入省份／州／地区"]',
                                                 'input[placeholder="请输入城市"]',
                                                 'input[placeholder="请输入街道地址及门牌号"]'))
                            if observe_call:
                                operation={**operation,'_observe_location':True}
                            if grouped_web is None:
                                with hybrid_webview.WebView(explorer, discovery_wait=5, reuse_context=reuse_context, origin='case_step') as web:
                                    form_before=web.form_page() if reuse_input_sample else None
                                    evidence=web.perform(operation)
                                    h5_snapshot=settled_h5_sample(web,action,form_before)
                                    if read_only_pair or readonly_tail:snapshot_page=web.form_page()
                            else:
                                form_before=grouped_page if reuse_input_sample else None
                                evidence=grouped_web.perform(operation)
                                if not next_groupable:
                                    h5_snapshot=settled_h5_sample(grouped_web,action,form_before)
                                    if read_only_pair or readonly_tail:snapshot_page=grouped_web.form_page()
                            if observe_call:
                                location_call=evidence.get('location_call')
                            if action=='web_save' and evidence.get('assertion_failed'):
                                raise AssertionError(evidence['reason'])
                            if reuse_input_sample and h5_snapshot is not None:
                                snapshot_signature=automation.signature(nodes)
                            if action=='web_select_storefront_store':
                                storefront_store=evidence
                                log(('按测试数据选中门店：' if step.get('target_store') else '本轮随机选中无门头照的门店：')+automation.redact(evidence['store'],explorer.secrets))
                            if (operation.get('restore_storefront_search') and step.get('text') and
                                    evidence.get('matched') is True and not evidence.get('input_unchanged')):
                                storefront_researched=True
                            if (storefront_researched and action=='web_assert' and
                                    'store-address-view-storefront-photo' in step['value'] and evidence.get('matched') is True):
                                storefront_save_step['web']['storefront_readback']=True
                                log('已重新搜索门店并确认门头照显示。')
                                storefront_researched=False
                            if submits_address:
                                runtime_metrics.emit('address_validation',stage='submit_action_completed')
                            if action=='web_input' and step.get('value')==excel_policy.SEARCH_FIELD:
                                searched_store=(step['text'],search_event_start)
                            if action=='web_input' and step.get('value')=='.lp-search input':
                                map_keyword=step['text']
                            if action=='web_save' and selected_store and evidence.get('saved_address'):
                                saved_address_this_case=evidence['saved_address']
                                recent_addresses[selected_store]=saved_address_this_case
                            if (case.get('address_scenario') and action=='web_observe' and step.get('by')=='xpath'
                                    and step.get('value','').endswith('//*[contains(@class,"store-address-page__address")]')):
                                saved=address_case_execution.address_key(saved_address_this_case)
                                address_texts=evidence.get('texts') or []
                                evidence['saved_address_readback']=bool(evidence.get('address_list') and saved and
                                    any(saved in address_case_execution.address_key(text) for text in address_texts))
                            if case.get('address_scenario') and step.get('value')=='.store-address-page__history-name':
                                if not evidence.get('present') or (evidence.get('actual_text') or '').strip()!=selected_store:
                                    raise CaseBlocked('无法确认修改历史属于用例指定的门店')
                            if (case.get('address_scenario') and step.get('value')=='.store-address-page__new-address'):
                                saved=recent_addresses.get(selected_store)
                                if not saved:raise CaseBlocked('该门店本轮没有已确认的保存地址，无法验证修改历史')
                                latest=next(iter(evidence.get('texts') or []),'')
                                if not latest or address_case_execution.address_key(latest)!=address_case_execution.address_key(saved):
                                    raise AssertionError('修改历史第一条新地址与本轮刚保存的地址不一致')
                                evidence['history_matches_latest_save']=True
                            if grouped_web is None or not next_groupable:
                                verified_signature=(automation.signature(nodes)
                                                    if explorer.platform=='Android' and readonly_tail
                                                    and isinstance(grouped_page,str) and grouped_page==snapshot_page
                                                    and h5_snapshot is not None else None)
                                if grouped_web is not None:
                                    runtime_metrics.emit('webview_group_closed',reason='tap_boundary' if action=='web_tap' else 'group_complete')
                                if action=='web_tap':explorer._webview_context_cache=None
                                web_group.close()
                                grouped_web=grouped_page=None
                                # The following permission check samples diagnostics itself.
                                # Avoid opening ChromeDriver twice across that boundary.
                                defer_location=(observe_call and explorer.platform=='Android'
                                                and options.get('evidence_policy')=='assertions'
                                                and action=='web_tap' and h5_snapshot is None)
                                source,nodes=stable_source(allow_web_dialog=True,h5_snapshot=h5_snapshot,
                                                           defer_h5=defer_location,
                                                           reason='after_h5_step',
                                                           readonly=readonly_tail and isinstance(snapshot_page,str) and bool(snapshot_page),
                                                           previous_signature=verified_signature,
                                                           snapshot_signature=snapshot_signature)
                                proof=capture('case-'+str(case['row'])+'-'+str(len(results))+'-step-'+str(number),source)
                                if not proof and options.get('evidence_policy','screenshots')=='screenshots':raise CaseBlocked('H5 步骤截图未保存')
                                if proof:result['screenshots'].append(proof)
                                h5_snapshot_ready=(options.get('evidence_policy')=='assertions'
                                                      and action in H5_FORM_STEPS|{'web_tap'}
                                                      and not any(n['secure'] for n in nodes)
                                                      and not popup_handler.modal_present(nodes)
                                                      and any('WebView' in node['kind'] for node in nodes))
                                if read_only_pair and h5_snapshot_ready and isinstance(snapshot_page,str) and snapshot_page:
                                    h5_snapshot_page=snapshot_page
                            if action=='web_address_confirm' and evidence.get('dialog_present') is False:
                                step_result={'status':'skipped','note':'弹窗未出现，未点击确认'}
                            elif action=='web_address_confirm' and evidence.get('cancelled_once'):
                                step_result={'status':'pass','note':'远距离弹窗已点击取消'}
                            elif action=='web_address_confirm' and evidence.get('confirmed_once'):
                                step_result={'status':'pass','note':'地址确认弹窗已点击确认'}
                            elif evidence.get('confirmation_pending'):
                                step_result={'status':'review','review_reason':evidence['reason']}
                            elif evidence.get('status')=='failed_or_unconfirmed':
                                step_result={'status':'fail','reason':evidence.get('reason','保存失败或结果未确认')}
                            else:
                                step_result={'status':'observed' if observing and action in ('web_assert','web_assert_input','web_observe') else 'pass'}
                            result['steps'].append({'number':number,'action':action,'web':evidence,**step_result})
                            if action=='web_save' and 'store-address-save-storefront-photo' in step['value']:
                                storefront_save_step=result['steps'][-1]
                                if step_result['status']=='fail':
                                    break
                            continue
                        if case.get('address_ids'):step=address_selectors.for_device(step)
                        if observing and action in ('assert','assert_absent','assert_selected','assert_count','assert_enabled','assert_input','assert_route'):
                            observed_nodes=automation.parse_ui(source,include_disabled=action in ('assert_count','assert_enabled'))
                            found=[n for n in observed_nodes if find_node([n],step,getattr(explorer,'control_aliases',{}))] if action!='assert_route' else []
                            record={'number':number,'action':action,'status':'observed','target':step.get('value'),'present':bool(found),'match_count':len(found)}
                            if found:record['actual_text']='[redacted]' if found[0].get('secure') else automation.redact(found[0].get('label',''),explorer.secrets);record['selected']=found[0].get('selected',False);record['enabled']=found[0].get('enabled',False)
                            if action=='assert_input' and found:
                                record['actual_input']='[redacted]' if found[0].get('secure') else automation.redact(found[0].get('value') or found[0].get('label',''),explorer.secrets)
                                record['input_matches']=not found[0].get('secure') and step.get('text') in (found[0].get('value'),found[0].get('label'))
                            if action=='assert_route':
                                reader=getattr(explorer,'route_reader',None);record['actual_route']=reader.read() if reader else None
                            result['steps'].append(record)
                            log('观察记录：'+str(step.get('value'))+' '+('存在' if found else '不存在')+'，匹配 '+str(len(found))+' 个')
                            continue
                        if action in ('assert_enabled','assert_count'):nodes=automation.parse_ui(source,include_disabled=True)
                        if action=='assert_count':
                            found=[n for n in nodes if find_node([n],step,getattr(explorer,'control_aliases',{}))]
                            found=[n for n in found if not any(m['path'].startswith(n['path']+'/') for m in found if m is not n)]
                            if len(found)!=step['count']:raise AssertionError('控件数量不符：'+step['value']+'，实际 '+str(len(found))+'，预期 '+str(step['count']))
                        measure_native=step.get('by')=='id' and action in ('tap','input','clear','input_local','input_secret','save','dispatch')
                        opens_login_settings=(auth['active'] and measure_native
                                              and action=='tap' and step.get('value')=='login-settings')
                        lookup_started=time.monotonic() if measure_native else None
                        if store_name and number==2 and explorer.platform=='Android':
                            node=locate_store(explorer,nodes,store_name,stable_source,sleep,stopped)
                        else:
                            node=find_node(nodes,step,getattr(explorer,'control_aliases',{}),getattr(explorer,'adapter',None),first_match=observing) if 'value' in step else None
                        preparing_login=(auth['active'] and not observing and number<=len(case['plan']['requires']))
                        if (preparing_login and step==EMPTY_ACCOUNT and node and not input_matches(node,'')
                                and node['id']=='login-account' and node['editable'] and not node['secure']
                                and sum(n['id']=='login-account' for n in nodes)==1):
                            log('登录前置要求账号为空，清空账号并重新检查')
                            cached_page=None
                            eid=explorer.find({'by':'xpath','value':node['path']})
                            explorer.call('POST',explorer.base+'/element/'+eid+'/clear',{})
                            source,nodes=stable_source()
                            accounts=[n for n in nodes if n['id']=='login-account' and n['editable'] and not n['secure']]
                            if len(accounts)!=1 or not input_matches(accounts[0],''):
                                raise AssertionError('清空后未能确认登录账号为空')
                            node=accounts[0]
                        if (node is None and preparing_login
                                and action=='assert'
                                and step.get('by')=='id' and step.get('value') in LOGIN_MODES):
                            target=step['value']
                            button=login_mode_switch(nodes,target)
                            if button:
                                mode=LOGIN_MODES[target]
                                log(f'登录前置条件不符，尝试切换为{mode}')
                                cached_page=None
                                explorer.tap(button)
                                source,nodes=stable_source(native_target=(target,True,'expect_new'))
                                node=find_node(nodes,step,getattr(explorer,'control_aliases',{}),getattr(explorer,'adapter',None))
                                if node is None or any(n['id'] in LOGIN_MODES and n['id']!=target for n in nodes):
                                    raise AssertionError(f'已尝试切换为{mode}，未能确认目标登录方式')
                                log(f'已重新读取页面并确认{mode}')
                        retry_switch=(node is None and auth['active'] and getattr(explorer,'platform',None)=='Android'
                                      and action in ('assert','tap') and step.get('by')=='id'
                                      and step.get('value')=='login-switch-mode')
                        if retry_switch:
                            log('未找到登录方式切换按钮，尝试收起键盘后重新查找 login-switch-mode')
                            hidden=False
                            if isinstance(explorer,automation.Explorer) and getattr(explorer,'device_id',''):
                                from devicecheck.devices.android_visual import AndroidVisual
                                try:hidden=AndroidVisual(explorer).hide_keyboard_if_visible()
                                except (RuntimeError,ValueError):
                                    if stopped():raise
                            if not hidden:login_flow.dismiss_keyboard(explorer)
                        if node is None and (retry_switch or action=='tap' or entry and step.get('value')==entry[0]):
                            source,nodes=stable_source(reason='native_locator_retry',native_target=native_target if retry_switch else None)
                            node=find_node(nodes,step,getattr(explorer,'control_aliases',{}),getattr(explorer,'adapter',None),first_match=observing)
                            if node is None:
                                ids=', '.join(dict.fromkeys(n['id'] for n in nodes if n['id'] and
                                                            n['package']==getattr(explorer,'app_package','')))[:300]
                                log('原生控件刷新后仍未找到：'+automation.redact(step['value'],explorer.secrets)+
                                    '；当前页面控件 ID：'+automation.redact(ids,explorer.secrets))
                                if entry and step['value']==entry[0]:
                                    detail='当前页面缺少业务入口：'+entry[0]
                                    if entry[0]=='mine-deployment-settings':
                                        detail+='，请核对账号角色、呼叫权限和当前场景'
                                    raise CaseEntryMissing(detail)
                        located=time.monotonic() if measure_native else None
                        if action=='assert_enabled':
                            found=[n for n in nodes if find_node([n],step,getattr(explorer,'control_aliases',{}))]
                            if len(found)!=1:raise CaseBlocked('启用状态控件未唯一匹配：'+step['value'])
                            if found[0]['enabled']!=step['enabled']:raise AssertionError('控件启用状态不符：'+step['value'])
                        if action in ('assert','assert_selected') and node is None:
                            reason='未找到预期控件/状态：'+step['value']
                            if auth['active'] and step['value']=='login-password':
                                if any(n['id']=='login-verification-code' for n in nodes) or login_flow.matching(nodes,login_flow.PASSWORD):
                                    reason='当前为验证码登录，预期为密码登录；'+reason
                                    if prepare_password and '全院' in case['precondition']:
                                        reason+='；请核对本机账号是否为全院账号及切换限制'
                                elif login_flow.password_field(nodes):
                                    reason='已识别密码输入框，但控件 ID 未匹配 login-password'
                            if account and action=='assert' and replayable_entry_step({**step,'action':'tap'}):
                                raise CaseEntryMissing(reason)
                            raise AssertionError(reason)
                        if number==len(plan_steps) and case.get('vertical_order'):
                            order=case['vertical_order']
                            result['vertical_order']={'ids':list(order),'center_y':verify_vertical_order(nodes,order)}
                        if action=='assert_absent' and node is not None:raise AssertionError('出现了预期不存在的控件：'+step['value'])
                        if action=='assert_route':
                            reader=getattr(explorer,'route_reader',None)
                            if not reader:raise CaseBlocked('缺少路由观察器，不能确认进入预期页面')
                            if reader.read()!=step['value']:raise AssertionError('未进入预期路由：'+step['value'])
                        if action=='assert_input':
                            if not node or node['secure']:raise CaseBlocked('未定位到可验证的普通输入框')
                            if not input_matches(node,step['text']):raise AssertionError('输入框实际内容与测试值不一致')
                        api_result=None
                        field_target=None
                        if action in ('tap','input','clear','input_local','input_secret','save','dispatch'):
                            if node is None:
                                error_type=CaseEntryMissing if action=='tap' else CaseBlocked
                                raise error_type('未找到操作控件：'+step['value'])
                            if node['secure'] and action not in ('clear','input_local','input_secret'):raise CaseBlocked('密码字段需使用本机登录测试输入动作')
                            if node['secure'] and not auth['active']:raise CaseBlocked('普通业务用例不能访问密码字段')
                            if action=='input_local' and step['text']=='password' and not node['secure']:raise CaseBlocked('本机密码仅输入系统标记的密码框')
                            blocked=any(word and word in (node['label']+' '+node['id']).casefold() for word in automation.DEFAULT_SKIP.split(','))
                            if action=='dispatch' and options.get('call_acceptance')!='backend_only':raise CaseBlocked('本轮未启用后台呼叫下发验收，未点击呼叫')
                            if action=='dispatch' and re.search(r'删除|注销|支付|取消任务|强制取消|delete|logout|pay|cancel task',node['label'],re.I):raise CaseBlocked('呼叫下发流程不执行删除、支付或取消任务')
                            consent=auth['active'] and action=='tap' and bool(re.fullmatch(r'同意(?:并继续|并登录)?|不同意|取消|登录|登录/注册|下一步|agree(?: and (?:continue|login))?|disagree|cancel|log in|login|sign in|next',node['label'].strip(),re.I))
                            if blocked and not consent and action!='dispatch' and not (action=='save' and re.fullmatch(r'保存|提交|确认|完成|save|submit|confirm|done',node['label'].strip(),re.I)):raise CaseBlocked('该操作涉及删除或设备控制，需要专用测试流程：'+step['value'])
                            if action in ('save','dispatch'):
                                probe=getattr(explorer,'http_probe',None)
                                if not probe:raise CaseBlocked('当前测试包没有接口观察器，请重新从源码构建')
                                if step['api']['path'] not in probe.manifest['paths']:raise CaseBlocked('保存接口未在源码观察范围内，未点击保存')
                                http_probe.safe_fields(list(step['api'].get('equals',{})))
                                if set(step['api'].get('equals',{}))-set(probe.manifest['response_fields']):raise CaseBlocked('响应字段未加入本次构建的观察范围，未点击保存')
                                marker=probe.mark();explorer.tap(node)
                                if measure_native:
                                    native_id_timing=runtime_metrics.id_action([step['value']],action,lookup_started,located)
                                until=min(budget_deadline,time.monotonic()+float(step['api'].get('timeout',20)))
                                while time.monotonic()<until:
                                    if stopped():raise CaseBlocked('用户停止')
                                    api_result=probe.check(marker,step['api'])
                                    if api_result:break
                                    sleep(.5)
                                if api_result is None:
                                    if action=='save':raise save_outcomes.OutcomeUnconfirmed('已点击保存，未收到对应接口响应，请核对后台是否保存成功')
                                    raise AssertionError('点击后未收到本次操作对应的接口响应')
                                if action=='dispatch':
                                    shape=api_result.get('request_shape')
                                    if not isinstance(shape,dict) or not shape.get('storeId') or not shape.get('sceneCode') or not (shape.get('targetPointId') or shape.get('multiPointCount',0)>0):raise CaseBlocked('呼叫接口已返回，但缺少本次目标点位与场景参数的观察证据，不能完整验收')
                            elif opens_login_settings:
                                login_flow.open_login_settings(explorer)
                            elif action=='tap':explorer.tap(node)
                            else:
                                text='' if action=='clear' else getattr(explorer,'test_credentials',{}).get(step['text'],'') if action=='input_local' else step['text']
                                if action=='input_local' and not text:raise CaseBlocked('本机测试账号或密码未配置')
                                if action in ('input_local','input_secret') and text:
                                    explorer.secrets=list(dict.fromkeys(list(explorer.secrets)+[text]))
                                # Android type() focuses by bounds and resolves the element again
                                # after focus. Clear and coordinate-free inputs still need an ID.
                                focus_first=((action!='clear' or step.get('value')=='staff-login-nickname' and node['editable']) and isinstance(explorer,automation.Explorer)
                                             and explorer.platform=='Android' and node.get('bounds'))
                                eid=None if focus_first else explorer.find({'by':'xpath','value':node['path']})
                                if (action in ('input','input_local','clear') and step.get('by')=='id'
                                        and focus_first and not observing and node['editable']
                                        and node['id'] and node['id']==step.get('value')
                                        and not any(n['secure'] or 'WebView' in n['kind'] for n in nodes)):
                                    # Only a boolean match leaves the local readiness check.
                                    field_target=(node['id'],auth['active'],'field_value',
                                                  lambda field,value=text:input_matches(field,value))
                                    explorer.type(eid,text,node,verify_after=True)
                                elif action=='clear' and focus_first:
                                    explorer.type(None,'',node)
                                elif action=='clear':explorer.call('POST',explorer.base+'/element/'+eid+'/clear',{})
                                else:explorer.type(eid,text,node)
                            if measure_native and action not in ('save','dispatch'):
                                native_id_timing=runtime_metrics.id_action([step['value']],action,lookup_started,located)
                        elif action=='back':
                            if back_saves():raise CaseBlocked('源码显示返回会保存数据，需使用 save 步骤绑定接口')
                            explorer.back(nodes)
                        elif action=='scroll':
                            for _ in range(step.get('times',1)):
                                if stopped():raise CaseBlocked('Stopped')
                                explorer.scroll()
                        elif action=='wait':sleep(float(step.get('seconds',1)))
                        checks_registration=(action=='tap' and step.get('value') in ('register-robot-next','staff-login-next')
                                             and number<len(plan_steps)
                                             and plan_steps[number]['action'] in ('assert_registration_info','assert_staff_machine_info','assert_staff_nickname_required'))
                        if opens_login_settings:
                            source=login_flow.wait_login_settings(explorer,sleep)
                            nodes=automation.parse_ui(source)
                        elif not checks_registration and (
                            options.get('evidence_policy','screenshots')!='assertions'
                            or action not in ('assert','assert_absent','assert_selected',
                                              'assert_enabled','assert_count','assert_input','assert_route')
                        ):
                            # A newly visible login field confirms a mode transition.
                            # The next assertion still checks a fresh tree independently.
                            expected=field_target
                            if (auth['active'] and action=='tap' and step.get('by')=='id'
                                    and step.get('value')=='login-switch-mode' and number<len(plan_steps)):
                                following=plan_steps[number]
                                key=following.get('value','')
                                if (following['action']=='assert' and following.get('by')=='id'
                                        and key in ('login-password','login-verification-code')
                                        and not any(n['id']==key for n in nodes)):
                                    expected=(key,True,'expect_new')
                            elif (action=='tap' and not observing
                                  and getattr(explorer,'platform',None)=='Android'
                                  and number<len(plan_steps) and not any(
                                      n['secure'] or 'WebView' in n['kind'] for n in nodes)):
                                following=plan_steps[number]
                                key=following.get('value')
                                locator=following.get('by','label')
                                if (locator in ('id','label') and key
                                        and following['action'] in ('tap','assert')
                                        and not any(n[locator]==key for n in nodes)):
                                    prefix='next_label_' if locator=='label' else 'next_'
                                    expected=(key,auth['active'],prefix+following['action'])
                                elif following['action'] in hybrid_webview.WEB_ACTIONS and not auth['active']:
                                    expected=('',False,'next_web')
                            next_action=plan_steps[number]['action'] if number<len(plan_steps) else None
                            defer_location=(getattr(explorer,'platform',None)=='Android' and not auth['active']
                                            and action=='tap' and step.get('value')=='store-address-manage'
                                            and next_action=='assert_location_prompt'
                                            and options.get('evidence_policy')=='assertions')
                            source,nodes=stable_source(native_target=expected,defer_h5=defer_location)
                        if store_name and number==2 and explorer.platform=='Android':
                            for _ in range(2):
                                if any(n['id']=='robots-tab' for n in nodes):break
                                if stopped() or store_opened(nodes,store_name):break
                                sleep(.3)
                                source,nodes=stable_source()
                            if not store_opened(nodes,store_name):
                                raise AssertionError('门店点击后未确认目标详情页：'+store_name+'，停止后续操作')
                        name='case-'+str(case['row'])+'-'+str(len(results))+'-step-'+str(number)
                        login_capture=getattr(explorer,'capture_login_page',None)
                        if auth['active'] and action=='screenshot':
                            proof=login_capture(name) if callable(login_capture) else None
                            if not proof:raise CaseBlocked('无法保存当前登录页的脱敏截图')
                        else:
                            proof=None if auth['active'] else capture(name,source)
                        if not proof and not auth['active'] and options.get('evidence_policy','screenshots')=='screenshots':raise CaseBlocked('当前步骤截图未能保存，不能作为完整用例通过')
                        if proof:result['screenshots'].append(proof)
                        result['steps'].append({'number':number,'action':action,'status':'pass',**({'api':api_result} if api_result else {}),**({'acceptance':'backend_task_accepted_only','robot_motion_verified':False} if action=='dispatch' else {})})
                    except Exception as error:
                        explorer._webview_context_cache=None
                        if (isinstance(error,hybrid_webview.DOMTargetMissing) and selected_store and
                                'store-address-page__card' in step.get('value','') and diagnostics is not None and
                                address_case_execution.store_query_was_empty(diagnostics.result['api_events'][first_api_event:],selected_store)):
                            empty_store_queries[selected_store]=time.monotonic()+600
                            runtime_metrics.emit('store_query_confirmed',outcome='empty')
                            reason='当前账号查询门店 '+selected_store+' 成功，但返回 0 条，无法进入用例指定门店'
                            result['steps'].append({'number':number,'action':step['action'],'status':'blocked','reason':reason})
                            raise CaseStoreUnavailable(reason) from error
                        if isinstance(error,AssertionError) and step['action'] in ('save','web_save'):
                            if step['action']=='save':save_outcomes.record(explorer,error)
                            result['steps'].append({'number':number,'action':step['action'],'status':'fail',
                                                    'reason':automation.redact(error,explorer.secrets)[:500]})
                            raise
                        if step['action'] not in ('save','web_save') or stopped() or isinstance(error,hybrid_webview.WebViewContextTimeout):
                            result['steps'].append({'number':number,'action':step['action'],
                                                    'status':'fail' if isinstance(error,AssertionError) else 'blocked',
                                                    'reason':automation.redact(error,explorer.secrets)[:500]})
                            raise
                        failure=save_outcomes.record(explorer,error)
                        outcome=({'status':'review','review_reason':failure['reason']} if failure.get('confirmation_pending')
                                 else {'status':'fail','reason':failure['reason']})
                        result['steps'].append({'number':number,'action':step['action'],'save':failure,**outcome})
                        continue
                    finally:
                        if result['steps'] and result['steps'][-1]['number']==number:
                            elapsed=round((time.monotonic()-step_started)*1000)
                            item=result['steps'][-1]
                            item['elapsed_ms']=elapsed
                            id_timing=native_id_timing or item.get('web',{}).get('id_action_timing')
                            if id_timing:
                                item['id_action_timing']=id_timing
                                ids=', '.join(id_timing['ids'])
                                log(f"步骤 {number} ID {ids} 定位到触发 {id_timing['total_ms']:.2f} ms"
                                    f"（查找 {id_timing['lookup_ms']:.2f} ms，触发 {id_timing['trigger_ms']:.2f} ms）")
                            if step['action'] in ('input','web_input'):
                                log(f'输入步骤 {number} 耗时 {elapsed/1000:.2f} 秒（含操作与检查）')
                location_observed=('定位冒烟' in case['title'] and observing and
                                   any(item.get('web',{}).get('selector')=='.lp-map-area' and
                                       item['web'].get('has_data') for item in result['steps']))
                if location_observed:
                    result.update(result='pass',status='流程执行成功',reason='已观察到地图，实际定位精度待复核')
                elif case.get('partial_reason'):
                    result.update(result='blocked',status='步骤不完整',reason=case_outcomes.PARTIAL+'：'+case['partial_reason'])
                elif observing:result.update(result='pass',status='流程执行成功',reason='已按计划走完操作流程')
                else:result.update(result='pass',status='已执行',reason='步骤与显式预期断言全部通过')
                if storefront_save_step and storefront_save_step['status']=='fail':
                    result.update(result='fail',status='执行受阻',reason=storefront_save_step['reason'])
                elif any(item.get('status')=='fail' for item in result['steps']):result.update(result='fail',status='保存失败，后续已继续',reason='保存失败或结果未确认，已记录并执行后续步骤')
                previous_address_list=(result['result']=='pass' and bool(excel_policy.address_list_steps(case))
                                       and not options.get('start_from_current'))
            except Exception as error:
                recover_registration=isinstance(error,RegistrationRejected)
                missing_entry=(isinstance(error,(CaseEntryMissing,CaseStoreUnavailable))
                               or isinstance(error,hybrid_webview.DOMTargetMissing) and step_number
                               and (plan_steps[step_number-1]['action'] in ('web_tap','web_assert')
                                    or plan_steps[step_number-1]['action']=='web_input'
                                    and replayable_entry_step(plan_steps[step_number-1])))
                # A missing target has not been acted on. A login page can also
                # appear after an action, so include that step in the replay check.
                prefix_end=step_number if login_page_blocked else max(0,step_number-1)
                if login_page_blocked:
                    bound_account_confirmed=False
                retry_account=(can_retry_account and not bound_account_confirmed and not stopped() and time.monotonic()<budget_deadline
                               and (login_page_blocked or missing_entry or isinstance(error,CaseStartPageEmpty))
                               and all(map(replayable_entry_step,plan_steps[:prefix_end])))
                if (entry and isinstance(error,CaseEntryMissing) and step_number and
                        plan_steps[step_number-1].get('value')==entry[0] and not retry_account and not bound_account_confirmed and not stopped()
                        and any(n['id'] in ('home-tab','mine-tab') for n in nodes)):
                    unavailable_entries[entry]=str(error)
                if recover_registration:
                    result.update(result='blocked',status='执行受阻',reason=automation.redact(error,explorer.secrets)[:500])
                elif bound_account_confirmed and missing_entry and not isinstance(error,CaseStoreUnavailable) and not stopped():
                    result.update(result='fail',status='断言失败',
                                  reason='已确认使用绑定账号，'+automation.redact(error,explorer.secrets)[:500])
                elif isinstance(error,AssertionError):
                    is_precondition=len(result['steps'])<=len(case['plan']['requires'])
                    reason=automation.redact(error,explorer.secrets)
                    if is_precondition and len(result['steps'])==1:
                        reason+='（恢复首页后未通过前置断言：该文案若只在导航后才出现，说明计划缺少从首页出发的导航步骤，需重新匹配自动化步骤）'
                    probe=getattr(explorer,'http_probe',None);event=getattr(probe,'last_event',None) if probe else None
                    if event:reason+=api_note(event)
                    result.update(status='前置条件不满足' if is_precondition else '断言失败',reason=reason)
                else:
                    reason=automation.redact(error,explorer.secrets)[:500]
                    probe=getattr(explorer,'http_probe',None);event=getattr(probe,'last_event',None) if probe else None
                    if event:reason+=api_note(event)
                    result.update(status='已停止' if stopped() else '执行受阻',reason=reason[:600])
                    if (isinstance(error,(CasePermissionEvidenceUnavailable,CaseStoreUnavailable,hybrid_webview.StorefrontUnsupported,hybrid_webview.AddressValidationIncomplete,hybrid_webview.WebViewContextTimeout)) or isinstance(error,CaseEnvironmentBlocked) and not result['steps']
                            or entry and isinstance(error,CaseEntryMissing) and entry in unavailable_entries
                            or isinstance(getattr(explorer,'login_recovery_terminal',None),str)) and not stopped():
                        result['result']='blocked'
            finally:
                media_cleanup.close()
                try:web_group.close()
                except Exception as error:
                    result.update(result='fail',status='执行受阻',
                                  reason='无法恢复原生上下文：'+automation.redact(error,explorer.secrets)[:500])
                    retry_account=False
            if retry_account:
                log('当前会话的用例入口不可用，使用模块关联账号重试。')
                invalidate=getattr(prepare,'invalidate',None)
                if callable(invalidate):invalidate()
                pending.appendleft((case,True))
                empty_store_queries.clear()
                recent_addresses.clear()
                previous_address_list=False
                incomplete_web=False
                restart_unready=False
                continue
            if result['steps']:
                incomplete_web=(result['result']!='pass' and
                                any(item['action'] in hybrid_webview.WEB_ACTIONS for item in result['steps']))
            result['review_items']=[]
            if result.get('reason')=='已观察到地图，实际定位精度待复核':
                result['review_items'].append({'reason':'缺少真机实际位置的可信基准，无法核验定位偏差是否在 100 米内'})
            completed={item['number']:item for item in result['steps']}
            result['pending_steps']=[]
            map_selection=any(step['action']=='web_drag' and step.get('pick_end') for step in plan_steps)
            empty_keywords=excel_policy.empty_search_keywords(case['steps'],case['expected']) if observing else set()
            search_keyword=None
            for number,step in enumerate(plan_steps,1):
                if step['action']=='web_input' and step.get('value')==excel_policy.SEARCH_FIELD:
                    search_keyword=step['text']
                target=automation.redact(step.get('value',''),explorer.secrets) if not auth['active'] else ''
                item=completed.get(number)
                if item is None:
                    result['pending_steps'].append({'number':number,'action':step['action'],'target':target,'status':'not_run'})
                    continue
                if target:item.setdefault('target',target)
                if item['status']=='review':
                    result['review_items'].append({'number':number,'target':target,'reason':item['review_reason']})
                    continue
                if not observing or item['status']!='observed':continue
                web=item.get('web',{})
                if item.get('executed') is False:
                    item['status']='skipped'
                    continue
                issue=''
                if step['action']=='web_assert':
                    if not web.get('present'):issue='未观察到预期页面元素'
                    elif step.get('text') and step['text'] not in (web.get('actual_text') or ''):issue='页面文字与预期不一致'
                elif step['action']=='web_assert_input':
                    if not web.get('present') or web.get('actual_value')!=step['text']:issue='输入框未找到或回显与预期不一致'
                elif step['action']=='assert_input' and not item.get('input_matches'):
                    issue='输入框未找到或回显与预期不一致'
                elif step['action']=='assert_route' and item.get('actual_route')!=step['value']:
                    issue='无法确认当前路由与预期一致'
                elif step['action']=='assert_absent' and item.get('present'):
                    issue='实际观察到预期应隐藏的控件'
                elif step['action'] in ('assert','assert_selected','assert_enabled','assert_count'):
                    if not item.get('present') and not (step['action']=='assert_count' and step.get('count')==0):
                        issue='未观察到预期控件'
                    elif step['action']=='assert_selected' and not item.get('selected'):issue='未确认控件已选中'
                    elif step['action']=='assert_enabled' and item.get('enabled')!=step['enabled']:issue='控件启用状态与预期不一致'
                    elif step['action']=='assert_count' and item.get('match_count')!=step['count']:issue='控件数量与预期不一致'
                elif step['action']=='web_observe':
                    if web.get('history_matches_latest_save'):
                        item.update(status='pass',note='修改历史第一条为本轮刚保存的地址')
                    elif web.get('saved_address_readback'):
                        item.update(status='pass',note='列表读回地址与本轮保存请求一致')
                    elif 'saved_address_readback' in web:
                        issue='未能确认列表地址与本轮保存请求一致'
                    elif map_selection and number==len(plan_steps):
                        issue='核对保存后回读的地址与地图实际落点及坐标是否一致'
                    elif web.get('status')=='unavailable':
                        issue='页面观察未取得证据：'+str(web.get('selector_error','原因未知'))
                    elif (search_keyword in empty_keywords and step.get('by')=='css'
                          and step.get('value')=='article.store-address-page__card'
                          and web.get('address_list') is True and web.get('match_count')==0):
                        item.update(status='pass',note='列表为空，符合本次搜索预期')
                    elif step.get('by') and not map_selection:
                        issue='核对实际观察内容是否满足原预期：'+automation.redact(case['expected'],explorer.secrets)[:240]
                if issue:
                    item.update(status='review',review_reason=issue)
                    result['review_items'].append({'number':number,'target':target,'reason':issue})
                elif item['status']=='observed' and step['action'] not in ('record','web_observe'):
                    item['status']='pass'
            if case.get('address_scenario'):
                title=case['title']
                if '2.4km' in title or title in (address_case_execution.FAR_TITLE,address_case_execution.CANCEL_TITLE,address_case_execution.MAP_DRAG_TITLE):
                    result['review_items'].append({'reason':'实际距离或拖动落点坐标无法核验，已按用例执行可操作步骤'})
                if ('2.4km' in title or title==address_case_execution.NO_COORDS_TITLE) and any(
                        item.get('web',{}).get('confirmed_once') for item in result['steps']):
                    result['review_items'].append({'reason':'原用例预期不出现弹窗，本轮实际出现并已按默认规则确认；需核验测试前置状态'})
                if title==address_case_execution.NO_COORDS_TITLE:
                    result['review_items'].append({'reason':'原地址是否无经纬度和历史是否新增一条仍需复核；保存及地址回读结果见步骤明细'})
                if title==address_case_execution.CANCEL_TITLE:
                    result['review_items'].append({'reason':'已记录取消动作，未核验历史条数及后台写入'})
                if any(term in title for term in ('落库','其余三类地址','海外门店')):
                    result['review_items'].append({'reason':'已按原用例门店和选点执行，后台落库或其他地址基线需只读查询复核'})
            if observing and re.search(r'角色|管理员|权限|内部用户|指定账号',case['title']):
                result['review_items'].append({'reason':'使用当前登录账号，需核对原用例要求的账号角色、权限或门店绑定范围'})
            if result['result']=='pass' and result['review_items']:
                result.update(status='流程执行成功，有待复核项',reason='已走完计划步骤，待复核项见明细')
            probe=getattr(explorer,'http_probe',None)
            if probe and getattr(probe,'last_event',None):result['last_observed_api']=probe.last_event
            if (result['result'] in ('fail','blocked') and not stopped() and
                    (login_page_blocked or auth['active'])):
                login_capture=getattr(explorer,'capture_login_page',None)
                if callable(login_capture):
                    try:
                        proof=login_capture('case-'+str(len(results))+'-login-failure')
                        if proof:result['screenshots'].append(proof)
                    except Exception:pass
            elif (result['result'] in ('fail','blocked') and not stopped() and not auth['active']
                    and not cached_entry
                    and not (blank_start_unready and not result['steps'])
                    and not login_already_reported
                    and not getattr(explorer,'webview_context_failure',None)
                    and not reused_empty and not isinstance(getattr(explorer,'login_recovery_terminal',None),str)):
                try:
                    source,nodes=stable_source();proof=capture('case-'+str(len(results))+'-failure',source)
                    if proof:result['screenshots'].append(proof)
                except Exception:pass
        if auth['active']:result['evidence_policy']='登录测试保存动作与断言结果，登录页截图均脱敏'
        failure = getattr(explorer, 'driver_failure', None)
        if isinstance(failure, str) and failure and not driver_failure:
            result.update(result='blocked',status='执行受阻',reason=failure)
        case_outcomes.classify(result)
        results.append(result)
        log('用例结果 '+case['id']+'：'+result['result']+' / '+result['status']+' · '+result['reason'])
        progress(results)
        if callable(report_step):report_step('',0,0)
        if recover_registration and pending and not stopped() and time.monotonic()<budget_deadline:
            log('注册受阻，重新打开 App 恢复起点，不重复提交当前机编。')
            try:
                reopen()
                explorer._webview_context_cache=None
                incomplete_web=False
                invalidate=getattr(prepare,'invalidate',None)
                if callable(invalidate):invalidate()
            except RuntimeError as error:
                log('重开未完成，下一条重新核验起点：'+automation.redact(error,explorer.secrets)[:160])
    return results
