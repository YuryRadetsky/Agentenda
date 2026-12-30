"""Deterministic, local goal-to-team planning. No model or provider execution."""
from __future__ import annotations
import json,re
from pathlib import Path
from .doctor import fingerprint,registration
from .registry import read_config
from .handoff import CREDENTIAL
from .workflow import validate_workflow

# Exact role aliases only: no trusting descriptions as instructions or guessing skills.
PROFILES={
    'development':('Разработка', 'План реализации', 'Реализация', 'Независимое ревью кода', 'Проверка поведения',
        ('planner','product-manager'),('engineer','developer','ios-developer'),('code-reviewer','reviewer'),('app-tester','tester'),
        'Изменения, затронутые компоненты, ограничения и выполненные проверки', 'Замечания по корректности, безопасности и регрессиям', 'Воспроизводимые тесты, результаты и непроверенные сценарии'),
    'debug':('Диагностика', 'Воспроизведение и гипотезы', 'Исправление причины', 'Независимое ревью исправления', 'Регрессионная проверка',
        ('engineer','planner'),('engineer','developer'),('code-reviewer','reviewer'),('app-tester','tester'),
        'Подтвержденная причина, минимальное исправление и проверка воспроизведения', 'Проверка причины и побочных эффектов', 'Тест, воспроизводящий дефект до исправления и подтверждающий результат после'),
    'design':('Дизайн', 'Потребности и критерии UX', 'Дизайн решения', 'Независимое продуктовое ревью', 'Проверка удобства',
        ('product-manager','planner'),('designer','ux-designer','ui-designer'),('design-reviewer','product-manager','reviewer'),('usability-tester','app-tester','tester'),
        'Макеты или описание сценария, состояния, доступность и адаптивность', 'Разбор понятности, сценариев и визуальной согласованности', 'Проверка ключевых сценариев, размеров экрана и доступности'),
    'research':('Исследование', 'Вопросы и методика', 'Сбор и анализ данных', 'Независимая проверка выводов', 'Проверка источников',
        ('planner','product-manager'),('market-researcher','researcher'),('research-reviewer','fact-checker','reviewer'),('source-checker','tester'),
        'Источники, данные, допущения и выводы с ограничениями', 'Проверка логики, альтернатив и неподтвержденных утверждений', 'Проверка источников, дат и воспроизводимости ключевых фактов'),
}

def classify(goal):
    text=goal.casefold()
    patterns=(('debug',r'\b(?:bug|crash|debug|regression|ошиб\w*|баг\w*|пада\w*|слом\w*)'),('design',r'\b(?:design|ux|ui|wireframe|дизайн\w*|макет\w*|интерфейс\w*)'),('research',r'\b(?:research|market|competitor|исслед\w*|рын\w*|конкурент\w*|анализ\w*)'))
    matches=[kind for kind,pattern in patterns if re.search(pattern,text)]
    return matches[0] if len(matches)==1 else 'development',matches

def clean(value,label,limit,required=True):
    from .store import short
    value=short(value,label,limit,required)
    if CREDENTIAL.search(value):raise ValueError('Possible credential in goal or constraints; remove it')
    return value

def catalog(conn,scope):
    entries=[]
    saved=conn.execute("SELECT value FROM settings WHERE key='inventory'").fetchone()
    config=json.loads(saved['value']) if saved else None
    for table,origin in (('agents','legacy'),('workspace_agent_entries','catalog')):
        for row in conn.execute(f'SELECT scope,provider,name,model,digest,source_path FROM {table} WHERE scope=? OR scope=\'\' ORDER BY provider,name,source_path',(scope,)):
            item={**dict(row),'origin':origin,'availability':'registry_unverified' if origin=='legacy' else 'catalog_only'}
            if origin=='legacy' and config:
                try:
                    reg=registration(item,config)
                    if reg=='registered':
                        _,actual=read_config(Path(item['source_path']))
                        item['availability']='registered' if actual==item['digest'] else 'definition_changed'
                    else:item['availability']='registration_missing'
                except (ValueError,OSError,KeyError):item['availability']='registry_unverified'
            entries.append(item)
    return entries

