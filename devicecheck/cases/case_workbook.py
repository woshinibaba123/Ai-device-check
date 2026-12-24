"""Read case libraries and patch result cells without rebuilding the source XLSX."""
import json
import io
import math
import unicodedata
import posixpath
import re
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

NS={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
REL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
MAX_SIZE=30*1024*1024

def column(number):
    text=''
    while number:
        number,remainder=divmod(number-1,26);text=chr(65+remainder)+text
    return text

def column_number(address):
    value=0
    for ch in re.match(r'[A-Z]+',address)[0]:value=value*26+ord(ch)-64
    return value

def checked_path(value):
    path=Path(value).expanduser().resolve()
    if path.suffix.lower()!='.xlsx' or not path.is_file():raise ValueError('请选择存在的 .xlsx 用例文件')
    if path.stat().st_size>MAX_SIZE:raise ValueError('用例文件不能超过 30 MB')
    return path

def mobile_scope(case):
    title=case['title'];group=case.get('group','');text=title+' '+case.get('steps','')
    if re.search(r'压测|压力测试|埋点按照|接口性能',title):return False,'接口/埋点专项，不属于手机页面自动化'
    if group.startswith('云平台'):return False,'云平台用例'
    if group.startswith(('小程序','小程序端')) and not re.search(r'手机\s*APP|手机端|移动端',title,re.I):return False,'小程序用例'
    if re.search(r'验证小程序|小程序隐藏',title) and not re.search(r'手机\s*APP',title,re.I):return False,'小程序用例'
    if '小程序' in text and not re.search(r'手机|\bapp\b|安卓|Android|iOS',text,re.I):return False,'仅涉及小程序的步骤'
    if re.search(r'手机|APP|app|安卓|Android|iOS|IOS',text+group):return True,'手机 App 或手机联动用例'
    return True,'手机用例表中的页面/业务用例，执行前仍需核对条件'

def read(path):
    path=checked_path(path)
    content=path.read_bytes()
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(i.file_size for i in archive.infolist())>120*1024*1024:raise ValueError('解压内容过大')
        strings=[]
        if 'xl/sharedStrings.xml' in archive.namelist():
            strings=[''.join(n.itertext()) for n in ET.fromstring(archive.read('xl/sharedStrings.xml')).findall('m:si',NS)]
        rels={r.attrib['Id']:r.attrib['Target'] for r in ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))}
        sheets=[];cases=[]
        for sheet in ET.fromstring(archive.read('xl/workbook.xml')).findall('m:sheets/m:sheet',NS):
            target=rels[sheet.attrib['{'+REL+'}id']]
            target=target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
            xml=ET.fromstring(archive.read(target));rows=[]
            for row in xml.findall('m:sheetData/m:row',NS):
                values={}
                for cell in row.findall('m:c',NS):
                    value=cell.find('m:v',NS);value=value.text if value is not None else ''
                    if cell.get('t')=='s':value=strings[int(value)]
                    elif cell.get('t')=='inlineStr':value=''.join(t.text or '' for t in cell.findall('.//m:t',NS))
                    values[column_number(cell.get('r'))]=value or ''
                rows.append((int(row.get('r')),values))
            header=next(((n,v) for n,v in rows if '标题' in v.values() and ('步骤描述' in v.values() or '操作步骤' in v.values())),None)
            if not header:continue
            hn,hv=header;headers={str(v).strip():k for k,v in hv.items() if v}
            info={'name':sheet.get('name'),'xml':target,'header_row':hn,'last_column':max(headers.values()),'result_column':headers.get('执行结果'),'evidence_column':headers.get('实际结果与证据')};sheets.append(info)
            modules=['','','','']
            for nr,values in rows:
                if nr<=hn:continue
                def get(*names):return next((str(values.get(headers[k],'')) for k in names if k in headers),'')
                if not get('标题').strip():continue
                for index,key in enumerate(('一级模块','二级模块','三级模块','四级模块')):
                    if get(key):modules[index]=get(key);modules[index+1:]=['']*(3-index)
                case={'id':sheet.get('name')+':'+str(nr),'sheet':sheet.get('name'),'row':nr,'module':' / '.join(x for x in modules if x and x!='\\'),'title':get('标题'),'group':get('所属分组'),'priority':get('用例等级') or ('P0' if 'P0' in sheet.get('name','') else '未标注'),'precondition':get('前置条件'),'steps':get('步骤描述','操作步骤'),'expected':get('预期结果'),'plan_text':get('自动化步骤','自动化脚本'),'test_data':get('测试数据','输入数据')}
                case['mobile'],case['scope_reason']=mobile_scope(case)
                cases.append(case)
                if len(cases)>10000:raise ValueError('最多导入 10000 条用例')
    if not cases:raise ValueError('未找到包含“标题、步骤描述/操作步骤、预期结果”的用例表')
    return {'path':str(path),'content':content,'sheets':sheets,'cases':cases}

