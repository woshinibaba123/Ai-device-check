"""Explicitly authorized Keenon onboarding and login controls."""
import re
import time

class LoginRecoveryRequired(RuntimeError):
    """A login surface was observed; business actions must pause."""


def is_login_page(nodes, package=''):
    """Require a login-specific control plus an editable field in the tested app."""
    scoped=[n for n in nodes if not package or not n.get('package') or n.get('package')==package]
    labels={normalized(n.get('label','')) for n in scoped}
    editable=any(n.get('editable') for n in scoped)
    login_markers=PASSWORD|{'登录','登入','login','sign in','验证码登录','login by verify','密码登录'}
    return merged_login_page(scoped) or editable and bool(labels & login_markers)


def merged_login_page(nodes):
    ids={n.get('id','').rsplit('/',1)[-1] for n in nodes}
    return ('login-settings' in ids and 'login-account' in ids
            and 'login-config-confirm' not in ids
            and any(n['editable'] for n in nodes))


def install_session_recovery(explorer, config, sleep, on_recovery=None):
    """Shared native observation gate used by every business runner."""
    from devicecheck.automation.automation import parse_ui, LoginBlocked
    source=explorer.source
    state={'active':False,'attempts':0}
    explorer.login_recovery_terminal=None
    def terminal(reason):
        explorer.login_recovery_terminal=reason
        raise LoginBlocked(reason)
    def recover():
        if getattr(explorer,'login_recovery_terminal',None):terminal(explorer.login_recovery_terminal)
        if state['active']:raise LoginBlocked('登录恢复正在执行，禁止重复进入')
        if not config.get('account'):terminal('恢复登录缺少原测试账号配置')
        if state['attempts']>=2:terminal('本次任务登录恢复已达两次，登录状态持续失效')
        state['attempts']+=1;state['active']=True
        explorer.log('检测到未登录，使用原测试账号的内置登录流程恢复。')
        try:
            result=recover_saved_session(explorer,config,sleep)
            if on_recovery:on_recovery({'status':'confirmed','attempt':state['attempts']})
            return result
        finally:state['active']=False
    def guarded_source():
        xml=source()
        if state['active'] or not is_login_page(parse_ui(xml),getattr(explorer,'app_package','')):return xml
        recover()
        fresh=source()
        if is_login_page(parse_ui(fresh),getattr(explorer,'app_package','')):
            raise LoginBlocked('内置登录结束后仍处于登录页，未继续业务操作')
        return fresh
    explorer.source=guarded_source
    explorer.recover_login=recover


def recover_saved_session(explorer, config, sleep):
    from devicecheck.auth import login_credential_store
    from devicecheck.automation.automation import LoginBlocked
    login=dict(config)
    if not login.get('account'):raise LoginBlocked('恢复登录缺少原测试账号配置')
    if not login.get('password'):
        login['password']=login_credential_store.read(login['account'])
    if not login.get('password'):raise LoginBlocked('原测试账号未保存密码，无法恢复登录')
    login['enabled']=True
    if getattr(explorer,'login_probe',None) is None:
        login['verification']='ui'
        if not login.get('success',{}).get('value','').strip() and login.get('flow')=='keenon_china':
            login['success']={'by':'builtin_home','value':'keenon_root_navigation'}
        explorer.log('当前应用无登录接口观察器，恢复登录改用登录后页面状态核验。')
    explorer.secrets=list(explorer.secrets)+[login['account'],login['password']]
    explorer.native_context()
    explorer.prefer_webview=False
    explorer._active_webview_context=None
    result=explorer.login(login)
    if result.get('status')!='confirmed':raise LoginBlocked('内置流程未确认登录恢复，未继续业务操作')
    wait_post_login(explorer,sleep)
    return {'status':'confirmed','confirmation':result.get('confirmation','builtin_login')}


