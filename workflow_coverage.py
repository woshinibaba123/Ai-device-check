"""Explicit coverage ledger; an action or terminal model claim is not proof."""
import re

SURVEY_EDITOR_CHECKS=[
    ('text_number','文本和数字：填写实际可见字段，核对回填、必填及数值规则。'),
    ('choices','单选和多选：分别选择实际选项，核对选中值及取消结果。'),
    ('robots','机器人需求：核对总量、各机型数量与实际联动，不用一个字段代替全部。'),
    ('floors','楼层：填写最小/最大及到达楼层，核对范围、条件显隐和本次楼栋的添加/删除。'),
    ('elevators','电梯品牌：有跨楼层/电梯开关时进入可编辑分支，选择当前可用品牌并核对回填。'),
    ('shelves','货架尺寸：有货架需求是/否开关时先选是，显示尺寸后填写本次测试值；仅删除本次新增行。'),
    ('ramps','坡道：有是否坡道开关时先选是，填写实际坡道字段；不能以自己选否造成隐藏为缺功能。'),
    ('media','图片素材：仅添加本次专用测试文件，核对回显、限制与取消。')]

SURVEY_COMPLETION_CHECKS=[
    ('draft','草稿：实际保存并核对业务成功结果。'),
    ('submit','正式提交：实际提交本次工单并核对业务成功结果；草稿成功不能代替。'),
    ('readback','重新打开本次工单，对照实际保存字段和后端详情回读。'),
    ('media_limit','图片限制：实际验证当前控件配置的类型/数量/大小限制与反馈；没有声明的上限不虚构，不套用其他模块阈值。'),
    ('media_cancel','图片取消：实际取消选择及删除本次新增附件，核对数量变化。'),
    ('environment_slope','环境信息页的斜坡/门槛：进入是分支，填写类型及相关字段；工厂页坡度数字不能替代。'),
    ('remote_call','工厂远程呼叫是分支：填写显示的呼叫距离、场地长宽并核对回填；当前场景无入口则具体记录条件。'),
    ('outdoor','工厂室外运行是分支：核对路径/防滑/遮雨子字段的选择与显隐；不能只选否后概括通过。')]

PRIVACY_DOCUMENT_CHECKS=[('summary','隐私政策摘要'),('policy','隐私政策全文'),('agreement','用户协议'),
                         ('collection','个人信息收集清单'),('sharing','第三方信息共享清单'),('permissions','应用权限说明')]

TRANSFER_CHECKS=[('cancel','文件选择取消：实际关闭选择器，核对附件数量不增加。'),
                 ('failure','失败反馈：观察真实失败原因和界面状态，不把失败判为成功上传。'),
                 ('limits','类型/数量/大小限制：使用本次测试文件实际触发并核对当前控件阈值，不只查看提示。'),
                 ('progress','上传进度：实际观察上传中到终态，未触发上传不能判通过。'),
                 ('success','成功回调：至少一个本次测试文件实际上传成功并核对回显/业务结果。'),
                 ('repeat','重复选择：验证按钮/选择器可再次打开且不产生未授权重复提交，只清理本次附件。'),
                 ('download','下载：从实际提供下载按钮的协议、课程或报告详情执行，核对本地结果、对象和返回，不只检查按钮。')]


VIDEO_CHECKS=[('small','小视频：实际选中本次小文件，核对video/mp4类型、实际大小、上传成功接口和回显；PNG不能代替。'),
              ('over','视频上边界：实际接收大于209715200字节的视频，核对200M超限提示且未添加/上传；后端失败不能代替前端限制。'),
              ('under_retry','视频下边界重试：小视频成功后，对本次209714176字节视频最多一次重试，实际成功才通过；仍失败记录具体接口/耗时及blocked，不能再次上传或当超限。')]

