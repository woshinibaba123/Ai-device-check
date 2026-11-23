"""Read only non-secret locale codes from the owned WebView."""
import re

JS="""(()=>{const seen=new Set(),codes={i18n:[],app_query:[],store:[],component:[],document:[]};function add(k,x){if(typeof x==='string'&&/^[a-z]{2,3}(?:[-_][a-zA-Z]{2,8})?$/.test(x)&&!codes[k].includes(x))codes[k].push(x)}function walk(v){if(!v||seen.has(v))return;seen.add(v);add('i18n',v.$i18n?.locale);add('app_query',v.appRouteQuery?.lang);add('app_query',v.appRouteQuery?.language);add('store',v.$store?.getters?.getLang);add('component',v.language);(v.$children||[]).forEach(walk)}document.querySelectorAll('*').forEach(e=>walk(e.__vue__));add('document',document.documentElement.lang);return {route:location.pathname+location.hash.split('?')[0],visibility:document.visibilityState,codes}})()"""

def clean(value):
    if not isinstance(value,dict) or not isinstance(value.get('codes'),dict):return None
    result={}
    for key in ('i18n','app_query','store','component','document'):
        codes=value['codes'].get(key,[])
        if not isinstance(codes,list):continue
        result[key]=list(dict.fromkeys(x for x in codes if isinstance(x,str) and re.fullmatch(r'[a-z]{2,3}(?:[-_][a-zA-Z]{2,8})?',x)))[:10]
    route=value.get('route','')
    return {'route':route.split('?')[0][:200] if isinstance(route,str) else '',
            'visibility':value.get('visibility') if value.get('visibility') in ('visible','hidden') else 'unknown','codes':result}
