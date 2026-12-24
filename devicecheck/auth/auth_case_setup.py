"""Prepare case login boundaries without exporting credentials."""
import time
from devicecheck.runtime import runtime_metrics
from devicecheck.automation import automation
from devicecheck.auth import login_flow
from devicecheck.automation import popup_handler

class ModuleLoginAlreadyBlocked(automation.LoginBlocked):
    pass


class LoginPageRecoveryBlocked(automation.LoginBlocked):
    def __init__(self, message, nodes):
        super().__init__(message)
        self.page_signature=automation.signature(nodes)


def recovery_source(explorer):
    token=runtime_metrics.settled_source_reason.set('login_recovery')
    try:return explorer.settled_source()
    finally:runtime_metrics.settled_source_reason.reset(token)


def open_login_by_logout(explorer, sleep):
    """Restore the login page, using confirmed logout for signed-in accounts."""
    package=explorer.app_package
    routes=(
        ('account-logout', {'退出账号','退出帐号','退出帳號','退出登录','登出','log out','logout'}),
        ('settings-account-management', {'账号','帐号','帳號','账号管理','帳號管理','account','account management'}),
        ('mine-general-settings', {'通用设置','通用設置','common setting','general settings'}),
        ('mine-tab', {'我的','mine','me'}),
    )
    logout_prompts={'是否退出账号','是否退出帐号','是否退出帳號',
                    '确认退出账号','确认退出帐号','確認退出帳號',
                    '是否退出登录','是否退出登錄','是否退出登入','do you want to log out'}
    confirm_labels={'确认','確認','确定','確定','confirm','ok'}

    def unique(nodes, identifier, labels):
        candidates=[n for n in nodes if n['id']==identifier]
        if not candidates:
            candidates=login_flow.matching(nodes,labels)
        if len(candidates)>1:
            raise automation.LoginBlocked('退出登录控件无法唯一确认：'+identifier)
        return candidates[0] if candidates else None

    touched=set()
    confirmed=False
    dismissed_config=False
    entered_store=False
    backed_from=set()
    previous=None
    repeats=0
    reopened=False
    for attempt in range(12):
        if explorer.stopped():raise automation.LoginBlocked('登录前流程已停止')
        tree=automation.parse_ui(recovery_source(explorer))
        if explorer.stopped():raise automation.LoginBlocked('登录前流程已停止')
        nodes=[n for n in tree if not n['package'] or n['package']==package]
        # A settled read already waited through the login recovery window.
        # Only reopen an anonymous app surface before any logout action.
        if (attempt==0 and getattr(explorer,'platform',None)=='Android' and package
                and any(n['package']==package for n in nodes)
                and not any(n['id'] or n['label'].strip() or n['editable'] or n['secure']
                            or n['scrollable'] or 'WebView' in n['kind']
                            or 'ProgressBar' in n['kind'] for n in nodes)
                and not popup_handler.modal_present(tree)
                and not popup_handler.permission_target(tree,False)[0]):
            explorer.log('登录准备未识别到应用控件，保留数据重开 App 一次，再检查登录页和退出入口。')
            runtime_metrics.emit('app_reopen',reason='login_empty_controls')
            explorer._webview_context_cache=None
            explorer.call('POST',explorer.base+'/appium/device/terminate_app',{'appId':package})
            if explorer.stopped():raise automation.LoginBlocked('登录前流程已停止')
            explorer.call('POST',explorer.base+'/appium/device/activate_app',{'appId':package})
            reopened=True
            continue
        current=automation.signature(nodes)
        repeats=repeats+1 if current==previous else 0
        previous=current
        if repeats>=2 or (reopened and repeats and not touched and not automation.page_ready(nodes)):break
        if login_flow.close_release_notice(explorer,nodes):
            sleep(.5);continue
        if login_flow.login_store_picker(nodes):
            if not entered_store:entered_store=login_flow.enter_login_store(explorer,nodes)
            sleep(.5);continue
        # The data-center picker can cover the configuration dialog.
        if any(n['id'].startswith('login-data-center-option-') for n in nodes):
            if 'data-center-picker' not in backed_from:
                explorer.back(nodes)
                backed_from.add('data-center-picker')
            sleep(.5)
            continue
        if any(n['id']=='login-config-confirm' for n in nodes):
            if not dismissed_config:
                explorer.back(nodes)
                dismissed_config=True
            sleep(.5)
            continue
        if login_flow.is_login_page(nodes,package) or (
            any(n['id']=='login-account' and n['editable'] for n in nodes)
            and any(n['id']=='login-switch-mode' for n in nodes)
        ):
            return
        if confirmed:
            sleep(.5)
            continue
        if any(login_flow.normalized(n['label']).rstrip('?？') in logout_prompts for n in nodes):
            confirm=unique(nodes,'account-logout-confirm',confirm_labels)
            if confirm is None:raise automation.LoginBlocked('已看到退出登录提示，未找到唯一的确认按钮')
            explorer.tap(confirm)
            confirmed=True
            continue
        for identifier,labels in routes:
            target=unique(nodes,identifier,labels)
            if target is not None and identifier not in touched:
                explorer.tap(target)
                touched.add(identifier)
                break
        else:
            ids={n['id'] for n in nodes}
            auth_subpage=ids & {
                'register-robot-number','register-robot-next',
                'staff-login-robot-number','staff-login-next',
                'robot-scan-instructions','login-config-country',
            }
            if 'staff-machine-confirm' in ids and ids & {'staff-machine-image','staff-machine-model'}:
                auth_subpage=True
            report_webview='report' in ids and any('WebView' in node['kind'] for node in nodes)
            if (auth_subpage or report_webview) and not touched and not popup_handler.modal_present(nodes):
                page=automation.signature(nodes)
                if page not in backed_from and len(backed_from)<3:
                    backed_from.add(page)
                    explorer.back(nodes)
                    sleep(.5)
                    continue
            sleep(.5)
    # Record structural evidence only. Labels and input values may contain
    # account information or other user data.
    control_ids=list(dict.fromkeys(node['id'] for node in nodes if node['id']))
    detail='、'.join(control_ids[:12]) if control_ids else '未读取到控件 ID'
    raise LoginPageRecoveryBlocked(
        '未能在 App 内恢复登录页；当前页面控件：'+detail,nodes)


