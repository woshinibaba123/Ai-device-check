"""Execution bindings for the address-management acceptance scenarios."""
import re

from devicecheck.automation.automation import xpath_literal
from devicecheck.cases.excel_execution_policy import ADDRESS_LIST_NAV, POLICY, SEARCH_FIELD

ADDRESS_API='/api/merchant/mobile/store/terminal/address'

# Explicit locations and store identities from the original acceptance cases.
SOURCE_TARGETS={
    '验证新地址与当前地址距离2.4km时直接提交成功无弹窗':('国内测试门店_ZLL','世纪大道2000号'),
    '验证修改地址仅更新终端门店管理员定位地址其余三类地址不变':('浦东洲际酒店','世纪大道2000号'),
    '验证修改地址后地址与经纬度一并落库':('浦东洲际酒店','世纪大道2000号'),
    '验证海外门店修改地址时保存经纬度':('Tokyo Store','东京都千代田区丸之内1-9-1'),
    '验证修改历史按时间倒序展示且当前生效地址有标记':('浦东洲际酒店',''),
}
MAP_DRAG_TITLE='验证地图拖动选点保存后地址为落点位置'
CANCEL_TITLE='验证距离弹窗点取消后不提交且地址保持不变'

FAR_TITLE='验证新地址与当前地址距离85km时弹窗提示且确认更新后提交成功'
NO_COORDS_TITLE='验证当前地址无经纬度时修改不做距离校验直接提交'
SUGGESTION_TITLE='验证手动输入地址时联想补全且点选后保存为所选地址'
BOUND_LOCATIONS={FAR_TITLE:'苏州市工业园区苏州中心',CANCEL_TITLE:'苏州市工业园区苏州中心',
                 NO_COORDS_TITLE:'南京东路',SUGGESTION_TITLE:'上海中心',MAP_DRAG_TITLE:'世纪大道2000号'}


def card(store):
    return ('//article[contains(@class,"store-address-page__card")]'
            '[.//*[contains(@class,"store-address-page__store-name") and normalize-space(.)='+
            xpath_literal(store)+']]')


STORE_LINE = re.compile(r'^[ \t]*(?:【\d+】[ \t]*)?测试门店[ \t]*[：:=＝][ \t]*([^\r\n]*)', re.M)


def test_stores(data):
    return {name.strip() for name in STORE_LINE.findall(data) if name.strip()}


def bind_test_store(plan, data):
    """Bind one store after rebuilding and scoping the address workflow."""
    targets = test_stores(data)
    if not targets:
        return plan
    steps = plan['steps']
    fields = {SEARCH_FIELD, '[data-testid="store-address-search"]'}
    if not any('store-address-' in s.get('value', '') or s.get('value') == '门店地址管理'
               for s in steps):
        return plan
    sources = {s['text'] for s in steps if s['action'] == 'web_input'
               and s.get('value') in fields and s.get('text')}
    if any(s['action']=='web_select_storefront_store' for s in steps):
        if len(targets)!=1 or sources-targets-{'${storefront_store}'}:
            raise ValueError('测试门店或搜索目标不唯一，请核对测试数据和运行步骤')
        target=next(iter(targets))
        bound=list(steps)
        for index,step in enumerate(steps):
            if step['action']=='web_select_storefront_store':
                bound[index]={**step,'target_store':target}
                break
            if step['action']=='web_input' and step.get('value') in fields and not step.get('text'):
                bound[index]={**step,'text':target}
        return {**plan,'steps':bound}
    if not sources:
        return plan
    if len(targets) != 1 or len(sources) != 1:
        raise ValueError('测试门店或搜索目标不唯一，请核对测试数据和运行步骤')
    old, new = next(iter(sources)), next(iter(targets))
    if old == new:
        return plan
    if '${' in new or '${' in old:
        raise ValueError('测试门店需要明确的门店名称')
    literals = [xpath_literal(old)]
    if '"' not in old:
        literals.append('"' + old + '"')
    comparison = re.compile(r'(normalize-space\(\s*\.?\s*\)\s*=\s*)(?:'
                            + '|'.join(map(re.escape, literals)) + ')')

    def bind(step):
        value = step.get('value', '')
        if not step['action'].startswith('web_'):
            return step
        if step.get('by', 'text') == 'text' and value == old:
            return {**step, 'value': new}
        if value not in fields and 'store-address-' not in value:
            return step
        if step.get('by') == 'xpath':
            value, count = comparison.subn(lambda m: m[1] + xpath_literal(new), value)
            if not count and ('store-address-row' in value or 'store-address-page__card' in value):
                raise ValueError('无法确认门店行与搜索名称一致，请核对运行步骤')
        result = {**step, 'value': value}
        if step.get('text') == old and (value in fields or step['action'] in ('web_assert', 'web_observe')):
            result['text'] = new
        return result

    return {**plan, 'steps': [bind(s) for s in steps], 'requires': [bind(s) for s in plan['requires']]}