AGREE={'同意并继续','继续并同意','agree and continue','agree & continue'}
PASSWORD={'账号密码登录','帐号密码登录','密码登录','password login','log in with password','account password login','login by pwd'}
NEXT={'下一步','next'}
CHINA={'中国','中国大陆','china','china mainland','mainland china','china (cn)','中国 (cn)'}

def normalized(text):
    # Flutter appends a tab position to the visible footer label.
    text=re.sub(r'\s*Tab\s+\d+\s+of\s+\d+\s*$','',text.strip(),flags=re.I)
    return re.sub(r'\s+',' ',text).lower()

def matching(nodes, labels):
    matches=[n for n in nodes if normalized(n['label']) in labels]
    # Semantics scopes can expose both a button and its text child. parse_ui
    # copies the child's label onto an unlabeled actionable parent; these are
    # one physical control, not two equally named buttons.
    actionable=[n for n in matches if n.get('clickable')]
    def descendant(child,parent):
        return bool(parent.get('path')) and child.get('path','').startswith(parent['path']+'/')
    result=[]
    for node in matches:
        same=[other for other in actionable if other is not node and normalized(other['label'])==normalized(node['label'])]
        if node.get('clickable'):
            if any(descendant(other,node) for other in same):continue
        elif any(descendant(node,other) or descendant(other,node) for other in same):continue
        result.append(node)
    return result


def ui_confirmation(explorer,selector,nodes=None):
    """UI proof only; no source observer, screenshot or input-content export."""
    from devicecheck.automation.automation import parse_ui
    if nodes is None:nodes=parse_ui(explorer.source())
    if login_store_picker(nodes):return None
    if password_field(nodes):return None
    if sum(n['editable'] for n in nodes)>=2 and (matching(nodes,PASSWORD) or matching(nodes,PASSWORD_MODE_SWITCH)):return None
    by=selector.get('by','accessibility id');value=selector.get('value','').strip()
    if by=='builtin_home':
        from devicecheck.automation.automation import has_controls, startup_screen
        package=getattr(explorer,'app_package','')
        scoped=[n for n in nodes if not package or n.get('package')==package]
        if is_login_page(scoped) or startup_screen(scoped):return None
        if any(login_store_prompt(n) or n['id'].rsplit('/',1)[-1].startswith('login-') for n in scoped):return None
        if matching(scoped,{'登录','登 录','登入','登錄','login','log in','sign in',
                            '同意并登录','同意并登陆','agree and log in','agree and login','agree and sign in'}):
            return None
        controls=tuple((n['path'],n['kind'],n['id']) for n in scoped
                       if not n['editable'] and has_controls([n]))
        return ('builtin_home',controls) if controls else None

    if by in ('accessibility id','label'):found=matching(nodes,{normalized(value)})
    elif by=='id':found=[n for n in nodes if n['id']==value or value.startswith('flutter.') and n['id'].endswith('/'+value)]
    elif by=='xpath':found=[n for n in nodes if n['path']==value]
    elif by=='target':
        from devicecheck.devices import app_adapter
        try:found=[app_adapter.resolve(nodes,value,getattr(explorer,'adapter',None))]
        except RuntimeError:return None
    else:raise ValueError('不支持的登录成功标识定位方式')
    if len(found)!=1 or found[0]['editable']:return None
    return (found[0].get('id',''),found[0]['path'],found[0]['kind'])