def install_app_logout(explorer, login_cfg, log, sleep, language=None, accounts=None):
    """Prepare each module using a verified in-app account transition."""
    explorer.home_cases_before_logout=True
    explorer.test_credentials={key:login_cfg.get(key,'') for key in ('account','password')}
    session_account=None
    home_prepared=False
    failed_accounts={}
    timed_out=set()
    failed_recovery=None

    def recover_login_page():
        nonlocal failed_recovery
        if failed_recovery is not None and not explorer.stopped():
            snapshot=explorer.source() if isinstance(explorer,automation.Explorer) else recovery_source(explorer)
            nodes=[node for node in automation.parse_ui(snapshot)
                   if not node['package'] or node['package']==explorer.app_package]
            signature,reason=failed_recovery
            if automation.signature(nodes)==signature:
                raise ModuleLoginAlreadyBlocked('当前页面仍无法恢复登录页：'+reason)
        failed_recovery=None
        try:
            open_login_by_logout(explorer,sleep)
        except LoginPageRecoveryBlocked as error:
            failed_recovery=(error.page_signature,automation.redact(error,explorer.secrets))
            raise


    def prepare(state, account=None):
        nonlocal session_account, home_prepared
        cfg=accounts.get(account,login_cfg) if accounts and account else login_cfg
        explorer.test_credentials={key:cfg.get(key,'') for key in ('account','password')}
        explorer.auth_case_active=state!='home'
        if state=='login_config':
            raise automation.LoginBlocked('此用例要求首次启动配置页；退出登录只能恢复普通登录页')
        if state=='login':
            session_account=None
            home_prepared=False
            log('通过 App 内退出登录准备登录页，保留已安装应用的数据。')
            recover_login_page()
            return
        target=cfg.get('account')
        if accounts and target in failed_accounts:
            raise ModuleLoginAlreadyBlocked('本轮已记录此测试账号的登录失败：'+failed_accounts[target])
        if home_prepared and session_account==target:
            if not accounts or not login_flow.is_login_page(
                    automation.parse_ui(explorer.source()), explorer.app_package):
                return
        explorer.auth_case_active=True
        try:
            if accounts and session_account!=target:
                session_account=None
                home_prepared=False
                log('为当前模块切换测试账号，先通过 App 内退出登录。')
                recover_login_page()
            result=explorer.login(cfg)
            explorer.login_result=result
            if accounts and (result.get('status')!='confirmed' or result.get('confirmation')=='existing_session_ui'):
                raise automation.LoginBlocked('未确认模块账号完成登录，当前用例未执行')
            if result.get('status')=='confirmed':login_flow.wait_post_login(explorer,sleep)
            login_flow.dismiss_onboarding(explorer)
            if language and language.get('phase','after_login')=='after_login':
                explorer.switch_language(language)
            session_account=target
            home_prepared=True
            timed_out.discard(target)
        except automation.LoginBlocked as error:
            if (accounts and target and not explorer.stopped()
                    and not isinstance(error,(LoginPageRecoveryBlocked,ModuleLoginAlreadyBlocked))):
                if isinstance(error,automation.LoginConfirmationTimeout) and target not in timed_out:
                    timed_out.add(target)
                    session_account=None
                    home_prepared=False
                    log('登录结果超时，下条同账号用例将重新确认登录起点并重试一次。')
                else:
                    failed_accounts[target]=automation.redact(error,explorer.secrets)
            raise
        finally:
            explorer.auth_case_active=False

    def invalidate():
        nonlocal session_account, home_prepared, failed_recovery
        failed_recovery=None
        session_account=None
        home_prepared=False

    def account_confirmed(binding):
        config=accounts.get(binding) if accounts and binding else None
        return bool(config and config.get('account') and home_prepared
                    and session_account==config['account'])

    prepare.account_confirmed=account_confirmed
    prepare.invalidate=invalidate
    explorer.prepare_test_case=prepare