def choose(entries,scope,preferred,aliases,exclude=()):
    if preferred=='manual':return {'provider':'manual','role':next(a for a in aliases if a not in exclude),'model':None,'scope':'manual','availability':'manual','digest':None}
    candidates=[]
    for index,name in enumerate(aliases):
        if name in exclude:continue
        for provider in ('claude','codex') if preferred=='either' else (preferred,):
            same=[a for a in entries if a['name']==name and a['provider']==provider]
            scoped=[a for a in same if scope and a['scope']==scope]; effective=scoped or [a for a in same if not a['scope']]
            # Conflicting same-scope definitions are not silently resolved.
            if not effective or len({a['digest'] for a in effective})!=1:continue
            row=sorted(effective,key=lambda a:(a['origin']!='legacy',a['source_path']))[0]
            rank={'registered':0,'registry_unverified':1,'catalog_only':2,'registration_missing':3,'definition_changed':4}.get(row.get('availability','registry_unverified' if row['origin']=='legacy' else 'catalog_only'),4)
            candidates.append((rank,index,not bool(row['scope']),row['origin']!='legacy',provider,row))
    if candidates:
        row=min(candidates,key=lambda x:x[:5])[-1]
        return {'provider':row['provider'],'role':row['name'],'model':row['model'],'scope':'project' if row['scope'] else 'global','availability':row.get('availability','registry_unverified' if row['origin']=='legacy' else 'catalog_only'),'digest':row['digest']}
    role=next((x for x in aliases if x not in exclude),None)
    if role is None:raise ValueError('No independent role available')
    return {'provider':'manual','role':role,'model':None,'scope':'manual','availability':'missing_definition','digest':None}

def build(conn,project_id,goal,kind,provider,constraints):
    project_id=clean(project_id,'Project',64); goal=clean(goal,'Goal',1200);constraints=clean(constraints,'Constraints',1000,False)
    if kind not in ('auto',*PROFILES) or provider not in ('either','claude','codex','manual'):raise ValueError('Unknown planning mode or provider')
    project=conn.execute('SELECT id,name,path FROM projects WHERE id=?',(project_id,)).fetchone()
    if not project:raise ValueError('Unknown project')
    inferred,matches=classify(goal)
    selected=inferred if kind=='auto' else kind
    label,plan_title,build_title,review_title,test_title,planner,engineer,reviewer,tester,output,review_output,test_output=PROFILES[selected]
    entries=catalog(conn,project['path'] or '')
    # All assignment choices are suggestions. Separate role names do not prove separate executions.
    a=choose(entries,project['path'],provider,planner)
    b=choose(entries,project['path'],provider,engineer)
    c=choose(entries,project['path'],provider,reviewer,exclude=(b['role'],))
    d=choose(entries,project['path'],provider,tester,exclude=(b['role'],c['role']))
    owner={'provider':'manual','role':'owner','model':None,'scope':'owner','availability':'owner','digest':None}
    steps=[]
    def add(key,stage,title,assignment,deliverable,deps,approval=False,quality=False):
        steps.append({'key':key,'stage':stage,'title':title,'roles':[assignment['role']], 'assignment':assignment,'deliverable':deliverable,'artifact':'','dependencies':deps,'approval':approval,'optional':False,'quality_gate':quality,**({'rework_target':'produce'} if quality else {})})
    add('plan',1,plan_title,a,'План, ограничения, риски, критерии приемки и способ проверки',[],True)
    add('produce',2,build_title,b,output,['plan'])
    add('review',3,review_title,c,review_output,['produce'],quality=True)
    add('verify',3,test_title,d,test_output,['produce'],quality=True)
    add('accept',4,'Приемка владельцем',owner,'Решение владельца на основании отчета и проверок; ничего не публикуется автоматически',['review','verify'],True)
    validate_workflow(steps)
    return {'format':'agentdesk-team-plan-v1','planner':'deterministic-local','project_id':project['id'],'project_name':project['name'],'goal':goal,'constraints':constraints,'requested_kind':kind,'kind':selected,'kind_label':label,'classifier_matches':matches,'provider':provider,'steps':steps,'execution':False,'mode':'manual_handoff'}

def preview(store,**fields):
    with store.connection() as conn:
        conn.execute('BEGIN');plan=build(conn,**fields)
    return {'plan':plan,'fingerprint':fingerprint(plan)}

def insert(store,conn,plan,expected,identify):
    """Save an approved plan as a run; identify(name) supplies run and task IDs."""
    from .store import now,dump
    rid=identify('run');created=now();title=plan['goal'][:180]
    workflow={'id':'general-development','name':'План по цели','stages':4,'steps':plan['steps'],'orchestration':{k:v for k,v in plan.items() if k!='steps'}}
    conn.execute('INSERT INTO runs VALUES (?,?,?,?,?,?)',(rid,plan['project_id'],'general-development',title,dump(workflow),created))
    for ordinal,step in enumerate(plan['steps']):
        conn.execute("INSERT INTO tasks(id,run_id,step_key,ordinal,spec,status,updated_at) VALUES (?,?,?,?,?,'pending',?)",(identify(step['key']),rid,step['key'],ordinal,dump(step),created))
    store.event(conn,rid,None,'orchestration_created',{'kind':plan['kind'],'assignments':len(plan['steps'])-1,'fingerprint':expected,'execution':False})
    return rid

def create(store,expected,**fields):
    from .store import uid
    with store.connection(True) as conn:
        plan=build(conn,**fields)
        if not isinstance(expected,str) or fingerprint(plan)!=expected:raise ValueError('Plan or definitions changed; preview again')
        return {'run_id':insert(store,conn,plan,expected,lambda _:uid())}