def requirements(goal):
    rows=[{'id':'step_'+number,'requirement':text.strip(),'status':'pending'}
          for number,text in re.findall(r'(?m)^\s*(\d+)[.、]\s*(.+)$',goal)]
    if '距离、机型、区域、任务数筛选' in goal:
        filters=[{'id':'filter_'+key,'requirement':name+'筛选：实际选择可用条件，确认结果变化，再恢复原条件；不可只检查其他筛选后概括通过。','status':'pending'}
                 for key,name in [('distance','距离'),('model','机型'),('region','行政区'),('task','任务数')]]
        # Keep the final navigation check last for resume verification.
        rows[max(0,len(rows)-1):max(0,len(rows)-1)]=filters
    if '/reportRecord' in goal and '周报、月报、年报' in goal:
        checks=[('date','日期控件：实际前后切换或选择不同日期，核对结果后恢复原日期；周期Tab切换不能代替日期控件测试。'),
                ('business','报告类型：选择实际业务类型，核对并恢复原条件；不要把报告类型称为设备编号。'),
                ('week','周报：核对周报选中状态、范围和统计内容。'),
                ('month','月报：实际切换月报并核对范围和统计内容。'),
                ('year','年报：实际切换年报并核对范围和统计内容。')]
        rows[max(0,len(rows)-1):max(0,len(rows)-1)]=[{'id':'report_'+key,'requirement':text,'status':'pending'} for key,text in checks]
    if re.search(r'每种.*语言|逐.*语言|多语言',goal):
        for name,pattern in [('日语',r'日语|日、'),('韩语',r'韩语|韩、'),('法语',r'法语|法、'),('泰语',r'泰语|泰、'),('繁体',r'繁体')]:
            if re.search(pattern,goal):
                rows.append({'id':'language_'+name,'requirement':name+'：切换后核对选中项、根导航和功能入口；点击成功不算通过','status':'pending'})
    if 'H5检查日、韩、法、泰、繁体' in goal:
        rows += [{'id':'h5_language_'+code,'requirement':name+' H5：实际选择本语言并进入附近门店H5，核对标题/筛选文字及运行时locale；传参不能代替运行时locale，原生界面不能代替H5。当前未提供语言或功能时保留具体阻塞。','status':'pending'}
                 for code,name in [('ja','日本語'),('ko','한국어'),('fr','Français'),('th','泰语'),('zht','中文繁體')]]
    if '新版编辑器按配置逐项填写' in goal:
        checks=[{'id':'survey_'+key,'requirement':text+' 未提供的字段须分别记录当前场景和缺失条件，不概括通过。','status':'pending'} for key,text in SURVEY_EDITOR_CHECKS+SURVEY_COMPLETION_CHECKS]
        rows[max(0,len(rows)-1):max(0,len(rows)-1)]=checks
    if '个人信息收集清单' in goal and '第三方信息共享清单' in goal:
        checks=[{'id':'document_'+key,'requirement':name+'：实际打开，核对独立标题、正文加载、滚动与返回；其他文档不能代替。','status':'pending'} for key,name in PRIVACY_DOCUMENT_CHECKS]
        checks += [{'id':key,'requirement':text,'status':'pending'} for key,text in [
            ('about_version','关于页：核对实际版本与备案。'),('about_log','问题日志上报：实际触发并核对结果，区分UI提示与接口证据，未核验的层级不能判通过。'),
            ('privacy_history_list','隐私政策历史列表：核对实际入口、版本和日期；无入口具体记录。'),
            ('privacy_history_detail','隐私政策历史详情：实际打开历史版本并核对正文与返回。'),
            ('privacy_settings','权限管理：从实际说明入口跳转系统设置并返回App，核对前后状态。')]]
        rows[max(0,len(rows)-1):max(0,len(rows)-1)]=checks
    if '附件上传类型、数量、大小和回调逐项核验' in goal:
        checks=[{'id':'transfer_'+key,'requirement':text,'status':'pending'} for key,text in TRANSFER_CHECKS]
        rows[max(0,len(rows)-1):max(0,len(rows)-1)]=checks
    if '视频小文件、200MiB上下边界逐项核验' in goal:
        rows[max(0,len(rows)-1):max(0,len(rows)-1)]=[{'id':'media_video_'+key,'requirement':text,'status':'pending'} for key,text in VIDEO_CHECKS]
    if '门店配置入口' in goal and 'SharedPreferences' in goal:
        checks=[('store_list_basics','门店列表基本项：实际核对完整名称、空结果、清空搜索及返回。'),
                ('store_long_name','长名称显示：记录真实较长名称样例与缩字/截断/省略、边界表现；当前AutoSizeText单行缩放没有强制省略号，不以无省略号直接判缺数据。'),
                ('store_pagination','分页：在支持追加加载的选择/配置列表确认新页或追加条目证据；仅把当前页已有行滚入视野不代表翻页。'),
                ('store_home_context','首页展示对象：本地选择改变后，实际核对首页对应门店名称/统计对象；仅配置ID改变不能代替页面数据，无统计对象时单独记录。')]
        rows[max(0,len(rows)-1):max(0,len(rows)-1)]=[{'id':key,'requirement':text,'status':'pending'} for key,text in checks]
    return rows