def prepare(explorer):
    from devicecheck.automation.automation import parse_ui, LoginBlocked
    deadline=time.monotonic()+90
    country_open=False; country_open_since=0; searched=False; country_selected=False; taps=0
    unrecognized_since=None
    while time.monotonic()<deadline and taps<20:
        if explorer.stopped():raise LoginBlocked('登录前流程已停止。')
        nodes=parse_ui(explorer.wait_ui())
        if close_release_notice(explorer,nodes):
            taps+=1;time.sleep(.5);continue
        fields=[n for n in nodes if n['editable']]
        if merged_login_page(nodes):
            explorer.log('已进入合并登录页，使用页面当前的国家、地区和数据中心配置。')
            return
        if password_field(nodes):
            explorer.log('已进入账号密码登录页。')
            return
        if len(fields)>=2 and matching(nodes,PASSWORD):
            explorer.log('已到达登录页；此版本需先输入账号，才能判断并切换密码登录。')
            return
        target=None
        for labels, message in [(AGREE,'自动同意并继续。'),(PASSWORD,'自动切换账号密码登录。')]:
            found=matching(nodes,labels)
            if len(found)==1:
                target=found[0];explorer.log(message);break
        if target is None and country_open:
            found=matching(nodes,CHINA)
            if found:
                target=next((n for n in found if n['clickable']),found[-1])
                country_open=False;country_selected=True
                explorer.log('选择中国，保留 App 自动匹配的数据中心。')
            elif fields and not searched:
                explorer.type(explorer.find({'by':'xpath','value':fields[0]['path']}),'China',fields[0])
                searched=True;time.sleep(.5);continue
            else:
                if time.monotonic()-country_open_since<20:
                    time.sleep(.7);continue
                raise LoginBlocked('国家列表等待 20 秒后仍未识别中国；未修改数据中心。')
        if target is None:
            next_buttons=matching(nodes,NEXT)
            is_config=any(normalized(n['label']) in {'国家或区域','国家或地区','country or region','country/region','data center','数据中心'} for n in nodes)
            if is_config and next_buttons:
                china=matching(nodes,CHINA)
                if not country_selected:
                    # First placeholder belongs to country; data center is never selected directly.
                    choices=matching(nodes,{'请选择','please select','select'})
                    if choices:
                        target=choices[0];country_open=True;country_open_since=time.monotonic()
                        explorer.log('打开国家或地区选择。')
                    elif china:
                        country_selected=True
                    else:
                        raise LoginBlocked('国家尚未确认中国，未继续；请检查国家选择控件。')
                if target is None and country_selected:
                    if matching(nodes,{'请选择','please select','select'}):
                        time.sleep(.5);continue
                    target=next_buttons[0];explorer.log('点击下一步。')
        if target is None:
            now=time.monotonic()
            dialog=next((n for n in nodes if n['clickable'] and normalized(n['label']) in {'ok','got it','确定','知道了','我知道了','以后再说','稍后','later','dismiss',"don't show again","dont show again"}),None)
            if dialog:
                explorer.log('关闭系统弹窗：'+(dialog['label'][:30] or dialog['kind']))
                explorer.tap(dialog);taps+=1;time.sleep(.7);continue
            if unrecognized_since is None: unrecognized_since=now
            if now-unrecognized_since<10:
                time.sleep(1);continue
            raise LoginBlocked('未识别到预设登录前页面；未继续点击。请检查 App 版本或使用自定义流程。')
        unrecognized_since=None
        explorer.tap(target);taps+=1;time.sleep(.7)
    raise LoginBlocked('登录前流程超过时间或操作次数上限。')

def agree_checkbox(explorer):
    from devicecheck.automation.automation import parse_ui, LoginBlocked
    def visible_boxes():
        return [node for node in parse_ui(explorer.source(), include_disabled=True)
                if 'CheckBox' in node['kind'] or node['kind']=='XCUIElementTypeSwitch']

    boxes=visible_boxes()
    if len(boxes)>1:raise LoginBlocked('登录页存在多个勾选框，无法确认协议勾选框。')
    if not boxes or boxes[0]['checked']:
        return
    if not boxes[0]['enabled']:
        raise LoginBlocked('登录协议勾选框不可用。')
    explorer.tap(boxes[0])
    for attempt in range(4):
        if attempt:
            time.sleep(.4)
        boxes=visible_boxes()
        if len(boxes)==1 and boxes[0]['checked']:
            explorer.log('已确认登录协议勾选。')
            return
    raise LoginBlocked('点击登录协议后未确认勾选状态。')


