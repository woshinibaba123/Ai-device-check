"""Infer login setup only from explicit instructions and matching leading checks."""
import re

LOGIN_MODES={'login-password':'密码登录','login-verification-code':'验证码登录'}
EMPTY_ACCOUNT={'action':'assert_input','by':'id','value':'login-account','text':''}


def prepare_plan(plan,case):
    if not plan or plan.get('start_state')!='login' or plan.get('execution_policy'):
        return plan
    pre=case.get('precondition') or ''
    steps=case.get('steps') or case.get('description') or ''
    if not isinstance(steps,str) or not isinstance(pre,str):
        return plan
    first=re.split(r'【\d+】|[，。\n]',re.sub(r'^\s*【\d+】','',steps).strip())[0].strip()
    empty=first in ('不输入账号','账号为空','保持账号为空','未输入账号')
    clauses=[v.strip() for v in re.split(r'【\d+】|[，。；\n]',pre)]
    if re.search(r'已输入[^，。\n]*账号',pre):
        return plan
    modes=[key for key,name in LOGIN_MODES.items() if any(
        re.fullmatch(r'(?:APP\s*)?(?:当前)?(?:默认)?(?:登录方式为|处于|为|使用)'+name+r'(?:模式)?',v,re.I)
        for v in clauses)]
    requires=list(plan.get('requires',[]))
    # Keep original checks, including the only assertion of a partial plan.
    for check in plan.get('steps',[]):
        if check=={'action':'assert','by':'id','value':'login-account'}:
            continue
        if check==EMPTY_ACCOUNT and (empty or '账号为空' in clauses):
            pass
        elif len(modes)==1 and check=={'action':'assert','by':'id','value':modes[0]}:
            if any(s.get('value') in LOGIN_MODES for s in requires):
                continue
        else:
            break
        if check not in requires and len(requires)<20:
            requires.append(dict(check))
    return {**plan,'requires':requires}