def final_return_check(rows):
    numbered=[r for r in rows if re.fullmatch(r'step_\d+',r.get('id',''))]
    if not numbered:return None
    last=max(numbered,key=lambda r:int(r['id'][5:]))
    text=last.get('requirement','')
    # Appended evidence ledgers are not navigation. Never reset a successful
    # submit merely because it happens to be the last numbered requirement.
    if re.search(r'提交|保存|支付|退款|删除',text) and not re.match(r'返回|恢复|完成后返回',text):return None
    return last if re.search(r'(?:返回|回)(?:到)?(?:当前|本|原)?(?:App|应用|首页|模块|入口|列表|我的|语言页|地图|登录)|恢复.*(?:简体|语言)',text,re.I) else None


def record(rows,updates,round_number):
    if not isinstance(updates,list):return
    for update in updates:
        if not isinstance(update,dict):continue
        row=next((r for r in rows if r['id']==update.get('id')),None)
        evidence=update.get('evidence')
        # Done itself cannot certify a workflow. Require separate observations
        # from earlier rounds and preserve their provenance in the report.
        if row is None or update.get('status') not in ('observed','blocked') or not isinstance(evidence,str) or len(evidence.strip())<8:continue
        if update['status']=='observed' and re.search(r'待(?:后续|核对|确认|验证|继续|独立验证|补充)|尚未(?:核对|确认|验证|执行)|未(?:证实|核实|覆盖)|归属.*待|尚待|正在(?:逐项)?(?:填写|输入|核对|测试|查看)|(?:填写|测试|验证|联动)进行中|准备(?:点击|输入)|仍需(?:填写|核对|验证)',evidence):
            continue
        if update['status']=='observed' and re.search(r'随后(?:将|会)|尚需|还需|接下来|等待.*保存|未保存|保存未成功|保存结果未确认',evidence):continue
        if update['status']=='observed' and re.search(r'即将(?:点击|输入|核对|返回|检查|验证|切换)',evidence):continue
        if update['status']=='observed' and re.search(r'整体仍待|部分记录|本项按.*子项|整体.*(?:未闭合|未完成)',evidence):continue
        if update['status']=='observed' and row['id']=='transfer_limits' and not all(
                word in evidence for word in ('类型','数量','大小')):
            continue
        if update['status']=='observed' and row['id']=='transfer_failure' and re.search(
                r'无(?:任何)?(?:可见)?(?:错误|失败)(?:反馈|提示)|结果不明|未成功上传且无',evidence):
            continue
        if update['status']=='observed' and row['id']=='transfer_progress' and re.search(
                r'未见.*进度|无进行中进度|仅.*终态|成功回显.*佐证',evidence):
            continue
        if update['status']=='observed' and row['id']=='transfer_download' and re.search(
                r'(?:内容|格式|一致性).*(?:受阻|不符|错误|未成功)|非(?:标准)?DOCX',evidence,re.I):
            continue
        language_check=(row['id'].startswith('language_') or '每种语言分别执行完整导航链' in row.get('requirement',''))
        if update['status']=='blocked' and language_check and re.search(r'闭环进行中|闭环未完成|尚未回语言页',evidence):
            continue
        if update['status']=='observed' and language_check and re.search(r'待|尚未|还差|未完成|进行中|需在下一步|本轮未|暂记|历史.*为准|基本完成',evidence):
            continue
        if update['status']=='observed' and language_check and not (
                re.search(r'(?:根导航|底部(?:导航|标签)|root navigation)[^；。]*?(?:[/、|,，][^；。]*){3}',evidence,re.I) and
                re.search(r'功能入口|业务入口|function entr',evidence,re.I)):
            continue
        if update['status']=='observed' and row['id'].startswith('h5_language_'):
            aliases={'ja':'ja(?:[-_]JP)?','ko':'ko(?:[-_]KR)?','fr':'fr(?:[-_]FR)?','th':'th(?:[-_]TH)?','zht':'zht|zh[-_](?:TW|HK|Hant)'}
            code=row['id'][len('h5_language_'):]
            expected=aliases.get(code,'(?!)')
            if not ('H5' in evidence and all(word in evidence for word in ('标题','筛选'))
                    and re.search(r'(?:locale|i18n)\s*[=:：为是]\s*[\"\x27]?(?:'+expected+r')(?![\w-])',evidence,re.I)
                    and not re.search(r'不一致|不匹配|仅传参|无法确认|未翻译',evidence)):
                continue
        if update['status']=='observed' and row['id'].startswith('document_'):
            markers={'document_summary':('隐私','摘要'),'document_policy':('隐私政策',),'document_agreement':('用户协议',),
                     'document_collection':('个人信息','收集'),'document_sharing':('第三方','共享'),'document_permissions':('权限','说明')}
            if not all(word in evidence for word in markers.get(row['id'],())):continue
            if row['id']=='document_policy' and '摘要' in evidence and not re.search(r'全文|完整隐私政策',evidence):continue
        if update['status']=='observed' and row['id']=='survey_shelves' and not (
                '货架' in evidence and re.search(r'尺寸|长.{0,8}宽|宽.{0,8}高',evidence)):
            continue
        if update['status']=='observed' and row['id']=='survey_floors' and not (
                all(word in evidence for word in ('最小','最大','到达')) and
                re.search(r'添加|新增',evidence) and re.search(r'删除|移除',evidence)):
            continue
        if update['status']=='observed' and row['id']=='survey_media_cancel' and not (
                '取消' in evidence and re.search(r'删除|移除',evidence)):
            continue
        if update['status']=='observed' and '分别保存草稿及正式提交' in row.get('requirement','') and not (
                '草稿' in evidence and '正式提交' in evidence and re.search(r'重新打开|回读',evidence)):
            continue
        status=update['status']
        if status=='observed' and re.search(r'整体(?:维持|仍|保持|为|判定为)?.{0,12}(?:blocked|受阻)|无权限部分仍blocked',evidence,re.I):
            status='blocked'
        row.update(status=status,evidence=evidence[:1500],round=round_number,provenance='visual_model_observation')
    reconcile(rows)