def agree_dialog(explorer):
    from devicecheck.automation.automation import parse_ui
    nodes=parse_ui(explorer.source())
    buttons=matching(nodes,{'同意并登录','同意并登陆','agree and log in','agree and login','agree and sign in'})
    if len(buttons)==1:explorer.tap(buttons[0]);explorer.log('确认同意并登录。')


ONBOARDING_LABELS={'skip','agree with','同意','允许','next','got it','确定','知道了','我知道了','以后再说','关闭','close','取消','cancel','暂不','稍后','later','跳过'}

def onboarding_present(nodes):
    from devicecheck.automation import popup_handler
    labels={n['label'].strip().casefold() for n in nodes}
    return bool(labels & popup_handler.TUTORIAL_LABELS or labels & {'skip','跳过','スキップ'} or popup_handler.privacy_update_target(nodes))


def dismiss_onboarding(explorer):
    """登录成功后依次关闭引导轮播、隐私更新弹窗、气泡提示；绝不点击不同意/退出。"""
    from devicecheck.automation.automation import parse_ui
    quiet=0;taps=0
    deadline=time.monotonic()+25
    while time.monotonic()<deadline and taps<15:
        if explorer.stopped():return
        nodes=parse_ui(explorer.source())
        from devicecheck.automation import popup_handler
        target,_=popup_handler.close_target(nodes)
        if target is None:target,_=popup_handler.permission_target(nodes)
        if target is None:
            if onboarding_present(nodes):
                quiet=0;time.sleep(.5);continue
            quiet+=1
            if quiet>=2:explorer.log('引导弹窗已清理完毕。') if taps else None
            if quiet>=2:return
            time.sleep(1);continue
        quiet=0;taps+=1
        explorer.log('关闭引导弹层：'+target['label'][:30])
        explorer.tap(target);time.sleep(1)
    if onboarding_present(parse_ui(explorer.source())):
        from devicecheck.automation.automation import LoginBlocked
        raise LoginBlocked('登录后的引导弹层仍未关闭，已停止后续操作，避免点击被遮挡页面。')


PASSWORD_MODE_SWITCH={'验证码登录','验证码登陆','login by verify','verification code login'}
ACCOUNT_ERRORS={'账号信息获取失败，请检查网络后重试','unable to check account. please retry'}

def password_field(nodes):
    fields=[n for n in nodes if n['editable']]
    identified=identified_login_field(nodes,'login-password')
    if identified:return identified
    candidates=[n for n in fields if n['secure'] or any(
        normalized(value) in {'密码','请输入密码','password','enter password','enter your password'}
        for value in (n['label'],n.get('hint','')))]
    if candidates:return candidates[0] if len(candidates)==1 else None
    # A filled Flutter field may expose its current value instead of its hint.
    # The switch to verification-code login confirms the current password mode.
    if len(fields)==2 and matching(nodes,PASSWORD_MODE_SWITCH) and not matching(nodes,PASSWORD):
        account=identified_login_field(nodes,'login-account',False)
        field=fields[0] if account is fields[1] else fields[1]
        if not any(normalized(value) in {
            '验证码','请输入验证码','verification code','enter verification code','otp'
        } for value in (field['label'],field.get('hint',''))):
            return field
    return None

def dismiss_keyboard(explorer):
    if explorer.platform=='Android':
        # Avoid the driver's hide timeout when the IME is already closed.
        # Unknown state still uses Appium; never send an unconditional Back.
        if isinstance(getattr(explorer,'device_id',None),str) and explorer.device_id:
            try:
                if explorer.call('GET',explorer.base+'/appium/device/is_keyboard_shown') is False:return
            except RuntimeError:
                if explorer.stopped():raise
        try:explorer.call('POST',explorer.base+'/appium/device/hide_keyboard',{})
        except Exception:
            if explorer.stopped():
                from devicecheck.automation.automation import LoginBlocked
                raise LoginBlocked('登录已停止。')


