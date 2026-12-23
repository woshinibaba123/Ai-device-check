"""Translate address-suite locators while keeping its existing workflow rules."""
import re


def test_id(name):
    return '[data-testid="' + name + '"]'


NATIVE = {'我的': 'mine-tab', '门店地址管理': 'store-address-manage'}
CSS = {
    'input[type="search"]': test_id('store-address-search'),
    '.store-address-page__store-name': test_id('store-address-store-name'),
    'article.store-address-page__card': test_id('store-address-row'),
    '.store-address-page__address': test_id('store-address-current'),
    'div.store-address-page__meta': test_id('store-address-meta'),
    '.store-address-page__actions button:first-child': test_id('store-address-row') + ' ' + test_id('store-address-edit-button'),
    '.store-address-page__actions button:last-child': test_id('store-address-row') + ' ' + test_id('store-address-history-button'),
    '.store-address-edit': test_id('store-address-edit-page'),
    '.store-address-edit__address-choice': test_id('store-address-choose'),
    '#store-address-detail': test_id('store-address-detail'),
    '.lp-map-area': test_id('location-picker-map'),
    '.lp-search input': test_id('location-picker-search'),
    '.lp-results': test_id('location-picker-results'),
    '.lp-results li:first-child button': test_id('location-picker-results') + ' > :first-child > ' + test_id('location-picker-result'),
    'input[placeholder="请输入省份／州／地区"]': test_id('location-picker-manual-province'),
    'input[placeholder="请输入城市"]': test_id('location-picker-manual-city'),
    'input[placeholder="请输入街道地址及门牌号"]': test_id('location-picker-manual-street-address'),
    '.lp-manual button[type=submit]': test_id('location-picker-manual-submit'),
    '.store-address-page__history-name': test_id('store-address-history-name'),
    '.store-address-page__history-card': test_id('store-address-history-row'),
    '.store-address-page__history-heading': test_id('store-address-history-heading'),
    '.store-address-page__old-address': test_id('store-address-history-old'),
    '.store-address-page__new-address': test_id('store-address-history-new'),
    '.store-address-page__effective': test_id('store-address-history-effective'),
    '.van-dialog__confirm': test_id('store-address-distance-dialog') + ' .van-dialog__confirm',
}
CSS_ALIASES = {
    'input[type=search]': 'input[type="search"]',
    'div.store-address-page__store-name': '.store-address-page__store-name',
    'div.store-address-page__address': '.store-address-page__address',
}
TEXT = {
    '门店地址管理': test_id('store-address-manage'),
    '暂无门店': test_id('store-address-empty'),
    '当前生效地址（用于激活校验）': test_id('store-address-current-label'),
    '手动输入地址': ', '.join(test_id('location-picker-' + name) for name in
                           ('manual', 'manual-failed', 'manual-fallback')),
    '确认使用该地址': test_id('location-picker-confirm'),
    '保存地址': test_id('store-address-save'),
}
XPATH = {
    'contains(@class,"store-address-page__card")': '@data-testid="store-address-row"',
    'contains(@class,"store-address-page__store-name")': '@data-testid="store-address-store-name"',
    'contains(@class,"store-address-page__address")': '@data-testid="store-address-current"',
    'contains(concat(" ",normalize-space(@class)," ")," lp-results ")]//li//button':
        '@data-testid="location-picker-results"]//*[@data-testid="location-picker-result"]',
    "button[normalize-space(.)='修改地址']": '*[@data-testid="store-address-edit-button"]',
    "button[normalize-space(.)='修改历史']": '*[@data-testid="store-address-history-button"]',
}
# Keep store names as data within the ID-scoped row.
STORE_NAME = re.compile(r'(//article\[@data-testid="store-address-row"\]\[\.//\*)\[normalize-space\(\.\)=')
STORE_NAME_ID = '[@data-testid="store-address-store-name" and normalize-space(.)='


def uses_ids(plan):
    return bool(plan and any(step.get('by') == 'id' and step.get('value') == NATIVE['我的']
                             for step in plan['steps']))


def for_device(step):
    action, value = step['action'], step.get('value')
    by = step.get('by', 'text' if action.startswith('web_') else 'label')
    if action == 'web_address_confirm' and step.get('distance_choice') == 'cancel':
        return {**step, 'value': test_id('store-address-distance-dialog') + ' .van-dialog__cancel'}
    if by == 'label' and value in NATIVE:
        return {**step, 'by': 'id', 'value': NATIVE[value]}
    if by == 'css' and value in CSS.keys() | CSS_ALIASES.keys():
        return {**step, 'value': CSS[CSS_ALIASES.get(value, value)]}
    if by == 'xpath':
        value = re.sub(r'button\[normalize-space\(\.\)="(修改地址|修改历史)"\]',
                       lambda match: "button[normalize-space(.)='" + match[1] + "']", value)
        for old, new in XPATH.items():
            value = value.replace(old, new)
        value = STORE_NAME.sub(lambda match: match[1] + STORE_NAME_ID, value)
        return {**step, 'value': value}
    if by == 'text' and value in TEXT:
        return {**step, 'by': 'css', 'value': TEXT[value]}
    if action == 'web_assert' and by == 'text':
        return {**step, 'by': 'css', 'value': CSS['.store-address-page__store-name'], 'text': value}
    if action == 'web_observe' and 'by' not in step:
        return {**step, 'by': 'css', 'value': TEXT['暂无门店'], 'text': value}
    return step


def for_workflow(step):
    """Recover the canonical selectors used by existing address business rules."""
    by, value = step.get('by'), step.get('value')
    if by == 'id' and value in NATIVE.values():
        return {**step, 'by': 'label', 'value': next(k for k, v in NATIVE.items() if v == value)}
    if by == 'css':
        if step['action'] == 'web_address_confirm':
            return {**step, 'value': '.van-dialog__confirm'}
        for old, new in CSS.items():
            if value == new:
                return {**step, 'value': old}
        for old, new in TEXT.items():
            if value == new and old != '暂无门店':
                return {**step, 'by': 'text', 'value': old}
    if by == 'xpath':
        for old, new in XPATH.items():
            value = value.replace(new, old)
        return {**step, 'value': value}
    return step


def map_plan(plan, convert):
    return {**plan, **{key: [convert(step) for step in plan.get(key, [])]
                       for key in ('requires', 'steps')}}
