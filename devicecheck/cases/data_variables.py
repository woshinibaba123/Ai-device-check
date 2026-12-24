"""Case-local data templates. Only business strings can be interpolated."""
import re
from devicecheck.automation.automation import xpath_literal

LINE = re.compile(r'^[ \t]*(?:【\d+】[ \t]*)?([^\s：:=＝{}\r\n][^：:=＝{}\r\n]{0,79}?)[ \t]*[：:=＝]([^\r\n]*)', re.M)
REF = re.compile(r'\$\{([^{}\r\n]+)\}')
SECRET = re.compile(r'账号|帐号|密码|口令|令牌|密钥|凭据|account|password|passwd|token|secret|api[ _-]?key|^(?:user[ _-]?name|pwd)$',re.I)
RUNTIME = {'storefront_store','storefront_store_id'}
PROMPT = """测试数据每行“变量名=值”或“变量名：值”（含中英文等号和冒号，支持【序号】）。优先在搜索、输入、点击、断言的 text 或标签 value 中引用已定义的 ${变量名}，同一数据的输入和核验复用同一变量，不写死样例。XPath 中引用放在引号内。不要编造变量，不替换动作、接口、控件ID、登录凭据，账号密码只走 input_local。"""


class DataError(ValueError):
    pass


def assignments(data):
    values={}
    for key,value in LINE.findall(data or ''):
        key=key.strip()
        if SECRET.search(key):
            continue
        values.setdefault(key,set()).add(value.strip())
    return values


def check_credentials(data):
    for key,value in LINE.findall(data or ''):
        if SECRET.search(key.strip()) and value.strip() not in ('','[已隐藏]','[本机数据]'):
            raise DataError('账号、密码等凭据请使用本机安全配置，不可填写在测试数据中')


def references(plan):
    if isinstance(plan,str):
        yield from (m[1].strip() for m in REF.finditer(plan) if m[1] not in RUNTIME)
    elif isinstance(plan,dict):
        for value in plan.values():yield from references(value)
    elif isinstance(plan,list):
        for value in plan:yield from references(value)


def selector(text,by,replace):
    # Re-quote whole literals, including mixed literal text and variables.
    quoted=re.compile(r''''[^']*'|"[^"]*"''')
    parts=[]
    pos=0
    for match in quoted.finditer(text):
        outside=text[pos:match.start()]
        if list(references(outside)):raise DataError('选择器中的变量必须放在引号内')
        parts.append(outside)
        raw=match[0]
        if list(references(raw)):
            value=REF.sub(replace,raw[1:-1])
            if by=='xpath':raw=xpath_literal(value)
            else:
                quote=raw[0]
                raw=quote+value.replace(chr(92),chr(92)*2).replace(quote,chr(92)+quote)+quote
        parts.append(raw)
        pos=match.end()
    if list(references(text[pos:])):raise DataError('选择器中的变量必须放在引号内')
    return ''.join(parts)+text[pos:]


def resolve(plan,data):
    if not isinstance(plan,dict):return plan
    check_credentials(data)
    values=assignments(data)
    names=set(references(plan))
    if any(SECRET.search(key) for key in names):
        raise DataError('登录凭据占位符不可作为测试变量，请使用本机安全配置')
    # Imported workbooks also use repeated enumeration lines as documentation.
    conflicts=sorted(k for k,v in values.items() if len(v)>1 and
                     (k in names or k not in ('文案/枚举','枚举','按钮文案')))
    missing=sorted(k for k in names if not values.get(k) or values[k]=={''})
    errors=[]
    if conflicts:errors.append('同名变量值冲突：'+'、'.join(conflicts))
    if missing:errors.append('缺少必需变量：'+'、'.join(missing))
    if errors:raise DataError('；'.join(errors))
    if not names:return plan

    def replace(m):
        if m[1] in RUNTIME:return m[0]
        val=next(iter(values[m[1].strip()]))
        if '${' in val or val in ('[本机数据]','[已隐藏]'):
            raise DataError('变量不可嵌套或使用脱敏占位值')
        return val

    def bind(step):
        if not isinstance(step,dict) or not list(references(step)):return step
        item=dict(step)
        action=item.get('action','')
        if not isinstance(action,str):raise DataError('操作类型无效')
        for field,text in step.items():
            if not list(references(text)):continue
            if field not in ('text','value') or not isinstance(text,str) or not (
                action in ('input','tap','web_input','web_tap','web_assert','web_assert_input','web_observe','assert')
                or action.startswith('assert_')):
                raise DataError('变量只能绑定搜索、输入、点击和断言的业务内容')
            by=step.get('by','text' if action.startswith('web_') else 'label')
            if field=='value' and by in ('id','field','target'):
                raise DataError('变量不能替换控件 ID 或角色，请绑定业务文案')
            item[field]=selector(text,by,replace) if field=='value' and by in ('xpath','css') else REF.sub(replace,text)
        if action in ('input','web_input') and SECRET.search(str(item.get('value',''))):
            raise DataError('登录输入必须使用本机安全配置')
        return item

    result=dict(plan)
    for key in ('steps','requires'):
        if isinstance(plan.get(key),list):result[key]=[bind(s) for s in plan[key]]
    if list(references(result)):raise DataError('存在不支持的变量位置')
    return result


def mask_credentials(data):
    """Avoid carrying spreadsheet credentials into library records or AI context."""
    return LINE.sub(lambda m:m[1].strip()+'=[本机数据]' if SECRET.search(m[1].strip()) else m[0],data)


def prefer_references(plan,data):
    """Convert only unambiguous, whole input samples in newly generated plans."""
    if not plan:return plan
    by_value={}
    for key,values in assignments(data).items():
        if len(values)!=1 or key in RUNTIME or key in ('枚举','文案/枚举','按钮文案'):continue
        value=next(iter(values))
        if value and '${' not in value and not value.startswith('['):
            by_value.setdefault(value,[]).append(key)
    if not by_value:return plan
    steps=[]
    for step in plan['steps']:
        action=step['action']
        keys=by_value.get(step.get('text'),[])
        if (len(keys)==1 and action in ('input','web_input','assert_input','web_assert_input','web_assert')
                and not SECRET.search(step.get('value',''))):
            step={**step,'text':'${'+keys[0]+'}'}
        steps.append(step)
    return {**plan,'steps':steps}
