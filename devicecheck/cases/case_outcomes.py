"""Keep execution gaps out of product-failure counts."""
import re

DATA_GAP = re.compile(
    r'请在已解析用例的本机运行参数中填写|请在云端用例库配置本机目标门店/设备|请在云端脚本与用例库填写|请在测试数据中填写唯一的机器人生产编号|'
    r'未找到可上传门头照的候选门店|指定门店不支持上传门头照|未检测到机编回填|'
    r'尚未分配归属|未通过 App 的注册资格检查|用户名或密码错误|账号或密码错误|'
    r'账号已被锁定|账号不存在|返回 0 条|登录门店选择页未找到可进入的门店')
PARTIAL = '已执行连续匹配的部分步骤，完整用例未完成'


def classify(row):
    status = row.get('status')
    if row.get('result') in ('pass','review') or status in ('已停止','未执行','断言失败'):
        return
    reason = row.get('reason','')
    if reason.startswith(PARTIAL):
        row.update(result='blocked', status='步骤不完整')
    elif status in ('执行受阻','已跳过','前置条件不满足') and DATA_GAP.search(reason):
        row.update(result='blocked', status='数据不足')
    elif status=='已跳过' and reason.startswith(('缺少操作步骤或预期结果','未匹配到可执行步骤')):
        row.update(result='blocked', status='步骤不完整')