def summary(book):
    return {'total':len(book['cases']),'mobile':sum(c['mobile'] for c in book['cases']),'excluded':sum(not c['mobile'] for c in book['cases']),'priorities':dict(Counter(c['priority'] for c in book['cases'] if c['mobile'])),'sheets':[{'name':s['name'],'count':sum(c['sheet']==s['name'] for c in book['cases'])} for s in book['sheets']]}

STEP_STATUS={'pass':'OK','observed':'已记录','review':'待复核','reused':'复用导航',
             'fail':'失败','blocked':'执行受阻','skipped':'跳过','not_run':'未执行'}


def step_details(result):
    details=[]
    for step in result.get('steps',[])+result.get('pending_steps',[]):
        web=step.get('web',{})
        target=step.get('target') or web.get('selector','')
        reason=step.get('review_reason') or step.get('reason') or step.get('note') or web.get('note','')
        actual='；'.join(web.get('texts') or web.get('messages') or step.get('messages') or [])[:350]
        if not actual and step.get('status')=='review':
            actual=web.get('actual_text') or step.get('actual_text') or ''
        status=STEP_STATUS.get(step.get('status'),step.get('status',''))
        elapsed=f"{step['elapsed_ms']/1000:.2f} 秒" if 'elapsed_ms' in step else ''
        timing=step.get('id_action_timing')
        id_elapsed=(f"ID 定位到触发 {timing['total_ms']:.2f} ms"
                    f"（查找 {timing['lookup_ms']:.2f} ms，触发 {timing['trigger_ms']:.2f} ms）") if timing else ''
        details.append(' · '.join(str(x) for x in (step.get('number',''),status,step.get('action',''),elapsed,id_elapsed,target,reason,actual) if x!=''))
    return '\n'.join(details)


def review_details(result):
    return '\n'.join(' · '.join(str(value) for value in (item.get('number',''),item.get('target',''),item['reason']) if value!='')
                     for item in result.get('review_items',[]))