def open_login_settings(explorer):
    """Open the settings sheet from the unified login page."""
    from devicecheck.automation.automation import LoginBlocked, parse_ui
    dismiss_keyboard(explorer)
    nodes=parse_ui(explorer.wait_ui())
    controls=[n for n in nodes if n['id']=='login-settings']
    if len(controls)!=1:
        raise LoginBlocked('登录页左上角的国家或地区入口未唯一匹配。')
    control=controls[0]
    if explorer.platform=='Android':
        bounds=re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]',control['bounds'])
        if bounds:
            left,top,right,bottom=map(int,bounds.groups())
            # Flutter reports the toolbar slot, but only its left-hand label opens the sheet.
            label_right=min(right,left+bottom-top)
            control={**control,'bounds':f'[{left},{top}][{label_right},{bottom}]'}
    explorer.tap(control)


def wait_login_settings(explorer, sleep):
    from devicecheck.automation.automation import LoginBlocked, parse_ui
    deadline=time.monotonic()+8
    while not explorer.stopped():
        source=explorer.source()
        if any(n['id']=='login-config-country' for n in parse_ui(source)):
            explorer.log('已打开登录页底部的国家、地区和数据中心设置。')
            return source
        if time.monotonic()>=deadline:
            raise LoginBlocked('点击登录页左上角的国家或地区入口后，未看到设置面板。')
        sleep(.4)
    raise LoginBlocked('已停止等待登录设置面板。')

def wait_login_snapshot(explorer, timeout=12):
    """An empty Flutter semantics frame is not evidence of a mode change."""
    from devicecheck.automation.automation import parse_ui, LoginBlocked
    deadline=time.monotonic()+timeout
    while True:
        if explorer.stopped():raise LoginBlocked('登录已停止。')
        nodes=parse_ui(explorer.source())
        if password_field(nodes) or (sum(n['editable'] for n in nodes)>=2 and matching(nodes,PASSWORD)):
            return nodes
        if time.monotonic()>=deadline:
            raise LoginBlocked('登录控件暂不可读或页面未稳定，未将其判为验证码模式，未继续填写或提交。')
        time.sleep(.5)

def ensure_password(explorer):
    from devicecheck.automation.automation import parse_ui, LoginBlocked
    nodes=parse_ui(explorer.source())
    if field:=password_field(nodes):return field
    # Hiding the keyboard alone leaves Flutter's account Focus active. Move focus
    # to the empty second field before switching modes so its blur callback and
    # account lookup cannot reset a password mode selected moments earlier.
    if not getattr(explorer, '_account_focus_settled', False):
        fields=[n for n in nodes if n['editable']]
        if len(fields)==2 and (fields[1]['bounds'] or explorer.platform=='iOS'):
            explorer.tap(fields[1])
            explorer._account_focus_settled=True
            explorer.log('先让账号框失焦，等待账号判断，再切换密码模式。')
            time.sleep(1.3)
            nodes=parse_ui(explorer.source())
    if field:=password_field(nodes):return field
    dismiss_keyboard(explorer)
    explorer.log('收起键盘，等待账号输入及账号类型判断完成。')
    deadline=time.monotonic()+45
    ready_at=time.monotonic()+1
    last_click=None;clicks=0;last_state=None;last_error_click=None
    while time.monotonic()<deadline:
        if explorer.stopped():raise LoginBlocked('登录已停止。')
        nodes=parse_ui(explorer.source())
        if field:=password_field(nodes):
            explorer.log('已识别密码输入框。')
            return field
        buttons=matching(nodes,PASSWORD)
        explorer.login_diagnostics={'phase':'password_mode','editable_fields':sum(n['editable'] for n in nodes),
            'secure_fields':sum(n['editable'] and n['secure'] for n in nodes),
            'raw_switch_labels':sum(normalized(n['label']) in PASSWORD for n in nodes),
            'unique_switch_controls':len(buttons),'switch_clicks':clicks}
        now=time.monotonic()
        if matching(nodes,ACCOUNT_ERRORS):
            if not buttons or clicks>=2:
                raise LoginBlocked('App 提示账号信息获取失败，请检查测试账号对应的环境和网络；尚未发送登录请求。')
            if last_error_click!=clicks:
                last_error_click=clicks;ready_at=now+3
                explorer.log('账号类型查询暂时失败，等待提示消失后重试一次模式切换。')
        if len(buttons)==1 and now>=ready_at and clicks<2 and (last_click is None or now-last_click>=13):
            dismiss_keyboard(explorer)
            # Keyboard dismissal can rebuild Flutter semantics and move bounds.
            # Resolve again and invoke the actionable element, not old coordinates.
            fresh=parse_ui(explorer.source())
            if field:=password_field(fresh):return field
            current=matching(fresh,PASSWORD)
            if len(current)!=1:
                time.sleep(.5);continue
            if hasattr(explorer,'find'):
                eid=explorer.find({'by':'xpath','value':current[0]['path']})
                explorer.call('POST',explorer.base+'/element/'+eid+'/click',{})
            else:explorer.tap(current[0])
            clicks+=1;last_click=time.monotonic()
            explorer.login_diagnostics['switch_clicks']=clicks
            # A slow driver call must not consume the response window for the
            # click it just completed, nor make two real clicks occur back-to-back.
            deadline=max(deadline,last_click+15)
            explorer.log('点击账号密码登录，等待页面切换（第 '+str(clicks)+' 次）。')
        state='验证码模式' if buttons else '未识别到模式切换按钮'
        if state!=last_state:
            explorer.log('当前登录页：'+state+'，可识别输入框 '+str(sum(n['editable'] for n in nodes))+' 个。')
            last_state=state
        time.sleep(.5)
    detail=getattr(explorer,'login_diagnostics',{})
    raise LoginBlocked('45 秒内仍未识别密码输入框；模式切换控件 '+str(detail.get('unique_switch_controls',0))+' 个，实际切换 '+str(clicks)+' 次；未填密码、未发送验证码或登录请求。')