def reconcile(rows):
    """Summaries follow their individual evidence, never override it."""
    final=next((r for r in rows if '恢复中文简体并返回首页' in r.get('requirement','')),None)
    if final and final.get('status')=='observed' and any(r is not final and r.get('status')=='pending' for r in rows):
        final['status']='pending'
        for key in ('evidence','round','provenance'):final.pop(key,None)
    groups=[('距离、机型、区域、任务数筛选',['filter_'+k for k in ('distance','model','region','task')],'filter'),
            ('日期、报告类型或设备筛选',['report_date','report_business'],'report'),
            ('逐一切换当前页面实际提供的日报、周报、月报、年报',['report_week','report_month','report_year'],'report'),
            ('新版编辑器按配置逐项填写',['survey_'+key for key,_ in SURVEY_EDITOR_CHECKS],'survey_editor'),
            ('覆盖字段联动、条件显隐',['survey_'+key for key in ('choices','robots','floors','shelves','ramps','media','media_limit','media_cancel','environment_slope','remote_call','outdoor')],'survey_conditions')]
    groups += [('分别保存草稿及正式提交',['survey_draft','survey_submit','survey_readback'],'survey_persistence')]
    groups += [('更多中逐一打开',['document_'+key for key,_ in PRIVACY_DOCUMENT_CHECKS],'privacy_documents'),
               ('我的 → 关于，分别检查版本',['about_version','about_log'],'about'),
               ('隐私政策历史列表与历史详情',['privacy_history_list','privacy_history_detail'],'privacy_history'),
               ('权限管理页检查授权说明',['document_permissions','privacy_settings'],'privacy_permissions')]
    groups += [('文件选取取消、失败、超限、进度、成功回调',['transfer_'+key for key in ('cancel','failure','limits','progress','success','repeat')],'file_transfer')]
    groups += [('H5检查日、韩、法、泰、繁体',['h5_language_'+code for code in ('ja','ko','fr','th','zht')],'h5_languages')]
    groups += [('视频小文件、200MiB上下边界逐项核验',['media_video_'+key for key,_ in VIDEO_CHECKS],'video_boundaries')]
    groups += [('检查完整名称、长名称显示',['store_list_basics','store_long_name','store_pagination','store_home_context'],'store_list')]
    for marker,identifiers,kind in groups:
        group=next((r for r in rows if marker in r.get('requirement','')),None)
        parts=[next((r for r in rows if r['id']==key),None) for key in identifiers]
        if group is None or not all(parts):continue
        if any(r['status']=='pending' for r in parts):
            group['status']='pending'
            for field in ('evidence','round','provenance'):group.pop(field,None)
            continue
        group.update(status='observed' if all(r['status']=='observed' for r in parts) else 'blocked',
                     evidence='；'.join(r['requirement'].split('：')[0]+'：'+r.get('evidence','') for r in parts)[:1500],
                     provenance='aggregated_explicit_'+kind+'_observations')


def pending(rows):
    return [r for r in rows if r['status']=='pending']