def scope_plan(plan):
    steps=[]
    store=''
    for step in plan['steps']:
        if (step['action'] in ('web_input','web_assert_input') and step.get('by')=='css'
                and re.fullmatch(r"input\[type\s*=\s*['\"]?search['\"]?\]",step['value'])):
            step={**step,'value':SEARCH_FIELD}
        if step['action']=='web_input' and step.get('value')==SEARCH_FIELD:
            store=step.get('text','')
        if store and step['action']=='web_tap' and step.get('value') in (
                '.store-address-page__actions button:first-child','.store-address-page__actions button:last-child'):
            label='修改地址' if 'first-child' in step['value'] else '修改历史'
            step={**step,'by':'xpath','value':card(store)+'//button[normalize-space(.)='+xpath_literal(label)+']'}
        steps.append(step)
    return {**plan,'steps':steps}


def starts_at_address_list(plan):
    steps=plan['steps']
    return (not plan['requires'] and len(steps)>3 and
            tuple((s['action'],s.get('value')) for s in steps[:2])==ADDRESS_LIST_NAV and
            steps[2]['action']=='web_input' and steps[2].get('value')==SEARCH_FIELD and
            bool(steps[2].get('text')) and any(
                s['action']=='web_tap' and s.get('by')=='xpath' and
                'store-address-page__card' in s['value'] and
                (xpath_literal(steps[2]['text']) in s['value'] or
                 '"'+steps[2]['text']+'"' in s['value']) for s in steps[3:]))

def can_resume_at_address_list(plan):
    from devicecheck.stores.address_selectors import NATIVE, for_device
    steps=plan['steps']
    return (not plan['requires'] and len(steps)>2
            and [(s['action'],s.get('by'),s.get('value')) for s in map(for_device,steps[:2])]
            == [('tap','id',NATIVE[label]) for _,label in ADDRESS_LIST_NAV]
            and not any(s['action']=='assert_location_prompt' and s['enabled'] is False
                        for s in steps))


def execution_plan(case, plan):
    title=case.get('title','')
    target=SOURCE_TARGETS.get(title)
    if not target and title not in BOUND_LOCATIONS:return None
    existing=(plan or {}).get('steps',[])
    store,location=target or ('','')
    if not store:
        store=next((s.get('text') for s in existing if s['action']=='web_input' and s.get('value')==SEARCH_FIELD),None)
    if not store:return None
    steps=[{'action':'tap','value':label} for label in ('我的','门店地址管理')]
    steps.append({'action':'web_input','by':'css','value':SEARCH_FIELD,'text':store})
    history=title.startswith('验证修改历史')
    selector=card(store)+'//button[normalize-space(.)='+xpath_literal('修改历史' if history else '修改地址')+']'
    steps.append({'action':'web_tap','by':'xpath','value':selector})
    if history:
        steps.append({'action':'web_assert','by':'css','value':'.store-address-page__history-name','text':store})
        steps.append({'action':'web_observe','by':'css','value':'.store-address-page__new-address'})
    else:
        steps.append({'action':'web_tap','by':'css','value':'.store-address-edit__address-choice'})
        location=location or BOUND_LOCATIONS[title]
        steps.append({'action':'web_input','by':'css','value':'.lp-search input','text':location})
        # Match the specified POI/address instead of selecting the first arbitrary result.
        term=xpath_literal('苏州中心' if title in (FAR_TITLE,CANCEL_TITLE) else location)
        result_buttons='//*[contains(concat(" ",normalize-space(@class)," ")," lp-results ")]//li//button'
        selector=(result_buttons+'[contains(normalize-space(.),'+term+')]')
        if title==SUGGESTION_TITLE:
            selector='('+result_buttons+')[1][contains(normalize-space(.),'+term+')]'
        elif title in (FAR_TITLE,CANCEL_TITLE):
            selector=selector+'[contains(normalize-space(.),"苏州市")]'
        steps.append({'action':'web_tap','by':'xpath','value':selector})

        if title==MAP_DRAG_TITLE:
            steps.append({'action':'web_drag','by':'css','value':'.lp-map-area','dx':.25,'dy':.12,'pick_end':True})
        steps.append({'action':'web_tap','value':'确认使用该地址'})
        if title==CANCEL_TITLE:
            steps.append({'action':'web_observe','value':'记录取消后页面反馈'})
        else:
            steps.extend([
                {'action':'web_save','value':'保存地址','click_mode':'dom_checked','api':{'method':'PUT','path':ADDRESS_API}},
                {'action':'web_observe','by':'xpath','value':card(store)+'//*[contains(@class,"store-address-page__address")]'},
            ])
    return {'requires':[],'execution_policy':POLICY,'steps':steps}


def address_key(value):
    return re.sub(r'\s+','',re.sub(r'^\s*新\s*[：:]?\s*','',value or ''))


def store_query_was_empty(events, store):
    """Use the latest successful matching list response as evidence of unavailability."""
    for event in reversed(events):
        if event.get('method')!='POST' or not event.get('url','').split('?')[0].split('#')[0].endswith(ADDRESS_API):
            continue
        body=(event.get('params') or {}).get('body')
        if not isinstance(body,dict) or body.get('storeName')!=store:continue
        response=event.get('response_body')
        data=response.get('data') if isinstance(response,dict) else None
        return not event.get('failed') and isinstance(data,dict) and data.get('list')==[]
    return False