def identified_login_field(nodes, identifier, secure=None):
    fields=[n for n in nodes if n['editable'] and (secure is None or n['secure']==secure)]
    anchors=[n for n in nodes if n['id'].rsplit('/',1)[-1]==identifier]
    matches=[n for n in fields if any(n['path']==a['path'] or n['path'].startswith(a['path']+'/') for a in anchors)]
    return matches[0] if len(matches)==1 else None


def account_field(nodes, account):
    fields=[n for n in nodes if n['editable'] and not n['secure']]
    anchors=[n for n in nodes if n['id'].rsplit('/',1)[-1]=='login-account']
    if anchors:
        field=identified_login_field(nodes,'login-account',False)
        return dict(field,login_field_id='login-account') if field else None
    labels={'账号','account','请输入账号','enter account','邮箱','email','手机号','phone number'}
    named=[n for n in fields if any(normalized(v) in labels for v in (n['label'],n.get('hint','')))
           or n['label'].strip()==account.strip()]
    return named[0] if len(named)==1 else fields[0] if len(fields)==1 else None


def fill_account(explorer, account, selector=None):
    """Do not switch login mode until the account field reports the actual value."""
    from devicecheck.automation.automation import parse_ui, LoginBlocked
    selector=selector or {}
    def locate():
        if selector.get('value','').strip():
            # A generated XPath still refers to an input node. Preserve its role
            # and bounds so Android uses targeted native replacement, not the
            # generic set-value path that can lose Flutter text on focus changes.
            node=None
            raw=explorer.source()
            if isinstance(raw,str):
                fields=[n for n in parse_ui(raw) if n['editable'] and not n['secure']]
                by=selector.get('by','accessibility id');value=selector['value']
                candidates=[n for n in fields if n.get('path')==value] if by=='xpath' else [n for n in fields if n.get('id')==value] if by=='id' else [n for n in fields if n.get('label')==value]
                if len(candidates)==1:node=candidates[0]
            return explorer.find(selector), node
        node=account_field(parse_ui(explorer.source()),account)
        if node is None:return None,None
        return explorer.find({'by':'xpath','value':node['path']}), node
    expected=account.strip();writes=0;stable=0;located=False
    # Native typing and a Flutter semantics refresh can each take several
    # seconds on a cold emulator. Allow two confirmed reads after that work.
    deadline=time.monotonic()+60;next_write=0
    while time.monotonic()<deadline:
        if explorer.stopped():raise LoginBlocked('登录已停止。')
        try:
            eid,node=locate()
        except RuntimeError as error:
            # Flutter may rebuild the field between reading the tree and finding
            # its element. Re-resolve only the lookup, never replay a submission.
            if 'no such element' not in str(error).lower() or explorer.stopped():raise
            explorer.log('账号控件定位失效，刷新页面后重新定位一次。')
            time.sleep(.3)
            if explorer.stopped():raise LoginBlocked('登录已停止。')
            try:
                eid,node=locate()
            except RuntimeError as retry:
                if 'no such element' not in str(retry).lower():raise
                raise LoginBlocked('刷新后仍无法定位账号输入框，未提交登录。') from retry
        if eid is None:
            stable=0;time.sleep(.5);continue
        located=True
        now=time.monotonic()
        if writes<2 and stable==0 and now>=next_write:
            explorer._account_focus_settled=False
            if writes==0:explorer.type(eid,account,node)
            else:
                explorer.log('账号回读未确认，改用字段定向输入重试一次；未提交登录。')
                explorer.call('POST',explorer.base+'/element/'+eid+'/clear',{})
                explorer.call('POST',explorer.base+'/element/'+eid+'/value',{'text':account})
            writes+=1;next_write=now+3
        value=None
        try:value=explorer.call('GET',explorer.base+'/element/'+eid+'/text')
        except Exception:
            if explorer.stopped():raise LoginBlocked('登录已停止。')
        matches=isinstance(value,str) and value.strip()==expected
        if not matches:
            try:
                raw=explorer.call('GET',explorer.base+'/element/'+eid+'/attribute/value')
                matches=isinstance(raw,str) and raw.strip()==expected
            except Exception:
                if explorer.stopped():raise LoginBlocked('登录已停止。')
        if not matches and node is not None:
            # Flutter can replace the element reference after typing. Verify fresh UI data in memory.
            fresh=account_field(parse_ui(explorer.source()),account)
            if fresh:matches=any(isinstance(value,str) and value.strip()==expected for value in (fresh['label'],fresh['value']))
        stable=stable+1 if matches else 0
        if stable>=2:
            explorer.log('已确认测试账号填入输入框，接下来判断账号类型并切换密码登录。')
            return
        time.sleep(.3)
    if not located:raise LoginBlocked('登录页未找到唯一的账号输入框，未填写账号或密码。')
    raise LoginBlocked('账号输入内容未能确认，未点击账号密码登录；请检查账号输入框定位。')