def install(explorer,login_cfg,reset_test_app,log,sleep,language=None,accounts=None):
    if accounts:
        install_app_logout(explorer,login_cfg,log,sleep,language,accounts)
        prepare_module_home=explorer.prepare_test_case
    dirty={'value':True}
    explorer.test_credentials={k:login_cfg.get(k,'') for k in ('account','password')}
    session={'account':None}

    def sign_in(cfg):
        explorer.test_credentials={k:cfg.get(k,'') for k in ('account','password')}
        result=explorer.login(cfg)
        explorer.login_result=result
        if result.get('status')!='confirmed':raise automation.LoginBlocked('登录后用例需要已配置的有效测试账号密码')
        login_flow.wait_post_login(explorer,sleep)
        login_flow.dismiss_onboarding(explorer)
        if language:explorer.switch_language(language)
        session['account']=cfg.get('account')
        dirty['value']=False

    def prepare(state, account=None):
        cfg=accounts.get(account,login_cfg) if accounts and account else login_cfg
        explorer.auth_case_active=state!='home'
        if state=='home':
            if accounts:
                prepare_module_home(state,account)
                return
            if dirty['value']:sign_in(login_cfg)
            return
        reset_test_app();dirty['value']=True
        if accounts:prepare_module_home.invalidate()
        log('准备独立登录测试起点：'+state+'；重置当前源码测试副本的本地数据，不提交业务数据')
        if state=='login':
            login_flow.prepare(explorer)
            # Switch to password login after entering an account only when the case requests it.
            return
        reader=getattr(explorer,'route_reader',None)
        if not reader:raise automation.LoginBlocked('登录配置测试需要源码路由观察器')
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            if explorer.stopped():raise automation.LoginBlocked('用户停止')
            if reader.read()=='/loginConfig':return
            nodes=automation.parse_ui(explorer.source())
            agree=login_flow.matching(nodes,login_flow.AGREE)
            if len(agree)==1:explorer.tap(agree[0])
            sleep(.5)
        raise automation.LoginBlocked('未到达独立登录前配置页，未执行当前用例')
    if accounts:
        prepare.account_confirmed=prepare_module_home.account_confirmed
        prepare.invalidate=prepare_module_home.invalidate
    explorer.prepare_test_case=prepare