def annotate(book,results,destination):
    """Only add automation columns; all other ZIP entries and original cells survive."""
    by_id={r['id']:r for r in results}
    with zipfile.ZipFile(io.BytesIO(book['content'])) as source,zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as output:
        changes={}
        workbook_xml=source.read('xl/workbook.xml').decode('utf-8')
        if '<calcPr' in workbook_xml:
            workbook_xml=re.sub(r'<calcPr\b[^>]*/>', '<calcPr calcId="191029" fullCalcOnLoad="1" forceFullCalc="1" calcMode="auto"/>',workbook_xml)
        else:workbook_xml=workbook_xml.replace('</workbook>','<calcPr calcId="191029" fullCalcOnLoad="1" forceFullCalc="1" calcMode="auto"/></workbook>')
        changes['xl/workbook.xml']=workbook_xml.encode('utf-8')
        wrapped_style=None
        if 'xl/styles.xml' in source.namelist():
            styles=source.read('xl/styles.xml').decode('utf-8')
            match=re.search(r'(<cellXfs\b[^>]*>)(.*?)(</cellXfs>)',styles,re.S)
            if match:
                wrapped_style=len(ET.fromstring('<x>'+match[2]+'</x>'))
                opening=re.sub(r'count="\d+"','count="'+str(wrapped_style+1)+'"',match[1])
                extra='<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
                changes['xl/styles.xml']=(styles[:match.start()]+opening+match[2]+extra+match[3]+styles[match.end():]).encode('utf-8')
        for sheet in book['sheets']:
            entries={sheet['header_row']:['自动化备注','自动化执行状态','自动化原因','自动化证据','自动化步骤明细','待复核项']}
            actual={}
            for case in book['cases']:
                if case['sheet']!=sheet['name']:continue
                result=by_id.get(case['id'],{})
                if result:actual[case['row']]=result
                entries[case['row']]=[result.get('result',''),result.get('status','未执行' if case['mobile'] else '排除非手机'),result.get('reason',case['scope_reason'] if not case['mobile'] else '尚未执行'),'; '.join(result.get('screenshots',[])),step_details(result),review_details(result)]
            raw=source.read(sheet['xml']).decode('utf-8')
            def patch_row(match):
                start,content,end=match.groups();nr=int(re.search(r'\br="(\d+)"',start)[1])
                if nr not in entries:return match[0]
                if nr in actual:
                    result=actual[nr]
                    status=result.get('status','未执行')
                    visible='未执行' if status=='已停止' else 'pass' if result.get('result')=='pass' else 'blocked' if result.get('result') in ('blocked','skip') or status in ('待转换','执行受阻','前置条件不满足','前序阶段未通过','已跳过') else '未执行' if status in ('未执行','已停止') else 'fail'
                    for field,value in (('result_column',visible),('evidence_column',result.get('reason','')+'\n'+'; '.join(result.get('screenshots',[])))):
                        if not sheet.get(field):continue
                        addr=column(sheet[field])+str(nr)
                        pattern=r'<c\b(?=[^>]*\br="'+addr+r'")[^>]*?(?:/>|>.*?</c>)'
                        old=re.search(pattern,content,re.S)
                        style=re.search(r'\bs="(\d+)"',old[0]) if old else None
                        clean=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',str(value))[:32000]
                        cell='<c r="'+addr+'"'+(' s="'+style[1]+'"' if style else '')+' t="inlineStr"><is><t xml:space="preserve">'+escape(clean)+'</t></is></c>'
                        content=re.sub(pattern,lambda _:cell,content,flags=re.S) if old else content+cell
                for offset,value in enumerate(entries[nr],1):
                    addr=column(sheet['last_column']+offset)+str(nr)
                    content=re.sub(r'<c\b(?=[^>]*\br="'+addr+r'")[^>]*?(?:/>|>.*?</c>)','',content,flags=re.S)
                    clean=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',str(value))[:32000]
                    content+='<c r="'+addr+'"'+(' s="'+str(wrapped_style)+'"' if wrapped_style is not None else '')+' t="inlineStr"><is><t xml:space="preserve">'+escape(clean)+'</t></is></c>'
                if nr!=sheet['header_row']:
                    widths=[16,26,80,80,85,70]
                    needed=max(sum(max(1,math.ceil(sum(2 if unicodedata.east_asian_width(ch) in ('W','F') else 1 for ch in line)/width))
                                   for line in str(value).split('\n')) for value,width in zip(entries[nr],widths))
                    height=max(float((re.search(r'\bht="([\d.]+)"',start) or [None,'15'])[1]),min(max(needed,2)*15,400))
                    start=re.sub(r'\s(?:ht|customHeight)="[^"]*"','',start)[:-1]+' ht="'+str(height)+'" customHeight="1">'
                return start+content+end
            raw=re.sub(r'(<row\b[^>]*>)(.*?)(</row>)',patch_row,raw,flags=re.S)
            # Used-range metadata must include the appended columns.
            dimension=re.search(r'<dimension\b[^>]*\bref="([^"]+)"',raw)
            last=max(entries);last_col=sheet['last_column']+6
            if dimension:
                end=dimension[1].split(':')[-1]
                last=max(last,int(re.search(r'\d+',end)[0]));last_col=max(last_col,column_number(end))
            raw=re.sub(r'<dimension\b[^>]*/>',lambda m:'<dimension ref="A1:'+column(last_col)+str(last)+'"/>',raw,count=1)
            # Split inherited column ranges so only the new result columns widen.
            cols=re.search(r'<cols>(.*?)</cols>',raw,re.S)
            definitions=[]
            if cols:
                for item in re.findall(r'<col\b[^>]*/>',cols[1]):
                    attrs=dict(ET.fromstring(item).attrib);low=int(attrs['min']);high=int(attrs['max'])
                    for left,right in ((low,min(high,sheet['last_column'])),(max(low,sheet['last_column']+7),high)):
                        if left<=right:definitions.append({**attrs,'min':str(left),'max':str(right)})
            for offset,width in enumerate((16,26,80,80,85,70),1):
                index=str(sheet['last_column']+offset)
                definitions.append({'min':index,'max':index,'width':str(width),'customWidth':'1'})
            definitions.sort(key=lambda d:int(d['min']))
            newcols='<cols>'+''.join('<col '+' '.join(k+'="'+escape(v)+'"' for k,v in d.items())+'/>' for d in definitions)+'</cols>'
            raw=raw[:cols.start()]+newcols+raw[cols.end():] if cols else raw.replace('<sheetData>',newcols+'<sheetData>',1)
            changes[sheet['xml']]=raw.encode('utf-8')
        for item in source.infolist():output.writestr(item,changes.get(item.filename,source.read(item.filename)))