def login_store_prompt(node):
    return any(prompt in normalized(node['label']) for prompt in (
        '请选择您要登录的门店','請選擇您要登入的門店','請選擇您要登錄的門店',
        'select the store you want to log in'))


def login_store_picker(nodes):
    return (any(normalized(line) in {'切换门店','切換門店','switch store'}
                for n in nodes for line in n['label'].splitlines())
            and any(login_store_prompt(n) for n in nodes))


def close_release_notice(explorer,nodes):
    from devicecheck.automation.popup_handler import release_notice_close
    target=release_notice_close(nodes)
    if target is None:return False
    explorer.log('关闭顶部发版公告。')
    explorer.tap(target)
    return True


def enter_login_store(explorer,nodes,options=(),*,strict=False):
    """Choose a visible store on the dedicated login picker."""
    package=getattr(explorer,'app_package','')
    start=next((i for i,n in enumerate(nodes) if login_store_prompt(n)),len(nodes))
    rows=[n for n in nodes[start+1:] if not n['editable'] and not n['scrollable']
                and n['label'].strip() and (not package or n['package']==package)
                and normalized(n['label']) not in {
                    '切换门店','切換門店','switch store','取消','返回','关闭','關閉','cancel','back','close'}
                and not login_store_prompt(n)]
    candidates=[n for n in rows if n['clickable']]
    if getattr(explorer,'platform',None)=='Android':
        # Some Flutter store rows expose only a bounded text node.
        candidates.extend(n for n in rows if not n['clickable'] and n['bounds']
                          and not any(n['path'].startswith(parent['path']+'/') for parent in candidates))
    preferred,bare=options or ('','')
    required=getattr(explorer,'required_login_store','')
    if isinstance(required,str) and required:
        preferred,strict=required,True
    if not candidates:return False
    matches=[n for n in candidates if n['label'].strip()==(preferred or bare)]
    if strict and len(matches)!=1:return False
    selected=matches[0] if len(matches)==1 else candidates[0]
    explorer.log('登录门店选择页：进入'+('用例指定门店。' if preferred and len(matches)==1 else '页面可用门店。'))
    explorer.tap(selected)
    return True


