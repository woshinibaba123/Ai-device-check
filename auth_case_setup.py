"""Prepare case login boundaries without exporting credentials."""
import time
import automation,login_flow


def open_login_by_logout(explorer, sleep):
    """Use only the in-app logout route and its confirmed dialog."""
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
    reopened=False
    confirmed=False
    dismissed_config=False
    for _ in range(12):
        if explorer.stopped():raise automation.LoginBlocked('登录前流程已停止')
        nodes=[n for n in automation.parse_ui(explorer.settled_source())
               if not n['package'] or n['package']==package]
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
            if touched or reopened:
                sleep(.5)
                continue
            explorer.call('POST',explorer.base+'/appium/device/terminate_app',{'appId':package})
            explorer.call('POST',explorer.base+'/appium/device/activate_app',{'appId':package})
            reopened=True
    raise automation.LoginBlocked('未能通过 App 内退出登录到达登录页，请检查当前页面或手动退出后重试')


def install_app_logout(explorer, login_cfg, log, sleep, language=None):
    """Keep installed app data; finish business cases before leaving the session."""
    explorer.home_cases_before_logout=True
    explorer.test_credentials={key:login_cfg.get(key,'') for key in ('account','password')}
    home_prepared=False

    def prepare(state):
        nonlocal home_prepared
        explorer.auth_case_active=state!='home'
        if state=='login':
            log('通过 App 内退出登录准备登录页，保留已安装应用的数据。')
            open_login_by_logout(explorer,sleep)
        elif state=='login_config':
            raise automation.LoginBlocked('此用例要求首次启动配置页；退出登录只能恢复普通登录页')
        elif not home_prepared:
            result=explorer.login(login_cfg)
            explorer.login_result=result
            if result.get('status')=='confirmed':login_flow.wait_post_login(explorer,sleep)
            login_flow.dismiss_onboarding(explorer)
            if language and language.get('phase','after_login')=='after_login':
                explorer.switch_language(language)
            home_prepared=True

    explorer.prepare_test_case=prepare


def install(explorer,login_cfg,reset_test_app,log,sleep,language=None):
    dirty={'value':True}
    explorer.test_credentials={k:login_cfg.get(k,'') for k in ('account','password')}
    def prepare(state):
        explorer.auth_case_active=state!='home'
        if state=='home':
            if dirty['value']:
                result=explorer.login(login_cfg)
                explorer.login_result=result
                if result.get('status')!='confirmed':raise automation.LoginBlocked('登录后用例需要已配置的有效测试账号密码')
                login_flow.wait_post_login(explorer,sleep)
                login_flow.dismiss_onboarding(explorer)
                if language:explorer.switch_language(language)
                dirty['value']=False
            return
        reset_test_app();dirty['value']=True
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
    explorer.prepare_test_case=prepare