def result_label(result):
    status=result.get('status')
    if status in ('未执行','已停止','断言失败','数据不足','步骤不完整'):return status
    if status in ('执行受阻','前置条件不满足','前序阶段未通过'):
        return '部分执行' if result.get('steps') else '执行受阻'
    if status in ('待转换','已跳过'):return '跳过'
    return {'pass':'通过','fail':'失败','skip':'跳过','review':'待复核',
            'blocked':'执行受阻'}.get(result.get('result'),'未执行')


def export_results(book, results, destination):
    """Original workbooks retain their layout; parsed/AI suites get a result workbook."""
    if zipfile.is_zipfile(io.BytesIO(book.get('content', b''))):
        return annotate(book, results, destination)
    by_id={r['id']:r for r in results}
    headers=['用例ID','标题','等级','前置条件','操作步骤','预期结果','测试数据','判定','执行状态','原因','已执行步骤','证据','步骤明细','待复核项']
    counts=Counter(map(result_label,results))
    with_review=sum(bool(r.get('review_items')) for r in results)
    pass_with_review=sum(r.get('result')=='pass' and bool(r.get('review_items')) for r in results)
    categories=('通过','断言失败','失败','数据不足','步骤不完整','部分执行','执行受阻','未执行','已停止','跳过','待复核')
    rows=[['自动化测试结果'],[value for label in categories for value in (label,counts[label])]+
          ['含复核项',with_review,'通过但含复核项',pass_with_review],
          ['执行判定与待复核项分别记录'],headers]
    for c in book['cases']:
        r=by_id.get(c['id'],{})
        rows.append([c['id'],c['title'],c.get('priority',''),c.get('precondition',''),c.get('steps',c.get('description','')),
                     c.get('expected',''),c.get('test_data',''),result_label(r),r.get('status','未执行'),
                     r.get('reason',c.get('ai_pending','尚未执行')),len(r.get('steps',[])),'; '.join(r.get('screenshots',[])),step_details(r),review_details(r)])
    def cell(value,addr,style):
        if type(value) in (int,float):return f'<c r="{addr}" s="{style}"><v>{value}</v></c>'
        clean=re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]','',str(value))[:32767]
        return f'<c r="{addr}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(clean)}</t></is></c>'
    xml_rows=[]
    widths=[24,48,8,45,60,65,35,12,24,65,14,35,85,70]
    for nr,row in enumerate(rows,1):
        style=2 if nr==4 else 3 if nr==1 else 1
        height=26 if nr<=4 else min(360,max(50,max((max(len(line) for line in str(v).split('\n'))/max(6,widths[i]/2)+str(v).count('\n'))*15 for i,v in enumerate(row))))
        xml_rows.append(f'<row r="{nr}" ht="{height:.0f}" customHeight="1">'+''.join(cell(v,column(i)+str(nr),style) for i,v in enumerate(row,1))+'</row>')
    columns=''.join(f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i,w in enumerate(widths,1))
    sheet=f'''<worksheet xmlns="{NS['m']}"><dimension ref="A1:N{len(rows)}"/><sheetViews><sheetView workbookViewId="0" showGridLines="0"><pane xSplit="2" ySplit="4" topLeftCell="C5" activePane="bottomRight" state="frozen"/></sheetView></sheetViews><cols>{columns}</cols><sheetData>{''.join(xml_rows)}</sheetData><autoFilter ref="A4:N{len(rows)}"/></worksheet>'''
    styles=f'''<styleSheet xmlns="{NS['m']}"><fonts count="3"><font><sz val="11"/><name val="Arial"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Arial"/></font><font><b/><sz val="15"/><name val="Arial"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF263B50"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf><xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    parts={
      '[Content_Types].xml':'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
      '_rels/.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="'+REL+'/officeDocument" Target="xl/workbook.xml"/></Relationships>',
      'xl/workbook.xml':f'<workbook xmlns="{NS["m"]}" xmlns:r="{REL}"><sheets><sheet name="用例执行结果" sheetId="1" r:id="rId1"/></sheets></workbook>',
      'xl/_rels/workbook.xml.rels':'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="'+REL+'/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="'+REL+'/styles" Target="styles.xml"/></Relationships>',
      'xl/styles.xml':styles,'xl/worksheets/sheet1.xml':sheet}
    destination=Path(destination);temp=destination.with_suffix('.tmp')
    with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED) as z:
        for name,xml in parts.items():z.writestr(name,'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'+xml)
    temp.replace(destination)