def wait_post_login(explorer, sleep, timeout=90):
    """A successful API callback can precede navigation and leave a loading overlay."""
    from devicecheck.automation.automation import parse_ui, has_controls, LoginBlocked
    deadline=time.monotonic()+timeout
    markers=('password','login by verify','other login methods','already read and agree')
    picker_seen=False;store_selected=False
    while time.monotonic()<deadline:
        if explorer.stopped():raise LoginBlocked('登录等待已停止。')
        nodes=parse_ui(explorer.source())
        if close_release_notice(explorer,nodes):
            sleep(.7)
            continue
        if login_store_picker(nodes):
            if not picker_seen:explorer.log('已识别切换门店页，等待可选门店。')
            picker_seen=True
            if not store_selected:
                store_selected=enter_login_store(explorer,nodes,getattr(explorer,'login_store_options',()))
            sleep(.7)
            continue
        labels=' '.join(n['label'].casefold() for n in nodes)
        reader=getattr(explorer,'route_reader',None)
        route=reader.read() if reader else ''
        if has_controls(nodes) and not any(n['editable'] for n in nodes) and not any(m in labels for m in markers) and not route.startswith('/login'):
            return
        sleep(.7)
    if picker_seen:raise LoginBlocked('登录后停在门店选择页，未能进入门店。')
    raise LoginBlocked('登录接口已确认成功，但登录后的页面持续加载，90 秒内未就绪。')


LOGIN_ERRORS = ('用户名或密码错误','账号或密码错误','账号已被锁定','账号不存在')


def visible_login_error(nodes):
    for node in nodes:
        if node.get('editable') or node.get('secure'):
            continue
        text=node.get('label','').strip().rstrip('。！!')
        if text in LOGIN_ERRORS:
            return text


def login_rejection_reader(reader):
    """Only return allowlisted errors from this Android process after submission."""
    if getattr(reader,'platform',None)!='Android' or not reader.adb:
        return None
    adb=[reader.adb,'-s',reader.device]
    pid=reader.command(adb+['shell','pidof','-s',reader.bundle])
    if not pid['ok'] or not pid['output'].isdigit():
        return None
    baseline=reader.command(adb+['shell','date','+%s.%3N'])
    if not baseline['ok'] or not re.fullmatch(r'\d+\.\d{3}',baseline['output']):
        return None
    start=float(baseline['output'])
    def read():
        result=reader.command(adb+['logcat','-d','--pid='+pid['output'],'-v','epoch',
                                   '-t','150','-e','|'.join(LOGIN_ERRORS)])
        if not result['ok']:return None
        for line in result['output'].splitlines():
            stamp=re.match(r'\s*(\d+\.\d+)',line)
            if stamp and float(stamp[1])>start and re.search(r'login|登录',line,re.I):
                for message in LOGIN_ERRORS:
                    if message in line:return message
    return read
