"""Read-only current-survey geometry; all actions remain physical UI touches."""
import re
from devicecheck.devices import debug_overlay

TARGETS_JS="""(()=>{if(!location.pathname.endsWith('/survey.html')||!location.hash.startsWith('#/edit'))return null;const vs=[...new Set([...document.querySelectorAll('*')].map(e=>e.__vue__).filter(Boolean))];const root=vs.find(v=>v.$options.name==='SurveyEditV2');if(!root)return null;const targets=[];for(const v of vs){if(v.$options.name!=='FieldDispatcher'||!v.visible||!v.$el?.querySelectorAll)continue;const f=v.field,q=v.$el.closest('.question-block');const question=q?.querySelector('.form-item>.row')?.textContent.trim()||'';const label=f.label?v.$t(f.label):question;const selector=f.type==='bool'?'.select-item':f.type==='text'||f.type==='digit'?'input':null;if(!selector)continue;for(const e of v.$el.querySelectorAll(selector)){const r=e.getBoundingClientRect();if(r.width<=0||r.height<=0||r.top<100||r.bottom>innerHeight-60)continue;targets.push({type:f.type,model:f.model,label,question,option:f.type==='bool'?e.textContent.trim():null,rect:{x:r.x,y:r.y,width:r.width,height:r.height}});}}return {survey_id:String(root.appRouteQuery?.surveyId||''),store_id:String(root.getSurveyDetail?.storeId||''),width:innerWidth,height:innerHeight,targets};})()"""


def choose_target(state,label,action,data,image_size):
    if not isinstance(state,dict) or not data.get('survey_id'):return None
    if state.get('survey_id')!=str(data['survey_id']) or state.get('store_id')!=data.get('store_id'):return None
    normalize=lambda s:re.sub(r'[\W_]|^\d+','',str(s))
    wanted=normalize(label)
    option=re.search(r'[「“\"](是|否)[」”\"]',label)
    matches=[]
    for target in state.get('targets',[]):
        name=normalize(target.get('label',''))
        if len(name)<3 or name not in wanted:continue
        if action=='input' and target.get('type') not in ('text','digit'):continue
        if action=='tap' and (target.get('type')!='bool' or not option or target.get('option')!=option[1]):continue
        matches.append(target)
    if len(matches)!=1:return None
    width,height=image_size;scale=width/state['width'];top=height-state['height']*scale
    if not 0<=top<height*.06:return None
    rect=matches[0]['rect'];x=(rect['x']+rect['width']/2)*scale;y=top+(rect['y']+rect['height']/2)*scale
    if not(0<x<width and height*.06<y<height*.94):return None
    return {'center':[x,y],'field_type':matches[0].get('type'),'model':matches[0].get('model')}


def numeric_input(point,key,text,data):
    if not point or point.get('field_type')!='digit' or re.fullmatch(r'\d+(?:\.\d+)?',text):return key,text
    fallback=data.get('test_number')
    if not isinstance(fallback,str) or not re.fullmatch(r'\d+(?:\.\d+)?',fallback):
        raise ValueError('数字字段没有有效的本地数字测试数据，未清空或输入')
    return 'test_number',fallback


def locate(explorer,label,action,data,image_size):
    return choose_target(debug_overlay.suppress(explorer,TARGETS_JS),label,action,data,image_size)


SCROLL_JS="""(()=>{if(!location.pathname.endsWith('/survey.html')||!location.hash.startsWith('#/edit'))return null;const root=[...document.querySelectorAll('*')].map(e=>e.__vue__).find(v=>v?.$options?.name==='SurveyEditV2');if(!root)return null;return {survey_id:String(root.appRouteQuery?.surveyId||''),store_id:String(root.getSurveyDetail?.storeId||''),height:innerHeight,questions:[...document.querySelectorAll('.question-block')].map(e=>({key:e.dataset.questionKey,rect:e.getBoundingClientRect().toJSON()})).filter(q=>q.rect.width>0)};})()"""


def choose_scroll_direction(state,reason,data):
    if not isinstance(state,dict) or not data.get('survey_id'):return None
    if state.get('survey_id')!=str(data['survey_id']) or state.get('store_id')!=data.get('store_id'):return None
    names={'远程呼叫':'remoteCall','室外运行':'hasOutdoorRunningArea'}
    keys=[v for k,v in names.items() if k in reason]
    if len(keys)!=1:return None
    questions=[q for q in state.get('questions',[]) if q.get('key')==keys[0]]
    if len(questions)!=1:return None
    rect=questions[0]['rect'];height=state['height']
    if rect['top']>height*.70:return 'up'
    if rect['bottom']<height*.25:return 'down'
    return None


VALIDATION_JS="""(()=>{if(!location.pathname.endsWith('/survey.html')||!location.hash.startsWith('#/edit'))return null;const v=[...document.querySelectorAll('*')].map(e=>e.__vue__).find(v=>v?.$options?.name==='SurveyEditV2');if(!v)return null;const r=v.formStore.validate(v.schema);return {survey_id:String(v.appRouteQuery.surveyId),store_id:String(v.getSurveyDetail.storeId),valid:r.valid,message:r.message||'',unanswered:(r.unanswered||[]).map(u=>{const tab=v.schema.tabs.find(t=>t.key===u.tabKey);const q=tab.questions.find(q=>q.key===u.questionKey);return {tab:v.$t(tab.label),question:v.$t(q.label),number:u.displayIndex,empty_images:q.fields.filter(f=>f.type==='image'&&f.required&&v.formStore.isFieldVisible(f)&&!(v.formStore.state.picList[f.picKey||f.model]||[]).length).map(f=>f.picKey||f.model)};})};})()"""


def validation_hint(explorer,data):
    if not data.get('survey_id'):return None
    state=debug_overlay.suppress(explorer,VALIDATION_JS)
    if not isinstance(state,dict) or state.get('survey_id')!=str(data['survey_id']) or state.get('store_id')!=data.get('store_id'):return None
    return {key:state.get(key) for key in ('valid','message','unanswered')}
