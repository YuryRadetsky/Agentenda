"use strict";
const $=q=>document.querySelector(q);
const token=window.AgentdeskToken;
let data=null,stateFingerprint="",page="live",activeRun=null,modalAction=null,searchText="",providerFilter="all",scopeFilter="all",effectiveProject="",registryReport=null,registryLoading=false,toastTimer;
let updateNavigation=()=>{};
const labels={launch:DeskI18n.t("Проверь и запусти"),review:DeskI18n.t("Проверить и принять"),sessions:DeskI18n.t("Сессии"),overview:DeskI18n.t("Задачи"),agents:DeskI18n.t("Агенты"),projects:DeskI18n.t("Проекты"),workflows:DeskI18n.t("Шаблоны процессов"),activity:DeskI18n.t("История"),live:DeskI18n.t("Работа сейчас"),settings:DeskI18n.t("Настройки")};
const statuses={pending:[DeskI18n.t("Ожидает"),""],ready:[DeskI18n.t("Готово к запуску"),"purple"],running:[DeskI18n.t("Отмечена в работе"),"purple"],awaiting_approval:[DeskI18n.t("Нужно согласование"),"amber"],done:[DeskI18n.t("Завершено"),"green"],failed:[DeskI18n.t("Ошибка"),"red"],cancelled:[DeskI18n.t("Отменено"),"red"],skipped:[DeskI18n.t("Пропущено"),""]};
const eventLabels={run_created:DeskI18n.t("Создан процесс"),local_draft_adopted:DeskI18n.t("Черновик передан в процесс"),local_execution_planned:DeskI18n.t("Локальный план"),local_execution_queued:DeskI18n.t("Локальный вызов в очереди"),local_execution_running:DeskI18n.t("Ollama выполняет задачу"),local_execution_succeeded:DeskI18n.t("Локальный черновик готов"),local_execution_failed:DeskI18n.t("Ошибка локального вызова"),local_execution_cancel_requested:DeskI18n.t("Запрос отмены Ollama"),local_execution_cancelled:DeskI18n.t("Локальный вызов отменен"),orchestration_created:DeskI18n.t("Создан план по цели"),rework_reset:DeskI18n.t("Сброшена проверка после доработки"),rework:DeskI18n.t("Возврат результата на доработку"),handoff_prepared:DeskI18n.t("Подготовлен черновик"),dynamic_proposed:DeskI18n.t("Предложен временный агент"),dynamic_approved:DeskI18n.t("Роль утверждена"),dynamic_rejected:DeskI18n.t("Роль отклонена"),dynamic_retired:DeskI18n.t("Роль закрыта"),dynamic_completed:DeskI18n.t("Результат специалиста записан"),execution_planned:DeskI18n.t("План симуляции"),execution_queued:DeskI18n.t("Симуляция в очереди"),execution_running:DeskI18n.t("Симуляция запущена"),execution_retry:DeskI18n.t("Повтор симуляции"),execution_failed:DeskI18n.t("Симуляция не удалась"),execution_cancelled:DeskI18n.t("Симуляция отменена"),execution_succeeded:DeskI18n.t("Симуляция завершена"),mcp_reported:DeskI18n.t("Отчет MCP (не проверен)")};
const actions={rework:DeskI18n.t("Вернуть на доработку"),start:DeskI18n.t("Отметить начатой"),submit:DeskI18n.t("Записать результат"),approve:DeskI18n.t("Утвердить"),reject:DeskI18n.t("На доработку"),fail:DeskI18n.t("Ошибка"),retry:DeskI18n.t("Повторить"),cancel:DeskI18n.t("Отменить"),skip:DeskI18n.t("Пропустить")};
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
function put(parent,...children){for(const node of children)if(node)parent.append(node);return parent;}
function btn(text,cls,fn){const b=el("button",cls,text);b.type="button";b.addEventListener("click",fn);return b;}
function labelFrame(cls,text){return put(el("span",cls),el("span","frame-label",String(text)));}
function pill(text,style=""){return labelFrame("pill "+style,text);}
function stepDisc(stage){return labelFrame("step-disc",String(stage).padStart(2,"0"));}
function section(title,other){return put(el("div","section-title"),el("h2","",title),other);}
function headline(title,sub){return put(el("div","page-heading"),el("h1","page-title",title),el("p","sub",sub));}
function project(id){return data.projects.find(p=>p.id===id);}
function timeLabel(value){if(!value)return "";const d=new Date(value);return Number.isNaN(d.getTime())?value:d.toLocaleString(DeskI18n.locale,{dateStyle:"short",timeStyle:"short"});}
function taskState(t){return t.status==="pending"&&t.ready?"ready":t.status;}
function toast(message,error=false){const box=$("#toast");box.textContent=message;box.className="toast show"+(error?" error-toast":"");clearTimeout(toastTimer);toastTimer=setTimeout(()=>box.className="toast",3400);}
async function api(url,body){const options=body===undefined?{headers:{"X-AgentDesk-Token":token}}:{method:"POST",headers:{"Content-Type":"application/json","X-AgentDesk-Token":token},body:JSON.stringify(body)};const res=await fetch(url,options);const value=await res.json();if(!res.ok)throw Error(value.error||DeskI18n.t("Ошибка запроса"));return value;}
// Localize only system-owned catalog and plan fields. Identifiers, goals and reports remain unchanged.
function localizedState(next){
 if(DeskI18n.language!=="en")return next;
 return {...next,
   runs:next.runs.map(r=>{
     if(!r.orchestration&&r.workflow_id!=="general-development")return r;
     return {...r,orchestration:r.orchestration?{...r.orchestration,kind_label:DeskI18n.t(r.orchestration.kind_label)}:r.orchestration,
       tasks:r.tasks.map(t=>({...t,spec:{...t.spec,title:DeskI18n.t(t.spec.title),deliverable:DeskI18n.t(t.spec.deliverable)}}))};
   }),
   workflows:next.workflows.map(w=>w.id==="general-development"?{...w,name:DeskI18n.t(w.name),steps:w.steps.map(s=>({...s,title:DeskI18n.t(s.title),deliverable:DeskI18n.t(s.deliverable)}))}:w),
   builtin_roles:(next.builtin_roles||[]).map(a=>({...a,title:DeskI18n.t(a.title),description:DeskI18n.t(a.description)}))
 };
}
function displayTaskTitle(runId,taskId,fallback){const r=data?.runs.find(r=>r.id===runId),task=r?.tasks.find(t=>t.id===taskId);return task?.spec.title||fallback;}
async function refresh({passive=false}={}){
    const next=await api("/api/state"),compare={...next,project_discovery:{...(next.project_discovery||{}),checked_at:null,new:0}};
    const sig=JSON.stringify(compare),changed=sig!==stateFingerprint;
    data=localizedState(next);stateFingerprint=sig;$("#agent-count").textContent=data.agents.length+(data.workspace_agents||[]).length;$("#agent-count").title=DeskI18n.t("Определения в реестре и дополнительных каталогах, не запущенные агенты");
    if(!activeRun&&data.runs.length)activeRun=data.runs[0].id;
    if(changed||!$("#content").firstElementChild){if(passive&&document.activeElement?.matches("#content input,#content select,#content textarea")&&!$("#modal").open){stateFingerprint="";}else render();}
    else if(page==="projects"){const t=$("#discovery-checked");if(t)t.textContent=discoveryLabel(data.project_discovery||{});}
}
function go(target,{fromHistory=false}={}){
    if(!data||!Object.hasOwn(labels,target))return;
    if(!fromHistory&&(page!==target||revealTeam||graphRunId()||["#team","#graph","#timeline","#session-monitor"].includes(location.hash)))history.pushState({page:target},"","#"+target);
    document.title=labels[target]+" — Agentenda";
    page=target;if(target!=="review")reviewScreen=null;if(target!=="launch")launchState=null;updateNavigation();
    for(const b of document.querySelectorAll(".nav")){const active=b.dataset.page===(target==="review"?reviewLocation().back:target==="launch"?launchState?.back:target)||(target==="workflows"&&b.dataset.page==="overview");b.classList.toggle("active",active);if(active)b.setAttribute("aria-current","page");else b.removeAttribute("aria-current");}$("#crumb").textContent=labels[target];render();window.scrollTo(0,0);if(target==="agents"&&!registryReport&&!registryLoading)loadDoctor();if(target==="live"){loadLive();loadLifecycle();}if(target==="live"||target==="overview")loadManagedLive();if(target==="activity")loadHistory();if(target==="sessions")loadWorks();if(target==="review")loadReview();}
function field(title,input){return put(el("label"),el("span","",title),input);}
function input(name,value="",placeholder=""){const i=el("input");i.name=name;i.value=value;i.placeholder=placeholder;return i;}
function choice(name,options,value){const s=el("select");s.name=name;for(const [id,title] of options){const o=el("option","",title);o.value=id;s.append(o);}if(value)s.value=value;return s;}
function modal(title,fields,submitText,fn){$("#modal-title").textContent=title;$("#modal-body").replaceChildren(...fields.filter(Boolean));$("#modal-error").textContent="";$("#submit-modal").textContent=submitText;modalAction=fn;$("#modal").showModal();$("#modal").scrollTop=0;
    $("#modal-body").querySelector("input:not([type=hidden]):enabled,textarea:enabled,select:enabled")?.focus({preventScroll:true});}
function closeModal(){if($("#modal").open)$("#modal").close();}
$("#modal").setAttribute("aria-labelledby","modal-title");
$("#modal-error").setAttribute("role","alert");
$("#close-modal").onclick=closeModal;$("#cancel-modal").onclick=closeModal;
$("#modal-form").onsubmit=async ev=>{ev.preventDefault();const button=$("#submit-modal");const caption=button.textContent;button.disabled=true;$("#modal-error").textContent="";try{const info=Object.fromEntries(new FormData(ev.currentTarget));if(info.mode==="local")button.textContent=DeskI18n.t("MiMo предлагает роль…");const after=await modalAction(info);closeModal();await refresh();toast(info.goal&&info.kind?DeskI18n.t("Предварительный план готов"):DeskI18n.t("Изменения сохранены"));if(typeof after==="function")after();}catch(err){$("#modal-error").textContent=err.message;}finally{button.disabled=false;if(button.textContent===DeskI18n.t("MiMo предлагает роль…"))button.textContent=caption;}};
function createRun(projectId,workflowId){
    if(!data.projects.length){
        const name=input("name","",DeskI18n.t("Например, мой первый проект"));name.required=true;
        const folderButton=btn(DeskI18n.t("Добавить существующую папку"),"secondary",()=>{closeModal();go("projects");addWorkspaceFolder(true);});
        modal(DeskI18n.t("Первый проект"),[el("p","sub",DeskI18n.t("Добавь проект, чтобы создать процесс. Виртуальный вариант не создает файлов или папок.")),field(DeskI18n.t("Название виртуального проекта"),name),folderButton],DeskI18n.t("Создать виртуальный"),async f=>{const r=await api("/api/projects",f);return ()=>createRun(r.project_id,workflowId);});return;
    }
    const p=choice("project_id",data.projects.map(x=>[x.id,x.name]),projectId);
    const w=choice("workflow_id",data.workflows.map(x=>[x.id,x.name]),workflowId);
    const title=input("title","",DeskI18n.t("Например, новая версия приложения"));title.required=true;title.maxLength=180;
    modal(DeskI18n.t("Новый процесс"),[btn(DeskI18n.t("Подобрать команду по цели"),"secondary",()=>{const id=p.value;closeModal();createPlan(id);}),field(DeskI18n.t("Проект"),p),field(DeskI18n.t("Шаблон процесса"),w),field(DeskI18n.t("Название процесса"),title),el("p","sub",DeskI18n.t("Создается локальный план. Агент не запускается автоматически."))],DeskI18n.t("Создать"),async fields=>{const r=await api("/api/runs",fields);activeRun=r.run_id;go("overview");});
}
const planAvailability={manual:DeskI18n.t("Ручная работа"),owner:DeskI18n.t("Решение владельца"),registered:DeskI18n.t("Роль подключена"),registry_unverified:DeskI18n.t("Проверим перед запуском"),catalog_only:DeskI18n.t("Текстовая роль из каталога"),registration_missing:DeskI18n.t("Роль не подключена"),definition_changed:DeskI18n.t("Определение изменилось"),missing_definition:DeskI18n.t("Нет подходящей роли"),built_in:DeskI18n.t("Без отдельной роли")};
function planAssignment(a){return (a.provider==="manual"?DeskI18n.t("Ручная роль"):a.provider==="claude"?"Claude Code":"Codex")+" / "+a.role;}
function planSteps(steps){
    const list=el("div","plan-steps");
    for(const step of steps){const a=step.assignment;list.append(put(el("div","plan-step"),stepDisc(step.stage),put(el("div","plan-step-body"),el("strong","",DeskI18n.t(step.title)),el("span","task-meta",planAssignment(a)),el("span","task-info",DeskI18n.t(step.deliverable)),put(el("div","tags"),pill(planAvailability[a.availability]||a.availability),step.quality_gate?pill(DeskI18n.t("Обязательный вердикт"),"amber"):null,step.approval?pill(DeskI18n.t("Согласование"),"amber"):null),el("span","mini",step.dependencies.length?DeskI18n.t("После: ")+steps.filter(s=>step.dependencies.includes(s.key)).map(s=>DeskI18n.t(s.title)).join(" + "):DeskI18n.t("Начальный этап")))));}
    return list;
}
function advancedFields(...fields){return put(el("details","role-details"),el("summary","",DeskI18n.t("Дополнительные настройки")),put(el("div","manual-fields"),...fields));}
function recommendedProvider(projectId){const path=project(projectId)?.path;if(!path)return "manual";const providers=new Set([...data.agents,...(data.workspace_agents||[])].filter(a=>!a.scope||a.scope===path).map(a=>a.provider));return providers.size>1?"either":providers.size===1?[...providers][0]:"manual";}
// A space never occurs in a model name, so this value cannot match one.
const claudeWorker="claude code";
// The same sentences describe both cloud agents; only the name differs.
const named=(text,agent)=>agent==="claude"?text.replaceAll("Codex","Claude Code"):text;
// Unsent text survives closing the window and redrawing the home screen.
const startDraft={goal:"",project:"",worker:""};
let modelsAt=0,modelList;
function localModels(){
    if(Date.now()-modelsAt>60000){modelsAt=Date.now();modelList=api("/api/worktrees/local-models",{}).then(r=>r.models).catch(()=>[]);}
    return modelList;
}
function workerSelect(initial){
    // No name attribute here: the ordinary plan request does not know this field.
    const option=(name,size)=>new Option(name+DeskI18n.t(" · на этом Mac, без лимита")+(size?" · "+Math.round(size/1e9)+DeskI18n.t(" ГБ"):""),name);
    const worker=el("select");worker.append(new Option("Codex"+DeskI18n.t(" · лимит Codex"),""),new Option("Claude Code"+DeskI18n.t(" · лимит Claude"),claudeWorker));
    // A chosen model stays selected even when Ollama is off; the preview then explains why.
    if(initial.local_model){worker.append(option(initial.local_model));worker.value=initial.local_model;}
    if(initial.agent==="claude")worker.value=claudeWorker;
    localModels().then(list=>{for(const m of list)if(m.name!==initial.local_model)worker.append(option(m.name,m.size));});
    return worker;
}
const workerFields=value=>value===claudeWorker?{agent:"claude"}:value?{local_model:value}:{};
function createPlan(projectId,initial={}){
    if(!data.projects.length){createRun(projectId);return;}
    const selected=projectId||initial.project_id||data.runs.find(r=>r.id===activeRun)?.project_id||data.projects[0].id;
    const p=choice("project_id",data.projects.map(x=>[x.id,x.name]),selected);
    const goal=el("textarea");goal.name="goal";goal.required=true;goal.maxLength=1200;goal.value=initial.goal||startDraft.goal;goal.placeholder=DeskI18n.t("Например: добавь восстановление подписки и проверь ошибки");
    const kind=choice("kind",[["auto",DeskI18n.t("Подобрать автоматически")],["development",DeskI18n.t("Разработка")],["debug",DeskI18n.t("Диагностика")],["design",DeskI18n.t("Дизайн")],["research",DeskI18n.t("Исследование")]],initial.kind||"auto");
    const provider=choice("provider",[["codex","Codex"],["either",DeskI18n.t("Любая доступная роль")],["claude","Claude Code"],["manual",DeskI18n.t("Без облачных агентов")]],initial.provider||recommendedProvider(p.value));
    const constraints=el("textarea");constraints.name="constraints";constraints.maxLength=1000;constraints.value=initial.constraints||"";constraints.placeholder=DeskI18n.t("Например: без платных API, не менять архитектуру");
    let customized=!!initial.provider;provider.onchange=()=>{customized=true;};const mode=el("p","sub");
    function updateMode(){if(!customized)provider.value=recommendedProvider(p.value);mode.textContent=project(p.value)?.path?DeskI18n.t("Покажем план, файлы и лимит запросов. Без твоего согласия ничего не запустится."):DeskI18n.t("Можно подготовить план и локальные черновики без облачных моделей.");}
    p.onchange=updateMode;updateMode();
    const worker=workerSelect(initial),busy=el("p","warn-box",DeskI18n.t("Сейчас идёт другая задача. Текст сохранится, а запустить можно будет после неё."));busy.hidden=true;
    api("/api/managed-live",{}).then(r=>{busy.hidden=!r.jobs.some(codeRunning);}).catch(()=>{});
    if(!initial.replaces)goal.oninput=()=>{startDraft.goal=goal.value;const start=$("#start-goal");if(start)start.value=goal.value;};
    modal(DeskI18n.t("Новая задача"),[busy,field(DeskI18n.t("Проект"),p),field(DeskI18n.t("Что нужно сделать?"),goal),field(DeskI18n.t("Кто выполнит"),worker),mode,advancedFields(field(DeskI18n.t("Тип задачи"),kind),field(DeskI18n.t("Предпочитаемый агент"),provider),field(DeskI18n.t("Ограничения (необязательно)"),constraints),btn(DeskI18n.t("Использовать готовый шаблон"),"secondary",()=>{const id=p.value;closeModal();createRun(id);}))],DeskI18n.t("Показать план"),async f=>{
        const claude=worker.value===claudeWorker,again={...f,provider:customized?f.provider:"",local_model:claude?"":worker.value,agent:claude?"claude":null,replaces:initial.replaces},local=claude?"":worker.value,report=await api("/api/orchestration/preview",f);
        const code=project(f.project_id)?.path&&["development","debug"].includes(report.plan.kind);
        if(claude&&!code)throw Error(DeskI18n.t("Claude Code здесь выполняет только задачи с кодом в папке проекта. Выбери Codex или тип «Разработка»."));
        if(local&&!code)throw Error(DeskI18n.t("Локальная модель пока выполняет только задачи с кодом в папке проекта. Выбери Codex или тип «Разработка»."));
        if(code&&(local||claude||!customized||["codex","either"].includes(f.provider))){
            const request={project_id:f.project_id,goal:f.goal,kind:f.kind,constraints:f.constraints,...(local?{local_model:local}:{}),...(claude?{agent:"claude"}:{})};
            const plan=await launchReadiness(request);
            const manual=local||claude?null:{report,fields:f};
            return ()=>showStart(plan,request,again,manual);
        }
        return ()=>showPlan(report,f,again);
    });
}
const startReasons=[
    ["not a Git repository",DeskI18n.t("Папка проекта не под контролем Git. Создай в ней репозиторий и первый коммит.")],
    ["exact Git checkout root",DeskI18n.t("Проект указывает на вложенную папку. Добавь корневую папку репозитория.")],
    ["Local Git operation failed",DeskI18n.t("Не удалось прочитать последний коммит. Проверь, что в проекте есть хотя бы один коммит.")],
    ["No supported offline tests",DeskI18n.t("В последнем коммите нет тестов, которые можно запустить: папки tests, Package.swift или npm test.")],
    ["Possible sensitive file",DeskI18n.t("В последнем коммите есть файл, похожий на ключи или пароли. Убери его из Git, чтобы он не попал в облако.")],
    ["Symlinks and submodules",DeskI18n.t("В проекте есть символические ссылки или подмодули. Для них автоматический запуск не работает.")],
    ["Snapshot exceeds",DeskI18n.t("Проект слишком большой для отдельной копии.")],
    ["already active",DeskI18n.t("Сейчас выполняется другая задача. Дождись её завершения и попробуй снова.")],
    ["Provider CLI not installed",DeskI18n.t("Codex не найден на этом Mac. Установи его и войди в аккаунт.")],
    ["Provider executable unavailable",DeskI18n.t("Codex не найден на этом Mac. Установи его и войди в аккаунт.")],
    ["Claude Code unavailable",DeskI18n.t("Claude Code не найден на этом Mac или его версия не подходит. Установи или обнови его.")],
    ["CLAUDE_CONFIG_DIR=~/.claude-agentdesk",DeskI18n.t("Claude Code не вошёл в аккаунт. Выполни в терминале: ")+"CLAUDE_CONFIG_DIR=~/.claude-agentdesk claude auth login"],
    ["Claude Code is not signed in",DeskI18n.t("Claude Code не вошёл в аккаунт. Выполни в терминале: ")+"claude auth login"],
    ["Claude Code sign-in state is unknown",DeskI18n.t("Не удалось проверить вход в Claude Code. Попробуй снова.")],
    ["Local Ollama unavailable",DeskI18n.t("Ollama не отвечает. Открой приложение Ollama и попробуй снова.")],
    ["Chosen local model is not installed",DeskI18n.t("Выбранная локальная модель не найдена в Ollama или не умеет менять файлы.")],
    ["it again",DeskI18n.t("Запуск не начался: проект или план изменился. Проверь план снова.")]
];
// A refined task replaces the stopped one only once the new one exists.
async function closeReplaced(again){
    try{if(again.replaces)await api("/api/worktrees/task-reject",{id:again.replaces});return ()=>{};}
    catch(e){return ()=>toast(DeskI18n.t("Прежняя задача не закрыта: ")+resultReason(e.message),true);}
}
function startReason(message){return startReasons.find(([part])=>message.includes(part))?.[1]||message;}
let launchState=null;
async function launchReadiness(request){
    try{return await api("/api/worktrees/task-start-readiness",request);}
    catch(e){return {blocked:e.message};}
}
function showStart(plan,request,again,manual){
    const back=page==="launch"?launchState?.back:page;
    launchState={plan,request,again,manual,back};
    $("#toast").className="toast";
    if(page==="launch")render();
    else go("launch");
}
function launchFold(title,text,key){
    const box=fold(title,"launch:"+key,false);
    box.classList.add("launch-fold");
    return put(box,el("pre","",text));
}
async function recheckLaunch(state){
    if(launchState!==state||state.checking||state.saving)return;
    state.checking=true;state.error="";render();
    const plan=await launchReadiness(state.request);
    if(launchState!==state)return;
    Object.assign(state,{plan,checking:false});render();
    const next=plan.blocked?"launch-recheck":"launch-confirm";
    requestAnimationFrame(()=>{if(launchState===state)$('[data-agent="'+next+'"]')?.focus({preventScroll:true});});
}
function launchReady(state){
    return !!(state.plan.fingerprint&&state.plan.request_id&&state.plan.manifest&&!state.plan.blocked&&!state.checking&&!state.saving);
}
async function confirmLaunch(state){
    if(launchState!==state||!launchReady(state))return;
    const {plan,request,again}=state;
    state.saving=true;state.error="";render();
    try{
        const r=await api("/api/worktrees/task-start",{...request,request_id:plan.request_id,expected:plan.fingerprint});
        if(!again.replaces)startDraft.goal="";
        const replaced=await closeReplaced(again);activeRun=r.run_id;
        if(launchState===state)go("live");
        else loadManagedLive();
        refresh().catch(()=>{});   // the new task shows its own name at once
        toast(["starting","running"].includes(r.status)?(plan.local_model?DeskI18n.t("Локальная модель начала работу. Ход и результат будут здесь."):
            named(DeskI18n.t("Codex начал работу. Ход и результат будут здесь."),plan.agent)):DeskI18n.t("Задача уже создана. Проверь её состояние."));
        replaced();
    }catch(error){
        state.saving=false;
        if(/already active|plan changed|review it again|is not signed in|sign-in state is unknown|Claude Code unavailable|Provider CLI not installed|Provider executable unavailable|Local Ollama unavailable|Chosen local model is not installed|not a Git repository|No supported offline tests|Possible sensitive file/.test(error.message))
            state.plan={...plan,blocked:error.message};
        else state.error=startReason(error.message);
        // An unknown outcome keeps the exact approval ID for an idempotent retry.
        if(launchState===state)render();
        else toast(startReason(error.message),true);
    }
}
function launchLimits(plan,local,agent){
    const limits=plan.limits||plan.manifest;
    if(!limits)return null;
    const account=local?DeskI18n.t("Модель работает на этом Mac через Ollama. Код не отправляется в облако.")
        :agent==="claude"?DeskI18n.t("Используется лимит твоего аккаунта Claude."):DeskI18n.t("Используется лимит твоего аккаунта Codex. Денежного предела у запросов нет.");
    const money=new Intl.NumberFormat(DeskI18n.locale,{style:"currency",currency:"USD"});
    const budget=plan.budget_usd?DeskI18n.t("Оценочный предел Claude Code: {edit} на попытку правки и {review} на ревью.")
        .replace("{edit}",money.format(Number(plan.budget_usd.edit))).replace("{review}",money.format(Number(plan.budget_usd.review))):null;
    return put(el("section","launch-limits"),put(el("div","launch-limit-grid"),
        put(el("div"),el("strong","",DeskI18n.t("До {count} запросов").replace("{count}",limits.max_model_calls)),
            el("p","sub",limits.max_model_calls>2?DeskI18n.t("Правка · одна доработка при необходимости · ревью"):DeskI18n.t("Правка · ревью"))),
        put(el("div"),el("strong","",DeskI18n.t("До {minutes} мин").replace("{minutes}",Math.ceil(limits.timeout_seconds/60))),
            el("p","sub",DeskI18n.t("На весь цикл")))),
        el("p","sub",account),budget?el("p","sub",budget):null);
}
function launchBlock(state){
    const blocked=state.plan.blocked;
    if(!blocked)return null;
    const again=btn(state.checking?DeskI18n.t("Проверка…"):DeskI18n.t("Проверить снова"),"secondary",()=>recheckLaunch(state));
    again.dataset.agent="launch-recheck";again.disabled=state.checking||state.saving;
    const heading=blocked.includes("Claude Code is not signed in")?DeskI18n.t("Claude Code требует входа"):DeskI18n.t("Запуск заблокирован");
    const box=put(el("section","review-block"),el("h2","",heading),el("p","",startReason(blocked)),
        put(el("div","review-recovery"),el("p","sub",DeskI18n.t("Устрани причину, затем проверь снова.")),again));
    box.setAttribute("aria-live","polite");
    if(state.manual&&!blocked.includes("already active")){
        const {report,fields}=state.manual;
        box.append(btn(DeskI18n.t("Открыть ручной план"),"work-link",()=>showPlan(report,fields,state.again,startReason(blocked))));
    }
    return box;
}
function launch(){
    const root=put(el("div","page-stack review-page launch-page"),el("h1","page-title",DeskI18n.t("Проверь и запусти")));
    const state=launchState;
    if(!state)return put(root,el("p","sub",DeskI18n.t("План недоступен. Открой новую задачу, чтобы подготовить его снова.")),
        btn(DeskI18n.t("Новая задача"),"primary",()=>createPlan()));
    const {plan,request,again}=state,local=request.local_model,agent=request.agent;
    const blocked=!!plan.blocked,worker=local||named("Codex",agent),projectName=plan.project_name||project(request.project_id)?.name;
    const prefix=JSON.stringify(request);
    const steps=put(el("ol","launch-steps"),...[
        DeskI18n.t("Правка в отдельной копии"),DeskI18n.t("Локальные тесты"),
        DeskI18n.t("Ревью изменений"),DeskI18n.t("Решение примешь ты")
    ].map(title=>put(el("li"),el("strong","",title))));
    put(root,put(el("div","review-task"),el("h2","",plan.goal||request.goal),el("p","sub",[projectName,worker].filter(Boolean).join(" · ")),
        request.constraints?el("p","sub",DeskI18n.t("Ограничения: ")+request.constraints):null),
        launchBlock(state),state.error?el("p","warn-box",state.error):null,steps,launchLimits(plan,local,agent));

    const files=plan.files,commit=plan.commit?.slice(0,8),prompt=plan.manifest?.editor?.manifest?.prompt;
    const known=Array.isArray(files)&&!!commit;
    const summary=known?(blocked?DeskI18n.t("Файлов в коммите {commit}: {count}."):
        DeskI18n.t("Исполнитель получит описание задачи и файлы из коммита {commit}. Всего файлов: {count}. Незакоммиченные правки останутся на этом Mac."))
        .replace("{commit}",commit).replace("{count}",files.length):DeskI18n.t("Список файлов станет доступен после проверки проекта.");
    const scope=put(el("section","launch-scope"),el("h2","",blocked?DeskI18n.t("Предварительный план"):DeskI18n.t("Что получит исполнитель")),el("p","sub",summary));
    if(known)scope.append(launchFold(DeskI18n.t("Файлы из коммита")+" · "+files.length,files.join("\n"),prefix+":files:"+commit));
    if(!blocked&&prompt){
        const note=local?DeskI18n.t("Изменения проверит та же локальная модель."):DeskI18n.t("Отдельный запрос увидит только изменения.");
        scope.append(put(launchFold(DeskI18n.t("Точный текст запроса"),prompt,prefix+":prompt:"+plan.fingerprint),el("p","sub",note)));
    }else scope.append(put(el("div","launch-unavailable"),el("strong","",DeskI18n.t("Точный текст запроса")),
        el("span","sub",DeskI18n.t("Будет доступен после проверки готовности"))));
    if(plan.commands?.length)scope.append(put(launchFold(DeskI18n.t("Команда тестов")+" · "+plan.tests.join(", "),
        plan.commands.map(command=>JSON.stringify(command)).join("\n"),prefix+":commands:"+commit),
        el("p","sub",DeskI18n.t("Изменение существующих тестов или их настроек остановит запуск."))));
    root.append(scope);

    const edit=btn(DeskI18n.t("Изменить задачу"),"secondary",()=>createPlan(request.project_id,again));
    edit.disabled=state.checking||state.saving;edit.dataset.agent="launch-edit";
    const start=btn(state.saving?DeskI18n.t("Запускаем…"):DeskI18n.t("Согласовать и запустить"),"primary",()=>confirmLaunch(state));
    start.disabled=!launchReady(state);start.dataset.agent="launch-confirm";
    return put(root,put(el("div","review-footer"),el("p","sub",blocked?DeskI18n.t("Повторная проверка не запускает задачу."):
        DeskI18n.t("Проект изменится только после принятия результата.")),put(el("div","review-actions"),edit,start)));
}
function showPlan(report,fields,again,reason){
    const p=report.plan,assigned=p.steps.filter(s=>s.assignment.provider!=="manual"),ready=assigned.filter(s=>["registered","catalog_only"].includes(s.assignment.availability)).length;
    const summary=put(el("div","plan-summary"),el("strong","",DeskI18n.t(p.kind_label)+" · "+p.project_name),el("p","task-info",p.goal),el("span","mini",p.steps.length+DeskI18n.t(" этапов · ")+ready+DeskI18n.t(" ролей для подготовки запроса · 2 проверки после результата")));
    const note=p.requested_kind==="auto"?(p.classifier_matches.length===1?DeskI18n.t("Тип задачи подобран по цели."):DeskI18n.t("Предложен универсальный план разработки.")):DeskI18n.t("Тип задачи выбран вручную.");
    modal(DeskI18n.t("Предлагаемый план работы"),[reason?el("div","warn-box",DeskI18n.t("Запустить одной кнопкой не получится. ")+reason+DeskI18n.t(" Ниже обычный план: его этапы запускаются по отдельности.")):null,summary,el("p","sub",note),planSteps(p.steps),el("div","warn-box",ready<assigned.length||project(p.project_id)?.path&&ready===0?DeskI18n.t("Не все роли готовы к запуску. Этап можно выполнить вручную или подключить подходящего агента. Модель не запускается без твоего согласия."):DeskI18n.t("Ты принимаешь план и будешь согласовывать внешние запуски и результаты. Сейчас создается только задача.")),btn(DeskI18n.t("Изменить параметры"),"secondary",()=>{closeModal();createPlan(fields.project_id,again);})],DeskI18n.t("Принять план и открыть задачу"),async()=>{const r=await api("/api/orchestration/create",{...fields,expected:report.fingerprint});if(!again.replaces)startDraft.goal="";const replaced=await closeReplaced(again);activeRun=r.run_id;return ()=>{go("overview");replaced();};});
}
$("#new-run").onclick=()=>createPlan();
for(const b of document.querySelectorAll(".nav"))b.onclick=()=>go(b.dataset.page);
function progress(current,total){const p=el("progress");p.max=total||1;p.value=current;return put(el("div","progress"),p);}
function metric(label,value,note){return put(el("div","stat"),el("div","stat-label",label),el("div","stat-value",String(value)),el("div","stat-note",note));}
function runMeta(run){return (project(run.project_id)?.name||DeskI18n.t("Проект"))+" · "+run.complete+"/"+run.total+DeskI18n.t(" этапов");}
function runList(){const c=el("div","card");if(!data.runs.length)return put(c,el("div","empty",DeskI18n.t("Нет запущенных процессов. Создай первый.")));for(const r of data.runs.slice(0,6)){let info=put(el("div"),el("div","run-title",r.title),el("div","run-meta",runMeta(r)),progress(r.complete,r.total));c.append(put(el("div","run-item"),info,btn(r.id===activeRun?DeskI18n.t("Открыт"):DeskI18n.t("Открыть"),"small-btn",()=>{activeRun=r.id;render();})));}return c;}
function eventList(events,limit=15){const c=el("div","card");if(!events.length)return put(c,el("div","empty",DeskI18n.t("Пока нет событий.")));for(const e of events.slice(0,limit)){const run=data.runs.find(r=>r.id===e.run_id);const task=run?.tasks.find(t=>t.id===e.task_id);const title=(actions[e.action]||eventLabels[e.action]||e.action)+" · "+(task?.spec.title||run?.title||DeskI18n.t("Процесс"));const text=put(el("div"),el("strong","",title),el("small","",timeLabel(e.at)+(e.detail.note?" · "+e.detail.note.slice(0,150):"")));c.append(put(el("div","event"),el("span","event-marker"),text));}return c;}
function actionTask(task,action){const needs=["submit","fail","reject","cancel","skip","rework"].includes(action);if(action==="approve"){modal(DeskI18n.t("Подтверждение владельца"),[el("p","sub",task.spec.title),el("div","task-result",task.result||DeskI18n.t("Нет отчета")),el("p","sub",DeskI18n.t("Утверждение откроет зависимые этапы."))],DeskI18n.t("Утвердить"),()=>api("/api/tasks/"+task.id+"/transition",{action,expected_attempt:task.attempt}));return;}if(needs){const area=el("textarea");area.name="result";area.required=true;area.maxLength=4000;area.placeholder=action==="submit"?DeskI18n.t("Что сделано и как проверено?"):DeskI18n.t("Причина");const fields=[field(action==="submit"?DeskI18n.t("Результат"):DeskI18n.t("Причина"),area)];if(action==="submit"){const artifact=input("artifact","",DeskI18n.t("Ожидается: ")+(task.spec.artifact||DeskI18n.t("путь или ссылка"))+DeskI18n.t(" (не проверяется)"));artifact.maxLength=500;fields.push(field(DeskI18n.t("Артефакт"),artifact));if(task.spec.quality_gate)fields.push(field(DeskI18n.t("Вердикт проверки"),choice("verdict",[["",DeskI18n.t("Выбери результат")],["pass",DeskI18n.t("Пройдено: доказательства в отчете")],["changes_required",DeskI18n.t("Не пройдено: требуется доработка")]])));}if(action==="rework")fields.unshift(el("div","warn-box",DeskI18n.t("Результат и обе проверки вернутся в очередь. Старые отчеты останутся в истории, старые MCP-подключения потеряют актуальность. Внешние агенты не останавливаются автоматически.")));modal(actions[action]+" · "+task.spec.title,fields,actions[action],f=>api("/api/tasks/"+task.id+"/transition",{action,expected_attempt:task.attempt,...f}));return;}api("/api/tasks/"+task.id+"/transition",{action,expected_attempt:task.attempt}).then(refresh).then(()=>toast(DeskI18n.t("Статус обновлен"))).catch(e=>toast(e.message,true));}
async function loadDoctor(){registryLoading=true;try{registryReport=await api("/api/registry/preview");}catch(e){toast(e.message,true);}finally{registryLoading=false;if(page==="agents")render();}}
function agentKey(a){return [a.scope,a.provider,a.name].join("|");}
function doctorPanel(){const card=el("div","card");const r=registryReport;card.append(put(el("div","registry-head"),put(el("div"),el("h2","",DeskI18n.t("Состояние реестра")),el("p","sub",DeskI18n.t("Сверка файлов и путей регистрации, без запуска CLI."))),btn(registryLoading?DeskI18n.t("Проверка…"):DeskI18n.t("Проверить реестр"),"secondary",loadDoctor)));
if(!r){card.append(el("p","sub",DeskI18n.t("Нажми «Проверить реестр» для диагностики.")));return card;}if(!r.configured){card.append(el("div","warn-box",DeskI18n.t("Источники реестра еще не настроены. Выполни импорт.")));return card;}
const current=r.entries.filter(e=>e.status==="current").length,registered=r.entries.filter(e=>e.registration==="registered").length;
card.append(put(el("div","registry-metrics"),pill(current+"/"+r.entries.length+DeskI18n.t(" актуальны"),current===r.entries.length?"green":"amber"),pill(registered+"/"+r.entries.length+DeskI18n.t(" зарегистрированы"),registered===r.entries.length?"green":"amber"),pill(r.changes.length+DeskI18n.t(" изменений"),r.changes.length?"amber":"green")));
const cli=Object.entries(r.provider_tools||{}).map(([p,ok])=>p+": "+(ok?DeskI18n.t("CLI найден в PATH"):DeskI18n.t("CLI не найден в PATH"))).join("  ·  ");
card.append(el("p","sub",cli+DeskI18n.t("; это не подтверждает доступ к модели или лимитам.")));
for(const w of r.warnings||[])card.append(el("div","warn-box",w));
for(const c of r.changes.slice(0,20))card.append(el("div","registry-change",c.provider+" / "+c.name+" · "+c.status));
if(r.workflow_changed)card.append(el("div","warn-box",DeskI18n.t("FLOW.md изменился. Новые процессы получат свежую версию; текущие остаются прежними.")));
if(r.project_changes&&(r.project_changes.added.length||r.project_changes.missing.length))card.append(el("div","mini",DeskI18n.t("Папки: +")+r.project_changes.added.length+DeskI18n.t(" / отсутствуют ")+r.project_changes.missing.length+DeskI18n.t(". История не удаляется.")));
if(r.fingerprint&&!r.blocked&&(r.changes.length||r.workflow_changed||r.project_changes?.added.length))card.append(btn(DeskI18n.t("Обновить локальный реестр"),"primary",()=>modal(DeskI18n.t("Применить предварительный просмотр"),[el("p","sub",DeskI18n.t("Обновится только копия метаданных в Agentenda. Ни один файл Claude/Codex не будет изменен."))],DeskI18n.t("Применить"),async()=>{await api("/api/registry/refresh",{fingerprint:r.fingerprint});registryReport=null;return loadDoctor;})));
return card;}
function showHandoff(h){const m=h.manifest;const meta=put(el("div","handoff-meta"),pill(m.agent.provider+" / "+m.agent.role,"purple"),pill(m.agent.scope==="builtin"?DeskI18n.t("Встроенный шаблон"):m.agent.scope==="project"?"Project override":"Global","green"),pill("Preview · no execution","amber"));
const prompt=el("textarea","prompt-area");prompt.readOnly=true;prompt.value=h.prompt;
const fields=[meta,el("p","sub",DeskI18n.t("Манифест сохранен. Копирование не запускает Claude/Codex. Проверь актуальность конфигурации и разрешенную область работы перед передачей.")),prompt];
if(h.attempt_changed||h.task_status&&!["pending","running"].includes(h.task_status))fields.unshift(el("div","warn-box",DeskI18n.t("Это исторический черновик; текущая попытка или статус задачи изменились.")));
modal(DeskI18n.t("Готовое задание"),fields,DeskI18n.t("Копировать"),async()=>{if(!navigator.clipboard)throw Error(DeskI18n.t("Выдели текст и скопируй вручную"));await navigator.clipboard.writeText(h.prompt);});}
function handoffTask(task,run){const projectInfo=project(run.project_id);const viable=[];
if(run.workflow_id==="general-development")for(const role of task.spec.roles.filter(r=>!["owner","main-session"].includes(r)))viable.push(["manual|"+role,DeskI18n.t("Встроенный шаблон / ")+role]);
for(const role of task.spec.roles){if(["owner","main-session"].includes(role))continue;for(const provider of ["claude","codex"]){if(task.spec.assignment&&(task.spec.assignment.provider!==provider||!["registry_unverified","registered"].includes(task.spec.assignment.availability)))continue;const list=data.agents.filter(a=>a.provider===provider&&a.name===role);const override=list.find(a=>a.scope&&a.scope===projectInfo?.path);const global=list.find(a=>!a.scope);if(override||global)viable.push([provider+"|"+role,provider+" / "+role+" · "+(override?"Project override":"Global")]);}}
if(!viable.length){toast(DeskI18n.t("Нет совместимого определения для этой задачи"),true);return;}
const recommendation=task.spec.assignment;const preferred=recommendation&&viable.some(v=>v[0]===recommendation.provider+"|"+recommendation.role)?recommendation.provider+"|"+recommendation.role:undefined;const select=choice("agent",viable,preferred),constraints=el("textarea");constraints.name="constraints";constraints.maxLength=2000;constraints.placeholder=DeskI18n.t("Например: не менять архитектуру, не запускать платные сервисы");
modal(DeskI18n.t("Подготовить задание · ")+task.spec.title,[field(DeskI18n.t("Агент и провайдер"),select),field(DeskI18n.t("Дополнительные ограничения (необязательно)"),constraints),el("p","sub",DeskI18n.t("Сохранится неизменяемый черновик с результатами зависимостей и критериями. Статус задачи не изменится, модель не запустится."))],DeskI18n.t("Подготовить"),async fields=>{const [provider,role]=fields.agent.split("|");const h=await api("/api/tasks/"+task.id+"/handoff",{provider,role,constraints:fields.constraints});return ()=>showHandoff(h);});}
async function openHandoff(id){try{showHandoff(await api("/api/handoffs/"+id));}catch(e){toast(e.message,true);}}
const dynamicStatus={proposed:[DeskI18n.t("Предложен"),"amber"],approved:[DeskI18n.t("Утвержден"),"green"],rejected:[DeskI18n.t("Отклонен"),"red"],retired:[DeskI18n.t("Закрыт"),""],completed:[DeskI18n.t("Результат записан"),"green"]};
function checkBox(name,label,checked,disabled=false){const c=el("input");c.type="checkbox";c.name=name;c.checked=checked;c.disabled=disabled;return put(el("label","cap-checkbox"),c,el("span","",label));}
function proposeSpecialist(task,run,parent=null){
    const parents=parent?[parent.name]:task.spec.roles.filter(r=>!["owner","main-session"].includes(r));
    if(!parents.length){toast(DeskI18n.t("Нет назначенной роли, которая может предложить специалиста"),true);return;}
    const source=choice("mode",[["local",DeskI18n.t("Локальный AI-планировщик (MiMo)")],["manual",DeskI18n.t("Описать роль вручную")]]);
    const parentSelect=choice("parent_role",parents.map(r=>[r,r]));
    const need=el("textarea");need.name="need";need.maxLength=500;need.placeholder=DeskI18n.t("Например, нужен специалист по доступности интерфейса");
    const localBlock=field(DeskI18n.t("Недостающая компетенция (передается только локальной модели)"),need);
    const role=input("name","","accessibility-reviewer");role.maxLength=48;
    const desc=input("description","",DeskI18n.t("Специализация"));desc.maxLength=600;
    const instructions=el("textarea");instructions.name="instructions";instructions.maxLength=2000;
    const expected=input("expected_result","",DeskI18n.t("Список проверенных рекомендаций"));expected.maxLength=600;
    const manualBlock=put(el("div","manual-fields"),field(DeskI18n.t("Уникальное имя роли"),role),field(DeskI18n.t("Описание роли"),desc),field(DeskI18n.t("Инструкции"),instructions),field(DeskI18n.t("Ожидаемый результат"),expected));
    const budget=input("budget",parent?String(Math.min(parent.budget,500)):"1000");budget.type="number";budget.min="1";budget.max=parent?String(parent.budget):"2000";budget.required=true;
    const possible=parent?parent.caps:["read_context","propose_result","propose_child"];
    const checks=put(el("div","caps-box"),el("span","cap-label",DeskI18n.t("Возможности (проектный лимит, не разрешения исполнения)")),checkBox("cap_read",DeskI18n.t("Чтение переданного контекста"),possible.includes("read_context"),!possible.includes("read_context")),checkBox("cap_result",DeskI18n.t("Предложение результата"),possible.includes("propose_result"),!possible.includes("propose_result")),checkBox("cap_child",DeskI18n.t("Предложение дочерней роли"),false,!possible.includes("propose_child")));
    function update(){const local=source.value==="local";localBlock.hidden=!local;manualBlock.hidden=local;need.required=local;for(const f of [role,desc,instructions,expected])f.required=!local;}
    source.onchange=update;update();
    modal(DeskI18n.t("Предложить временного специалиста"),[field(DeskI18n.t("Способ"),source),field(DeskI18n.t("Кто предлагает"),parentSelect),localBlock,manualBlock,field(DeskI18n.t("Номинальный лимит токенов"),budget),checks,el("p","sub",DeskI18n.t("Новая роль появится только как предложение в этом процессе. Локальный AI не может назначить права, запускать инструменты или согласовать себя."))],DeskI18n.t("Создать предложение"),async f=>{const caps=[];if(f.cap_read)caps.push("read_context");if(f.cap_result)caps.push("propose_result");if(f.cap_child)caps.push("propose_child");const body={parent_role:f.parent_role,caps,budget:Number(f.budget)};if(parent)body.parent_id=parent.id;if(f.mode==="local")body.need=f.need;else body.spec={name:f.name,description:f.description,instructions:f.instructions,expected_result:f.expected_result};await api("/api/tasks/"+task.id+"/dynamic/"+(f.mode==="local"?"suggest":"propose"),body);});
}
function dynamicAction(agent,action){
    const titles={approve:DeskI18n.t("Утвердить роль"),reject:DeskI18n.t("Отклонить"),retire:DeskI18n.t("Закрыть роль"),complete:DeskI18n.t("Записать результат")};
    if(action==="approve"){modal(titles[action],[el("p","sub",agent.name+" · "+agent.caps.join(", ")),el("div","warn-box",DeskI18n.t("Утверждение активирует только временный профиль. Не запускает агента и не предоставляет фактические права доступа."))],DeskI18n.t("Утвердить"),()=>api("/api/dynamic/"+agent.id+"/action",{action}));return;}
    const area=el("textarea");area.name="result";area.required=true;area.maxLength=2000;area.placeholder=action==="complete"?DeskI18n.t("Результат специалиста (ручной отчет, не проверен)"):DeskI18n.t("Причина");
    modal(titles[action],[field(action==="complete"?DeskI18n.t("Результат"):DeskI18n.t("Причина"),area)],titles[action],f=>api("/api/dynamic/"+agent.id+"/action",{action,result:f.result}));
}
function dynamicTeam(run){const root=el("div");const team=(data.dynamic_agents||[]).filter(a=>a.run_id===run.id);
root.append(section(DeskI18n.t("Временная команда"),pill(team.length+DeskI18n.t(" / 6 ролей"),"purple")));
if(!team.length){root.append(el("div","empty",DeskI18n.t("Временных специалистов пока нет. На готовой задаче нажми «Новая роль».")));return root;}
const grid=el("div","dynamic-grid dynamic-tree");const ordered=[];const visited=new Set();function visit(a){if(visited.has(a.id))return;visited.add(a.id);ordered.push(a);team.filter(x=>x.parent_id===a.id).forEach(visit);}team.filter(a=>!a.parent_id||!team.some(x=>x.id===a.parent_id)).forEach(visit);team.forEach(visit);for(const a of ordered){const [label,style]=dynamicStatus[a.status]||[a.status,""];const task=run.tasks.find(t=>t.id===a.task_id);const c=put(el("div","agent-card"),put(el("div","agent-head"),el("div","avatar","＋"),put(el("div"),el("div","agent-name",a.name),el("div","sub",DeskI18n.t("Родитель: ")+a.parent_role+DeskI18n.t(" · глубина ")+a.depth))),put(el("div","tags"),pill(label,style),pill(a.origin==="local_planner"?"Local MiMo":a.origin==="mcp"?"MCP":"Manual","purple"),pill(a.budget+" nominal tokens")),el("p","agent-desc",a.spec.description),el("div","mini",DeskI18n.t("Задача: ")+(task?.spec.title||"")+" · "+a.caps.join(", ")));
const details=el("details","role-details");details.append(el("summary","",DeskI18n.t("Инструкции и ожидаемый результат")),el("p","task-info",a.spec.instructions),el("p","task-info",a.spec.expected_result));c.append(details);
if(a.origin==="local_planner"&&Number.isInteger(a.model_meta?.prompt_eval_count)&&Number.isInteger(a.model_meta?.eval_count))c.append(el("div","mini",DeskI18n.t("Локальный вызов планировщика: ")+a.model_meta.prompt_eval_count+DeskI18n.t(" входных / ")+a.model_meta.eval_count+DeskI18n.t(" выходных токенов по счетчику Ollama; не облачный биллинг.")));if(a.result)c.append(el("div","task-result",a.result));
const actions=el("div","tags");if(a.status==="proposed")actions.append(btn(DeskI18n.t("Утвердить"),"small-btn primary",()=>dynamicAction(a,"approve")),btn(DeskI18n.t("Отклонить"),"small-btn",()=>dynamicAction(a,"reject")));
if(a.status==="approved"){actions.append(btn(DeskI18n.t("Записать результат"),"small-btn primary",()=>dynamicAction(a,"complete")),btn(DeskI18n.t("Закрыть"),"small-btn",()=>dynamicAction(a,"retire")));if(task&&a.depth<2&&a.caps.includes("propose_child"))actions.append(btn(DeskI18n.t("Дочерняя роль"),"small-btn",()=>proposeSpecialist(task,run,a)));}
c.append(put(el("div","tags"),pill(a.status==="approved"&&a.depth<2&&a.caps.includes("propose_child")?DeskI18n.t("Может предложить дочернюю роль"):DeskI18n.t("Без активного права на дочернюю роль"),a.status==="approved"&&a.depth<2&&a.caps.includes("propose_child")?"green":"")),actions);c.style.setProperty("--tree-indent",String(Math.min(Math.max(a.depth-1,0),2)));grid.append(c);}
root.append(grid,el("p","mini",DeskI18n.t("Временные роли принадлежат только этому процессу и попытке задачи. Номинальный бюджет суммарно ограничен: ")+team.reduce((n,a)=>n+a.budget,0)+DeskI18n.t(" / 6000. Ни одна роль не выполняется автоматически.")));return root;}
const executionStates={planned:[DeskI18n.t("Нужно согласование"),"amber"],queued:[DeskI18n.t("В очереди"),"purple"],running:[DeskI18n.t("Выполняется"),"purple"],succeeded:[DeskI18n.t("Симуляция завершена"),"green"],failed:[DeskI18n.t("Ошибка"),"red"],cancelled:[DeskI18n.t("Отменена"),"red"]};
function simulateTask(task){
    const roles=task.spec.roles.filter(r=>!["owner","main-session"].includes(r));
    const role=choice("role",roles.map(r=>[r,r]));
    const scenario=choice("scenario",[["success",DeskI18n.t("Обычное завершение")],["fail_once",DeskI18n.t("Ошибка и повтор")],["timeout_once",DeskI18n.t("Таймаут и восстановление")]]);
    modal(DeskI18n.t("План тестового запуска"),[field(DeskI18n.t("Роль"),role),field(DeskI18n.t("Тестовый сценарий"),scenario),el("div","warn-box",DeskI18n.t("Только симуляция: без AI, файлов, внешних запросов и изменения статуса задачи. После создания плана нужно отдельное подтверждение."))],DeskI18n.t("Создать план"),f=>api("/api/tasks/"+task.id+"/execution/plan",f));
}
function jobAction(job,action){
    modal(action==="approve"?DeskI18n.t("Подтвердить симуляцию"):DeskI18n.t("Отменить симуляцию"),[el("p","sub",job.role+" · "+job.scenario),el("div","warn-box",action==="approve"?DeskI18n.t("Разрешить один тестовый запуск и максимум одну повторную попытку. Реальный агент не запускается."):DeskI18n.t("Результат опоздавшего worker будет отклонен."))],action==="approve"?DeskI18n.t("Запустить тест"):DeskI18n.t("Отменить"),()=>api("/api/execution/"+job.id+"/action",{action}));
}
function executionPanel(run){
    const jobs=(data.execution_jobs||[]).filter(j=>j.run_id===run.id);
    const active=jobs.filter(j=>["queued","running"].includes(j.status)).length;
    const root=put(el("div"),section(DeskI18n.t("Execution Engine · тестовый режим"),btn(DeskI18n.t("Обновить"),"small-btn",()=>refresh().catch(e=>toast(e.message,true)))),el("p","sub",DeskI18n.t("Работают до двух локальных workers. План согласуется вручную; результат тестовой симуляции не завершает задачу.")));
    if(!jobs.length)return put(root,el("div","empty",DeskI18n.t("В виртуальном проекте на готовой задаче выбери «Симуляция».")));
    const grid=el("div","dynamic-grid");
    for(const j of jobs){
        const [label,style]=executionStates[j.status]||[j.status,""];
        const t=run.tasks.find(t=>t.id===j.task_id);
        const box=put(el("div","agent-card"),el("div","agent-name",j.role),el("p","sub",t?.spec.title||DeskI18n.t("Задача")),put(el("div","tags"),pill(label,style),pill("SIMULATION"),pill(j.attempt+"/"+j.max_attempts+DeskI18n.t(" попыток"))),el("p","mini",j.scenario+" · "+timeLabel(j.updated_at)));
        if(j.result)box.append(el("div","task-result",j.result));
        const controls=el("div","tags");if(j.status==="planned")controls.append(btn(DeskI18n.t("Запустить тест"),"small-btn primary",()=>jobAction(j,"approve")));
        if(["planned","queued","running"].includes(j.status))controls.append(btn(DeskI18n.t("Отменить"),"small-btn",()=>jobAction(j,"cancel")));
        box.append(controls);grid.append(box);
    }
    return put(root,grid,el("p","mini",active+DeskI18n.t(" активных запусков; кол-во одновременно работающих workers ограничено 2.")));
}
const localStates={planned:[DeskI18n.t("Нужно согласование"),"amber"],queued:[DeskI18n.t("В очереди"),"purple"],running:[DeskI18n.t("Ollama выполняет"),"purple"],succeeded:[DeskI18n.t("Черновик готов"),"green"],failed:[DeskI18n.t("Ошибка"),"red"],cancelled:[DeskI18n.t("Отменено"),"red"]};
function taskBrief(task,run){return [run?.orchestration?.goal||run?.title,task.spec.title,task.spec.deliverable,run?.orchestration?.constraints?DeskI18n.t("Ограничения: ")+run.orchestration.constraints:""].filter(Boolean).join("\n").slice(0,1600);}
function localPlan(task,run){
    const roles=task.spec.roles.filter(r=>!["owner","main-session"].includes(r));
    const role=choice("role",roles.map(r=>[r,r]),task.spec.assignment?.role);
    const brief=el("textarea");brief.name="brief";brief.required=true;brief.maxLength=1600;brief.placeholder=DeskI18n.t("Опиши задачу и необходимые факты");brief.value=taskBrief(task,run);
    const tokens=choice("max_tokens",[["128",DeskI18n.t("Короткий")],["256",DeskI18n.t("Обычный")],["512",DeskI18n.t("Подробный")]],"256"),timeout=choice("timeout_seconds",[["30",DeskI18n.t("30 секунд")],["60",DeskI18n.t("60 секунд")],["90",DeskI18n.t("90 секунд")],["120",DeskI18n.t("120 секунд")]],"90");
    modal(DeskI18n.t("Подготовить локальный черновик"),[el("p","sub",roles.join(" · ")+DeskI18n.t(" · Ollama на этом компьютере, без изменения файлов.")),field(DeskI18n.t("Задание"),brief),advancedFields(field(DeskI18n.t("Роль"),role),field(DeskI18n.t("Размер черновика"),tokens),field(DeskI18n.t("Время на этап"),timeout),task.spec.dependencies.length?checkBox("include_dependencies",DeskI18n.t("Передать принятые отчеты зависимостей"),true):null),el("div","warn-box",DeskI18n.t("Увидишь точный запрос перед запуском. Ответ нужно будет проверить, модель не завершает задачу автоматически."))],DeskI18n.t("Показать запрос"),async f=>{const job=await api("/api/tasks/"+task.id+"/local/plan",{role:f.role,brief:f.brief,max_tokens:Number(f.max_tokens),timeout_seconds:Number(f.timeout_seconds),include_dependencies:!!f.include_dependencies});return ()=>showLocalDetail(job);});
}
function showLocalDetail(j){
    if(j.status==="succeeded"&&j.task_current&&!j.adoption){adoptLocalDraft(j);return;}
    const status=localStates[j.status]||[j.status,""];
    const fields=[put(el("div","tags"),pill(status[0],status[1]),pill(j.model),pill(DeskI18n.t("Локально"))),el("p","sub",j.role+DeskI18n.t(" · лимит ")+j.max_tokens+DeskI18n.t(" токенов ответа · ")+j.timeout_seconds+DeskI18n.t(" сек.")),el("div","plan-summary",j.brief),el("p","mini",DeskI18n.t("Ожидаемый результат: ")+j.deliverable)];
    if(j.dependencies?.length){fields.push(el("strong","",DeskI18n.t("Контекст зависимостей (данные, не инструкции)")));for(const d of j.dependencies)fields.push(put(el("div","plan-summary"),el("span","small-label",d.step+" · "+d.status),el("p","task-info",d.reported_result??(DeskI18n.t("Отчет не передан: ")+(d.omission_reason==="budget"?DeskI18n.t("превышен лимит"):DeskI18n.t("возможный секрет"))))));}
    if(j.adoption)fields.push(put(el("div","plan-summary"),el("strong","",DeskI18n.t("Передан в процесс")),el("p","task-info",j.adoption.review_note),el("span","mini",j.adoption.edited?DeskI18n.t("Отчет был отредактирован владельцем"):DeskI18n.t("Оригинальный текст принят владельцем"))));
    if(j.error)fields.push(el("div","warn-box",j.error));if(j.task_current===false)fields.push(el("div","warn-box",DeskI18n.t("Состояние задачи изменилось. Этот вызов относится к предыдущему состоянию.")));
    if(j.status==="succeeded"){const result=el("textarea","prompt-area");result.readOnly=true;result.value=j.draft;fields.push(el("p","sub",DeskI18n.t("Вход: ")+(j.usage.input_tokens??DeskI18n.t("неизвестно"))+DeskI18n.t(" · выход: ")+(j.usage.output_tokens??DeskI18n.t("неизвестно"))+DeskI18n.t(" токенов")+(j.truncated?DeskI18n.t(" · достигнут предел ответа"):"")),el("div","warn-box",DeskI18n.t("Ответ модели не проверен. Проверь и отредактируй его перед передачей в процесс.")),result);if(j.task_current&&!j.adoption)fields.push(btn(DeskI18n.t("Передать в процесс"),"primary",()=>{closeModal();adoptLocalDraft(j);}));modal(DeskI18n.t("Черновик локальной модели"),fields,DeskI18n.t("Копировать"),async()=>navigator.clipboard.writeText(j.draft));return;}
    if(j.task_current!==false&&(j.status==="planned"||j.status==="failed"&&j.attempt<j.max_attempts)){fields.push(el("div","warn-box",DeskI18n.t("Разрешается один вызов на локальном Mac, без скачивания моделей. При ошибке автоматического повторного вызова нет.")));modal(DeskI18n.t("Подтвердить локальный вызов"),fields,j.status==="planned"?DeskI18n.t("Запустить локально"):DeskI18n.t("Повторить локально"),()=>api("/api/local/"+j.id+"/action",{action:j.status==="planned"?"approve":"retry"}));return;}
    modal(DeskI18n.t("Локальный вызов"),fields,DeskI18n.t("Закрыть"),async()=>{});
}
function ownerReviewWarning(approve){return el("div","warn-box",approve?DeskI18n.t("После твоего согласования отчет сохранится и зависимые этапы откроются. Если ранее включено автовыполнение, следующий разрешенный текстовый этап может запуститься в пределах согласованного лимита. Это не подтверждает выполнение кода или тестов."):DeskI18n.t("Отчет не подтверждает выполнение кода или тестов. Оригинальный черновик сохраняется."));}
function reviewSubmitLabel(approve){return approve?DeskI18n.t("Утвердить отчет и продолжить"):DeskI18n.t("Записать отчет");}
function adoptLocalDraft(j){
    const report=el("textarea","prompt-area");report.name="report";report.value=j.draft;report.maxLength=4000;report.required=true;
    const note=el("textarea");note.name="review_note";note.required=true;note.maxLength=1000;note.placeholder=DeskI18n.t("Что проверено, какие ограничения или исправления?");
    const verdict=j.quality_gate?choice("verdict",[["",DeskI18n.t("Выбери результат")],["pass",DeskI18n.t("Пройдено")],["changes_required",DeskI18n.t("Нужна доработка")]]):null;
    const approve=j.approval_required===true;
    modal(DeskI18n.t("Проверить результат"),[put(el("div","tags"),pill(j.role),pill(j.model),pill(DeskI18n.t("Локально"))),el("p","sub",DeskI18n.t("Проверь и отредактируй отчет. Оригинальный ответ модели сохранится отдельно. Отчет будет записан от владельца, а зависимые этапы откроются только по правилам процесса.")),j.draft.length>4000?el("div","warn-box",DeskI18n.t("Сократи отчет до 4000 символов, оригинал останется в истории.")):null,field(DeskI18n.t("Проверенный текст отчета"),report),field(DeskI18n.t("Комментарий владельца"),note),verdict?field(DeskI18n.t("Вердикт проверки"),verdict):null,ownerReviewWarning(approve)],reviewSubmitLabel(approve),async f=>{await api("/api/local/"+j.id+"/adopt",{report:f.report,review_note:f.review_note,verdict:f.verdict||"",expected_attempt:j.task_attempt,approve_step:approve});});
}
async function openLocalJob(id){try{showLocalDetail(await api("/api/local/"+id+"/detail",{}));}catch(e){toast(e.message,true);}}
function cancelLocal(j){modal(DeskI18n.t("Отменить локальный вызов"),[el("p","sub",j.role+" · "+j.model),el("div","warn-box",DeskI18n.t("Запрос будет закрыт, черновик отброшен. Ollama может остановить вычисление не сразу; daemon не завершится."))],DeskI18n.t("Отменить вызов"),()=>api("/api/local/"+j.id+"/action",{action:"cancel"}));}
const dispatchNotes={"Waiting for the dispatcher":DeskI18n.t("Ожидает диспетчер"),"Waiting for owner approval":DeskI18n.t("Нужно согласование владельца"),"Waiting for the current job":DeskI18n.t("Вызов в очереди или выполняется"),"Waiting for manually started work":DeskI18n.t("Ожидается ручная работа"),"Waiting for final owner acceptance":DeskI18n.t("Готово к приемке владельцем"),"Waiting for owner review of the draft":DeskI18n.t("Черновик готов, нужна проверка"),"All workflow steps accepted":DeskI18n.t("Все этапы приняты"),"A step failed, was cancelled or needs rework":DeskI18n.t("Ошибка или нужна доработка"),"Previous attempt needs owner intervention; no automatic retry":DeskI18n.t("Попытка требует решения, автоповтора нет"),"Authorized automatic dispatch budget exhausted":DeskI18n.t("Лимит автоматических назначений исчерпан"),"Task limits, conflict or dependency report prevent safe dispatch":DeskI18n.t("Ограничение или отчет зависимости требует решения"),"Owner paused further dispatch; already authorized job may finish":DeskI18n.t("Пауза: уже разрешенный вызов может завершиться"),"Owner resumed within the original limits":DeskI18n.t("Возобновлено в прежних пределах"),"Owner stopped automatic dispatch":DeskI18n.t("Автоматические назначения остановлены")};
function startDispatcher(run){
    const brief=el("textarea");brief.name="brief";brief.required=true;brief.maxLength=1600;brief.value=[run.orchestration?.goal||run.title,run.orchestration?.constraints].filter(Boolean).join(DeskI18n.t("\nОграничения: ")).slice(0,1600);
    const jobs=choice("max_jobs",[["1",DeskI18n.t("1 этап")],["2",DeskI18n.t("2 этапа")],["4",DeskI18n.t("4 этапа")],["6",DeskI18n.t("6 этапов")],["8",DeskI18n.t("8 этапов")]],"4"),tokens=choice("max_tokens",[["128",DeskI18n.t("Короткий · 128 токенов")],["256",DeskI18n.t("Обычный · 256 токенов")],["512",DeskI18n.t("Подробный · 512 токенов")]],"256"),time=choice("timeout_seconds",[["30",DeskI18n.t("30 секунд")],["60",DeskI18n.t("60 секунд")],["90",DeskI18n.t("90 секунд")],["120",DeskI18n.t("120 секунд")]],"90");
    const summary=el("p","sub",DeskI18n.t("До 4 готовых этапов · только на этом компьютере"));jobs.addEventListener("change",()=>{summary.textContent=DeskI18n.t("До ")+jobs.value+DeskI18n.t(" готовых этапов · только на этом компьютере");});
    const advanced=put(el("details","role-details"),el("summary","",DeskI18n.t("Расширенные настройки (необязательно)")),put(el("div","manual-fields"),field(DeskI18n.t("Максимум этапов"),jobs),field(DeskI18n.t("Размер черновика"),tokens),field(DeskI18n.t("Время на этап"),time)));
    modal(DeskI18n.t("Запустить локальный помощник"),[el("p","sub",DeskI18n.t("Ollama последовательно готовит текстовые черновики по этапам. Не изменяет код и не использует лимиты Claude или Codex.")),field(DeskI18n.t("Что нужно сделать?"),brief),summary,advanced,el("div","warn-box",DeskI18n.t("Каждый черновик ты проверяешь сам. При необходимости согласования или ошибке процесс остановится. Рекомендуемые настройки уже выбраны."))],DeskI18n.t("Запустить"),f=>api("/api/runs/"+run.id+"/dispatch/start",{brief:f.brief,max_jobs:Number(f.max_jobs),max_tokens:Number(f.max_tokens),timeout_seconds:Number(f.timeout_seconds)}));
}
const autoProviderNotes={waiting:DeskI18n.t("Маршрут включен. Следующий готовый этап будет назначен автоматически."),running:DeskI18n.t("Вызов в очереди или выполняется"),owner_review:DeskI18n.t("Результат ожидает твоего решения"),manual_step:DeskI18n.t("Нужен ручной этап или отдельное согласование работы с кодом"),other_execution:DeskI18n.t("Ожидает другое выполнение"),task_failed:DeskI18n.t("Этап требует доработки"),call_failed_no_retry:DeskI18n.t("Предыдущий вызов не удался. Автоматического повтора не будет"),changed_or_invalid:DeskI18n.t("План, роль или провайдер изменились. Нужно проверить"),owner_paused:DeskI18n.t("Пауза"),owner_stopped:DeskI18n.t("Остановлено"),expired:DeskI18n.t("Истек срок разрешения"),budget_used:DeskI18n.t("Лимит вызовов использован"),eligible_steps_done:DeskI18n.t("Все разрешенные этапы пройдены")};
function startProviderAuto(run){const max=choice("max_calls",[[1,DeskI18n.t("1 запрос")],[2,DeskI18n.t("2 запроса")],[3,DeskI18n.t("3 запроса")],[4,DeskI18n.t("4 запроса")]],2),timeout=choice("timeout",[[30,DeskI18n.t("30 секунд")],[60,DeskI18n.t("60 секунд")],[90,DeskI18n.t("90 секунд")],[120,DeskI18n.t("120 секунд")]],60);modal(DeskI18n.t("Автозапуск текстовых этапов"),[el("p","sub",DeskI18n.t("Агенты сами берут готовые текстовые этапы. Независимые этапы не ждут принятия соседнего черновика. Запросы идут по одному. Ты проверяешь каждый результат; работа с кодом и применение изменений согласуются отдельно.")),field(DeskI18n.t("Не более запросов"),max),advancedFields(field(DeskI18n.t("Лимит времени одного запроса"),timeout)),el("div","warn-box",DeskI18n.t("Внешний провайдер может расходовать подписку или средства API. Настройка ограничивает число вызовов и время, но не гарантирует денежный или токенный лимит."))],DeskI18n.t("Показать план запуска"),async f=>{const fields={max_calls:Number(f.max_calls),timeout:Number(f.timeout)},result=await api("/api/runs/"+run.id+"/auto-provider/preview",fields);return ()=>showProviderAutoGrant(run,fields,result);});}
function showProviderAutoGrant(run,fields,r){const m=r.manifest;const list=el("div","plan-summary");for(const t of m.tasks)list.append(put(el("div","workspace-row"),put(el("div"),el("strong","",t.title),el("span","live-muted",providerTitle(t.provider)+" · "+t.role+" · "+t.model))));const skipped=m.manual_tasks.length?put(el("div","warn-box"),el("strong","",DeskI18n.t("Останутся ручными:")),...m.manual_tasks.map(t=>el("p","mini",t.title))):null;modal(DeskI18n.t("Согласовать автоматический маршрут"),[el("strong","",m.project_name+DeskI18n.t(" · до ")+m.max_calls+DeskI18n.t(" запросов за 30 минут")),el("p","task-info",m.brief),list,skipped,el("p","sub",DeskI18n.t("Допустимые данные: цель задачи, определение роли и твои утвержденные отчеты зависимых этапов. Файлы проекта не передаются. Не будет автоповторов, замены провайдера или автоматического принятия результата.")),el("div","warn-box",DeskI18n.t("Каждый запрос может расходовать лимит Claude/Codex или оплачиваемый API. Лимит: количество вызовов, не сумма денег."))],DeskI18n.t("Разрешить до ")+m.max_calls+DeskI18n.t(" вызовов"),()=>api("/api/runs/"+run.id+"/auto-provider/start",{...fields,expected:r.fingerprint}));}
function providerAutoPanel(run){const d=run.provider_auto;if(!d&&(!run.orchestration||!run.tasks.some(t=>t.spec.assignment?.availability==="registered")))return null;const root=put(el("div","card dispatcher-panel"),section(DeskI18n.t("Автовыполнение"),d?pill({active:DeskI18n.t("Включено"),paused:DeskI18n.t("Пауза"),stopped:DeskI18n.t("Остановлено"),complete:DeskI18n.t("Завершено"),expired:DeskI18n.t("Истекло")}[d.state]||d.state,d.state==="active"?"green":"amber"):pill(DeskI18n.t("По согласованию"))),el("p","sub",DeskI18n.t("Автозапуск только готовых текстовых этапов; код и проверки отдельно.")));if(!d)return put(root,btn(DeskI18n.t("Настроить автозапуск"),"secondary",()=>startProviderAuto(run)));root.append(put(el("div","tags"),pill(d.jobs.length+" / "+d.max_calls+DeskI18n.t(" вызовов")),pill(DeskI18n.t("До ")+timeLabel(new Date(d.expires_at*1000).toISOString()))),el("p","sub",autoProviderNotes[d.note]||DeskI18n.t("Проверь состояние маршрута")));const controls=el("div","tags");for(const [action,title] of (d.state==="active"?[["pause",DeskI18n.t("Пауза")],["stop",DeskI18n.t("Остановить")]]:d.state==="paused"?[["resume",DeskI18n.t("Продолжить")],["stop",DeskI18n.t("Остановить")]]:[]))controls.append(btn(title,"secondary",()=>{const go=()=>api("/api/runs/"+run.id+"/auto-provider/action",{action}).then(()=>refresh()).catch(e=>toast(e.message,true));if(action==="stop")modal(DeskI18n.t("Остановить автоматический маршрут"),[el("p","sub",DeskI18n.t("Новые вызовы не создаются; собственные запросы маршрута отменяются. Черновики и другие задачи сохраняются."))],DeskI18n.t("Остановить"),()=>api("/api/runs/"+run.id+"/auto-provider/action",{action}));else go();}));return put(root,controls);}
function dispatcherPanel(run){
    const d=run.dispatcher,virtual=!project(run.project_id)?.path;
    if(!virtual)return put(el("div","card dispatcher-panel"),section(DeskI18n.t("Работа с кодом"),pill("Codex","purple")),el("p","sub",DeskI18n.t("Запускай назначенного агента из готовой задачи в отдельной копии проекта. Изменения попадут в исходную папку только после твоего одобрения.")));
    const root=put(el("div","card dispatcher-panel"),section(DeskI18n.t("Локальные черновики"),pill(DeskI18n.t("Ollama · без облачных вызовов"),"purple")),el("p","sub",DeskI18n.t("Помощник последовательно готовит черновики по готовым этапам и передает проверенные результаты дальше.")));
    if(!d)return put(root,btn(DeskI18n.t("Запустить помощника"),"primary",()=>startDispatcher(run)));
    const labels={active:[DeskI18n.t("Маршрут включен"),"green"],paused:[DeskI18n.t("Пауза"),"amber"],stopped:[DeskI18n.t("Остановлен"),"red"],complete:[DeskI18n.t("Завершен"),"green"]},[label,style]=labels[d.state]||[d.state,""];
    root.append(put(el("div","tags"),pill(label,style),pill(d.jobs.length+" / "+d.max_jobs+DeskI18n.t(" назначений")),pill(d.max_tokens+DeskI18n.t(" токенов на этап"))),el("p","sub",dispatchNotes[d.note]||(d.note.startsWith("Assigned ")?DeskI18n.t("Задача назначена; результат требует проверки"):d.note)));
    const controls=el("div","tags");if(d.state==="active")controls.append(btn(DeskI18n.t("Пауза после текущего"),"secondary",()=>api("/api/runs/"+run.id+"/dispatch/action",{action:"pause"}).then(()=>refresh()).catch(e=>toast(e.message,true))));if(d.state==="paused")controls.append(btn(DeskI18n.t("Продолжить"),"primary",()=>api("/api/runs/"+run.id+"/dispatch/action",{action:"resume"}).then(()=>refresh()).catch(e=>toast(e.message,true))));if(["active","paused"].includes(d.state))controls.append(btn(DeskI18n.t("Остановить маршрут"),"secondary",()=>modal(DeskI18n.t("Остановить автоматический маршрут"),[el("p","sub",DeskI18n.t("Новые автоматические задания не создаются; вызовы этого маршрута отменяются. Ручные вызовы и утвержденные результаты сохраняются."))],DeskI18n.t("Остановить"),()=>api("/api/runs/"+run.id+"/dispatch/action",{action:"stop"}))));root.append(controls);return root;
}
function localPanel(run){
    const jobs=(data.local_jobs||[]).filter(j=>j.run_id===run.id),budget=run.local_budget||{};
    const root=put(el("div","card local-execution-panel"),section(DeskI18n.t("Локальное исполнение · Ollama"),pill("1 worker","purple")),el("p","sub",DeskI18n.t("Только текстовые черновики для виртуального проекта. Один вызов после явного согласования.")),put(el("div","local-budget-grid"),metric(DeskI18n.t("Вызовы"),(budget.calls||0)+" / "+(budget.max_calls||8),DeskI18n.t("В очереди: ")+(budget.queued_calls||0)),metric(DeskI18n.t("Резерв ответа"),(budget.output_reserved||0)+" / "+(budget.max_output_reserved||4096),DeskI18n.t("Токены · в очереди: ")+(budget.queued_output||0)),metric(DeskI18n.t("Планы"),(budget.jobs||0)+" / "+(budget.max_jobs||12),DeskI18n.t("Повтор только вручную"))));
    if(!jobs.length)return put(root,el("p","sub",DeskI18n.t("На готовой задаче нажми «Ollama», затем согласуй текст и лимиты.")));
    const list=el("div","local-job-list");
    for(const j of jobs){const t=run.tasks.find(t=>t.id===j.task_id),[label,style]=localStates[j.status]||[j.status,""];
        const box=put(el("div","local-job-row"),put(el("div"),el("strong","",t?.spec.title||j.role),el("p","task-meta",j.role+" · "+j.model),put(el("div","tags"),pill(j.cancel_requested&&j.status==="running"?DeskI18n.t("Отмена…"):label,style),pill(j.attempt+"/"+j.max_attempts+DeskI18n.t(" попыток")),j.adopted_at?pill(DeskI18n.t("Передан в процесс"),"green"):null),el("span","mini",j.status==="succeeded"?DeskI18n.t("Токены вход/выход: ")+(j.usage.input_tokens??"—")+" / "+(j.usage.output_tokens??"—"):j.error||DeskI18n.t("Лимит ответа: ")+j.max_tokens+" · "+j.timeout_seconds+DeskI18n.t(" сек."))));
        const controls=el("div","task-actions");controls.append(btn(j.status==="planned"?DeskI18n.t("Согласовать"):j.status==="succeeded"?DeskI18n.t("Посмотреть черновик"):j.status==="failed"&&j.attempt<j.max_attempts?DeskI18n.t("Детали / повтор"):DeskI18n.t("Детали"),"small-btn primary",()=>openLocalJob(j.id)));if(["planned","queued","running"].includes(j.status)&&!j.cancel_requested)controls.append(btn(DeskI18n.t("Отменить"),"small-btn",()=>cancelLocal(j)));box.append(controls);list.append(box);
    }
    return put(root,list);
}
function showMcpConfig(config){
    const provider=choice("provider",[["claude","Claude Code · JSON"],["codex","Codex · TOML"]]);
    const area=el("textarea","prompt-area");area.readOnly=true;area.value=config.claude;
    provider.onchange=()=>area.value=config[provider.value];
    modal(DeskI18n.t("MCP · конфигурация подключения"),[el("p","sub",config.role+DeskI18n.t(" · попытка ")+config.epoch+" · "+(config.read_only?DeskI18n.t("Только чтение"):DeskI18n.t("Есть разрешенные предложения"))),field(DeskI18n.t("Клиент"),provider),area,el("div","warn-box",DeskI18n.t("Добавь эту запись в конфигурацию клиента, не заменяя существующие серверы. Agentenda не подключает и не запускает Claude/Codex автоматически."))],DeskI18n.t("Копировать"),async()=>{await navigator.clipboard.writeText(area.value);});
}
function mcpConfig(task){
    const roles=task.spec.roles.filter(r=>!["owner","main-session"].includes(r));
    const role=choice("role",roles.map(r=>[r,r]));
    modal(DeskI18n.t("Подготовить MCP-подключение"),[field(DeskI18n.t("Роль в задаче"),role),el("p","sub",DeskI18n.t("По умолчанию агент получает только контекст этой задачи. Разрешения ниже действуют лишь для этой попытки.")),checkBox("allow_reports",DeskI18n.t("Разрешить непроверенные отчеты"),false),checkBox("allow_specialists",DeskI18n.t("Разрешить предложения специалистов"),false),el("div","warn-box",DeskI18n.t("Никаких автоматических запусков, записи в проект, согласований или расходов. Конфигурация создается как черновик."))],DeskI18n.t("Подготовить"),async f=>{const c=await api("/api/tasks/"+task.id+"/mcp/config",{role:f.role,allow_reports:!!f.allow_reports,allow_specialists:!!f.allow_specialists});return ()=>showMcpConfig(c);});
}
const providerStates={planned:[DeskI18n.t("Нужно согласование"),"amber"],queued:[DeskI18n.t("В очереди"),"purple"],running:[DeskI18n.t("Вызов выполняется"),"purple"],succeeded:[DeskI18n.t("Черновик готов"),"green"],failed:[DeskI18n.t("Ошибка"),"red"],cancelled:[DeskI18n.t("Отменен"),"red"]};
function providerTitle(p){return p==="claude"?"Claude Code":"Codex";}
function providerPlan(task,run){
    const roles=task.spec.roles.filter(r=>!["owner","main-session"].includes(r)),fixed=task.spec.assignment?.provider,options=["codex","claude"].filter(p=>!["claude","codex"].includes(fixed)||p===fixed);
    const provider=choice("provider",options.map(p=>[p,providerTitle(p)])),role=choice("role",roles.map(r=>[r,r]),task.spec.assignment?.role),brief=el("textarea");brief.name="brief";brief.required=true;brief.maxLength=1600;brief.value=taskBrief(task,run);
    const timeout=choice("timeout_seconds",[["30",DeskI18n.t("30 секунд")],["60",DeskI18n.t("60 секунд")],["90",DeskI18n.t("90 секунд")],["120",DeskI18n.t("120 секунд")]],"60");
    const summary=el("p","sub",providerTitle(provider.value)+" · "+role.value+DeskI18n.t(" · текстовый запрос, без файлов проекта."));const update=()=>summary.textContent=providerTitle(provider.value)+" · "+role.value+DeskI18n.t(" · текстовый запрос, без файлов проекта.");provider.onchange=role.onchange=update;
    modal(DeskI18n.t("Подготовить запуск агента"),[summary,field(DeskI18n.t("Задание"),brief),advancedFields(field(DeskI18n.t("Провайдер"),provider),field(DeskI18n.t("Роль"),role),field(DeskI18n.t("Время выполнения"),timeout),task.spec.dependencies.length?checkBox("include_dependencies",DeskI18n.t("Передать принятые отчеты зависимостей"),true):null),el("div","warn-box",DeskI18n.t("На этом шаге модель не запускается. Сначала увидишь точные данные и сможешь согласовать один вызов."))],DeskI18n.t("Показать запрос"),async f=>{const job=await api("/api/tasks/"+task.id+"/provider/plan",{provider:f.provider,role:f.role,brief:f.brief,timeout_seconds:Number(f.timeout_seconds),include_dependencies:!!f.include_dependencies});return ()=>showProviderDetail(job);});
}
function showProviderDetail(j){
    if(j.status==="succeeded"&&j.task_current&&!j.adopted_at&&!j.adoption_blocked){adoptProvider(j);return;}
    const [label,style]=providerStates[j.status]||[j.status,""],m=j.manifest;
    const fields=[put(el("div","tags"),pill(label,style),pill(providerTitle(j.provider),"purple"),pill(j.role)),el("p","sub",m.version+DeskI18n.t(" · модель ")+(j.model||"inherit")+" · "+j.timeout_seconds+DeskI18n.t(" сек.")),el("p","mini",m.definition_source==="registered_definition"?DeskI18n.t("Зарегистрированная роль: инструкции зафиксированы в запросе."):m.definition_source==="catalog_definition"?DeskI18n.t("Роль из каталога: только текст, инструкции показаны ниже. Установка в клиенте и доступ к файлам не предоставляются."):DeskI18n.t("Виртуальная роль: инструкции по умолчанию, без внешнего определения."))];
    if(j.task_current===false)fields.push(el("div","warn-box",DeskI18n.t("Попытка задачи изменилась. Этот черновик нельзя запустить или принять.")));
    if(j.error)fields.push(el("div","warn-box",j.error));
    if(j.status==="planned"){
        const area=el("textarea","prompt-area");area.readOnly=true;area.value=m.prompt;fields.push(el("strong","",DeskI18n.t("Точные данные, которые получит ")+providerTitle(j.provider)),area,el("div","warn-box",DeskI18n.t("Запуск использует уже авторизованный локальный CLI: расходует лимит подписки или может оплачивать API, если CLI настроен так. Claude получает расчетный порог $0.10, Codex не имеет гарантированного денежного лимита. Нет автоматических повторов. Не запускай, если данные или расходы не согласованы.")));
        if(j.task_current===false){modal(DeskI18n.t("Вызов устарел"),fields,DeskI18n.t("Закрыть"),async()=>{});return;}
        modal(DeskI18n.t("Разрешить один вызов ")+providerTitle(j.provider),fields,DeskI18n.t("Согласовать и запустить"),()=>api("/api/provider/"+j.id+"/action",{action:"approve",expected:j.fingerprint}));return;
    }
    if(j.status==="succeeded"){const area=el("textarea","prompt-area");area.readOnly=true;area.value=j.draft;fields.push(el("p","sub",DeskI18n.t("Токены по отчету провайдера: ")+(j.usage?.input_tokens??"—")+" / "+(j.usage?.output_tokens??"—")),el("div","warn-box",DeskI18n.t("Черновик не является доказательством выполнения или тестирования кода.")),area);if(j.adoption_blocked)fields.push(el("div","warn-box",DeskI18n.t("Этот ответ не прошёл проверку или был заменён. Он доступен для сравнения.")));else if(j.task_current&&!j.adopted_at)fields.push(btn(DeskI18n.t("Проверить и передать в процесс"),"primary",()=>{closeModal();adoptProvider(j);}));modal(DeskI18n.t("Результат провайдера"),fields,DeskI18n.t("Закрыть"),async()=>{});return;}
    modal(DeskI18n.t("Вызов провайдера"),fields,DeskI18n.t("Закрыть"),async()=>{});
}
function adoptProvider(j){const report=el("textarea","prompt-area");report.name="report";report.value=j.draft;report.maxLength=4000;report.required=true;const note=el("textarea");note.name="review_note";note.required=true;note.maxLength=1000;note.placeholder=DeskI18n.t("Что проверено и что необходимо уточнить?");const verdict=j.quality_gate?choice("verdict",[["",DeskI18n.t("Выбери результат")],["pass",DeskI18n.t("Пройдено")],["changes_required",DeskI18n.t("Нужна доработка")]]):null;const approve=j.approval_required===true;
    modal(DeskI18n.t("Проверить результат"),[put(el("div","tags"),pill(providerTitle(j.provider),"purple"),pill(j.role),pill(DeskI18n.t("Черновик готов"),"green")),el("p","sub",DeskI18n.t("Токены по отчету провайдера: ")+(j.usage?.input_tokens??"—")+" / "+(j.usage?.output_tokens??"—")),j.draft.length>4000?el("div","warn-box",DeskI18n.t("Сократи отчет до 4000 символов, оригинал останется в истории.")):null,field(DeskI18n.t("Проверенный отчет"),report),field(DeskI18n.t("Комментарий владельца"),note),verdict?field(DeskI18n.t("Вердикт проверки"),verdict):null,ownerReviewWarning(approve)],reviewSubmitLabel(approve),f=>api("/api/provider/"+j.id+"/adopt",{report:f.report,review_note:f.review_note,verdict:f.verdict||"",expected_attempt:j.task_attempt,approve_step:approve}));}
async function openProviderJob(id){try{showProviderDetail(await api("/api/provider/"+id+"/detail",{}));}catch(e){toast(e.message,true);}}
function providerPanel(run){const jobs=(data.provider_jobs||[]).filter(j=>j.run_id===run.id),root=put(el("div","card provider-execution-panel"),section("Claude Code / Codex",pill(DeskI18n.t("По согласованию"),"purple")),el("p","sub",DeskI18n.t("Отдельный текстовый вызов провайдера из Agentenda, с предпросмотром данных и явным разрешением. Пока без доступа к рабочей копии проекта.")));
    if(!jobs.length)return put(root,el("p","mini",DeskI18n.t("На готовом этапе нажми «Claude / Codex», чтобы подготовить вызов.")));const list=el("div","local-job-list");for(const j of jobs){const t=run.tasks.find(t=>t.id===j.task_id),[label,style]=providerStates[j.status]||[j.status,""];const controls=put(el("div","task-actions"),btn(j.status==="planned"?DeskI18n.t("Согласовать"):j.status==="succeeded"?DeskI18n.t("Посмотреть черновик"):DeskI18n.t("Детали"),"small-btn primary",()=>openProviderJob(j.id)));if(["planned","queued","running"].includes(j.status)&&!j.cancel_requested)controls.append(btn(DeskI18n.t("Отменить"),"small-btn",()=>modal(DeskI18n.t("Отменить вызов"),[el("p","sub",DeskI18n.t("Вызов будет остановлен; уже использованный лимит не возвращается автоматически."))],DeskI18n.t("Отменить"),()=>api("/api/provider/"+j.id+"/action",{action:"cancel"}))));list.append(put(el("div","local-job-row"),put(el("div"),el("strong","",t?.spec.title||j.role),el("p","task-meta",providerTitle(j.provider)+" · "+j.role+" · "+j.model),put(el("div","tags"),pill(j.cancel_requested&&j.status==="running"?DeskI18n.t("Отмена…"):label,style),j.adopted_at?pill(DeskI18n.t("Передан в процесс"),"green"):null),j.error?el("div","mini",j.error):null),controls));}return put(root,list);
}
function roleCandidate(task,run,provider,textOnly=false){
    const a=task.spec.assignment;if(a&&a.provider==="manual")return false;if(a&&["claude","codex"].includes(a.provider)&&a.provider!==provider)return false;
    if(a?.availability==="built_in")return !textOnly&&a.provider===provider;
    if(a?.availability==="catalog_only")return textOnly&&a.provider===provider&&!!a.digest;
    if(a&&["definition_changed","registration_missing","missing_definition"].includes(a.availability))return false;
    const path=project(run.project_id)?.path;
    return task.spec.roles.some(role=>data.agents.some(x=>x.name===role&&x.provider===provider&&(!x.scope||x.scope===path)));
}
function codingStage(task,run){const kind=run.orchestration?.kind;return ["implement","produce"].includes(task.step_key)&&(!kind||["development","debug"].includes(kind))||task.spec.roles.some(r=>["engineer","developer","ios-developer"].includes(r))&&!["plan","review","verify","test"].includes(task.step_key);}
function taskJobs(task){
    const current=j=>j.task_id===task.id&&j.task_epoch===task.attempt+(task.status==="pending"?1:0)&&(!j.task_status||j.task_status===task.status);
    const active=j=>current(j)&&["planned","queued","running"].includes(j.status);
    const worktree=(data.worktree_bindings||[]).find(j=>j.task_id===task.id&&["preparing","prepared","running","cancelling","review_required"].includes(j.status));
    const provider=(data.provider_jobs||[]).find(j=>active(j)||current(j)&&j.status==="succeeded"&&!j.adopted_at);
    const local=(data.local_jobs||[]).find(j=>active(j)||current(j)&&j.status==="succeeded"&&!j.adopted_at);
    return {worktree,provider,local,sim:(data.execution_jobs||[]).find(active)};
}
function taskCard(task,run){
    const state=taskState(task),[label,style]=statuses[state],controls=el("div","task-actions"),secondary=[];
    const specialist=task.spec.roles.some(r=>!["owner","main-session"].includes(r)),virtual=!project(run.project_id)?.path,active=taskJobs(task),busy=!!(active.worktree||active.provider||active.local||active.sim),codex=roleCandidate(task,run,"codex"),claude=roleCandidate(task,run,"claude"),textReady=roleCandidate(task,run,"codex",true)||roleCandidate(task,run,"claude",true);
    if(["ready","running"].includes(state)){
        if(active.worktree){const b=btn(active.worktree.status==="review_required"?DeskI18n.t("Проверить изменения"):active.worktree.status==="preparing"?DeskI18n.t("Подготовка копии…"):DeskI18n.t("Открыть работу"),"small-btn primary",()=>location.assign("/worktrees#job="+active.worktree.id));b.disabled=active.worktree.status==="preparing";controls.append(b);}
        else if(active.provider)controls.append(btn(active.provider.status==="planned"?DeskI18n.t("Согласовать запуск"):active.provider.status==="succeeded"?DeskI18n.t("Проверить результат"):DeskI18n.t("Открыть работу"),"small-btn primary",()=>openProviderJob(active.provider.id)));
        else if(active.local)controls.append(btn(active.local.status==="planned"?DeskI18n.t("Согласовать запуск"):active.local.status==="succeeded"?DeskI18n.t("Проверить результат"):DeskI18n.t("Открыть работу"),"small-btn primary",()=>openLocalJob(active.local.id)));
        else if(active.sim)controls.append(btn(DeskI18n.t("Посмотреть симуляцию"),"small-btn primary",()=>{const section=$("#task-advanced");if(section){section.open=true;section.scrollIntoView({block:"start"});}}));
        else if(state==="running")controls.append(btn(DeskI18n.t("Записать результат"),"small-btn primary",()=>actionTask(task,"submit")));
        else if(!specialist)controls.append(btn(DeskI18n.t("Начать этап"),"small-btn primary",()=>actionTask(task,"start")));
        else if(!virtual&&codex&&codingStage(task,run))controls.append(btn(DeskI18n.t("Начать работу с кодом"),"small-btn primary",()=>location.assign("/worktrees#task="+task.id)));
        else if(!virtual&&textReady)controls.append(btn(DeskI18n.t("Подготовить запуск"),"small-btn primary",()=>providerPlan(task,run)));
        else if(virtual)controls.append(btn(DeskI18n.t("Подготовить черновик"),"small-btn primary",()=>localPlan(task,run)));
        else controls.append(btn(DeskI18n.t("Начать этап"),"small-btn primary",()=>actionTask(task,"start")));
        if(specialist){
            if(active.provider?.status==="succeeded")secondary.push(btn(DeskI18n.t("Подготовить новый запрос"),"small-btn",()=>providerPlan(task,run)));if(active.local?.status==="succeeded")secondary.push(btn(DeskI18n.t("Подготовить новый черновик"),"small-btn",()=>localPlan(task,run)));
            if(!busy){if(!virtual&&codex&&!codingStage(task,run))secondary.push(btn(DeskI18n.t("Рабочая копия Codex"),"small-btn",()=>location.assign("/worktrees#task="+task.id)));if(!virtual&&textReady&&codex&&codingStage(task,run)||virtual)secondary.push(btn(DeskI18n.t("Текстовый запуск Claude/Codex"),"small-btn",()=>providerPlan(task,run)));if(virtual&&state==="running")secondary.push(btn(DeskI18n.t("Локальный черновик"),"small-btn",()=>localPlan(task,run)));secondary.push(btn(DeskI18n.t("Подготовить задание для внешней сессии"),"small-btn",()=>handoffTask(task,run)));if(virtual)secondary.push(btn(DeskI18n.t("Тестовая симуляция"),"small-btn",()=>simulateTask(task)));}
            secondary.push(btn(DeskI18n.t("MCP-подключение"),"small-btn",()=>mcpConfig(task)),btn(DeskI18n.t("Предложить новую роль"),"small-btn",()=>proposeSpecialist(task,run)));
        }
        if(!busy&&state==="ready")secondary.push(btn(DeskI18n.t("Отметить начатой вручную"),"small-btn",()=>actionTask(task,"start")));
        if(!busy&&state==="running")secondary.push(btn(DeskI18n.t("Сообщить ошибку"),"small-btn danger",()=>actionTask(task,"fail")));
        if(!busy&&state==="ready"&&task.spec.optional)secondary.push(btn(DeskI18n.t("Пропустить"),"small-btn",()=>actionTask(task,"skip")));
    }else if(state==="awaiting_approval")controls.append(btn(DeskI18n.t("Проверить и утвердить"),"small-btn primary",()=>actionTask(task,"approve")),btn(DeskI18n.t("На доработку"),"small-btn",()=>actionTask(task,"reject")));
    else if(["failed","cancelled"].includes(state)){if(task.quality_verdict==="changes_required")controls.append(btn(DeskI18n.t("На доработку"),"small-btn primary",()=>actionTask(task,"rework")));else controls.append(btn(DeskI18n.t("Повторить"),"small-btn primary",()=>actionTask(task,"retry")));}
    const latest=(data.handoffs||[]).find(h=>h.task_id===task.id);if(latest)secondary.push(btn(DeskI18n.t("Черновик"),"small-btn",()=>openHandoff(latest.id)));
    if(["pending","ready","running","awaiting_approval"].includes(state))secondary.push(btn(DeskI18n.t("Отменить задачу"),"small-btn danger",()=>actionTask(task,"cancel")));
    if(secondary.length){const more=el("details","task-more");more.append(el("summary","",DeskI18n.t("Еще")),put(el("div","task-more-menu"),...secondary));controls.append(more);}
    const textBox=put(el("div","task-body"),put(el("div","task-title"),el("span","",task.spec.title),pill(task.quality_verdict==="changes_required"?DeskI18n.t("Нужна доработка"):label,style),task.spec.approval?pill(DeskI18n.t("Согласование"),"amber"):null),el("div","task-meta",task.spec.roles.join(" · ")+(task.spec.artifact?"  /  "+task.spec.artifact:"")),el("div","task-info",task.spec.deliverable));
    if(task.spec.assignment)textBox.append(put(el("div","tags"),pill(planAssignment(task.spec.assignment),"purple"),pill(planAvailability[task.spec.assignment.availability]||task.spec.assignment.availability),task.quality_verdict?pill(task.quality_verdict==="pass"?DeskI18n.t("Проверка пройдена"):DeskI18n.t("Нужна доработка"),task.quality_verdict==="pass"?"green":"red"):null));
    if(task.blockers.length&&state==="pending")textBox.append(el("div","task-meta",DeskI18n.t("Ждет этапы: ")+task.blockers.map(k=>k.includes("rework required")?DeskI18n.t("доработку результата"):k).join(", ")));
    const mcpReport=data.events.find(e=>e.task_id===task.id&&e.action==="mcp_reported"&&e.detail.attempt_epoch===task.attempt+(task.status==="pending"?1:0));
    if(mcpReport)textBox.append(el("div","task-result","MCP • "+mcpReport.detail.kind+DeskI18n.t(" (не проверено): ")+mcpReport.detail.note));
    if(task.result)textBox.append(el("div","task-result",task.result+(task.artifact?DeskI18n.t("\nАртефакт: ")+task.artifact:"")));
    return put(el("div","task-card"),el("div","step-num",String(task.spec.stage).padStart(2,"0")),textBox,controls);
}
function taskButton(task){const b=btn(task.action,task.state==="active"?"secondary":"primary",task.open);b.dataset.agent="task:"+task.run;b.disabled=!!task.disabled;return b;}
function overview(){
    const root=put(el("div","workflow-dashboard"),headline(DeskI18n.t("Задачи"),DeskI18n.t("Следующий шаг, исполнитель и результат в одном месте.")));
    const adaptiveLink=el("a","run-graph-link",DeskI18n.t("Адаптивный маршрут"));adaptiveLink.href="/adaptive";root.append(adaptiveLink);
    if(!data.runs.length){
        root.append(put(el("div","live-empty"),el("div","empty-icon","＋"),el("h2","",DeskI18n.t("Создай первую задачу")),el("p","sub",DeskI18n.t("Опиши цель и выбери проект. Agentenda предложит команду и последовательность действий.")),btn(DeskI18n.t("Новая задача"),"primary",()=>createPlan())));
        return root;
    }
    const selected=data.runs.find(x=>x.id===activeRun)||data.runs[0];activeRun=selected.id;
    const runChoice=choice("selected_run",data.runs.map(r=>[r.id,(project(r.project_id)?.name||DeskI18n.t("Проект"))+" · "+r.title]),selected.id);
    runChoice.setAttribute("aria-label",DeskI18n.t("Выбрать рабочий процесс"));runChoice.onchange=()=>{activeRun=runChoice.value;render();};
    const awaiting=selected.tasks.filter(t=>t.status==="awaiting_approval"),ready=selected.tasks.filter(t=>t.status==="pending"&&t.ready),running=selected.tasks.filter(t=>t.status==="running"),failed=selected.tasks.filter(t=>["failed","cancelled"].includes(t.status));
    const blocked=selected.tasks.filter(t=>t.status==="pending"&&!t.ready),done=selected.tasks.filter(t=>["done","skipped"].includes(t.status));
    // The home screen and this page must tell the same story about a running code task.
    const task=shownTask();taskSignature=flowState(task);
    root.append(put(el("div","card selected-run"),put(el("div","run-header"),put(el("div"),el("span","small-label",DeskI18n.t("ТЕКУЩИЙ ПРОЦЕСС")),el("h2","",selected.title),el("span","sub",project(selected.project_id)?.name||DeskI18n.t("Проект"))),runChoice,btn(DeskI18n.t("＋ Новый"),"secondary",()=>createPlan())),...(task?[stepList(task.flow),put(el("div","task-actions"),taskButton(task))]:[put(el("div","run-progress-line"),el("strong","",selected.complete+" / "+selected.total+DeskI18n.t(" этапов")),progress(selected.complete,selected.total)),put(el("div","tags"),pill(ready.length+DeskI18n.t(" готовы"),"green"),pill(awaiting.length+DeskI18n.t(" на согласовании"),"amber"),pill(running.length+DeskI18n.t(" отмечены в работе")),failed.length?pill(failed.length+DeskI18n.t(" требуют решения"),"red"):null)])));
    const auto=providerAutoPanel(selected);if(auto)root.append(auto);
    if(selected.orchestration){const plan=fold(DeskI18n.t("План команды · ")+selected.orchestration.kind_label,selected.id+":team-plan");put(plan,el("p","task-info",selected.orchestration.goal),selected.orchestration.constraints?el("p","sub",DeskI18n.t("Ограничения: ")+selected.orchestration.constraints):null,planSteps(selected.tasks.map(t=>t.spec)));root.append(plan);}
    function group(title,tasks,open){
        if(!tasks.length)return;
        if(task)open=false;
        const container=open?el("div","task-group"):fold(title+" ("+tasks.length+")",selected.id+":"+title,false);
        if(open)container.append(section(title,pill(String(tasks.length))));
        const list=el("div","task-list");tasks.forEach(t=>list.append(taskCard(t,selected)));container.append(list);root.append(container);
    }
    group(DeskI18n.t("Нужно твое решение"),awaiting,true);group(DeskI18n.t("Следующий шаг"),ready,true);group(DeskI18n.t("В работе"),running,true);group(DeskI18n.t("Требуют решения"),failed,true);group(DeskI18n.t("Ожидают зависимости"),blocked,false);group(DeskI18n.t("Завершенные этапы"),done,false);
    const virtual=!project(selected.project_id)?.path;
    if(virtual){const automation=fold(DeskI18n.t("Автовыполнение локальных черновиков"),"run-auto:"+selected.id,false);automation.append(dispatcherPanel(selected));root.append(automation);}
    const advanced=fold(DeskI18n.t("Дополнительные инструменты"),selected.id+":advanced",false);advanced.id="task-advanced";if((data.provider_jobs||[]).some(j=>j.run_id===selected.id))advanced.append(providerPanel(selected));if(virtual&&(data.local_jobs||[]).some(j=>j.run_id===selected.id))advanced.append(localPanel(selected));advanced.append(dynamicTeam(selected));if(virtual)advanced.append(executionPanel(selected));else advanced.append(btn(DeskI18n.t("Отдельная рабочая копия без задачи"),"secondary",()=>location.assign("/worktrees")));root.append(advanced);
    const history=fold(DeskI18n.t("Последние события по процессу"),selected.id+":history",false);history.append(graphLink(selected.id),eventList(data.events.filter(e=>e.run_id===selected.id),10));root.append(history);
    return root;
}
const delegationLabels={blocked:[DeskI18n.t("Исполнитель · вызов запрещен"),""],declared:[DeskI18n.t("Agent/Task объявлен"),"green"],inherited:[DeskI18n.t("Права наследуются"),"amber"],unverified:[DeskI18n.t("Права не подтверждены"),"amber"]};
function delegationBadge(a){const [label,style]=delegationLabels[a.delegation]||delegationLabels.unverified;return pill(label,style);}
function hierarchyPanel(){
    const root=put(el("section","card hierarchy-panel"),section(DeskI18n.t("Как устроена команда"),pill(DeskI18n.t("Права ≠ активность"),"purple")),el("p","sub",DeskI18n.t("Уровни управления и возможности. Реальные полномочия определяет конфигурация провайдера и текущая сессия.")));
    const step=(title,desc,tag)=>put(el("div","hierarchy-step"),put(el("div"),el("strong","",title),el("p","mini",desc)),pill(tag,"purple"));
    root.append(put(el("div","hierarchy-layout"),step(DeskI18n.t("Владелец"),DeskI18n.t("Утверждает новые временные роли и итог задачи."),DeskI18n.t("Управление")),step(DeskI18n.t("Главная сессия / координатор"),DeskI18n.t("Может делегировать при наличии разрешенного инструмента и ограничений провайдера."),DeskI18n.t("Координация")),step(DeskI18n.t("Специалисты"),DeskI18n.t("Исполняют задачу. Вызов других агентов определяется инструментами конкретного определения."),DeskI18n.t("Исполнение")),step(DeskI18n.t("Временные специалисты"),DeskI18n.t("Назначенная роль может предложить профиль через Agentenda; дочерние предложения только после утверждения, с propose_child и в пределах лимитов."),DeskI18n.t("Создание по согласованию"))));
    root.append(el("p","mini",DeskI18n.t("Создание профиля не означает запуск, запись файлов агента или выдачу прав. У Codex и наследуемых конфигураций разрешения не предполагаются автоматически.")));return root;
}
function agents(){
    const root=put(el("div","page-stack agents-page"),headline(DeskI18n.t("Агенты"),DeskI18n.t("Выбирай роль, а Agentenda подберет нужное определение для проекта.")));
    const filter=el("div","search role-search"),search=input("search",searchText,DeskI18n.t("Поиск по роли, модели или описанию")),providers=choice("provider",[["all",DeskI18n.t("Все провайдеры")],["claude","Claude"],["codex","Codex"]],providerFilter),scopes=choice("scope",[["all",DeskI18n.t("Все области")],["global",DeskI18n.t("Общие")],["project",DeskI18n.t("Проектные")]],scopeFilter),effectiveChoice=choice("effective",[["",DeskI18n.t("Все определения")],...data.projects.filter(p=>p.path).map(p=>[p.path,p.name])],effectiveProject);search.setAttribute("aria-label",DeskI18n.t("Поиск агента"));providers.setAttribute("aria-label",DeskI18n.t("Провайдер"));scopes.setAttribute("aria-label",DeskI18n.t("Область роли"));effectiveChoice.setAttribute("aria-label",DeskI18n.t("Определения для проекта"));filter.append(search,providers);
    const advanced=fold(DeskI18n.t("Дополнительные фильтры"),"agent-catalog-filters",!!effectiveProject||scopeFilter!=="all");const filterNote=el("p","sub");
    advanced.append(put(el("div","agent-advanced-fields"),field(DeskI18n.t("Область определения"),scopes),field(DeskI18n.t("Какие агенты применяются в проекте"),effectiveChoice),btn(DeskI18n.t("Сбросить"),"small-btn",()=>{scopeFilter="all";effectiveProject="";scopes.value="all";effectiveChoice.value="";display();})),el("p","mini",DeskI18n.t("Проектные определения имеют приоритет над общими для того же провайдера и роли.")));
    const count=el("p","catalog-count"),grid=el("div","agent-grid");count.setAttribute("aria-live","polite");
    root.append(put(el("section","section-stack role-catalog"),put(el("div","catalog-header"),el("h2","",DeskI18n.t("Каталог ролей")),put(el("div","catalog-actions"),count,btn(DeskI18n.t("Добавить каталог"),"secondary",()=>previewAgentSource()))),filter,filterNote,advanced,grid));
    function display(){
        grid.replaceChildren();filterNote.hidden=!effectiveProject&&scopeFilter==="all";filterNote.textContent=[effectiveProject?DeskI18n.t("Определения для: ")+(data.projects.find(p=>p.path===effectiveProject)?.name||DeskI18n.t("выбранного проекта")):null,scopeFilter!=="all"?(scopeFilter==="global"?DeskI18n.t("Только общие"):DeskI18n.t("Только проектные")):null].filter(Boolean).join(" · ");const combined=[...data.agents.map(a=>({...a,catalogOnly:false})),...(data.workspace_agents||[]).map(a=>({...a,catalogOnly:true}))];const dedup=new Map();for(const a of combined){const key=[a.provider,a.scope,a.name,a.source_path,a.digest].join("|");if(!dedup.has(key))dedup.set(key,a);}let pool=[...dedup.values()];if(effectiveProject){const scoped=pool.filter(a=>!a.scope||a.scope===effectiveProject);const overrides=new Set(scoped.filter(a=>a.scope===effectiveProject).map(a=>a.provider+"|"+a.name));pool=scoped.filter(a=>a.scope===effectiveProject||!overrides.has(a.provider+"|"+a.name));}
        const items=pool.filter(a=>(providerFilter==="all"||a.provider===providerFilter)&&(scopeFilter==="all"||(scopeFilter==="global"?!a.scope:!!a.scope))&&(a.name+" "+a.description+" "+a.model).toLowerCase().includes(searchText.toLowerCase()));
        const groups=new Map();for(const a of items){const variants=groups.get(a.name)||[];variants.push(a);groups.set(a.name,variants);}count.textContent=groups.size+DeskI18n.t(" ролей · ")+items.length+DeskI18n.t(" определений");
        if(!items.length){grid.append(el("div","empty",DeskI18n.t("Нет совпадений.")));return;}
        for(const [name,variants] of [...groups.entries()].sort((a,b)=>a[0].localeCompare(b[0]))){
            const base=variants.find(a=>!a.scope)||variants[0],providerNames=[...new Set(variants.map(a=>a.provider))],global=variants.filter(a=>!a.scope).length,local=variants.length-global;
            const card=put(el("div","agent-card"),put(el("div","agent-head"),labelFrame("avatar",name.slice(0,2).toUpperCase()),put(el("div"),el("div","agent-name",name),el("div","sub",DeskI18n.t("Вариантов: ")+variants.length))),el("div","agent-desc",base.description||DeskI18n.t("Описание не указано")),put(el("div","tags"),...providerNames.map(p=>pill(p==="claude"?"Claude Code":"Codex","purple")),global?pill(DeskI18n.t("Общих: ")+global,"green"):null,local?pill(DeskI18n.t("Проектных: ")+local,"amber"):null),put(el("div","tags"),...([...new Set(variants.filter(a=>!a.catalogOnly).map(a=>a.delegation||"unverified"))].map(d=>delegationBadge({delegation:d})))));
            const detail=el("details","role-details agent-variants");detail.append(el("summary","",variants.length===1?DeskI18n.t("Определение"):DeskI18n.t("Варианты роли (")+variants.length+")"));
            for(const a of variants){const scope=a.scope?(data.projects.find(p=>p.path===a.scope)?.name||DeskI18n.t("Проектный")):DeskI18n.t("Общая роль");const row=put(el("div","agent-variant"),el("strong","",(a.provider==="claude"?"Claude Code":"Codex")+" · "+scope),el("span","live-muted",DeskI18n.t("Модель: ")+(a.model||"inherit")),a!==base?el("p","task-info",a.description):null);
                const health=registryReport?.entries.find(x=>agentKey(x)===agentKey(a));if(health)row.append(put(el("div","tags"),pill(({current:DeskI18n.t("Актуален"),changed:DeskI18n.t("Изменен"),missing:DeskI18n.t("Отсутствует"),added:DeskI18n.t("Новый")})[health.status]||health.status,health.status==="current"?"green":"amber"),pill(({registered:DeskI18n.t("Зарегистрирован"),missing:DeskI18n.t("Не зарегистрирован")})[health.registration]||health.registration,health.registration==="registered"?"green":"red")));row.append(put(el("div","tags"),a.catalogOnly?pill(DeskI18n.t("Только текст из каталога"),"amber"):delegationBadge(a)));if(a.tools)row.append(el("div","mini",a.tools));detail.append(row);}
            card.append(detail);grid.append(card);
        }
    }
    search.oninput=()=>{searchText=search.value;display();};providers.onchange=()=>{providerFilter=providers.value;display();};scopes.onchange=()=>{scopeFilter=scopes.value;display();};effectiveChoice.onchange=()=>{effectiveProject=effectiveChoice.value;scopeFilter="all";scopes.value="all";display();};display();const diagnostics=fold(DeskI18n.t("Устройство команды и диагностика"),"agent-diagnostics",false);diagnostics.append(hierarchyPanel(),doctorPanel());const sources=fold(DeskI18n.t("Дополнительные каталоги (")+(data.agent_sources||[]).length+")","agent-sources",false);sources.append(externalAgentCatalog());root.append(sources,diagnostics);return root;
}
function addWorkspaceFolder(single=false){
    const path=input("path","",DeskI18n.t("Например, ~/Projects/Example"));path.required=true;path.maxLength=4096;
    const fields=[field(DeskI18n.t("Абсолютный путь или путь через ~"),path),el("p","sub",single?DeskI18n.t("Регистрируется только выбранная папка. Файлы не читаются."):DeskI18n.t("Все непосредственные папки будут добавлены в реестр. Код и настройки агентов не читаются.")),el("p","mini",DeskI18n.t("В Finder выбери папку и нажми Option + Command + C, чтобы скопировать ее путь."))];
    if(!single)fields.push(checkBox("auto",DeskI18n.t("Автоматически добавлять новые папки"),true));
    modal(single?DeskI18n.t("Добавить отдельный проект"):DeskI18n.t("Добавить папку проектов"),fields,DeskI18n.t("Добавить"),async f=>{const r=await api(single?"/api/workspace/project":"/api/workspace/root",single?{path:f.path}:{path:f.path,auto:!!f.auto});return ()=>toast(DeskI18n.t("Добавлено: ")+(single?Number(r.added):r.added));});
}
async function setRoot(root,action,auto){
    if(action==="remove"){
        modal(DeskI18n.t("Прекратить наблюдение"),[el("p","sub",root.path),el("div","warn-box",DeskI18n.t("Папка исключается из автообнаружения. Уже зарегистрированные проекты, история и наблюдение за их сессиями сохраняются. Наблюдение за провайдерами можно отключить отдельно."))],DeskI18n.t("Отключить"),()=>api("/api/workspace/root/action",{root_id:root.id,action}));
        return;
    }
    try{await api("/api/workspace/root/action",{root_id:root.id,action,auto});await refresh();toast(DeskI18n.t("Настройка сохранена"));}catch(e){toast(e.message,true);}
}
function previewAgentSource(initial=null){
    const provider=choice("provider",[["claude","Claude Code · Markdown"],["codex","Codex · TOML"]],initial?.provider);
    const path=input("path",initial?.folder||"",DeskI18n.t("Например, ~/.claude/agents"));path.required=true;
    const projectSelect=choice("project_id",[["",DeskI18n.t("Общие для рабочего пространства")],...data.projects.filter(p=>p.path).map(p=>[p.id,p.name])],initial?.scope?data.projects.find(p=>p.path===initial.scope)?.id:"");
    modal(DeskI18n.t("Каталог определений агентов"),[field(DeskI18n.t("Провайдер"),provider),field(DeskI18n.t("Папка с определениями"),path),field(DeskI18n.t("Область"),projectSelect),el("p","sub",DeskI18n.t("Сохраняются только метаданные роли, модели и объявленных инструментов. Исходные инструкции не хранятся. Регистрация в провайдерах не выполняется."))],DeskI18n.t("Предпросмотр"),async f=>{const r=await api("/api/workspace/agent-source/preview",f);return ()=>showAgentSourcePreview(r);});
}
function showAgentSourcePreview(r){
    const list=el("div","task-result",r.names.join("\n")||DeskI18n.t("Нет подходящих определений"));
    const fields=[el("p","sub",r.provider+" · "+r.path),el("strong","",DeskI18n.t("Найдено: ")+r.count),list];
    for(const warning of r.warnings)fields.push(el("div","warn-box",warning));
    fields.push(el("p","sub",DeskI18n.t("Это каталог ролей, а не установка или разрешение на запуск. Существующий реестр не изменится.")));
    modal(DeskI18n.t("Предпросмотр каталога"),fields,r.fingerprint?DeskI18n.t("Импортировать"):DeskI18n.t("Закрыть"),async()=>{if(r.fingerprint)await api("/api/workspace/agent-source/apply",{path:r.path,provider:r.provider,project_id:r.project_id,expected:r.fingerprint});});
}
function externalAgentCatalog(){
    const root=put(el("div","card workspace-card"),put(el("div","workspace-card-head"),put(el("div"),el("h2","",DeskI18n.t("Свои каталоги агентов")),el("p","sub",DeskI18n.t("Можно добавить любые папки с определениями Claude Code или Codex."))),btn(DeskI18n.t("＋ Каталог"),"secondary",()=>previewAgentSource())));
    const sources=data.agent_sources||[],defs=data.workspace_agents||[];
    if(!sources.length)root.append(el("div","empty",DeskI18n.t("Нет дополнительных каталогов. Можно пользоваться встроенными шаблонами.")));
    for(const source of sources){
        const items=defs.filter(d=>d.source_id===source.id);
        const info=put(el("div","workspace-root-info"),el("strong","",source.folder),el("span","live-muted",(source.provider==="claude"?"Claude Code":"Codex")+" · "+(source.scope?data.projects.find(p=>p.path===source.scope)?.name||DeskI18n.t("Проект"):DeskI18n.t("Общие"))+" · "+items.length+DeskI18n.t(" определений")));
        root.append(put(el("div","workspace-row"),info,btn(DeskI18n.t("Обновить"),"small-btn",()=>previewAgentSource(source))));
        const details=el("details","role-details");details.append(el("summary","",DeskI18n.t("Роли (")+items.length+")"));
        for(const a of items)details.append(put(el("div","registry-change"),el("strong","",a.name+" · "+a.model),el("p","mini",a.description),delegationBadge(a)));
        root.append(details);
    }
    root.append(el("p","mini",DeskI18n.t("Роли из каталога доступны для текстовых запросов по согласованию. Для работы с кодом и автоматического запуска нужна зарегистрированная роль.")));
    return root;
}
async function lifecyclePreview(provider){try{const info=await api("/api/workspace/lifecycle/preview",{provider}),area=el("textarea","prompt-area");area.readOnly=true;area.value=JSON.stringify(info.config,null,2);modal(DeskI18n.t("Подключение событий · ")+(provider==="claude"?"Claude Code":"Codex"),[el("p","sub",DeskI18n.t("Место конфигурации: ")+info.destination),el("div","warn-box",DeskI18n.t("Объедини запись с существующими hooks, не заменяя файл целиком. В Codex проверь доверие к hook через настройки клиента. Этот предпросмотр не меняет чужие конфигурации.")),area,el("p","sub",DeskI18n.t("Hook получает событие провайдера в памяти. Сохраняются только идентификаторы, роль, модель, статус и время; тексты сообщений, аргументы инструментов и результаты отбрасываются."))],DeskI18n.t("Копировать"),async()=>navigator.clipboard.writeText(area.value));}catch(e){toast(e.message,true);}}
async function finishSetup(){try{await api("/api/workspace/finish",{});await refresh();go("live");}catch(e){toast(e.message,true);}}
function settings(){
    const ws=data.workspace||{initialized:false,roots:[],monitors:{}};
    const root=put(el("div","workspace-settings"),headline(ws.initialized?DeskI18n.t("Настройки рабочего пространства"):DeskI18n.t("Добро пожаловать в Agentenda"),ws.initialized?DeskI18n.t("Выбирай свои папки и провайдеров. Настройки остаются на этом устройстве."):DeskI18n.t("Начни с любой структуры папок. Не нужно переносить проекты или менять настройки агентов.")));
    if(!ws.initialized){
        const ready=ws.roots.length>0||data.projects.some(p=>!!p.path);
        const actions=ready?[btn(DeskI18n.t("Перейти к мониторингу"),"primary",finishSetup)]:[
            btn(DeskI18n.t("Выбрать проект"),"primary",()=>addWorkspaceFolder(true)),
            btn(DeskI18n.t("Добавить папку"),"secondary",()=>addWorkspaceFolder(false)),
            btn(DeskI18n.t("Пока пропустить"),"setup-skip",finishSetup)];
        root.append(put(el("div","setup-intro"),el("span","monitor-caption",DeskI18n.t("ПЕРВЫЙ ЗАПУСК")),
            el("h2","",ready?DeskI18n.t("Папки добавлены"):DeskI18n.t("Подключи первый проект")),
            el("p","sub",ready?DeskI18n.t("Проверь список ниже или продолжи настройку позже."):DeskI18n.t("Выбери один проект или папку с несколькими проектами. Добавить остальные можно позже.")),
            put(el("div","setup-actions"),...actions),orbitArt()));
    }
    const roots=el("div","card workspace-card");
    roots.append(put(el("div","workspace-card-head"),put(el("div"),el("h2","",DeskI18n.t("Папки проектов")),el("p","sub",DeskI18n.t("Сканируются только непосредственные папки. Никакого чтения исходного кода."))),btn(DeskI18n.t("＋ Добавить папку"),"primary",()=>addWorkspaceFolder(false))));
    if(!ws.roots.length)roots.append(el("div","empty",DeskI18n.t("Папки для автообнаружения пока не выбраны.")));
    for(const r of ws.roots){
        const info=put(el("div","workspace-root-info"),el("strong","",r.path),el("span","live-muted",r.auto?DeskI18n.t("Автообнаружение включено · 10 сек."):DeskI18n.t("Только ручная проверка")));
        const toggle=el("input");toggle.type="checkbox";toggle.checked=r.auto;toggle.setAttribute("aria-label",DeskI18n.t("Автообнаружение: ")+r.path);toggle.onchange=()=>setRoot(r,"set_auto",toggle.checked);
        roots.append(put(el("div","workspace-row"),info,put(el("label","native-switch"),toggle,el("span","")),btn(DeskI18n.t("Отключить"),"small-btn",()=>setRoot(r,"remove"))));
    }
    roots.append(put(el("div","workspace-card-footer"),btn(DeskI18n.t("＋ Отдельный проект"),"secondary",()=>addWorkspaceFolder(true)),el("span","mini",DeskI18n.t("Не нужно выделять общую папку для одиночного проекта."))));
    if(ws.initialized||ws.roots.length)root.append(roots);
    const providers=el("div","card workspace-card");
    providers.id="monitor-settings";
    providers.append(put(el("div","workspace-card-head"),put(el("div"),el("h2","",DeskI18n.t("Наблюдение за провайдерами")),el("p","sub",DeskI18n.t("Включай только те приложения, сессии которых хочешь видеть. Их переписка читается на этом Mac, чтобы показать её и продолжить в другом приложении.")))));
    for(const [key,name,detail] of [["claude","Claude Code",DeskI18n.t("Локальный статус сессий и известных субагентов")],["codex","Codex",DeskI18n.t("Последний записанный статус turn, без доказательства живого процесса")]]){
        const toggle=el("input");toggle.type="checkbox";toggle.checked=!!ws.monitors[key];toggle.setAttribute("aria-label",DeskI18n.t("Наблюдение за ")+name);
        toggle.onchange=async()=>{try{await api("/api/workspace/monitors",{claude:key==="claude"?toggle.checked:!!ws.monitors.claude,codex:key==="codex"?toggle.checked:!!ws.monitors.codex});await refresh();toast(DeskI18n.t("Настройка сохранена"));}catch(e){toast(e.message,true);}};
        providers.append(put(el("div","workspace-row"),put(el("div"),el("strong","",name),el("span","live-muted",detail)),put(el("label","native-switch"),toggle,el("span",""))));
    }
    root.append(providers);
    const notices=el("input");notices.type="checkbox";notices.checked=noticesOn();notices.disabled=!window.Notification;notices.dataset.agent="notices";
    notices.setAttribute("aria-label",DeskI18n.t("Уведомления о задачах"));
    notices.onchange=async()=>{notices.checked=await setNotices(notices.checked);};
    root.append(put(el("div","card workspace-card"),put(el("div","workspace-row"),put(el("div","workspace-root-info"),el("strong","",DeskI18n.t("Уведомления о задачах")),
        el("span","live-muted",DeskI18n.t("Когда задача с кодом ждёт твоего решения или остановилась. Вкладка Agentenda должна быть открыта."))),put(el("label","native-switch"),notices,el("span","")))));
    const hooks=put(el("div","card workspace-card"),put(el("div","workspace-card-head"),put(el("div"),el("h2","",DeskI18n.t("События агентов в реальном времени")),el("p","sub",DeskI18n.t("Lifecycle hooks передают начало и завершение, без сохранения промптов. Подключение выполняется отдельно для каждого клиента.")))));
    for(const [provider,name] of [["claude","Claude Code"],["codex","Codex"]]){const toggle=el("input");toggle.type="checkbox";toggle.checked=!!ws.lifecycle_capture?.[provider];toggle.setAttribute("aria-label",DeskI18n.t("События ")+name);toggle.onchange=async()=>{try{await api("/api/workspace/lifecycle",{provider,enabled:toggle.checked});lifecycleReading=null;await refresh();toast(DeskI18n.t("Настройка сохранена"));}catch(e){toggle.checked=!toggle.checked;toast(e.message,true);}};hooks.append(put(el("div","workspace-row"),put(el("div","workspace-root-info"),el("strong","",name),el("span","live-muted",DeskI18n.t("Нужна установка hook и разрешение клиента"))),btn(DeskI18n.t("Конфигурация"),"small-btn",()=>lifecyclePreview(provider)),put(el("label","native-switch"),toggle,el("span",""))));}const advancedSettings=fold(DeskI18n.t("Дополнительные настройки"),"workspace-advanced",false);advancedSettings.append(hooks);
    const systemToggle=el("input");systemToggle.type="checkbox";systemToggle.checked=ws.system_monitor===true;systemToggle.setAttribute("aria-label",DeskI18n.t("Состояние компьютера"));
    systemToggle.onchange=async()=>{try{await api("/api/workspace/system-monitor",{enabled:systemToggle.checked});systemReading=null;lastLiveFingerprint="";if(liveReport)liveReport.system={enabled:systemToggle.checked};await refresh();toast(DeskI18n.t("Настройка сохранена"));}catch(e){systemToggle.checked=!systemToggle.checked;toast(e.message,true);}};
    advancedSettings.append(put(el("div","card workspace-card"),put(el("div","workspace-row"),put(el("div","workspace-root-info"),el("strong","",DeskI18n.t("Состояние компьютера")),el("span","live-muted",DeskI18n.t("Опциональные локальные CPU/RAM/Swap и тепловое состояние. По умолчанию выключено."))),put(el("label","native-switch"),systemToggle,el("span","")))));

    const templates=put(el("div","card workspace-card"),put(el("div","workspace-card-head"),put(el("div"),el("h2","",DeskI18n.t("Встроенный стартовый процесс")),el("p","sub",DeskI18n.t("Универсальная задача · план → реализация → ревью / тестирование → приемка")))));
    templates.append(el("p","mini",DeskI18n.t("Встроенные роли являются шаблонами задач. Они не установлены как агенты Claude/Codex и не запускаются автоматически.")));
    const roles=el("div","setup-roles");
    for(const a of data.builtin_roles||[])roles.append(put(el("div","setup-role"),el("strong","",a.title),el("span","live-muted",a.description)));
    templates.append(roles,btn(DeskI18n.t("Шаблоны процессов"),"secondary",()=>go("workflows")));
    advancedSettings.append(templates);root.append(advancedSettings,put(el("div","card workspace-card"),section(DeskI18n.t("Агенты"),btn(DeskI18n.t("Открыть каталог"),"secondary",()=>go("agents"))),el("p","sub",DeskI18n.t("Подключение и настройка определений в одном разделе."))));
    if(!ws.initialized)root.append(put(el("div","setup-finish"),el("span","sub",DeskI18n.t("Настройки можно поменять в любое время.")),btn(DeskI18n.t("Завершить настройку"),"primary",finishSetup)));
    return root;
}
function discoveryLabel(discovery){return discovery.checked_at?DeskI18n.t("Проверено: ")+timeLabel(discovery.checked_at)+DeskI18n.t(" · найдено папок: ")+(discovery.found??"—")+(discovery.new?DeskI18n.t(" · добавлено: ")+discovery.new:""):DeskI18n.t("Ожидает проверки");}
let projectFilter="",projectSort="name";
function actionMenu(label,key,items,style=""){
    const menu=el("details","project-menu "+style);
    menu.dataset.key=key;
    const trigger=el("summary",style?"primary":"small-btn",label);
    const options=el("div","project-menu-options");
    for(const [text,action] of items){
        const close=()=>{menu.open=false;trigger.focus();};
        if(typeof action==="string"){
            const link=el("a","",text);
            link.href=action;
            link.addEventListener("click",close);
            options.append(link);
        }else options.append(btn(text,"",()=>{close();action();}));
    }
    menu.addEventListener("focusout",event=>{
        if(!menu.contains(event.relatedTarget))menu.open=false;
    });
    menu.addEventListener("keydown",event=>{
        if(event.key==="Escape"&&menu.open){
            event.preventDefault();
            menu.open=false;
            trigger.focus();
        }
    });
    return put(menu,trigger,options);
}
document.addEventListener("click",event=>{
    if(!["projects","sessions","live","activity"].includes(page))return;
    for(const menu of document.querySelectorAll(".project-menu[open]")){
        if(!menu.contains(event.target))menu.open=false;
    }
});
function createVirtualProject(){
    const name=input("name","",DeskI18n.t("Название проекта"));
    name.required=true;
    modal(DeskI18n.t("Новый проект"),[field(DeskI18n.t("Название"),name),
        el("p","sub",DeskI18n.t("Виртуальный проект в Agentenda; папки не создаются."))],
        DeskI18n.t("Создать"),form=>api("/api/projects",form));
}
function projectRow(p,ws,absent,duplicates){
    const row=el("li","project-row");
    row.dataset.project=p.id;
    const details=el("div","project-details");
    const key="project-info:"+p.id;
    details.id=key;
    details.hidden=!detailPreferences.get(key);

    const fullPath=p.path||DeskI18n.t("Без папки");
    const parts=p.path?.split("/").filter(Boolean)||[];
    const path=el("span","project-path",!duplicates&&parts.length>3?"…/"+parts.slice(-3).join("/"):fullPath);
    path.title=fullPath;
    const title=put(el("span","project-name"),el("strong","",p.name));
    if(absent)title.append(el("small","project-unavailable",DeskI18n.t("Папка недоступна")));
    const runs=data.runs.filter(run=>run.project_id===p.id).length;
    if(runs)title.append(el("small","",DeskI18n.t("Задач: ")+runs));

    const toggleDetails=()=>{
        details.hidden=!details.hidden;
        detailPreferences.set(key,!details.hidden);
        open.setAttribute("aria-expanded",String(!details.hidden));
    };
    const open=put(btn("","project-open",toggleDetails),symbol("projects"),title,path,
        Object.assign(el("span","project-chevron","›"),{ariaHidden:"true"}));
    open.dataset.agent=key;
    open.setAttribute("aria-controls",key);
    open.setAttribute("aria-expanded",String(!details.hidden));

    const task=put(btn("","small-btn project-new-task",()=>createPlan(p.id)),
        Object.assign(el("span","","＋"),{ariaHidden:"true"}),el("span","project-task-text",DeskI18n.t("Новая задача")));
    task.setAttribute("aria-label",DeskI18n.t("Новая задача")+" · "+p.name);
    task.dataset.agent="project-task:"+p.id;
    const actions=[[DeskI18n.t("Подробнее"),()=>{if(details.hidden)toggleDetails();open.focus();}]];
    if(p.path)actions.push([DeskI18n.t("Скопировать путь"),async()=>{
        try{await navigator.clipboard.writeText(p.path);toast(DeskI18n.t("Путь скопирован"));}
        catch(e){if(details.hidden)toggleDetails();toast(DeskI18n.t("Выдели текст и скопируй вручную"),true);}
    }]);
    const menu=actionMenu("⋯","project-menu:"+p.id,actions);
    menu.firstElementChild.setAttribute("aria-label",DeskI18n.t("Действия проекта")+" · "+p.name);
    row.append(put(el("div","project-row-main"),open,put(el("div","project-row-actions"),absent?null:task,menu)),details);

    details.append(el("p","project-full-path",fullPath),
        el("p","sub",DeskI18n.t("Проектных определений: ")+data.agents.filter(agent=>agent.scope===p.path).length));
    if(absent)details.append(el("p","sub",DeskI18n.t("История сохранена. Проверь путь перед новым процессом.")));
    if(p.path){
        const enabled=!(ws.excluded_projects||[]).includes(p.id);
        const monitor=el("input");monitor.type="checkbox";monitor.checked=enabled;
        monitor.name="project-monitor:"+p.id;
        monitor.setAttribute("aria-label",DeskI18n.t("Наблюдать проект ")+p.name);
        monitor.onchange=async()=>{
            monitor.disabled=true;
            try{
                await api("/api/workspace/project/monitor",{project_id:p.id,enabled:monitor.checked});
                await refresh();
                toast(DeskI18n.t("Настройка наблюдения сохранена"));
            }catch(e){monitor.checked=enabled;toast(e.message,true);}
            finally{monitor.disabled=false;}
        };
        details.append(put(el("div","project-monitor"),
            el("span","live-muted",enabled?DeskI18n.t("Наблюдать сессии"):DeskI18n.t("Наблюдение выключено")),
            put(el("label","native-switch"),monitor,el("span",""))));
    }
    return row;
}
function projects(){
    const add=actionMenu(DeskI18n.t("＋ Добавить проект"),"project-add",[
        [DeskI18n.t("Подключить папку"),()=>addWorkspaceFolder(true)],
        [DeskI18n.t("Создать без папки"),createVirtualProject]
    ],"project-menu-primary");
    const root=put(el("div","page-stack projects-page"),put(el("div","project-heading"),
        el("h1","page-title",DeskI18n.t("Проекты")),add));
    const discovery=data.project_discovery||{},ws=data.workspace||{roots:[]};
    const missing=new Set((discovery.missing||[]).map(p=>p.id));
    const sync=put(el("div","card project-discovery"),put(el("div"),el("h2","",DeskI18n.t("Автообнаружение")),el("p","sub",ws.roots.length?DeskI18n.t("Автоматически: ")+ws.roots.filter(r=>r.auto).length+DeskI18n.t(" из ")+ws.roots.length+DeskI18n.t(" папок · проверка каждые 10 секунд"):DeskI18n.t("Папки для наблюдения не выбраны.")),Object.assign(el("p","mini",discoveryLabel(discovery)),{id:"discovery-checked"}),discovery.error?el("div","warn-box",discovery.error):null),put(el("div","task-actions"),btn(DeskI18n.t("Настроить"),"secondary",()=>go("settings")),btn(DeskI18n.t("↻ Проверить сейчас"),"secondary",async()=>{try{const result=await api("/api/projects/discover",{});await refresh();toast(result.error||(DeskI18n.t("Новых проектов: ")+result.new),!!result.error);}catch(e){toast(e.message,true);}})));
    const filter=input("project-filter",projectFilter,DeskI18n.t("Фильтр проектов…"));
    filter.type="search";
    filter.setAttribute("aria-label",filter.placeholder);
    const sort=choice("project-sort",[["name",DeskI18n.t("Сортировка: по названию")],
        ["folder",DeskI18n.t("Сортировка: по папке")]],projectSort);
    sort.setAttribute("aria-label",DeskI18n.t("Сортировка проектов"));
    const list=el("ul","project-list"),empty=el("p","empty");
    const names=new Map();
    for(const p of data.projects)names.set(p.name.toLowerCase(),(names.get(p.name.toLowerCase())||0)+1);
    function update(){
        const query=projectFilter.trim().toLocaleLowerCase(DeskI18n.locale);
        const order=new Intl.Collator(DeskI18n.locale,{sensitivity:"base",numeric:true});
        const found=data.projects.filter(p=>[p.name,p.path||""].some(value=>value.toLocaleLowerCase(DeskI18n.locale).includes(query)));
        found.sort((a,b)=>(projectSort==="folder"?order.compare(a.path||"",b.path||""):0)
            ||order.compare(a.name,b.name)||order.compare(a.path||"",b.path||""));
        list.replaceChildren(...found.map(p=>projectRow(p,ws,missing.has(p.id),names.get(p.name.toLowerCase())>1)));
        list.hidden=!found.length;
        empty.hidden=!!found.length;
        empty.textContent=data.projects.length?DeskI18n.t("Проекты не найдены"):DeskI18n.t("Добавь папку или создай проект без папки.");
    }
    filter.oninput=()=>{projectFilter=filter.value;update();};
    sort.onchange=()=>{projectSort=sort.value;update();};
    update();
    root.append(put(el("div","project-toolbar"),filter,sort),list,empty);
    if(discovery.error)root.append(el("div","warn-box",DeskI18n.t("Не удалось проверить папки. Открой дополнительные параметры.")));
    root.append(put(fold(DeskI18n.t("Автообнаружение и папки"),"project-discovery-settings",false),sync));
    return root;
}
function workflows(){const root=put(el("div","page-stack workflows-page"),headline(DeskI18n.t("Шаблоны процессов"),DeskI18n.t("Встроенный универсальный процесс и импортированные пользовательские процессы.")));for(const w of data.workflows){const group=put(el("section","section-stack workflow-template"),put(el("div","workflow-head"),put(el("div"),el("h2","",w.name),el("p","sub",w.stages+DeskI18n.t(" стадий · ")+w.steps.length+DeskI18n.t(" задач · ")+(w.source_path?DeskI18n.t("Импорт"):DeskI18n.t("Встроенный")))),btn(DeskI18n.t("Создать по шаблону"),"primary",()=>createRun(undefined,w.id))));const card=el("div","card");for(const s of w.steps){card.append(put(el("div","workflow-step"),stepDisc(s.stage),put(el("div","workflow-step-body"),put(el("div","task-title"),el("span","",s.title),s.approval?pill(DeskI18n.t("Согласование"),"amber"):null,s.optional?pill(DeskI18n.t("Необязательно")):null),el("div","task-meta",s.roles.join(" · ")),el("div","task-info",s.deliverable),el("div","task-meta",s.dependencies.length?DeskI18n.t("После: ")+s.dependencies.map(key=>w.steps.find(x=>x.key===key)?.title||key).join(" · "):DeskI18n.t("Можно начать сразу")))));}group.append(card);root.append(group);}root.append(el("div","warn-box",DeskI18n.t("MVP: этапы импортируются и валидируются. Визуальный редактор зависимостей и автоматический запуск агентов будут отдельными этапами.")));return root;}
let historyReading=null,historyLoading=false,historyError="",historySignature="",historyProject="all",historyProvider="all",historySource="all";
const historyActions={auto_provider_authorized:DeskI18n.t("Согласован автоматический маршрут"),auto_provider_queued:DeskI18n.t("Этап назначен автоматически"),auto_provider_paused:DeskI18n.t("Автомаршрут на паузе"),auto_provider_stopped:DeskI18n.t("Автомаршрут остановлен"),auto_provider_complete:DeskI18n.t("Автомаршрут завершен"),auto_provider_expired:DeskI18n.t("Срок автоматического разрешения истек"),auto_provider_active:DeskI18n.t("Автомаршрут возобновлен"),start:DeskI18n.t("Этап отмечен начатым"),submit:DeskI18n.t("Результат записан"),approve:DeskI18n.t("Этап утвержден"),reject:DeskI18n.t("Возврат на доработку"),fail:DeskI18n.t("Этап завершился ошибкой"),retry:DeskI18n.t("Запрошен повтор"),cancel:DeskI18n.t("Этап отменен"),skip:DeskI18n.t("Этап пропущен"),provider_planned:DeskI18n.t("Запрос подготовлен"),provider_queued:DeskI18n.t("Запуск согласован"),provider_running:DeskI18n.t("Агент начал работу"),provider_succeeded:DeskI18n.t("Получен черновик"),provider_failed:DeskI18n.t("Ошибка запуска"),provider_cancel_requested:DeskI18n.t("Запрошена остановка"),provider_cancelled:DeskI18n.t("Запуск остановлен"),provider_draft_adopted:DeskI18n.t("Черновик принят владельцем"),worktree_reserved:DeskI18n.t("Рабочая копия зарезервирована"),worktree_prepared:DeskI18n.t("Рабочая копия готова"),worktree_running:DeskI18n.t("Агент запущен в рабочей копии"),worktree_review_required:DeskI18n.t("Изменения ждут проверки"),worktree_failed:DeskI18n.t("Ошибка выполнения"),worktree_cancelling:DeskI18n.t("Запрошена остановка"),worktree_cancelled:DeskI18n.t("Выполнение остановлено"),worktree_obsolete:DeskI18n.t("Попытка устарела"),worktree_released:DeskI18n.t("Рабочая копия освобождена"),receipt_prepared:DeskI18n.t("Рабочая копия подготовлена"),receipt_implementation:DeskI18n.t("Запись выполнения"),receipt_reviewer:DeskI18n.t("Запись независимого ревью"),receipt_test:DeskI18n.t("Запись тестирования"),receipt_adoption:DeskI18n.t("Запись применения изменений"),hook_SessionStart:DeskI18n.t("Сессия открыта"),hook_UserPromptSubmit:DeskI18n.t("Запрос отправлен"),hook_SubagentStart:DeskI18n.t("Субагент запущен"),hook_SubagentStop:DeskI18n.t("Субагент вернул результат"),hook_Stop:DeskI18n.t("Получен сигнал завершения хода"),hook_Interrupt:DeskI18n.t("Получен сигнал прерывания"),hook_SessionEnd:DeskI18n.t("Сессия закрыта"),hook_Notification:DeskI18n.t("Запрошено разрешение"),session_observed:DeskI18n.t("Последняя запись сессии"),workflow_event:DeskI18n.t("Событие процесса"),dispatch_authorized:DeskI18n.t("Разрешена локальная обработка"),dispatch_queued:DeskI18n.t("Запланирован локальный запуск")};
const historySources={workflow:DeskI18n.t("Журнал Agentenda"),receipt:DeskI18n.t("Запись проверки"),hook:DeskI18n.t("Сигнал провайдера"),observed:DeskI18n.t("Наблюдение")};
const historyStates={...managedHistoryStatus(),passed:DeskI18n.t("Тест прошел"),reviewed:DeskI18n.t("Ревью получено"),failed_to_verify:DeskI18n.t("Не удалось подтвердить"),stale:DeskI18n.t("Запись устарела"),returned:DeskI18n.t("Получен сигнал возврата"),waiting:DeskI18n.t("Ожидает разрешения"),ended:DeskI18n.t("Получен сигнал закрытия"),interrupted:DeskI18n.t("Получен сигнал прерывания"),uncertain:DeskI18n.t("Статус не подтвержден"),open:DeskI18n.t("Получен сигнал запуска"),working:DeskI18n.t("Последний сигнал активности"),recorded:DeskI18n.t("Последняя запись"),attention:DeskI18n.t("Требует внимания"),idle:DeskI18n.t("Последний сигнал ожидания"),unknown:DeskI18n.t("Не подтверждено"),review_required:DeskI18n.t("Нужно проверить изменения"),not_started:DeskI18n.t("Не начато")};
function managedHistoryStatus(){return {running:DeskI18n.t("Выполнение"),starting:DeskI18n.t("Подготовка"),cancelling:DeskI18n.t("Остановка запрошена"),needs_review:DeskI18n.t("Нужно проверить"),awaiting_approval:DeskI18n.t("Ожидает решения"),failed:DeskI18n.t("Ошибка"),interrupted_unknown:DeskI18n.t("Нет подтверждения"),needs_attention:DeskI18n.t("Нужна проверка"),obsolete:DeskI18n.t("Устарело"),prepared:DeskI18n.t("Подготовлено"),applied:DeskI18n.t("Изменения применены"),released:DeskI18n.t("Освобождено"),cancelled:DeskI18n.t("Остановлено")};}
function historyProviderName(p){return {codex:"Codex",claude:"Claude Code",local:DeskI18n.t("Локально"),manual:"Agentenda"}[p]||"Agentenda";}
function historyOpen(e){if(e.job_kind==="worktree"&&/^[a-f0-9]{32}$/.test(e.job_id||"")){location.assign("/worktrees#job="+e.job_id);return;}if(e.job_kind==="provider"&&/^[a-f0-9]{16}$/.test(e.job_id||""))return openProviderJob(e.job_id);if(e.job_kind==="local"&&/^[a-f0-9]{16}$/.test(e.job_id||""))return openLocalJob(e.job_id);if(e.run_id&&data.runs.some(r=>r.id===e.run_id)){activeRun=e.run_id;go("overview");}}
let runGraphData=null,runGraphError="",runGraphRequest=0;
function graphRunId(){
    return location.hash.match(/^#graph\?run=([a-f0-9]{16})$/)?.[1]||"";
}
function graphLink(runId){
    if(!/^[a-f0-9]{16}$/.test(runId||""))return null;
    const link=el("a","run-graph-link",DeskI18n.t("Граф запуска"));
    link.href="#graph?run="+runId;
    return link;
}
async function loadRunGraph(){
    const id=graphRunId();
    if(!id||page!=="activity"||$("#modal").open)return;
    const request=++runGraphRequest;
    let next,error="";
    try{next=await api("/api/history/graph",{run_id:id});}
    catch(e){error=e.message;}
    if(page!=="activity"||graphRunId()!==id||request!==runGraphRequest)return;
    const changed=error!==runGraphError||JSON.stringify(runGraphData)!==JSON.stringify(next);
    runGraphData=next;runGraphError=error;
    if(changed)render();
}
function runGraph(){
    const root=el("section","orbit-space run-graph");
    const graph=runGraphData?.run_id===graphRunId()?runGraphData:null;
    const back=btn("← "+DeskI18n.t("История"),"orbit-back",()=>go("activity"));
    const heading=put(el("div","orbit-heading"),put(el("div"),el("h1","",DeskI18n.t("Граф запуска")),
        put(el("div","orbit-caption"),back,el("span","",graphRunId()))),btn(DeskI18n.t("Обновить"),"small-btn",loadRunGraph));
    root.append(heading);
    if(runGraphError)return put(root,el("p","warn-box",DeskI18n.t("Не удалось открыть этот запуск.")));
    if(!graph)return put(root,el("p","sub",DeskI18n.t("Загружаем историю…")));
    root.append(el("p","sub",graph.project_name+" · "+graph.title));
    const fmt=n=>Number.isInteger(n)?n.toLocaleString(DeskI18n.locale):"—";
    const labels={active:DeskI18n.t("Маршрут активен"),awaiting_owner:DeskI18n.t("Ожидает решения"),
        accepted:DeskI18n.t("Принято"),expired:DeskI18n.t("Лимит времени истек"),queued:DeskI18n.t("В очереди"),checking:DeskI18n.t("Проверка"),stopped:DeskI18n.t("Остановлено")};
    for(const r of graph.routes||[]){
        const desc=[DeskI18n.t("Резерв вызовов")+" "+fmt(r.reserved)+"/"+fmt(r.limit),
            r.kind==="worktree"?DeskI18n.t("Изолированное выполнение кода"):DeskI18n.t("Адаптивный маршрут")];
        if(r.adoption_status==="applied")desc.push(DeskI18n.t("Изменения применены"));
        if(r.owner_recorded)desc.push(DeskI18n.t("Результат записан владельцем"));
        const routeCard=put(el("div","graph-route-evidence"),pill(labels[r.phase]||managedLabels[r.phase]?.[0]||DeskI18n.t("Неизвестно"),
            ["interrupted_unknown","stopped","cancelled"].includes(r.phase)?"amber":""),el("span","mini",desc.join(" · ")));
        if(r.kind==="adaptive"){const link=el("a","run-graph-link",DeskI18n.t("Адаптивный маршрут"));link.href="/adaptive#run="+graph.run_id;routeCard.append(link);}
        root.append(routeCard);
    }
    if(!graph.jobs.length)return put(root,el("p","card empty",DeskI18n.t("В этом запуске еще нет попыток выполнения.")));
    const m=graph.summary,summary=el("div","adaptive-summary");
    const partial=m.reported_attempts!==m.attempts||!!m.unconfirmed_dispatches;
    const checks=m.checks_total?m.checks_passed+" / "+m.checks_total:"—";
    for(const [label,value] of [
        [partial?DeskI18n.t("Учтённые токены"):DeskI18n.t("Вход + выход"),fmt(m.reported_tokens)],
        [DeskI18n.t("Проверки"),checks],
        [DeskI18n.t("Попытки"),m.attempts]
    ])summary.append(put(el("div"),el("span","",label),el("strong","",value)));
    const stage=put(el("div","orbit-stage token-map benchmark"),summary);
    if(partial)stage.append(el("p","bench-hint",DeskI18n.t("Полные данные о токенах")+ " · "+m.reported_attempts+"/"+m.attempts+". "+DeskI18n.t("Сумма включает только известные значения.")));
    stage.append(el("p","bench-hint",DeskI18n.t("Финальные ответы с проверками")+" · "+m.checked_tasks+"/"+m.tasks));
    if(m.unconfirmed_dispatches)stage.append(el("p","bench-hint",DeskI18n.t("Отправка не подтверждена")+" · "+m.unconfirmed_dispatches));
    if(m.checks_unknown)stage.append(el("p","bench-hint",DeskI18n.t("Проверки без подтверждения")+" · "+m.checks_unknown));
    const groups=new Map();
    for(const j of graph.jobs){
        if(!groups.has(j.task_id))groups.set(j.task_id,[]);
        groups.get(j.task_id).push(j);
    }
    for(const attempts of groups.values()){
        const first=attempts[0],section=el("section","adaptive-step"),code=attempts.some(j=>j.kind==="worktree");
        const values=attempts.map(j=>j.tokens.input_tokens+j.tokens.output_tokens),called=values.filter((_,i)=>attempts[i].model_call!==false);
        const total=called.length&&called.every(Number.isInteger)?called.reduce((sum,n)=>sum+n,0):null;
        const level={simple:DeskI18n.t("Простая"),medium:DeskI18n.t("Средняя"),complex:DeskI18n.t("Сложная")};
        section.append(put(el("div","adaptive-step-title"),el("strong","",displayTaskTitle(first.run_id,first.task_id,first.task_title)),
            el("span","",code?DeskI18n.t("Рабочая копия"):level[first.adaptive]||""),el("b","",fmt(total))));
        const path=el("div","adaptive-path");
        for(const [i,j] of attempts.entries()){
            const reviewer=j.kind==="worktree"&&j.stage==="reviewer";
            const parent=attempts.findIndex(item=>item.id===(j.escalated_from||j.review_of));
            const card=btn("","adaptive-job",()=>openManaged(j));
            card.dataset.agent="attempt-"+j.id;
            const score=j.checks?.filter(Boolean).length;
            const badge=j.checks?el("b",score===j.checks.length?"pass":"partial",score+"/"+j.checks.length):el("span","",DeskI18n.t("Не проверено"));
            const model=["inherit","default",""].includes(j.model)?DeskI18n.t("Модель не указана"):j.model;
            const status=j.adopted?DeskI18n.t("Принято"):(managedLabels[j.status]?.[0]||labels[j.status]||DeskI18n.t("Неизвестно"));
            const role=reviewer?DeskI18n.t("Независимый ревьюер"):(roleNames.get(j.role.replaceAll("-","_"))||j.role);
            const t=j.tokens;
            if(parent>=0){
                const arrow=el("span","adaptive-arrow","→");
                const reason=reviewer?DeskI18n.t("Независимое ревью кандидата"):DeskI18n.t("Передача после ошибки проверки");
                arrow.title=reason+" · №"+(parent+1);arrow.setAttribute("role","img");arrow.setAttribute("aria-label",arrow.title);
                path.append(arrow);
            }
            card.append(put(el("div","bench-score"),el("strong","",model),badge),
                el("span","","№"+(i+1)+" · "+historyProviderName(j.provider)+" · "+role));
            if(j.model_call===false)card.append(el("span","",j.unknown_dispatch?DeskI18n.t("Отправка не подтверждена"):DeskI18n.t("Вызов модели не начат")));
            else card.append(put(el("div","adaptive-usage"),el("b","",fmt(values[i])),el("span","",DeskI18n.t("токенов"))),
                el("span","",DeskI18n.t("Вход")+" "+fmt(t.input_tokens)+" · "+DeskI18n.t("Выход")+" "+fmt(t.output_tokens)),
                el("span","",j.provider==="claude"?DeskI18n.t("Чтение кэша")+" "+fmt(t.cache_read_input_tokens)+" · "+DeskI18n.t("Создание кэша")+" "+fmt(t.cache_creation_input_tokens):DeskI18n.t("из них в кэше")+" "+fmt(t.cached_input_tokens)));
            if(j.answer_value!=null)card.append(el("strong","answer-value","tokens = "+fmt(j.answer_value)));
            card.append(el("span","",status+(j.final?" · "+(code?DeskI18n.t("Последний кандидат"):DeskI18n.t("Итоговый ответ")):"")));
            if(Number.isFinite(j.elapsed_seconds))card.append(el("span","",durationLabel(j.elapsed_seconds)));
            if(j.owner_recorded)card.append(el("span","",DeskI18n.t("Результат записан владельцем")));
            if(j.adoption_status==="applied")card.append(el("span","",DeskI18n.t("Изменения применены")));
            if(reviewer&&j.execution_status==="reviewed")card.append(el("span","",DeskI18n.t("Черновик ревью, решение за владельцем")));
            const tests=j.tests||[];
            for(const check of tests){
                const checkStatus=["passed","failed"].includes(check.status)&&!check.recorded_verified?DeskI18n.t("Запись без подтверждения"):historyStates[check.status]||managedLabels[check.status]?.[0]||DeskI18n.t("Неизвестно");
                const flags=[checkStatus,check.recorded_verified?DeskI18n.t("Есть подтвержденная запись"):DeskI18n.t("Не проверено")];
                if(!check.candidate)flags.push(DeskI18n.t("Другая версия кандидата"));
                card.append(put(el("span","graph-test-evidence"),el("strong","",check.kind),el("span","",flags.join(" · "))));
            }
            if(tests.length||j.freshness==="not_rechecked")card.append(el("span","",DeskI18n.t("Актуальность не перепроверена")));
            path.append(card);
        }
        section.append(path);
        if(attempts.some(j=>j.escalated_from))section.append(el("p","bench-hint",DeskI18n.t("Передача после ошибки проверки")+" · "+DeskI18n.t("Расход всех попыток включен")));
        stage.append(section);
    }
    return put(root,stage,el("p","mini",DeskI18n.t("Сумма — вход + выход по отчетам провайдера. Кэш Codex входит во вход, счетчики Claude показаны отдельно. Нажми на агента, чтобы открыть ответ.")));
}

function historyRow(e){const title=historyActions[e.action]||actions[e.action]||eventLabels[e.action]||DeskI18n.t("Событие процесса");const time=new Date(e.at).toLocaleTimeString(DeskI18n.locale,{hour:"2-digit",minute:"2-digit",second:"2-digit"}),meta=[e.project_name,historyProviderName(e.provider),e.role==="Implementation"?DeskI18n.t("Разработчик"):e.role==="main"?DeskI18n.t("Главная сессия"):e.role].filter(Boolean).join(" · ");const status=e.source==="receipt"&&e.status==="passed"&&!e.verified?DeskI18n.t("Запись без подтверждения"):historyStates[e.status||e.state];const source=historySources[e.source]||DeskI18n.t("Запись");const content=put(el("div","history-copy"),el("strong","",title),e.title?el("span","history-task",e.task_id?displayTaskTitle(e.run_id,e.task_id,e.title):e.title):null,el("span","history-meta",meta),el("span","history-meta",[source,e.session_id?DeskI18n.t("Сессия ")+e.session_id.slice(0,8):null,e.agent_id?DeskI18n.t("Агент ")+e.agent_id.slice(0,8):null].filter(Boolean).join(" · ")));
 if(["provider","local","worktree"].includes(e.job_kind)&&e.run_id)content.append(graphLink(e.run_id));
 const evidence=put(el("div","history-evidence"),status?pill(status,["failed","interrupted_unknown","needs_attention","failed_to_verify","stale","uncertain"].includes(e.status||e.state)?"amber":""):null,e.test_kind?el("span","mini",e.test_kind):null,e.freshness==="not_rechecked"?el("span","mini",DeskI18n.t("Актуальность не перепроверена")):null,e.verified===true&&e.freshness!=="not_rechecked"?el("span","mini",DeskI18n.t("Есть подтвержденная запись")):null);const canOpen=(e.job_id&&["worktree","provider","local"].includes(e.job_kind))||(e.run_id&&data.runs.some(r=>r.id===e.run_id));return put(el("article","history-row"),el("time","history-time",time),content,evidence,canOpen?btn(DeskI18n.t("Открыть"),"small-btn",()=>historyOpen(e)):null);}
// A watched session is shown once, as the same card as on the home screen, with its name and the transfer.
function historyWorks(events,works){
    const seen=new Set();
    return events.map(e=>{
        const work=e.action==="session_observed"&&(works||[]).find(w=>w.ids.includes(e.session_id));
        if(!work||seen.has(work.session_id))return null;
        seen.add(work.session_id);return work;
    });
}
function historyWorkRow(e,work){
    const row=historyRow(e);
    row.classList.add("history-work");row.replaceChildren(row.querySelector(".history-time"),put(el("div","history-card-box"),workCard(work)));
    return row;
}
function activity(){if(graphRunId())return runGraph();if(!workList)loadWorks();const root=put(el("div","page-stack activity-page"),put(el("div","history-header"),headline(DeskI18n.t("История"),DeskI18n.t("Что произошло с задачами и агентами по всем проектам.")),btn(historyLoading?DeskI18n.t("Обновление…"):DeskI18n.t("Обновить"),"secondary",loadHistory)));if(historyError)root.append(el("div","warn-box",DeskI18n.t("Не удалось обновить историю. ")+(historyReading?DeskI18n.t("Показаны данные последней проверки."):DeskI18n.t("Попробуй обновить."))));if(!historyReading)return put(root,el("div","card empty",historyError?DeskI18n.t("История недоступна."):DeskI18n.t("Загружаем историю…")));const r=historyReading,events=r.events;const projects=new Map(data.projects.map(p=>[p.id,p.name]));for(const e of events)if(e.project_id&&!projects.has(e.project_id))projects.set(e.project_id,e.project_name);
 const p=choice("history_project",[["all",DeskI18n.t("Все проекты")],...projects],historyProject),provider=choice("history_provider",[["all",DeskI18n.t("Все провайдеры")],["codex","Codex"],["claude","Claude Code"],["local",DeskI18n.t("Локально")],["manual","Agentenda"]],historyProvider),source=choice("history_source",[["all",DeskI18n.t("Все события")],["workflow",DeskI18n.t("Процессы Agentenda")],["receipt",DeskI18n.t("Записи проверок")],["hook",DeskI18n.t("Сигналы провайдеров")],["observed",DeskI18n.t("Наблюдения сессий")]],historySource);p.setAttribute("aria-label",DeskI18n.t("Проект"));provider.setAttribute("aria-label",DeskI18n.t("Провайдер"));source.setAttribute("aria-label",DeskI18n.t("Тип записи"));p.onchange=()=>{historyProject=p.value;render();};provider.onchange=()=>{historyProvider=provider.value;render();};source.onchange=()=>{historySource=source.value;render();};root.append(put(el("div","history-filters card"),field(DeskI18n.t("Проект"),p),field(DeskI18n.t("Провайдер"),provider),field(DeskI18n.t("Тип записи"),source),btn(DeskI18n.t("Сбросить"),"small-btn",()=>{historyProject=historyProvider=historySource="all";render();})));
 const selected=events.filter(e=>(historyProject==="all"||e.project_id===historyProject)&&(historyProvider==="all"||e.provider===historyProvider)&&(historySource==="all"||e.source===historySource));root.append(put(el("div","history-summary"),el("strong","",selected.length+DeskI18n.t(" из ")+events.length+DeskI18n.t(" записей")),Object.assign(el("span","mini",r.truncated?DeskI18n.t("Ограниченная выборка · последние ")+r.limit:DeskI18n.t("Обновлено: ")+timeLabel(r.checked_at)),{id:"history-checked"})));if(r.missing_sources.length)root.append(el("p","sub",DeskI18n.t("Не все внешние источники доступны: ")+r.missing_sources.map(historyProviderName).join(", ")+"."));if(!selected.length)root.append(put(el("div","card empty"),el("h2","",DeskI18n.t("Пока нет записей по этим фильтрам")),el("p","sub",DeskI18n.t("Создай задачу или дождись событий подключенного провайдера."))));
 const works=historyWorks(selected,workList);let day=null,group=null;for(const [i,e] of selected.entries()){const next=new Date(e.at).toLocaleDateString(DeskI18n.locale,{weekday:"long",day:"numeric",month:"long",year:"numeric"});if(next!==day){day=next;group=put(el("section","history-day card"),el("h2","",day));root.append(group);}group.append(works[i]?historyWorkRow(e,works[i]):historyRow(e));}root.append(put(fold(DeskI18n.t("О достоверности истории"),"history-explanation"),el("p","sub",DeskI18n.t("Журнал Agentenda хранит действия процесса. Записи в рабочих копиях показывают время сохранения результата, а наблюдения внешних сессий — только последний доступный сигнал. Новые сигналы сохраняются после включения сбора; до 5 000 событий, без промптов и ответов. История не доказывает успешное завершение агента."))));return root;}
async function loadHistory(){if(graphRunId())return loadRunGraph();if(page!=="activity"||historyLoading||$("#modal").open||document.activeElement?.matches("#content select"))return;historyLoading=true;let changed=false;try{const next=await api("/api/history",{}),sig=JSON.stringify({...next,checked_at:null});changed=sig!==historySignature||!!historyError;historyReading=next;historySignature=sig;historyError="";}catch(e){changed=e.message!==historyError;historyError=e.message;}finally{historyLoading=false;if(page==="activity"&&changed){if(document.activeElement?.matches("#content select"))historySignature="";else render();}else if(page==="activity"&&historyReading&&!historyReading.truncated){const t=$("#history-checked");if(t)t.textContent=DeskI18n.t("Обновлено: ")+timeLabel(historyReading.checked_at);}}}

let lifecycleReading=null,lifecycleLoading=false,lifecycleSignature="";
let managedReading=null,managedLoading=false,managedError="",managedSignature="";
let systemReading=null,systemLoading=false,liveReport=null,liveLoading=false,liveError="",liveScope="current",liveProject="all",liveProvider="all",lastLiveFingerprint="";
const detailPreferences=new Map();
const isLiveWorking=s=>s.observation==="working";
const isLiveRecorded=s=>s.observation==="recorded"||s.agents.some(a=>a.observation==="recorded");
const isLiveAttention=s=>s.observation==="attention"||s.agents.some(a=>a.observation==="attention");
const isLiveStale=s=>s.observation==="stale"||s.agents.some(a=>a.observation==="stale")||(s.provider==="Claude Code"&&s.observation==="unverified"&&!['absent','mismatch'].includes(s.process_identity)&&["running","busy","working","starting","waiting","waiting_for_input","waiting_for_permission"].includes(s.provider_status));
const isLiveRelevant=s=>isLiveWorking(s)||isLiveRecorded(s)||isLiveAttention(s);
const isLiveCheck=s=>!isLiveRelevant(s)&&isLiveStale(s);
const agentTerminal=a=>["finished","stopped","failed"].includes(a.status);
const liveStatuses={idle:DeskI18n.t("Неактивна"),running:DeskI18n.t("В работе"),busy:DeskI18n.t("В работе"),working:DeskI18n.t("В работе"),waiting:DeskI18n.t("Ожидает"),waiting_for_input:DeskI18n.t("Нужен ввод"),waiting_for_permission:DeskI18n.t("Нужно разрешение"),starting:DeskI18n.t("Запуск"),completed:DeskI18n.t("Завершена"),failed:DeskI18n.t("Ошибка"),unknown:DeskI18n.t("Неизвестно"),recorded_in_progress:DeskI18n.t("В работе · по записи"),recorded_stale:DeskI18n.t("Запись устарела"),recorded_completed:DeskI18n.t("Последний шаг завершен"),recorded_interrupted:DeskI18n.t("Прервано"),recorded_failed:DeskI18n.t("Последний шаг: ошибка")};
function currentTime(value){if(!value)return "—";const d=new Date(value);return Number.isNaN(d.getTime())?"—":d.toLocaleTimeString(DeskI18n.locale,{hour:"2-digit",minute:"2-digit",second:"2-digit"});}
function updateLiveClock(){const clock=$("#live-checked");if(clock&&liveReport)clock.textContent=DeskI18n.t("Обновлено в ")+currentTime(liveReport.checked_at);}
async function loadLive(){
    if(liveLoading)return;liveLoading=true;
    try{
        const next=await api("/api/live",{}),fingerprint=JSON.stringify({...next,checked_at:null,system:null,system_enabled:next.system?.enabled===true});
        const changed=fingerprint!==lastLiveFingerprint||!!liveError;
        liveReport=next;if(next.system&&(!systemReading||next.system.enabled!==systemReading.enabled||String(next.system.checked_at)>=String(systemReading.checked_at)))systemReading=next.system;lastLiveFingerprint=fingerprint;liveError="";
        updateLiveBadge();
        if(page==="live"){if(changed||!$("#live-checked")){if(document.activeElement?.matches("#content input,#content select,#content textarea")&&!$("#modal").open){lastLiveFingerprint="";}else render();}else updateLiveClock();paintSystem();paintLifecycle();}
    }catch(e){liveError=e.message;updateLiveBadge();if(page==="live")render();}
    finally{liveLoading=false;}
}
const managedActive=new Set(["running","starting","cancelling"]),managedAttention=new Set(["needs_review","awaiting_approval","failed","interrupted_unknown","needs_attention","obsolete"]);
const managedLabels={running:[DeskI18n.t("Выполняется"),"green"],starting:[DeskI18n.t("Готовится / в очереди"),"purple"],cancelling:[DeskI18n.t("Останавливается"),"amber"],needs_review:[DeskI18n.t("Нужно проверить"),"amber"],awaiting_approval:[DeskI18n.t("Нужно твое решение"),"amber"],failed:[DeskI18n.t("Ошибка"),"red"],interrupted_unknown:[DeskI18n.t("Нет подтверждения работы"),"amber"],needs_attention:[DeskI18n.t("Нужна проверка"),"amber"],obsolete:[DeskI18n.t("Попытка устарела"),"amber"],prepared:[DeskI18n.t("Готово к запуску"),"purple"],applied:[DeskI18n.t("Принято · staged"),"green"],released:[DeskI18n.t("Задача освобождена"),""],cancelled:[DeskI18n.t("Остановлено"),""]};
const managedActions={start_execution:DeskI18n.t("Рабочая копия готова — согласуй запуск"),approve_execution:DeskI18n.t("Согласуй точный запрос"),review_patch:DeskI18n.t("Посмотри изменения, тесты и ревью"),review_draft:DeskI18n.t("Проверь черновик перед передачей"),record_task_result:DeskI18n.t("Запиши принятый результат в задачу"),approve_task:DeskI18n.t("Утверди этап в процессе"),inspect_execution:DeskI18n.t("Проверь состояние и частичный результат"),inspect_checks:DeskI18n.t("Проверь результаты тестов и ревью"),inspect_adoption:DeskI18n.t("Проверь состояние исходного проекта"),inspect_obsolete:DeskI18n.t("Остались материалы старой попытки")};
const managedAgent=j=>(j.route||routeOf(j,managedReading?.jobs||[]))?.agent;
const managedLocal=j=>(j.route||routeOf(j,managedReading?.jobs||[]))?.local_model;
function managedProvider(j){const local=managedLocal(j);if(local&&!["test","adoption","owner"].includes(j.stage))return "Ollama · "+local;if(j.kind==="worktree")return j.stage==="reviewer"?named(DeskI18n.t("Codex · независимое ревью"),managedAgent(j)):j.stage==="test"?DeskI18n.t("Локальные тесты"):j.stage==="adoption"?DeskI18n.t("Agentenda · принятие"):j.stage==="owner"?DeskI18n.t("Agentenda · решение владельца"):named(DeskI18n.t("Codex · рабочая копия"),managedAgent(j));return j.provider==="local"?DeskI18n.t("Ollama · локально"):providerTitle(j.provider)+DeskI18n.t(" · текстовый запрос");}
function managedMatches(j){return (liveProject==="all"||j.project_id===liveProject)&&(liveProvider==="all"||liveProvider==="Codex"&&!managedLocal(j)&&!managedAgent(j)&&(j.kind==="worktree"||j.provider==="codex")||liveProvider==="Claude Code"&&(j.provider==="claude"||managedAgent(j)==="claude")||liveProvider==="Local"&&(managedLocal(j)||j.provider==="local"));}
function managedScope(j){if(liveScope==="all")return true;if(liveScope==="check")return managedAttention.has(j.status);return managedActive.has(j.status)||managedAttention.has(j.status)||j.status==="prepared";}
function updateLiveBadge(){const external=!liveError&&liveReport?liveReport.projects.flatMap(p=>p.sessions).filter(isLiveRelevant).length:0;const managed=!managedError&&managedReading?new Set(managedReading.jobs.filter(j=>managedActive.has(j.status)||managedAttention.has(j.status)||j.status==="prepared").map(j=>j.task_id||j.id)).size+nextSteps().length:0;const badge=$("#live-count");if(badge){badge.textContent=liveReport||managedReading?external+managed:"—";badge.title=DeskI18n.t("Текущая работа и решения по всем наблюдаемым и управляемым задачам");}}
function durationLabel(n){if(!Number.isFinite(n))return "";const seconds=Math.floor(n);return seconds>=60?Math.floor(seconds/60)+DeskI18n.t(" мин ")+seconds%60+DeskI18n.t(" сек"):seconds+DeskI18n.t(" сек");}
async function openManaged(j){
    if(j.pending_action==="approve_task"&&j.run_id){await refresh();activeRun=j.run_id;go("overview");return;}
    if(j.kind==="worktree"&&j.project_id&&/^\/worktrees#job=[a-f0-9]{32}$/.test(j.href||"")){location.assign(j.href);return;}
    if(j.kind==="provider")return openProviderJob(j.id);if(j.kind==="local")return openLocalJob(j.id);
}
function managedJobRow(j){
    const [label,style]=managedLabels[j.status]||[DeskI18n.t("Неизвестно"),"amber"],time=durationLabel(j.elapsed_seconds),progress=j.progress||{};
    const title=displayTaskTitle(j.run_id,j.task_id,j.task_title)||DeskI18n.t("Отдельная рабочая копия"),role=j.stage==="reviewer"?DeskI18n.t("Независимый ревьюер"):j.stage==="test"?DeskI18n.t("Проверка"):j.stage==="owner"?DeskI18n.t("Владелец"):j.role==="Implementation"?DeskI18n.t("Разработчик"):j.role;
    const meta=put(el("div","managed-job-meta"),el("strong","",title),el("span","live-muted",j.project_name+" · "+role),el("span","mini",managedProvider(j)));
    const state=put(el("div","managed-job-state"),pill(managedError?DeskI18n.t("Снимок устарел"):label,managedError?"amber":style),time?el("span","live-muted",time):null);
    const facts=[];if(j.stage==="implementation"){if(Number.isInteger(progress.commands_completed))facts.push(DeskI18n.t("Команд завершено: ")+progress.commands_completed);if(Number.isInteger(progress.file_events))facts.push(DeskI18n.t("Событий изменений: ")+progress.file_events);}
    if(j.review?.some(x=>x.status==="reviewed"))facts.push(DeskI18n.t("Есть отчет ревью"));if(j.tests?.some(x=>x.status==="passed"&&x.recorded_verified))facts.push(DeskI18n.t("Есть успешная запись теста"));
    if(j.review?.some(x=>x.freshness==="not_rechecked")||j.tests?.some(x=>x.freshness==="not_rechecked"))facts.push(DeskI18n.t("Актуальность проверок — при открытии"));
    if(j.route){
        const r=j.route,t=r.tokens;
        const phases={editing:DeskI18n.t("Первая правка"),repairing:DeskI18n.t("Доработка"),preparing_repair:DeskI18n.t("Подготовка доработки"),checking:DeskI18n.t("Проверка")};
        if(r.status==="running")facts.push(phases[r.stage],durationLabel(r.seconds_left)+" "+DeskI18n.t("до лимита"));
        facts.push(DeskI18n.t("Резерв вызовов")+" "+r.reserved+"/"+r.limit);
        if(t.input_tokens!=null||t.output_tokens!=null)facts.push(DeskI18n.t("Учтённые токены")+" ↑"+(t.input_tokens??"—")+" ↓"+(t.output_tokens??"—"));
    }
    if(facts.length)state.append(el("span","mini",facts.join(" · ")));
    const action=el("div","managed-job-action");if(j.kind!=="worktree"||j.project_id){const b=btn(managedAttention.has(j.status)?DeskI18n.t("Проверить"):j.status==="prepared"?DeskI18n.t("Открыть запуск"):DeskI18n.t("Открыть"),"small-btn",()=>openManaged(j).catch(e=>toast(e.message,true)));b.dataset.agent="managed-"+j.id;action.append(b);}
    const root=put(el("article","managed-job-row"),meta,state,action);if(j.pending_action)root.append(el("p","managed-next",managedActions[j.pending_action]||DeskI18n.t("Открой задачу для проверки")));return root;
}
function managedLivePanel(){
    const r=managedReading,root=el("section","card managed-live-panel");root.id="managed-live-panel";
    root.append(put(el("div","managed-live-heading"),put(el("div"),el("h2","",DeskI18n.t("Работа Agentenda")),el("p","sub",DeskI18n.t("Запущенные здесь задачи, ожидание согласования и результат."))),btn(DeskI18n.t("Новая задача"),"small-btn",()=>createPlan())));
    if(managedError)root.append(el("div","warn-box",DeskI18n.t("Не удалось обновить управляемые задачи. Последний снимок не подтверждает текущую работу.")));
    if(!r)return put(root,el("p","sub",DeskI18n.t("Загрузка задач…")));
    const scoped=r.jobs.filter(managedMatches),active=scoped.filter(j=>managedActive.has(j.status)),attention=scoped.filter(j=>managedAttention.has(j.status)),prepared=scoped.filter(j=>j.status==="prepared");
    root.append(put(el("div","tags"),pill(active.length+DeskI18n.t(" в ходе"),active.length?"green":""),pill(attention.length+DeskI18n.t(" ждут решения"),attention.length?"amber":""),pill(prepared.length+DeskI18n.t(" готовы"))));
    const selected=scoped.filter(managedScope);if(!selected.length)root.append(el("p","sub",scoped.length?DeskI18n.t("Нет задач с выбранным статусом."):DeskI18n.t("Здесь появятся запуски Agentenda и результаты, которые нужно проверить.")));
    for(const [title,items] of [[DeskI18n.t("Нужно твое решение"),selected.filter(j=>managedAttention.has(j.status))],[DeskI18n.t("В ходе"),selected.filter(j=>managedActive.has(j.status))],[DeskI18n.t("Готовы к запуску"),selected.filter(j=>j.status==="prepared")]])if(items.length){const group=put(el("div","managed-live-group"),el("h3","small-label",title));for(const j of items)group.append(managedJobRow(j));root.append(group);}
    const terminal=selected.filter(j=>!managedActive.has(j.status)&&!managedAttention.has(j.status)&&j.status!=="prepared");if(terminal.length){const group=put(el("div","managed-live-group"),el("h3","small-label",DeskI18n.t("Последние завершенные")));for(const j of terminal.slice(0,20))group.append(managedJobRow(j));root.append(group);}
    if(r.truncated)root.append(el("p","mini",DeskI18n.t("Показана ограниченная сводка; остальные результаты доступны в истории.")));return root;
}
let taskSignature="";
const shownTask=()=>homeTasks().find(x=>x.flow&&x.run===activeRun);
const flowState=task=>task?JSON.stringify([task.flow.steps,task.flow.note,task.action]):"";
function paintManaged(){
    if($("#modal").open)return;
    if(page==="overview"){
        // A full redraw closes open menus, so a passing minute only updates its own line.
        const task=shownTask(),line=$(".selected-run .task-flow .mini");
        if(flowState(task)!==taskSignature)render();else if(task&&line)line.textContent=task.flow.usage;
        return;
    }
    if(page==="live"&&(location.hash==="#graph"||$(".home-board"))){
        if(document.activeElement?.matches(".home-start textarea,.home-start select"))managedSignature="";else render();
        return;
    }
    const panel=$("#managed-live-panel");if(panel&&page==="live")replaceView(panel,managedLivePanel());}
// shortcut: the browser shows the notices, so one Agentenda tab must stay open; a native app can lift that.
const noticesOn=()=>window.Notification?.permission==="granted"&&localStorage.getItem("desk.notices")==="on";
const noticesOffered=()=>!!window.Notification&&!noticesOn()&&Notification.permission!=="denied"&&localStorage.getItem("desk.notices")!=="off";
async function setNotices(on){
    if(on&&(!window.Notification||await Notification.requestPermission()!=="granted")){
        toast(DeskI18n.t("Браузер не разрешил уведомления. Разреши их для этой страницы в настройках браузера."),true);
        return false;
    }
    localStorage.setItem("desk.notices",on?"on":"off");
    if(on){
        new Notification(DeskI18n.t("Уведомления включены"),{body:DeskI18n.t("Сообщим, когда задача закончится или остановится.")});
        toast(DeskI18n.t("Включено. Если уведомление не появилось, разреши их браузеру в Системных настройках Mac."));
    }
    render();
    return on;
}
const taskStates=new Map();
function notifyTasks(items){
    for(const item of items){
        if(!item.flow)continue;
        const before=taskStates.get(item.key);
        taskStates.set(item.key,item.state);
        if(before!=="active"||!["attention","failed"].includes(item.state)||item.stopped||!noticesOn())continue;
        if(document.hasFocus()&&["live","overview"].includes(page))continue;   // already on screen
        const failed=item.state==="failed";
        const notice=new Notification(failed?DeskI18n.t("Задача остановилась"):DeskI18n.t("Нужно твоё решение"),
            {body:failed?item.title+". "+item.flow.note:item.title,tag:item.key});
        notice.onclick=()=>{window.focus();notice.close();if(!$("#modal").open)item.open();};
    }
}
async function loadManagedLive(){if(managedLoading||!noticesOn()&&(!["live","overview"].includes(page)||$("#modal").open))return;managedLoading=true;try{const next=await api("/api/managed-live",{}),sig=JSON.stringify({...next,observed_at:null}),changed=sig!==managedSignature||!!managedError;managedReading=next;managedSignature=$("#modal").open?"":sig;managedError="";updateLiveBadge();if(data)notifyTasks(homeTasks());if(changed)paintManaged();}catch(e){managedError=e.message;updateLiveBadge();paintManaged();}finally{managedLoading=false;}}
const symbolPaths={
    projects:["M4 7.5c0-1.1.9-2 2-2h4l2 2h6c1.1 0 2 .9 2 2v7c0 1.1-.9 2-2 2H6c-1.1 0-2-.9-2-2z"],
    session:["M4 12h4l2.5-5 3 10 2.5-5H20","M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z"],
    attention:["M12 8v4m0 4h.01","M10.3 4.7 3.5 17a1.8 1.8 0 0 0 1.6 2.7h13.8a1.8 1.8 0 0 0 1.6-2.7L13.7 4.7a1.9 1.9 0 0 0-3.4 0z"],
    agents:["M4.5 18v-1.5a4 4 0 0 1 4-4h3a4 4 0 0 1 4 4V18M16.5 6a3 3 0 0 1 0 5.2M17 13.5a4 4 0 0 1 2.5 3.5v1"]
};
function symbol(name){
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    for(const [k,v] of Object.entries({viewBox:"0 0 24 24",fill:"none",stroke:"currentColor","stroke-width":"1.7","stroke-linecap":"round","stroke-linejoin":"round","aria-hidden":"true"}))svg.setAttribute(k,v);
    if(name==="agents"){const circle=document.createElementNS("http://www.w3.org/2000/svg","circle");circle.setAttribute("cx","10");circle.setAttribute("cy","8");circle.setAttribute("r","3");svg.append(circle);}
    for(const d of symbolPaths[name]||[]){const path=document.createElementNS("http://www.w3.org/2000/svg","path");path.setAttribute("d",d);svg.append(path);}
    return svg;
}
function statLive(label,value,note,kind,icon){
    return put(el("div","live-kpi "+(kind||"")),put(el("div","kpi-header"),el("span","live-kpi-label",label),put(el("span","kpi-icon "+icon),symbol(icon))),el("strong","live-kpi-value",String(value)),el("span","live-kpi-note",note));
}
function statusDot(label,kind){
    return put(el("span","live-status "+kind),el("span","status-dot"),el("span","frame-label",label));
}
function shortId(value){return String(value||"").slice(0,8);}
function fold(title,key,defaultOpen=false){
    const d=el("details","live-fold");d.dataset.key=key;
    d.open=detailPreferences.has(key)?detailPreferences.get(key):defaultOpen;
    d.addEventListener("toggle",()=>detailPreferences.set(key,d.open));
    d.append(el("summary","",title));return d;
}
const roleNames=new Map(Object.entries({
    home_ui:DeskI18n.t("Дизайнер интерфейса"),home_ux:DeskI18n.t("UX/UI-дизайнер"),home_product:DeskI18n.t("Продакт-менеджер"),
    canvas_design:DeskI18n.t("Дизайнер интерфейса"),canvas_product:DeskI18n.t("Продакт-менеджер"),canvas_interaction:DeskI18n.t("UX/UI-дизайнер"),
    design_review:DeskI18n.t("Дизайнер интерфейса"),product_review:DeskI18n.t("Продакт-менеджер"),
    graph_ui:DeskI18n.t("Дизайнер графа"),visual_ui:DeskI18n.t("UX/UI-дизайнер"),product_time:DeskI18n.t("Продакт-менеджер"),
    ux_ui:DeskI18n.t("UX/UI-дизайнер"),product_designer:DeskI18n.t("Продуктовый дизайнер"),designer:DeskI18n.t("Дизайнер"),
    pm:DeskI18n.t("Продакт-менеджер"),product_manager:DeskI18n.t("Продакт-менеджер"),illustrator:DeskI18n.t("Иллюстратор"),
    navigation:DeskI18n.t("Навигация"),interaction:DeskI18n.t("Взаимодействие"),reviewer:DeskI18n.t("Ревьюер"),tester:DeskI18n.t("Тестировщик"),
    copywriter:DeskI18n.t("Редактор"),engineer:DeskI18n.t("Инженер"),architect:DeskI18n.t("Архитектор")
}));
function agentIdentity(a){
    const raw=a.role&&a.role!=="unknown"?a.role:"";
    const role=roleNames.get(raw.replaceAll("-","_"))||raw.replaceAll("_"," ");
    const name=a.name&&a.name!=="unknown"?a.name:"";
    return {name:name||role||DeskI18n.t("Агент ")+shortId(a.id||a.agent),role:name?role:""};
}
function editAgentTask(a){
    const title=input("title",a.task_label||"",a.task||DeskI18n.t("Кратко опиши задачу"));
    title.maxLength=180;
    modal(agentIdentity(a).name,[field(DeskI18n.t("Задача этого запуска"),title),el("p","sub",DeskI18n.t("Подпись сохранится на этом Mac. Очисти поле, чтобы удалить её."))],DeskI18n.t("Сохранить"),
        async f=>{await api("/api/live/label",{agent_id:a.id,turn_id:a.turn_id,title:f.title});await loadLive();});
}
function agentLine(a,depth,s){
    const {name,role}=agentIdentity(a);
    const kind=a.status==="finished"?"done":a.status==="recorded"?"recorded":["failed","stale"].includes(a.status)?"attention":"unknown";
    const text=liveError?DeskI18n.t("Снимок"):agentState(a);
    const avatar=agentSeal(a.id);
    const row=el("article","crew-card "+(liveError?"idle":kind));
    const open=btn("","crew-open",()=>showAgent(a,s));
    open.dataset.agent="view:"+a.id;
    open.setAttribute("aria-label",DeskI18n.t("Подробнее · ")+name);
    open.setAttribute("aria-haspopup","dialog");
    row.append(open);
    const header=put(el("div","crew-head"),avatar,put(el("div","crew-person"),el("strong","",name),el("span","",role||"ID "+shortId(a.id))),statusDot(text,liveError?"idle":kind));
    const task=a.task_label||a.task;
    const detail=el("div","crew-task",task|| (a.activity?DeskI18n.t("Последнее действие · ")+a.activity:DeskI18n.t("Задача не указана")));
    if(a.turn_id){
        const edit=btn("","crew-edit",()=>editAgentTask(a));
        const icon=inkShape(edit,"svg",{viewBox:"0 0 24 24",width:16,height:16,fill:"none",stroke:"currentColor","stroke-width":1.6,"stroke-linejoin":"round","aria-hidden":"true"});
        inkShape(icon,"path",{d:"M4 20l1-5L16 4a2.8 2.8 0 014 4L9 19zM14 6l4 4"});
        edit.setAttribute("aria-label",DeskI18n.t("Изменить подпись задачи · ")+name);
        edit.dataset.agent="edit:"+a.id;
        detail.append(edit);
    }
    const meta=[a.model!=="unknown"&&a.model,task&&a.activity,a.relationship==="unlinked"&&DeskI18n.t("Нет связи с родителем"),depth>1&&DeskI18n.t("Родитель ")+shortId(a.parent_id)].filter(Boolean);
    return put(row,header,detail,put(el("div","crew-foot"),el("span","",meta.join(" · ")),el("time","",timeLabel(a.updated_at)||"—")));
}
function agentState(a){
    return {finished:DeskI18n.t("Завершён"),not_finished:DeskI18n.t("Нет финала"),recorded:DeskI18n.t("В работе · по записи"),stale:DeskI18n.t("Запись устарела"),stopped:DeskI18n.t("Остановлен"),failed:DeskI18n.t("Ошибка")}[a.status]||DeskI18n.t("Нет статуса");
}
function showAgent(a,s){
    const panel=el("dialog","agent-drawer");
    const dismiss=btn("×","drawer-close",()=>panel.close());
    dismiss.setAttribute("aria-label",DeskI18n.t("Закрыть"));
    const body=el("div","drawer-body");
    const edit=btn(DeskI18n.t("Изменить подпись задачи"),"secondary",()=>{panel.close();editAgentTask(a);});
    panel.append(put(el("div","drawer-bar"),el("span","",DeskI18n.t("Сведения об агенте")),dismiss),body,edit);
    panel.setAttribute("aria-labelledby","drawer-name");
    const opener=document.activeElement;
    const source=opener?.dataset.agent||"view:"+a.id;
    let stale=!!liveError;
    const notice=el("span","mini");
    notice.setAttribute("role","status");
    panel.insertBefore(notice,body);
    function paint(){
        const who=agentIdentity(a);
        const title=el("h2","",who.name);
        title.id="drawer-name";
        const parent=s.agents.find(x=>x.id===a.parent_id);
        const info=el("dl","drawer-info");
        const exact=t=>t?new Date(t).toLocaleString(DeskI18n.locale):"";
        for(const [label,value] of [
            [DeskI18n.t("Источник"),s.provider],[DeskI18n.t("Модель"),a.model!=="unknown"&&a.model],
            [DeskI18n.t("Сессия"),s.title],[DeskI18n.t("Родитель"),parent?agentIdentity(parent).name:a.relationship==="unlinked"?DeskI18n.t("Связь неизвестна"):DeskI18n.t("Главная сессия")],
            [DeskI18n.t("Начало"),exact(a.started_at)],[DeskI18n.t("Завершение"),exact(a.completed_at)],
            [DeskI18n.t("Последний сигнал"),!a.completed_at&&exact(a.updated_at)],[DeskI18n.t("Последнее действие"),a.activity]
        ])if(value)info.append(el("dt","",label),el("dd","",value));
        body.replaceChildren(agentSeal(a.id),title,el("p","sub",who.role||"ID "+shortId(a.id)),
            stale?statusDot(DeskI18n.t("Снимок · нет свежих данных"),"idle"):statusDot(agentState(a),a.status==="recorded"?"recorded":a.status==="finished"?"done":"idle"),
            el("h3","",a.task_label?DeskI18n.t("Подпись задачи"):DeskI18n.t("Задача")),
            el("p","drawer-task",a.task_label||a.task||DeskI18n.t("Источник не передал название задачи.")),info);
        if(s.provider==="Codex")body.append(el("p","mini",DeskI18n.t("Статус основан на записях Codex. Запуск процесса отдельно не проверяется.")));
        edit.hidden=!a.turn_id;
    }
    function sync(){
        const session=liveReport?.projects.flatMap(p=>p.sessions).find(x=>x.session_id===s.session_id&&x.provider===s.provider);
        const next=session?.agents.find(x=>x.id===a.id);
        const missing=!!liveError||!next;
        if(missing!==stale||(!missing&&JSON.stringify(next)!==JSON.stringify(a))){
            stale=missing;
            notice.textContent=stale?DeskI18n.t("Обновление недоступно"):next.turn_id!==a.turn_id?DeskI18n.t("Показано новое задание агента"):"";
            if(!stale){a=next;s=session;}
            paint();
        }
    }
    panel.onclick=e=>{if(e.target===panel&&e.clientX<panel.getBoundingClientRect().left)panel.close();};
    const timer=setInterval(sync,2000);
    panel.onclose=()=>{
        clearInterval(timer);panel.remove();
        if(!opener?.isConnected&&!document.querySelector("dialog[open]"))
            (document.querySelector('[data-agent="'+CSS.escape(source)+'"]')||
                $('.crew-modes [aria-pressed="true"]')||$(".dashboard-heading-actions button"))?.focus({preventScroll:true});
    };
    paint();document.body.append(panel);panel.showModal();
}
function teamTree(s){
    const tree=el("div","crew-grid"),byParent=new Map(),seen=new Set();
    const lead=put(el("div","crew-lead"),el("strong","",DeskI18n.t("Команда ")+s.provider),el("span","",String(s.agents.length)));
    const controls=el("div","crew-modes");
    controls.setAttribute("role","group");
    controls.setAttribute("aria-label",DeskI18n.t("Вид команды"));
    const key="layout:"+s.session_id;
    function choose(mode){
        detailPreferences.set(key,mode);
        tree.classList.toggle("as-rows",mode==="list");
        for(const b of controls.children)b.setAttribute("aria-pressed",String(b.dataset.mode===mode));
    }
    for(const [mode,label] of [["cards",DeskI18n.t("Карточки")],["list",DeskI18n.t("Список")],["graph",DeskI18n.t("Граф")]]){
        const b=btn(label,"",()=>mode==="graph"?openOrbit(s):choose(mode));
        b.dataset.mode=mode;b.dataset.agent=key+mode;controls.append(b);
    }
    tree.dataset.session=s.session_id;
    lead.append(controls);
    tree.append(lead,teamTimeline(s));
    for(const a of s.agents){const key=a.parent_id||null;const list=byParent.get(key)||[];list.push(a);byParent.set(key,list);}
    function draw(a,depth){
        if(seen.has(a.id))return;
        seen.add(a.id);
        tree.append(agentLine(a,depth,s));
        for(const child of byParent.get(a.id)||[])draw(child,depth+1);
    }
    for(const a of byParent.get(null)||[])draw(a,1);
    for(const a of s.agents)if(!seen.has(a.id))draw(a,1);
    if(revealTeam){
        detailPreferences.set(key,"cards");
        tree.querySelector(".crew-timeline").open=location.hash==="#timeline";
    }
    choose(detailPreferences.get(key)||"cards");
    return tree;
}

function liveSession(p,s){
    const working=isLiveWorking(s),needs=isLiveAttention(s),recorded=isLiveRecorded(s),stale=isLiveCheck(s);
    let status=liveStatuses[s.provider_status]||DeskI18n.t("Неизвестно");
    if(s.provider==="Codex"&&recorded&&s.observation!=="recorded")status=DeskI18n.t("Субагент · по записи");
    if(s.provider!=="Codex"){
        if(s.process_identity==="absent")status=DeskI18n.t("Процесс не найден");
        else if(s.process_identity==="mismatch")status=DeskI18n.t("PID другой сессии");
        else if(s.process_identity!=="matched")status+=DeskI18n.t(" · PID не подтвержден");
        else if(s.observation==="stale")status=DeskI18n.t("Статус работы устарел");
    }
    const kind=liveError?"idle":needs||stale?"attention":recorded?"recorded":working?"working":"idle";
    const finished=s.agents.filter(a=>a.status==="finished"),terminal=s.agents.filter(agentTerminal),open=s.agents.filter(a=>!agentTerminal(a)),total=s.agents.length;
    const projectIcon=labelFrame("project-icon",p.name.slice(0,2).toUpperCase());
    const evidence=s.provider==="Codex"?DeskI18n.t("Codex · запись, PID не подтвержден"):s.process_identity==="matched"?DeskI18n.t("Claude Code · процесс совпадает"):DeskI18n.t("Claude Code · метаданные");
    const identity=put(el("div","live-identity"),projectIcon,put(el("div"),el("span","live-project-name",p.name),el("strong","live-session-title",s.title==="Codex thread"?DeskI18n.t("Сессия Codex"):s.title),el("span","live-muted",evidence)));
    const progressCell=put(el("div","live-session-progress"),el("strong","",total?terminal.length+" / "+total:"—"),el("span","live-muted",DeskI18n.t("Закрытые субагенты")),total?progress(terminal.length,total):null);
    const signal=s.provider==="Claude Code"?s.status_updated_at:s.evidence_at||s.status_updated_at;
    const updated=put(el("div","live-timestamp"),el("strong","",timeLabel(signal)||"—"),el("span","live-muted",signal?DeskI18n.t("Последний сигнал"):DeskI18n.t("Время статуса неизвестно")));
    const card=put(el("article","session-panel "+kind),put(el("div","session-head"),identity,statusDot(liveError?status+DeskI18n.t(" · снимок"):status,kind),progressCell,updated));
    const details=fold(DeskI18n.t("Команда · ")+open.length+DeskI18n.t(" без финального статуса · ")+finished.length+DeskI18n.t(" завершено"),s.session_id+":agents",isLiveRelevant(s)&&total>0);
    if(total){details.append(teamTree(s),el("p","live-muted",DeskI18n.t("Связь показывается только при наличии метаданных. Отсутствие финального статуса не доказывает выполнение.")));}
    else details.append(el("p","live-muted",DeskI18n.t("Субагенты не обнаружены в доступных метаданных.")));
    if(s.agents_limited)details.append(el("p","live-muted",DeskI18n.t("Список ограничен. Некоторые записи могут отсутствовать.")));
    const technical=fold(DeskI18n.t("Технические детали"),s.session_id+":tech");
    technical.append(el("p","live-muted","Worktree: "+s.worktree+(s.provider==="Codex"?DeskI18n.t(" · PID не подтвержден"):" · PID: "+s.pid)+" · ID: "+shortId(s.session_id)),el("p","live-muted",DeskI18n.t("Начало: ")+(timeLabel(s.started_at)||"—")+DeskI18n.t(" · статус обновлен: ")+(timeLabel(s.status_updated_at)||"—")),el("p","live-muted",s.provider==="Codex"?(s.evidence_source==="turn_item_time"?DeskI18n.t("Сигнал: метка времени события текущего хода"):DeskI18n.t("Сигнал: сохраненный статус хода")):DeskI18n.t("Проверка: имя процесса и UTC-время запуска; статус из Claude.")));
    card.append(details,technical);return card;
}
const lifecycleLabels={open:[DeskI18n.t("Начал работу · событие"),"green"],waiting:[DeskI18n.t("Ожидает разрешения"),"amber"],stale:[DeskI18n.t("Нет свежего сигнала"),"amber"],returned:[DeskI18n.t("Ответ завершен"),""],interrupted:[DeskI18n.t("Прерван"),"red"],ended:[DeskI18n.t("Сессия закрыта"),""],uncertain:[DeskI18n.t("Статус не подтвержден"),"amber"],idle:[DeskI18n.t("Ожидает задачу"),""]};
function currentAgentsPanel(report){
    const panel=el("section","system-panel current-agents-panel");panel.id="current-agents-panel";
    const obs=report?.observations||[],enabled=report?.enabled||{},rows=[],keys=new Set();
    const scope=(pid,provider)=>(liveProject==="all"||pid===liveProject)&&(liveProvider==="all"||provider===liveProvider);
    for(const a of obs){const provider=a.provider==="claude"?"Claude Code":"Codex";if(!scope(a.project_id,provider))continue;keys.add([a.project_id,provider,a.session_id,a.agent_id].join("|"));if(!["open","waiting","stale","uncertain"].includes(a.state))continue;const [label,style]=lifecycleLabels[a.state]||[a.state,""];rows.push({projectId:a.project_id,project:a.project_name,role:a.agent_id?a.role:DeskI18n.t("Главная сессия"),provider,session:a.session_id,agent:a.agent_id,label,style,source:DeskI18n.t("Событие"),time:a.updated_at,active:a.state==="open"||a.state==="waiting"});}
    for(const p of liveReport?.projects||[])for(const s of p.sessions){if(!scope(p.project_id,s.provider)||!isLiveRelevant(s))continue;
        if((s.provider!=="Codex"||["recorded","attention"].includes(s.observation))&&!keys.has([p.project_id,s.provider,s.session_id,""].join("|")))rows.push({projectId:p.project_id,project:p.name,role:s.role&&s.role!=="unknown"?s.role:DeskI18n.t("Главная сессия"),provider:s.provider,session:s.session_id,title:s.title,label:isLiveWorking(s)?DeskI18n.t("Процесс совпадает · статус работы"):isLiveAttention(s)?DeskI18n.t("Нужно внимание"):DeskI18n.t("Недавняя запись"),style:isLiveAttention(s)?"amber":isLiveWorking(s)?"green":"purple",source:DeskI18n.t("Метаданные"),time:s.evidence_at||s.status_updated_at||s.updated_at,active:true});
        for(const a of s.agents||[]){if(agentTerminal(a)||keys.has([p.project_id,s.provider,s.session_id,a.id].join("|"))||a.observation!=="recorded"&&(!a.updated_at||Date.now()-new Date(a.updated_at).getTime()>600000))continue;rows.push({projectId:p.project_id,project:p.name,role:a.role,provider:s.provider,session:s.session_id,agent:a.id,label:a.observation==="recorded"?DeskI18n.t("Работа по записи"):DeskI18n.t("Без подтверждения завершения"),style:a.observation==="recorded"?"purple":"amber",source:DeskI18n.t("Метаданные"),time:a.updated_at,parent:a.parent_id||null,active:a.observation==="recorded"});}
    }
    // Only metadata-backed parent edges are drawn. A lifecycle event confirms session membership, not direct parentage.
    for(const a of rows){if(!a.agent)continue;const session=liveReport?.projects?.find(p=>p.project_id===a.projectId)?.sessions?.find(s=>s.provider===a.provider&&s.session_id===a.session);const match=session?.agents?.find(x=>x.id===a.agent);if(match){
        a.parent=match.parent_id||a.parent;
        if(match.role&&match.role!=="unknown")a.role=match.role;
        a.name=match.name;
        a.title=match.task_label||match.task||(match.activity?DeskI18n.t("Последнее действие · ")+match.activity:null);
    }}
    if(!rows.length&&!enabled.claude&&!enabled.codex&&!report?.limited){
        panel.hidden=true;
        return panel;
    }
    const count=rows.filter(a=>a.active).length;
    panel.append(put(el("div","system-head"),put(el("div"),el("h2","",DeskI18n.t("Активность агентов")),el("span","system-note",DeskI18n.t("Сигналов работы: ")+count)),btn(DeskI18n.t("Подключение событий"),"small-btn",()=>go("settings"))));
    if(!enabled.claude&&!enabled.codex)panel.append(el("p","system-note",DeskI18n.t("События не подключены. По локальным данным видна только часть активности.")));
    if(enabled.claude||enabled.codex){const tags=el("div","tags");for(const p of ["claude","codex"]){const name=p==="claude"?"Claude Code":"Codex",received=obs.some(a=>a.provider===p);tags.append(pill(name+" · "+(!enabled[p]?DeskI18n.t("сбор выключен"):received?DeskI18n.t("есть события"):DeskI18n.t("ждем первое событие")),!enabled[p]?"":received?"green":"amber"));}panel.append(tags);panel.append(el("p","system-note",DeskI18n.t("Включенный сбор не подтверждает, что провайдер уже выполняет hook. Новый Codex hook нужно проверить и разрешить в клиенте.")));}
    if(report?.limited)panel.append(el("p","system-note",DeskI18n.t("Список событий ограничен; часть записей может отсутствовать.")));
    if(!count)panel.append(el("div","agent-now-empty",DeskI18n.t("Сейчас нет сигналов от агентов.")));
    function renderGroups(items){const list=el("div","agent-now-list"),groups=new Map();
        for(const a of items){const key=JSON.stringify([a.projectId||a.project,a.provider,a.session]);const group=groups.get(key)||[];group.push(a);groups.set(key,group);}
        for(const group of groups.values()){const first=group[0],root=group.find(a=>!a.agent),box=el("div","agent-session-group"),seen=new Set();
            box.append(put(el("div","agent-session-title"),el("strong","",first.project+" · "+first.provider),el("span","mini",DeskI18n.t("Сессия ")+shortId(first.session))));
            function draw(a,depth){const key=a.agent||"root";if(seen.has(key))return;seen.add(key);const who=agentIdentity(a);
                const row=put(el("div","agent-now-row"),put(el("div","agent-now-identity"),labelFrame("role-icon",who.name.slice(0,2).toUpperCase()),put(el("div"),el("strong","",[who.name,who.role].filter(Boolean).join(" · ")),el("span","mini",a.title||(a.parent?DeskI18n.t("Родитель: ")+shortId(a.parent):DeskI18n.t("Задача не указана"))))),put(el("div","agent-now-state"),pill(a.label,a.style),el("span","live-muted",a.source+" · "+(timeLabel(a.time)||"—"))));row.style.setProperty("--tree-indent",String(Math.min(depth,3)));box.append(row);if(a.agent)for(const child of group.filter(x=>x.agent&&x.parent===a.agent))draw(child,depth+1);}
            if(root)draw(root,0);else box.append(el("p","mini",DeskI18n.t("Главная сессия: нет текущего сигнала")));
            for(const a of group.filter(a=>a.agent&&(!a.parent||!group.some(x=>x.agent===a.parent))))draw(a,1);for(const a of group)draw(a,a.agent?1:0);list.append(box);
        }return list;
    }
    if(count)panel.append(renderGroups(rows.filter(a=>a.active)));const uncertain=rows.filter(a=>!a.active);if(uncertain.length){const details=fold(DeskI18n.t("Неподтвержденные статусы (")+uncertain.length+")","current-agents-uncertain");details.append(renderGroups(uncertain));panel.append(details);}
    return panel;
}
function paintLifecycle(){const panel=$("#current-agents-panel");if(panel&&liveReport)replaceView(panel,currentAgentsPanel(lifecycleReading));}
async function loadLifecycle(){if(lifecycleLoading||page!=="live"||$("#modal").open)return;lifecycleLoading=true;try{const next=await api("/api/lifecycle"),sig=JSON.stringify({...next,checked_at:null});if(sig!==lifecycleSignature){lifecycleReading=next;lifecycleSignature=sig;paintLifecycle();}}catch(e){if(lifecycleReading){lifecycleReading=null;lifecycleSignature="";paintLifecycle();}}finally{lifecycleLoading=false;}}
setInterval(loadLifecycle,1000);
const thermalLabels={nominal:[DeskI18n.t("Норма"),"green"],fair:[DeskI18n.t("Умеренный"),"amber"],serious:[DeskI18n.t("Высокий"),"red"],critical:[DeskI18n.t("Критический"),"red"],unknown:[DeskI18n.t("Недоступно"),""]};
function memoryGB(n){return Number.isFinite(n)?(n/1073741824).toLocaleString(DeskI18n.locale,{maximumFractionDigits:1}):"—";}
function pct(n){return Number.isFinite(n)?Math.round(n)+"%":"—";}
function pctPrecise(n){return Number.isFinite(n)?n.toLocaleString(DeskI18n.locale,{maximumFractionDigits:1})+"%":"—";}
function systemMetric(label,value,note,percentage=null,style=""){
    const group=put(el("div","system-metric"),el("span","system-label",label),put(el("div","system-value "+style),el("strong","",value)),Number.isFinite(percentage)?progress(Math.max(0,Math.min(100,percentage)),100):null,el("span","system-note",note));return group;
}
function systemPanel(s){
    const stale=!!liveError||!s||s.stale;const root=el("section","system-panel"+(stale?" system-stale":""));root.id="system-panel";
    const sample=s?.checked_at?"CPU: "+currentTime(s.checked_at)+(s.cpu_sample_seconds?DeskI18n.t(" · интервал ")+s.cpu_sample_seconds+DeskI18n.t(" с"):"")+(s.memory_checked_at?" · RAM: "+currentTime(s.memory_checked_at):""):DeskI18n.t("Сбор показателей…");
    root.append(put(el("div","system-head"),put(el("div"),el("h2","",DeskI18n.t("Состояние компьютера")),el("span","system-note",stale?DeskI18n.t("Данные могут быть устаревшими"):sample)),pill(stale?DeskI18n.t("Снимок"):DeskI18n.t("Локально"),stale?"amber":"green")));
    const t=thermalLabels[s?.thermal_state]||thermalLabels.unknown;
    const cpu=Number.isFinite(s?.cpu_percent)?s.cpu_percent:null,mem=Number.isFinite(s?.used_percent)?s.used_percent:null;
    root.append(put(el("div","system-grid"),systemMetric(DeskI18n.t("Процессор"),pctPrecise(cpu),s?.cpu_detail?"User "+pctPrecise(s.cpu_detail.user_percent)+" · System "+pctPrecise(s.cpu_detail.system_percent)+" · Idle "+pctPrecise(s.cpu_detail.idle_percent):DeskI18n.t("Загрузка всех ядер"),cpu),systemMetric(DeskI18n.t("Оперативная память"),memoryGB(s?.used_bytes)+" / "+memoryGB(s?.total_bytes)+DeskI18n.t(" ГБ"),s?.memory_method==="macos_resident_estimate"?DeskI18n.t("Оценка RAM без файлового кэша")+(Number.isFinite(s.swap_used_bytes)?" · Swap "+memoryGB(s.swap_used_bytes)+DeskI18n.t(" ГБ"):"")+(Number.isFinite(s.compressed_bytes)?DeskI18n.t(" · сжато ")+memoryGB(s.compressed_bytes)+DeskI18n.t(" ГБ"):""):s?.memory_method==="linux_available"?DeskI18n.t("По MemAvailable"):DeskI18n.t("Метрика недоступна"),mem),systemMetric(DeskI18n.t("Нагрев"),t[0],Number.isFinite(s?.cpu_temperature_c)?s.cpu_temperature_c+" °C":DeskI18n.t("Системное состояние · °C CPU недоступны"),null,t[1])));return root;
}
function paintSystem(){const panel=$("#system-panel"),s=systemReading||liveReport?.system;if(panel&&s?.enabled===true)panel.replaceWith(systemPanel(s));else if(panel)panel.remove();}
function inkShape(parent,tag,attributes){
    const node=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for(const [key,value] of Object.entries(attributes))node.setAttribute(key,value);
    parent?.append(node);
    return node;
}
function orbitArt(){
    const svg=inkShape(null,"svg",{class:"orbit-art",viewBox:"0 0 480 320","aria-hidden":"true"});
    inkShape(svg,"circle",{cx:290,cy:129,r:86,fill:"#c86440"});
    for(let i=0;i<34;i++){
        const y=125+i*4;
        inkShape(svg,"path",{d:"M0 "+(y+64)+" C120 "+(y+70-i*2)+" 155 "+(y-90+i*4)+" 265 "+(y-3)+" S430 "+(y+49-i*3)+" 490 "+(y-18)+" V340 H0 Z",fill:"#efece2",stroke:"#49483f","stroke-width":1.1});
    }
    return svg;
}
// Stable geometric portraits generated from each agent identifier.
function agentSeal(id){
    const seed=Array.from(id).reduce((n,c)=>(n*31+c.charCodeAt(0))>>>0,7);
    const svg=inkShape(null,"svg",{class:"crew-avatar",viewBox:"-26 -26 52 52","aria-hidden":"true"});
    const count=7+seed%10;
    const forms=["M0 0Q-16 -23 0 -23Q16 -23 0 0","M-2 -4L-6 -23L3 -17Z","M0 -3C-18 -14 6 -33 0 -3","M-2 -6L-1 -24L3 -24L2 -6Z"];
    const form=(seed>>5)&3;
    const color=["#b34e2c","#27655b","#353632","#8c5c37","#5c587c"][(seed>>>8)%5];
    for(let i=0;i<count;i++)inkShape(svg,"path",{d:forms[form],transform:"rotate("+(360*i/count)+")",stroke:color,fill:form%2?color:"none","stroke-width":1.45,"stroke-linejoin":"round"});
    inkShape(svg,"circle",{r:2+seed%3,fill:"var(--surface)",stroke:color,"stroke-width":1.25});
    return svg;
}
function monitorSetup(){
    const open=()=>{
        go("settings");
        const panel=$("#monitor-settings");
        panel.scrollIntoView({block:"center"});
        panel.querySelector("input").focus({preventScroll:true});
    };
    return put(el("section","monitor-setup"),
        put(el("div","monitor-copy"),el("span","monitor-caption","CLAUDE CODE   /   CODEX"),
            el("h2","",DeskI18n.t("Подключи мониторинг")),
            el("p","",DeskI18n.t("Следи за активными сессиями и запросами агентов в одном окне. Данные собираются на этом Mac.")),
            btn(DeskI18n.t("Выбрать источники"),"primary",open)),orbitArt());
}
// A code task keeps one row while its route runs and until the owner decides.
const routeOf=(job,jobs)=>jobs.find(x=>x.route?.job_id===job.id)?.route;
const runOpen=job=>!!data?.runs.find(r=>r.id===job.run_id)?.tasks.some(t=>["pending","running","awaiting_approval"].includes(t.status));
const routeState=(job,route,open)=>{
    if(!route?.one_approval)return "";
    if(["starting","running","cancelling"].includes(route.status))return "active";
    if(job.status==="applied")return job.pending_action==="record_task_result"?"attention":"";
    if(route.status==="awaiting_owner")return job.status==="released"?"":"attention";
    return open&&["needs_attention","cancelled","interrupted_unknown"].includes(route.status)?"failed":"";
};
// The open step of each run that no current attempt represents, at most one per run.
function nextSteps(){
    if(!managedReading)return [];
    const current=managedReading.jobs.filter(j=>managedActive.has(j.status)||managedAttention.has(j.status)||j.status==="prepared"||routeState(j,routeOf(j,managedReading.jobs),runOpen(j)));
    const shown=new Set(current.map(j=>j.run_id+"/"+j.task_id)),busy=new Set(current.filter(j=>j.status!=="obsolete").map(j=>j.run_id));
    return (data?.runs||[]).flatMap(run=>{
        const find=status=>run.tasks.find(t=>t.status===status&&!shown.has(run.id+"/"+t.id));
        // A cancelled adaptive route leaves its task pending; it cannot be started from here.
        const ready=()=>!data.workflows.find(w=>w.id===run.workflow_id)?.route&&run.tasks.find(t=>t.status==="pending"&&t.ready&&!shown.has(run.id+"/"+t.id));
        const task=find("awaiting_approval")||!busy.has(run.id)&&(find("failed")||find("running")||ready());
        // "running" here is the owner's own mark, not proof that a process works.
        return task?[{run,task,state:({failed:"failed",running:"recorded"})[task.status]||"attention"}]:[];
    });
}
function latestAttempt(attempts,records){
    const parents=new Set(attempts.map(j=>j.escalated_from));
    // A released first copy keeps its route, but the repaired copy holds the result.
    const priority=j=>j.route&&j.status!=="released"?3:managedActive.has(j.status)?2:j.status==="awaiting_approval"?1:j.status==="released"?-1:0;
    return attempts.filter(j=>!parents.has(j.id)).sort((a,b)=>priority(b)-priority(a)||String(records.get(b.id)?.created_at||"").localeCompare(records.get(a.id)?.created_at||""))[0];
}
const codeRunning=j=>j.kind==="worktree"&&(managedActive.has(j.status)||routeState(j,j.route,true)==="active");
const stepNames=[DeskI18n.t("Правка"),DeskI18n.t("Тесты"),DeskI18n.t("Ревью"),DeskI18n.t("Решение")];
// Steps, their explanation and the budget of one code task, from its route and copies.
function taskFlow(route,state,jobs){
    const job=jobs.find(j=>j.id===route.job_id),reviewing=route.step==="tests"&&route.stage==="checking"&&job?.review?.length;
    const at=["edit","tests","review","decision"].indexOf(reviewing?"review":route.step);
    // Once an application has started, nobody can promise that the project is untouched.
    const untouched=jobs.every(j=>!j.adoption_status||j.adoption_status==="not_started");
    const spent=(route.error||"").includes("Quality check did not pass")&&({tests:DeskI18n.t("Тесты не прошли или не завершились. Повторной правки не будет."),review:DeskI18n.t("Ревью не завершилось. Повторного запроса не будет.")})[route.step];
    const note=state==="failed"?(spent||resultReason(route.error||(route.status==="interrupted_unknown"?"Route deadline exceeded":""),route.local_model,route.agent))+(untouched?DeskI18n.t(" Проект не изменён."):"")
        :state==="attention"?(job?.status==="applied"?DeskI18n.t("Изменения уже в проекте. Осталось закрыть задачу."):DeskI18n.t("Тесты пройдены. Прочти замечания ревьюера перед принятием."))
        :route.status==="cancelling"?DeskI18n.t("Останавливается"):reviewing?DeskI18n.t("Отдельный запрос проверяет изменения.")
        :route.local_model&&localSteps[route.stage]||named(routeSteps[route.stage]||DeskI18n.t("Готовится / в очереди"),route.agent);
    return {note,steps:stepNames.map((name,i)=>[name,i<at?"ok":i>at?"":state==="failed"?"bad":"now"]),
        usage:DeskI18n.t("Использовано запросов: ")+route.reserved+DeskI18n.t(" из доступных ")+route.limit+(state==="active"&&route.seconds_left?DeskI18n.t(" · остановится сама, если не успеет за ")+Math.ceil(route.seconds_left/60)+DeskI18n.t(" мин."):"")};
}
function stepList(flow){
    const list=el("ol","task-steps");list.setAttribute("aria-label",DeskI18n.t("Шаги задачи"));
    for(const [name,mark] of flow.steps){
        const item=el("li",mark,({ok:"✓ ",bad:"✕ "}[mark]||"")+name);
        if(mark==="now"||mark==="bad")item.setAttribute("aria-current","step");
        list.append(item);
    }
    return put(el("div","task-flow"),list,el("p","",flow.note),el("p","mini",flow.usage));
}
function homeTasks(){
    const jobs=managedReading?.jobs||[];
    const records=new Map([...(data.provider_jobs||[]),...(data.local_jobs||[])].map(j=>[j.id,j]));
    const grouped=new Map();
    for(const job of jobs){
        const key=job.task_id?job.run_id+"/"+job.task_id:job.id;
        if(!grouped.has(key))grouped.set(key,[]);
        grouped.get(key).push(job);
    }
    const items=[];
    for(const [key,attempts] of grouped){
        const latest=latestAttempt(attempts,records);
        if(!latest)continue;
        const j=latest,record=records.get(j.id);
        const failed=["failed","interrupted_unknown","needs_attention","obsolete"].includes(j.status);
        const state=failed?"failed":managedActive.has(j.status)?"active":managedAttention.has(j.status)||j.status==="prepared"?"attention":"done";
        const title=displayTaskTitle(j.run_id,j.task_id,j.task_title)||DeskI18n.t("Отдельная рабочая копия");
        const model=j.model?.replace(/^gpt-/i,"GPT-").replace(/-(astra|luna)$/i,(_,m)=>" "+m[0].toUpperCase()+m.slice(1));
        const run=data.runs.find(r=>r.id===j.run_id);
        const runTitle=run?.title?.endsWith(title)?"":run?.title;
        const source=j.kind==="provider"?providerTitle(j.provider):managedProvider(j);
        const meta=[...new Set([j.project_name,runTitle,source,model&&!["inherit","default"].includes(model)?model:""].filter(Boolean))].join(" · ");
        const details=[j.status==="needs_review"&&j.checks?"":managedLabels[j.status]?.[0],durationLabel(j.elapsed_seconds)];
        if(j.checks)details.push(DeskI18n.t("Проверки")+" "+j.checks.filter(Boolean).length+"/"+j.checks.length);
        if(j.status==="failed"&&record?.error?.includes("allowance or rate limit"))details[0]=DeskI18n.t("Провайдер сообщил о лимите");
        if(j.kind==="provider"&&["needs_review","failed","interrupted_unknown"].includes(j.status)){
            const tokens=attempts.map(a=>a.tokens?.input_tokens+a.tokens?.output_tokens);
            details.push(tokens.every(Number.isSafeInteger)?tokens.reduce((a,b)=>a+b,0).toLocaleString(DeskI18n.locale)+" "+DeskI18n.t("токенов"):DeskI18n.t("Расход неизвестен"));
        }
        let action=DeskI18n.t("Открыть");
        if(failed)action=DeskI18n.t("Посмотреть причину");
        else if(j.pending_action==="review_draft")action=DeskI18n.t("Открыть ответ");
        else if(j.pending_action==="review_patch")action=DeskI18n.t("Посмотреть изменения");
        else if(j.status==="awaiting_approval"||j.status==="prepared")action=DeskI18n.t("Проверить план");
        const canOpen=j.kind!=="worktree"||j.project_id;
        const open=()=>canOpen?openManaged(j).catch(e=>toast(e.message,true)):location.assign("/worktrees");
        const graph=j.run_id&&attempts.length>1?"#graph?run="+j.run_id:null;
        const route=routeOf(j,attempts),routed=routeState(j,route,runOpen(j)),id=attempts.find(a=>a.route===route)?.id;
        if(routed&&run){
            const flow=taskFlow(route,routed,attempts);
            items.push({key,run:run.id,stopped:route.status==="cancelled",title:run.title,meta:j.project_name+" · "+(route.local_model||named("Codex",route.agent)),state:routed,flow,graph,attempts:attempts.length,at:run.created_at,stale:!!managedError,
                details:[flow.note,flow.usage],
                action:routed==="active"?DeskI18n.t("Остановить"):routed==="attention"?DeskI18n.t("Проверить и принять"):DeskI18n.t("Что случилось"),
                open:()=>routed==="active"?stopTask(id):openResult(id,run).catch(e=>toast(resultReason(e.message),true)),disabled:route.status==="cancelling"});
            continue;
        }
        items.push({key,title,meta,details,state,action,open,graph,attempts:attempts.length,at:record?.updated_at,stale:!!managedError});
    }
    for(const {run,task,state} of nextSteps()){
        const key=run.id+"/"+task.id,old=items.findIndex(x=>x.key===key);
        if(old>=0)items.splice(old,1);
        grouped.set(key,[]);
        const label=({awaiting_approval:DeskI18n.t("Нужно твое решение"),failed:DeskI18n.t("Ошибка"),running:DeskI18n.t("Отмечено в работе")})[task.status]||DeskI18n.t("Следующий шаг");
        const open=()=>{activeRun=run.id;go("overview");};
        items.push({key,title:run.title,meta:project(run.project_id)?.name||DeskI18n.t("Проект"),details:[label+": "+task.spec.title,run.complete+"/"+run.total+DeskI18n.t(" этапов")],state,action:DeskI18n.t("Открыть"),open,at:run.created_at,stale:!!managedError});
    }
    const today=new Date().toDateString();
    for(const record of records.values()){
        if(!record.adopted_at||new Date(record.adopted_at).toDateString()!==today)continue;
        const key=record.run_id+"/"+record.task_id;
        if(grouped.has(key))continue;
        const run=data.runs.find(r=>r.id===record.run_id);
        if(!run)continue;
        grouped.set(key,[]);
        const title=displayTaskTitle(record.run_id,record.task_id,run.title);
        const meta=[project(run.project_id)?.name,record.model].filter(Boolean).join(" · ");
        const open=()=>location.assign("#graph?run="+record.run_id);
        items.push({key,title,meta,details:[timeLabel(record.adopted_at)],state:"done",action:DeskI18n.t("История"),open,at:record.adopted_at});
    }
    for(const p of liveReport?.projects||[])for(const s of p.sessions){
        const state=isLiveAttention(s)||isLiveCheck(s)?"attention":isLiveWorking(s)?"active":isLiveRecorded(s)?"recorded":"done";
        if(state==="done"&&!["completed","recorded_completed","finished"].includes(s.provider_status))continue;
        const details=[isLiveCheck(s)?DeskI18n.t("Запись устарела"):liveStatuses[s.provider_status]];
        if(s.agents.length)details.push(DeskI18n.t("Субагенты")+" "+s.agents.filter(agentTerminal).length+"/"+s.agents.length);
        const signal=s.evidence_at||s.status_updated_at||s.updated_at;
        if(signal)details.push(timeLabel(signal));
        const title=s.title==="Codex thread"?DeskI18n.t("Сессия Codex"):s.title;
        const meta=[p.name,s.provider,s.model!=="unknown"&&s.model].filter(Boolean).join(" · ");
        const open=()=>s.agents.length?openOrbit(s):mainAgent(s);
        items.push({key:s.session_id,title,meta,details,state,outside:true,team:s.agents.length>0,check:isLiveCheck(s),open,action:s.agents.length?DeskI18n.t("Открыть команду"):DeskI18n.t("Открыть"),at:signal,stale:!!liveError});
    }
    return items.sort((a,b)=>String(b.at||"").localeCompare(String(a.at||"")));
}
const localSteps={editing:DeskI18n.t("Модель меняет код в отдельной копии.")};
const secondTry=DeskI18n.t("Тесты не прошли. Идёт вторая, последняя попытка правки.");
const routeSteps={editing:DeskI18n.t("Codex меняет код в отдельной копии."),repairing:secondTry,preparing_repair:secondTry,checking:DeskI18n.t("Идут тесты на этом Mac.")};
const resultReasons=[
    ["Final patch or check evidence is stale",DeskI18n.t("Подтверждение проверок устарело. Запусти новую задачу для свежих проверок.")],
    ["Reviewed patch changed",DeskI18n.t("Изменения в копии отличаются от проверенных. Запусти новую задачу для свежих проверок.")],
    ["source_commit_changed",DeskI18n.t("После запуска в проекте появился новый коммит. Результат сделан для прежней версии.")],
    ["source_checkout_dirty",DeskI18n.t("В проекте есть незакоммиченные изменения. Закоммить или убери их, затем проверь снова.")],
    ["patch_conflict",DeskI18n.t("Изменения не накладываются на текущие файлы проекта.")],
    ["application attempt already exists",DeskI18n.t("Принятие уже начиналось и не завершилось. Проверь файлы проекта и индекс Git вручную.")],
    ["Application could not be verified",DeskI18n.t("Не удалось подтвердить, что изменения записаны. Проверь файлы проекта и индекс Git вручную.")],
    ["Wait until isolated execution",DeskI18n.t("Сейчас выполняется другая задача. Дождись её завершения и попробуй снова.")],
    ["Application plan changed",DeskI18n.t("Проект изменился, пока экран был открыт. Открой результат ещё раз.")],
    ["Editor did not complete",DeskI18n.t("Codex не завершил запрос. Возможно, закончился лимит или пропала связь.")],
    ["Editor produced no candidate patch",DeskI18n.t("Codex не внёс изменений.")],
    ["Existing tests or test manifest changed",DeskI18n.t("Codex изменил уже существующие тесты или их настройки, поэтому проверка остановлена.")],
    ["Quality check did not pass",DeskI18n.t("Тесты или ревью не прошли, согласованные попытки закончились.")],
    ["Route plan, provider, test scope",DeskI18n.t("Во время работы изменился проект, набор тестов или Codex.")],
    ["may already contain",DeskI18n.t("Изменения уже могли попасть в проект. Сначала проверь файлы и индекс Git.")],
    ["Cannot confirm that the process has stopped",DeskI18n.t("Прежний процесс ещё может работать. Попробуй снова позже, не позднее чем через 15 минут.")],
    ["Route deadline exceeded",DeskI18n.t("Работа прервалась: приложение остановилось или вышло время.")],
    ["Route not managed by this process",DeskI18n.t("Работа прервалась: приложение остановилось или вышло время.")],
    ["Route cancelled",DeskI18n.t("Ты остановил задачу.")]
];
const localReasons=[
    ["Editor did not complete",DeskI18n.t("Модель не завершила работу: вышло время, остановилась Ollama или задача для неё слишком сложная.")],
    ["Editor produced no candidate patch",DeskI18n.t("Модель не внесла изменений.")],
    ["Existing tests or test manifest changed",DeskI18n.t("Модель изменила уже существующие тесты или их настройки, поэтому проверка остановлена.")],
    ["Route plan, provider, test scope",DeskI18n.t("Во время работы изменился проект, набор тестов или локальная модель, либо остановилась Ollama.")]
];
function resultReason(message,local,agent){return named([...(local?localReasons:[]),...resultReasons].find(([part])=>(message||"").includes(part))?.[1]||message||DeskI18n.t("Причина не записана."),agent);}
function stopTask(id){
    modal(DeskI18n.t("Остановить задачу?"),[el("p","sub",DeskI18n.t("Уже отправленные запросы остаются в расходе. Проект не изменится, копия с наработками сохранится."))],DeskI18n.t("Остановить"),
        async()=>{await api("/api/worktrees/route-cancel",{id});return ()=>{toast(DeskI18n.t("Останавливаем. Это может занять несколько секунд."));loadManagedLive();};});
}
let reviewScreen=null;
function reviewLocation(){
    const params=new URLSearchParams(location.hash.split("?")[1]||"");
    const id=params.get("id");
    return {id:/^[a-f0-9]{32}$/.test(id||"")?id:null,back:params.get("from")==="overview"?"overview":"live"};
}
function reviewFiles(patch,changes){
    const files=(patch||"").split(/^diff --git /m).slice(1);
    if(files.length!==changes.length)return [];
    return files.map((section,index)=>{
        let before=null,after=null,added=0,deleted=0;
        const rows=section.split("\n").slice(1);
        if(rows.at(-1)==="")rows.pop();
        const lines=rows.map(text=>{
            const hunk=text.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
            if(hunk){before=Number(hunk[1]);after=Number(hunk[2]);return {text,kind:"hunk"};}
            if(before===null)return {text,kind:"meta"};
            if(text.startsWith("+")){added++;return {text,kind:"added",after:after++};}
            if(text.startsWith("-")){deleted++;return {text,kind:"removed",before:before++};}
            if(text.startsWith(" "))return {text,kind:"context",before:before++,after:after++};
            return {text,kind:"meta"};
        });
        return {path:changes[index].path,added,deleted,lines};
    });
}
async function loadReview({force=false,feedback=""}={}){
    const {id}=reviewLocation();
    if(!id)return;
    const existing=reviewScreen?.id===id?reviewScreen:null;
    if(existing&&(existing.loading||(!force&&existing.result)))return;
    const state=existing||{id,selected:"",log:null,feedback:""};
    reviewScreen=state;
    Object.assign(state,{loading:true,error:"",feedback});
    render();
    try{
        const result=await api("/api/worktrees/task-result",{id});
        if(state.result?.patch_sha256!==result.patch_sha256)state.log=null;
        state.result=result;
    }catch(error){state.error=resultReason(error.message);}
    finally{
        state.loading=false;
        if(reviewScreen===state&&page==="review")render();
    }
}
async function reviewLog(state,kind){
    if(state.log?.kind===kind){state.log=null;render();return;}
    const r=state.result,log={kind,loading:true};
    state.log=log;render();
    try{log.receipt=await api("/api/worktrees/test-status",{id:r.job_id,sha:r.patch_sha256,kind});}
    catch(e){log.error=resultReason(e.message);}
    finally{log.loading=false;if(reviewScreen===state&&state.log===log)render();}
}
function finishReview(state,message){
    if(reviewScreen===state)go(reviewLocation().back);
    toast(message);
    refresh().catch(()=>{});
    loadManagedLive();
}
async function acceptReview(state){
    if(reviewScreen!==state||state.loading||state.error||state.saving||!state.result?.expected
        ||state.result.closed||state.result.touched||state.result.status!=="awaiting_owner")return;
    state.saving=true;render();
    try{
        const done=await api("/api/worktrees/task-accept",{id:state.id,expected:state.result.expected});
        finishReview(state,done.complete?DeskI18n.t("Принято. Изменения в проекте, осталось сделать коммит."):DeskI18n.t("Изменения в проекте. Часть этапов задачи осталась открытой."));
    }catch(e){
        state.saving=false;
        if(reviewScreen===state)await loadReview({force:true,feedback:resultReason(e.message)});
        else toast(resultReason(e.message),true);
    }
}
function reviewCheckLabel(status){
    return ({
        passed:DeskI18n.t("пройдены"),reviewed:DeskI18n.t("выполнено"),
        failed:DeskI18n.t("не пройдены"),stale:DeskI18n.t("результат устарел")
    })[status]||DeskI18n.t("не выполнено");
}
function reviewBlock(state){
    const r=state.result;
    const blocker=r.blocked||(!["awaiting_owner","applied"].includes(r.status)?r.error:null);
    if(!blocker&&!state.error)return null;
    const changed=blocker?.includes("source_commit_changed");
    const recheck=btn(DeskI18n.t("Проверить снова"),"secondary",()=>loadReview({force:true}));
    recheck.dataset.agent="review-recheck";recheck.disabled=state.loading||state.saving;
    const box=put(el("section","review-block"),el("h2","",DeskI18n.t("Пока нельзя принять")),
        el("p","",state.error||resultReason(blocker,r.local_model,r.agent)));
    box.setAttribute("aria-live","polite");
    if(changed&&r.base&&r.current_commit)box.append(put(el("div","review-commits"),
        put(el("span"),DeskI18n.t("Коммит запуска: "),el("code","",r.base.slice(0,8))),
        put(el("span"),DeskI18n.t("Текущий коммит: "),el("code","",r.current_commit.slice(0,8)))));
    const recovery=changed?el("p","sub",DeskI18n.t("Верни рабочую копию на исходный коммит и проверь снова или запусти новую задачу на текущей версии.")):null;
    return put(box,put(el("div","review-recovery"),recovery,recheck));
}
function reviewDiff(r,state){
    const files=reviewFiles(r.patch,r.changes);
    const selected=files.find(file=>file.path===state.selected)||files[0];
    const details=el("a","home-history",DeskI18n.t("Подробная страница"));
    details.href="/worktrees#job="+r.job_id;
    const select=(path,line)=>{
        state.selected=path;
        render();
        if(line!==undefined)requestAnimationFrame(()=>{
            if(reviewScreen!==state)return;
            const target=$(".review-diff-line[data-line='"+line+"']");
            target?.focus({preventScroll:true});target?.scrollIntoView({block:"nearest"});
        });
    };
    let note=null;
    if(r.review){
        note=put(el("section","review-note"),el("h2","",DeskI18n.t("Замечания ревьюера")),el("p","",r.review));
        for(const ref of r.review.matchAll(/(?:^|[\s`(])([^\s`():]+):(\d+)\b/g)){
            const file=files.find(file=>file.path===ref[1]),line=Number(ref[2]);
            if(file?.lines.some(row=>row.after===line)){
                note.append(btn(DeskI18n.t("Перейти к ")+file.path+":"+line,"work-link",()=>select(file.path,line)));
                break;
            }
        }
    }
    if(!selected)return put(el("div","review-evidence"),note,put(el("div","card"),el("p","sub",r.patch_truncated
        ?DeskI18n.t("Diff превышает лимит предпросмотра. Полный патч можно сохранить на подробной странице.")
        :DeskI18n.t("Построчный просмотр недоступен.")),
        ...r.changes.map(file=>el("p","mini",file.path)),details));
    const list=put(el("section","review-file-list"),el("h2","",DeskI18n.t("Изменённые файлы")));
    for(const file of files){
        const button=put(btn("","review-file",()=>select(file.path)),el("span","",file.path),
            file.added?el("span","review-added-count","+"+file.added):null,
            file.deleted?el("span","review-removed-count","−"+file.deleted):null);
        button.title=file.path;button.dataset.agent="review-file:"+file.path;
        button.setAttribute("aria-pressed",String(file===selected));
        list.append(button);
    }
    const next=files[files.indexOf(selected)+1];
    const nextFile=next?btn(DeskI18n.t("Следующий файл")+" →","small-btn",()=>select(next.path)):null;
    if(nextFile)nextFile.dataset.agent="review-next";
    const diff=put(el("section","review-diff"),put(el("div","review-diff-heading"),el("h2","",selected.path),nextFile));
    const code=el("div","review-code");
    code.tabIndex=0;code.setAttribute("aria-label",DeskI18n.t("Изменения построчно")+" · "+selected.path);
    for(const line of selected.lines){
        const row=put(el("div","review-diff-line "+line.kind),
            el("span","review-line-number",line.before??""),el("span","review-line-number",line.after??""),el("code","",line.text));
        if(line.after!==undefined){row.dataset.line=line.after;row.tabIndex=-1;}
        code.append(row);
    }
    diff.append(code);
    return put(el("div","review-evidence"),note,put(el("div","review-files"),list,diff),details);
}
function review(){
    const root=put(el("div","page-stack review-page"),el("h1","page-title",DeskI18n.t("Проверить и принять")));
    const state=reviewScreen,r=state?.result;
    if(!r){
        put(root,el("p","sub",state?.error||(reviewLocation().id?DeskI18n.t("Загружаем результат…"):DeskI18n.t("Результат недоступен."))));
        if(state?.error)root.append(btn(DeskI18n.t("Проверить снова"),"secondary",()=>loadReview({force:true})));
        return put(root,btn(DeskI18n.t("Решить позже"),"secondary",()=>go(reviewLocation().back)));
    }
    const run=data.runs.find(run=>run.id===r.run_id),projectName=project(run?.project_id)?.name;
    put(root,put(el("div","review-task"),el("h2","",run?.title||DeskI18n.t("Результат задачи")),
        el("p","sub",[projectName,r.local_model||named("Codex",r.agent)].filter(Boolean).join(" · "))));
    const checks=el("ul","review-checks");
    for(const check of r.checks){
        const isReview=check.kind==="independent_review";
        const title=(isReview?DeskI18n.t("Ревью: "):DeskI18n.t("Тесты: "))+reviewCheckLabel(check.status);
        const testName=({"python-unittest":"Python unittest","swift-package":"Swift Package","npm-test":"npm test"})[check.kind];
        const good=["passed","reviewed"].includes(check.status);
        const link=!isReview&&testName&&r.patch_sha256&&check.verified?btn(
            state.log?.kind===check.kind?DeskI18n.t("Скрыть лог"):DeskI18n.t("Посмотреть лог"),
            "work-link",()=>reviewLog(state,check.kind)):null;
        if(link){link.dataset.agent="review-log:"+check.kind;link.setAttribute("aria-expanded",String(state.log?.kind===check.kind));}
        checks.append(put(el("li"),el("strong",good&&!isReview?"review-passed":"",title),
            put(el("div","sub"),isReview?(r.review?DeskI18n.t("Прочти замечания ниже"):""):testName||check.kind,link?" · ":null,link)));
    }
    checks.append(put(el("li"),el("strong","",DeskI18n.t("Изменённых файлов: ")+r.changes.length)));
    put(root,checks,reviewBlock(state));
    if(state.feedback&&!state.error&&!r.blocked)root.append(el("p","warn-box",state.feedback));
    if(state.log){
        const log=state.log,receipt=log.receipt;
        const excerpt=receipt?.verified&&receipt.output_excerpt;
        root.append(put(el("section","review-log"),el("h2","",DeskI18n.t("Лог тестов")),
            receipt?.command?el("pre","",receipt.command.join(" ")):null,
            excerpt?el("pre","",excerpt):el("p","sub",log.loading?DeskI18n.t("Загрузка…"):log.error||DeskI18n.t("Вывод тестов недоступен."))));
    }
    if(r.local_model&&r.review)root.append(el("p","sub",DeskI18n.t("Ревью сделала та же локальная модель, она могла пропустить ошибки. Прочти изменения сам.")));
    root.append(reviewDiff(r,state));
    const available=r.status==="awaiting_owner"&&!r.closed&&!r.touched;
    const later=btn(DeskI18n.t("Решить позже"),"secondary",()=>go(reviewLocation().back));
    later.disabled=state.saving;
    const reject=available?btn(DeskI18n.t("Отклонить результат"),"secondary",()=>{
        modal(DeskI18n.t("Отклонить результат?"),[el("p","sub",DeskI18n.t("Проект не изменится, задача закроется. Копия и история сохранятся."))],
            DeskI18n.t("Отклонить результат"),async()=>{
                try{await api("/api/worktrees/task-reject",{id:state.id});}
                catch(e){throw Error(resultReason(e.message));}
                return ()=>finishReview(state,DeskI18n.t("Отклонено. Проект не изменён."));
            });
    }):null;
    if(reject)reject.disabled=state.saving||state.loading;
    const accept=btn(DeskI18n.t("Принять изменения"),"primary",()=>acceptReview(state));
    accept.dataset.agent="review-accept";
    accept.disabled=!available||!r.expected||!!state.error||state.loading||state.saving;
    const application=projectName
        ?DeskI18n.t("Изменения попадут в проект «{project}» и в индекс Git. Коммит и push сделаешь сам.").replace("{project}",()=>projectName)
        :DeskI18n.t("Изменения попадут в проект и в индекс Git. Коммит и push сделаешь сам.");
    const effect=available&&!r.blocked&&!state.error?application
        :r.closed?DeskI18n.t("Задача уже закрыта."):r.touched?DeskI18n.t("Изменения уже могли попасть в проект. Сначала проверь файлы и индекс Git."):"";
    if(!available&&!r.closed&&run&&(r.touched||r.status==="applied"))
        root.append(btn(DeskI18n.t("Посмотреть результат"),"secondary",()=>openResult(state.id,run).catch(e=>toast(resultReason(e.message),true))));
    return put(root,put(el("div","review-footer"),effect?el("p","sub",effect):null,
        put(el("div","review-actions"),later,reject,accept)));
}
async function openResult(id,run){
    const from=location.hash;
    const r=await api("/api/worktrees/task-result",{id}),applied=r.status==="applied",mark={A:"+",D:"−"};
    if(location.hash!==from)return;
    if(r.status==="awaiting_owner"&&!r.touched){
        reviewScreen={id,result:r,selected:"",log:null};
        history.pushState({},"","#review?id="+id+"&from="+(page==="overview"?"overview":"live"));
        go("review",{fromHistory:true});
        return;
    }
    const fold=(title,text,open)=>{const box=put(el("details","role-details"),el("summary","",title),el("div","task-result",text));box.open=!!open;return box;};
    const close=message=>async()=>{try{await api("/api/worktrees/task-reject",r.touched?{id,touched:true}:{id});}catch(e){throw Error(resultReason(e.message));}return ()=>{toast(message);loadManagedLive();};};
    const again=()=>createPlan(run.project_id,{goal:run.orchestration?.goal||run.title,constraints:run.orchestration?.constraints||"",kind:run.orchestration?.requested_kind||"auto",local_model:r.local_model,agent:r.agent,replaces:id});
    const show=(title,parts,label,action)=>modal(title,[put(el("div","result-body"),...parts.filter(Boolean))],label,action);
    const quiet=()=>{$("#toast").className="toast";};   // nothing was saved, only another window opens
    const checks=r.checks.map(c=>el("li","",(({passed:"✓ ",reviewed:"✓ ",failed:"✕ "})[c.status]||"• ")+(c.kind==="independent_review"?DeskI18n.t("Независимое ревью"):DeskI18n.t("Тесты: ")+c.kind)+" · "+(({passed:DeskI18n.t("пройдены"),reviewed:DeskI18n.t("выполнено, прочти замечания ниже"),failed:DeskI18n.t("не пройдены")})[c.status]||DeskI18n.t("не выполнено"))));
    const body=[
        put(el("div","plan-summary"),el("strong","",run.title),el("p","mini",DeskI18n.t("Попыток: ")+r.attempts+(r.local_model?DeskI18n.t(" · запросов к ")+r.local_model+": ":named(DeskI18n.t(" · запросов к Codex: "),r.agent))+r.requests)),
        !applied&&!r.touched?el("div","warn-box",resultReason(r.error||(r.status==="interrupted_unknown"?"Route deadline exceeded":""),r.local_model,r.agent)):r.blocked?el("div","warn-box",resultReason(r.blocked)):null,
        checks.length?put(el("ul","result-checks"),...checks):null,
        r.local_model&&r.review?el("p","sub",DeskI18n.t("Ревью сделала та же локальная модель, она могла пропустить ошибки. Прочти изменения сам.")):null,
        r.review?fold(DeskI18n.t("Замечания ревьюера"),r.review,true):null,
        r.changes.length?fold(DeskI18n.t("Изменённые файлы: ")+r.changes.length,r.changes.map(c=>(mark[c.status]||"±")+" "+c.path).join("\n"),true):null,
        r.patch?fold(DeskI18n.t("Изменения построчно"),r.patch):r.patch_truncated?el("p","sub",DeskI18n.t("Изменений слишком много для этого окна. Посмотри их на подробной странице.")):null
    ];
    const details=btn(DeskI18n.t("Подробная страница"),"secondary",()=>location.assign("/worktrees#job="+r.job_id));
    const accept=async()=>{let done;try{done=await api("/api/worktrees/task-accept",{id,expected:r.expected||""});}catch(e){throw Error(resultReason(e.message));}return ()=>{toast(done.complete?DeskI18n.t("Принято. Изменения в проекте, осталось сделать коммит."):DeskI18n.t("Изменения в проекте. Часть этапов задачи осталась открытой."));loadManagedLive();};};
    if(applied)return show(DeskI18n.t("Изменения уже в проекте"),[...body,el("p","sub",DeskI18n.t("Осталось закрыть задачу. Проект больше не изменится."))],DeskI18n.t("Закрыть задачу"),accept);
    if(r.touched)return show(DeskI18n.t("Проверь проект вручную"),[...body,el("p","sub",DeskI18n.t("Изменения уже могли попасть в проект. Закрытие задачи их не отменит.")),put(el("div","task-actions"),details)],DeskI18n.t("Закрыть задачу"),close(DeskI18n.t("Задача закрыта. Проверь файлы проекта перед коммитом.")));
    return show(DeskI18n.t("Задача остановлена"),[...body,el("p","sub",DeskI18n.t("Проект не изменён. Уточни задачу, чтобы посмотреть новый план, или закрой её.")),
        put(el("div","task-actions"),btn(DeskI18n.t("Закрыть задачу"),"secondary",()=>{closeModal();modal(DeskI18n.t("Закрыть задачу?"),[el("p","sub",DeskI18n.t("Проект не изменится, задача закроется. Копия и история сохранятся."))],DeskI18n.t("Закрыть задачу"),close(DeskI18n.t("Задача закрыта.")));}),details)],
        DeskI18n.t("Уточнить задачу"),async()=>()=>{quiet();again();});
}
// A session that needs the owner goes up; other outside sessions stay in their own block.
const homeGroup=item=>item.outside&&item.state!=="done"&&(item.state!=="attention"||item.check)?"outside":item.state==="recorded"?"active":item.state;
function homeRow(item,full=false){
    const row=el("div","home-row"),flow=full&&item.flow;
    row.dataset.state=item.state;
    const icon=el("span","home-icon",({failed:"!",attention:"◆",active:"●",recorded:"◷",done:"✓"})[item.state]);
    icon.setAttribute("aria-hidden","true");
    const detail=el("div","home-detail",flow?"":item.details.filter(Boolean).join(" · "));
    if(item.graph){
        const link=el("a","home-history",DeskI18n.t("История попыток")+" ("+item.attempts+")");
        link.href=item.graph;
        link.dataset.agent="history:"+item.key;
        detail.append(flow?"":" · ",link);
    }
    const action=btn(item.action,"home-action",item.open);
    action.dataset.agent="home:"+item.key;action.disabled=!!item.disabled;
    action.setAttribute("aria-label",item.action+" · "+item.title+" · "+item.meta);
    return put(row,icon,put(el("div","home-info"),el("strong","",item.title),el("div","home-meta",item.meta),flow&&!item.graph?null:detail),action,flow?stepList(flow):null);
}
// Work done in Claude Code or Codex themselves, and its transfer to the other app.
let workList=null,workError="",workQuery="",workProvider="all",workLoading=false,workMark="";
const workViews=["live","activity","sessions"];
const workUi=new Map(),workNames={claude:"Claude",codex:"Codex"},workOwners={claude:"Anthropic",codex:"OpenAI"};
const workReasons=[
    ["Choose an existing project folder",DeskI18n.t("Такой папки нет. Выбери другую.")],
    ["Codex already has an older version",DeskI18n.t("В Codex эта работа уже продолжена отдельно, новые сообщения туда не попали. Скопируй описание и вставь его в новую сессию.")],
    ["Codex no longer has",DeskI18n.t("В Codex эту сессию удалили или убрали в архив. Скопируй описание и вставь его в новую сессию.")],
    ["Codex is not installed",DeskI18n.t("Codex не найден на этом Mac.")],
    ["Codex did not answer",DeskI18n.t("Codex не ответил. Попробуй ещё раз.")],
    ["Session log not found",DeskI18n.t("Сессия уже удалена.")]
];
// What one press does next: ask for the folder, warn about a session still at work, or move it.
function workStep(work,ui){return !(ui.folder||work.project)?"folder":work.busy&&!ui.sure?"busy":"move";}
// Separate copies have made-up names; the project behind them is what the owner knows.
function folderName(path){
    const name=path.replace(/\/\.claude\/worktrees\/.*$/,"").split("/").pop();
    return /\/\.(claude|codex)\/worktrees\//.test(path)?name+DeskI18n.t(" (отдельная копия)"):name;
}
// A session shown as a card needs no second row unless that row leads to its subagents.
function liveBesideWorks(rows,works){const shown=new Set(works.map(w=>w.session_id));return rows.filter(x=>!shown.has(x.key)||x.team);}
async function loadWorks(){
    if(workLoading||!workViews.includes(page)||graphRunId()||["#session-monitor","#graph"].includes(location.hash)||$("#modal").open)return;
    workLoading=true;
    try{workList=(await api("/api/sessions",{})).sessions;workError="";}catch(e){workError=e.message;}
    workLoading=false;
    const mark=JSON.stringify([workList,workError]);
    if(mark!==workMark&&workViews.includes(page)&&!graphRunId()&&!$("#modal").open
        &&!$(".session-open-actions details[open]")&&!document.activeElement?.matches("#content input,#content select,#content textarea")){workMark=mark;render();}
}
function sessionLink(provider,id){
    if(!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id||""))return "";
    if(provider==="claude")return "claude://resume?session="+id;
    if(provider==="codex")return "codex://threads/"+id;
    return "";
}
function existingSessionActions(work){
    const choices=["claude","codex"].map(provider=>[
        DeskI18n.t("Открыть в ")+workNames[provider],sessionLink(provider,work.copies?.[provider])
    ]);
    if(!choices.every(([,href])=>href))return null;
    const [label,href]=choices[work.provider==="claude"?0:1];
    const open=el("a","home-action session-open",label);
    open.href=href;
    open.dataset.agent="session-open:"+work.session_id;
    open.setAttribute("aria-label",label+" · "+work.title);
    const menu=actionMenu("⌄","session-app:"+work.session_id,choices.map(([text,url])=>[
        url===href?text+" · "+DeskI18n.t("Последнее активное"):text,url
    ]));
    menu.firstElementChild.setAttribute("aria-label",DeskI18n.t("Выбрать приложение")+" · "+work.title);
    return put(el("div","session-open-actions"),open,menu);
}
function workProjectName(work,projects){
    return projects.find(p=>p.path&&p.path===work.project)?.name||(work.project?folderName(work.project):"");
}
function sessionMatches(work,query,provider,projects){
    const available=provider==="all"||provider===work.provider||!!work.copies?.[provider];
    const searchable=[work.title,work.project,workProjectName(work,projects)].filter(Boolean).join(" ").toLowerCase();
    return available&&query.trim().toLowerCase().split(/\s+/).every(word=>searchable.includes(word));
}
function workCard(work,catalog=false){
    const id=work.session_id,ui=workUi.get(id)||{},to=work.provider==="claude"?"codex":"claude",name=workNames[to];
    const set=change=>{workUi.set(id,Object.assign(ui,change));render();};
    const press=(text,cls,key,fn)=>{const b=btn(text,cls,fn);b.dataset.agent="work-"+key+":"+id;return b;};
    const request=()=>({provider:work.provider,session_id:id,folder:ui.folder||work.project,lang:DeskI18n.language});
    const move=async()=>{
        if(ui.moving)return;
        const step=workStep(work,ui);
        if(step!=="move")return set({ask:step,error:"",result:null});
        set({ask:"",error:"",result:null,moving:true});
        try{const result=await api("/api/sessions/continue",request());set({moving:false,sure:false,result});}
        catch(e){set({moving:false,error:e.message,...(e.message.includes("Choose an existing")?{ask:"folder",folder:""}:{})});}
    };
    const read=async()=>{
        if(ui.reading)return;
        ui.reading=ui.open=true;ui.readError=false;
        try{const next=await api("/api/sessions/history",{provider:work.provider,session_id:id,before:ui.messages?ui.earlier:null});ui.reading=false;if(ui.open)set({messages:[...next.messages,...(ui.messages||[])],earlier:next.earlier});}
        catch(e){set({reading:false,readError:true});}
    };
    const who=role=>role==="user"?DeskI18n.t("Ты"):workNames[work.provider];
    const place=ui.folder||work.project,info=el("div","home-info"),folder=el("div","home-meta");
    if(place){const label=el("span","",DeskI18n.t("Папка: ")+folderName(place));label.title=place;put(folder,label," · ",press(DeskI18n.t("изменить"),"work-link","folder",()=>set({ask:ui.ask==="folder"?"":"folder"})));}
    const when=timeLabel(new Date(work.at*1000).toISOString());
    const source=work.provider==="claude"?"Claude Code":"Codex";
    const history=press(ui.open?DeskI18n.t("Скрыть переписку"):DeskI18n.t("Показать переписку"),"work-link","history",()=>ui.open?set({open:false,messages:null,scroll:null}):read());
    history.setAttribute("aria-expanded",String(!!ui.open));
    const projectName=workProjectName({...work,project:place},data.projects);
    const catalogMeta=el("div","home-meta session-meta");
    if(catalog&&projectName){
        const projectLabel=!work.both
            ?press(projectName,"work-link","folder",()=>set({ask:ui.ask==="folder"?"":"folder"}))
            :el("span","",projectName);
        if(!work.both)projectLabel.setAttribute("aria-label",DeskI18n.t("Изменить папку проекта")+" · "+projectName);
        projectLabel.title=ui.folder||work.project;
        catalogMeta.append(projectLabel," · ");
    }
    catalogMeta.append((work.both?DeskI18n.t("Последнее в ")+source:source)+" · "+when);
    put(info,el("strong","",work.title||DeskI18n.t("Без названия")),
        catalog&&work.both?el("span","session-both",DeskI18n.t("Есть в Claude и Codex")):null,
        catalog?catalogMeta:el("div","home-meta",(work.both?DeskI18n.t("Есть в Claude и Codex, последнее в ")+workNames[work.provider]:workNames[work.provider])+" · "+when),
        el("div","home-detail work-last",(work.last.role==="user"?DeskI18n.t("Ты")+": ":"")+work.last.text),
        work.limit?el("div","home-detail work-limit",(work.provider==="claude"?DeskI18n.t("Лимит Claude закончился. Вернётся "):DeskI18n.t("Лимит Codex закончился. Вернётся "))+timeLabel(new Date(work.limit*1000).toISOString())):null,
        !catalog&&place&&!work.both?folder:null,!catalog?put(el("div","home-meta"),history):null);

    let action=work.both?existingSessionActions(work):null;
    if(!work.both){
        action=press(ui.moving?DeskI18n.t("Открываем…"):DeskI18n.t("Продолжить в ")+name,"home-action","move",move);
        action.setAttribute("aria-disabled",String(!!ui.moving));
        action.setAttribute("aria-label",action.textContent+" · "+work.title);
    }
    const card=put(el("div","home-row work-card"+(catalog?" session-row":"")),catalog?symbol("projects"):null,info,
        catalog?put(el("div","session-row-actions"),history,action):action);
    const note=(...parts)=>{const box=put(el("div","work-note"),...parts);box.setAttribute("role","status");card.append(box);};
    if(!work.both&&ui.ask==="folder"){
        const known=[...new Set([place,...data.projects.map(p=>p.path),...(workList||[]).map(w=>w.project)].filter(Boolean))];
        const pick=choice("work_folder:"+id,[["",DeskI18n.t("Выбери папку")],...known.map(x=>[x,x]),["other",DeskI18n.t("Другая папка…")]],ui.other?"other":place||"");
        pick.dataset.agent="work-pick:"+id;pick.setAttribute("aria-label",DeskI18n.t("Папка проекта"));
        pick.onchange=()=>set(pick.value==="other"?{other:true}:{other:false,folder:pick.value,ask:pick.value&&place?"":"folder"});
        const path=input("work_path:"+id,ui.typed||"","/Users/…");path.dataset.agent="work-path:"+id;path.setAttribute("aria-label",DeskI18n.t("Полный путь к папке"));path.oninput=()=>{ui.typed=path.value;};
        note(el("p","",DeskI18n.t("Какая папка у этого проекта?")),put(el("div","work-actions"),pick,ui.other?path:null,
            press(DeskI18n.t("Продолжить в ")+name,"home-action","folder-go",()=>{if(ui.other){ui.folder=(ui.typed||"").trim();if(!ui.folder)return path.focus();}if(ui.folder||work.project)move();})));
    }
    if(!work.both&&ui.ask==="busy")note(el("p","",workNames[work.provider]+DeskI18n.t(" ещё работает в этой сессии. Если продолжить сейчас, оба смогут менять одни и те же файлы.")),
        put(el("div","work-actions"),press(DeskI18n.t("Подожду"),"home-action","wait",()=>set({ask:""})),press(DeskI18n.t("Всё равно продолжить"),"home-action","sure",()=>{ui.sure=true;move();})));
    if(ui.result){
        const link=el("a","home-history",DeskI18n.t("Открыть ")+name);link.href=ui.result.provider==="codex"?"codex://threads/"+ui.result.session_id:"claude://resume?session="+ui.result.session_id;
        note(el("p","",(ui.result.opened?DeskI18n.t("Открыто в ")+name+". ":DeskI18n.t("Сессия готова, но приложение не открылось. "))
            +(ui.result.rules?DeskI18n.t("Напиши там «прочитай CLAUDE.md и продолжай»: сам Codex этот файл не читает."):DeskI18n.t("Напиши там «продолжай»."))
            +" "+DeskI18n.t("После этого переписку получит ")+workOwners[to]+"."),link);
    }
    if(!work.both&&ui.error)note(el("p","home-error",workReasons.find(([part])=>ui.error.includes(part))?.[1]||DeskI18n.t("Не получилось. Исходная сессия не изменилась.")),
        ui.ask==="folder"?null:put(el("div","work-actions"),press(DeskI18n.t("Попробовать снова"),"home-action","retry",move),place?press(DeskI18n.t("Скопировать описание"),"home-action","copy",async()=>{
            try{
                // Safari allows copying only when the text is promised during the press itself.
                const text=api("/api/sessions/brief",request()).then(x=>new Blob([x.text],{type:"text/plain"}));
                await navigator.clipboard.write([new ClipboardItem({"text/plain":text})]);toast(DeskI18n.t("Описание скопировано. Вставь его в новую сессию."));}
            catch(e){toast(DeskI18n.t("Не удалось скопировать описание."),true);}
        }):null));
    if(ui.open){
        const box=el("div","work-history");
        box.tabIndex=0;box.setAttribute("aria-label",DeskI18n.t("Переписка"));
        if(ui.readError)put(box,el("p","home-error",DeskI18n.t("Не удалось прочитать переписку.")),press(DeskI18n.t("Попробовать снова"),"work-link","read-again",read));
        else if(!ui.messages)box.append(el("p","mini",DeskI18n.t("Загрузка…")));
        if(ui.earlier)box.append(press(DeskI18n.t("Показать раньше")+" · "+ui.earlier,"work-link","earlier",read));
        for(const m of ui.messages||[])box.append(put(el("div","work-message"),el("strong","",who(m.role)),el("p","",m.text)));
        card.append(box);
        // Kept as the distance from the end, so older messages can be added above.
        if(ui.messages)requestAnimationFrame(()=>{box.scrollTop=box.scrollHeight-box.clientHeight-(ui.scroll||0);box.onscroll=()=>{ui.scroll=box.scrollHeight-box.clientHeight-box.scrollTop;};});
    }
    return card;
}
function sessions(){
    const root=put(el("section","page-stack sessions-page"),el("h1","page-title",DeskI18n.t("Сессии")));
    if(!data.workspace?.monitors?.claude&&!data.workspace?.monitors?.codex)return put(root,monitorOff());

    const filter=input("session_query",workQuery,DeskI18n.t("Найти по названию или проекту"));
    filter.type="search";
    filter.setAttribute("aria-label",filter.placeholder);
    const providers=el("div","session-providers");
    providers.setAttribute("role","group");
    providers.setAttribute("aria-label",DeskI18n.t("Провайдер"));
    for(const [id,label] of [["all",DeskI18n.t("Все")],["claude","Claude"],["codex","Codex"]]){
        const toggle=btn(label,"session-provider",()=>{
            workProvider=id;
            for(const button of providers.children)button.setAttribute("aria-pressed",String(button===toggle));
            update();
        });
        toggle.dataset.agent="sessions-filter:"+id;
        toggle.setAttribute("aria-pressed",String(workProvider===id));
        providers.append(toggle);
    }
    const results=el("div","session-results"),count=el("h2");
    count.setAttribute("aria-live","polite");
    const list=el("div","session-list");
    function update(){
        const works=(workList||[]).filter(work=>sessionMatches(work,workQuery,workProvider,data.projects));
        count.textContent=workQuery.trim()||workProvider!=="all"
            ?DeskI18n.t("Результаты: ")+works.length:DeskI18n.t("Недавние сессии");
        count.hidden=!workList;
        if(!workList||!works.length){
            const message=!workList?(workError?DeskI18n.t("Не удалось обновить список сессий."):DeskI18n.t("Загружаем сессии…"))
                :workList.length?DeskI18n.t("Ничего не найдено."):DeskI18n.t("Нет обнаруженных сессий");
            list.replaceChildren(el("p","empty",message));
            return;
        }
        list.replaceChildren(...works.map(work=>workCard(work,true)));
    }
    filter.oninput=()=>{workQuery=filter.value;update();};
    update();
    put(root,put(el("div","session-toolbar"),filter,providers));
    if(workError&&workList)root.append(el("p","warn-box",DeskI18n.t("Не удалось обновить список сессий.")));
    const note=el("p","sub",DeskI18n.t("Продолжение открывает копию. Исходная сессия сохраняется. Переписка отправится только после первого сообщения в другом приложении."));
    put(root,put(results,count,workList?.length?note:null,list));
    const monitor=el("a","home-history",DeskI18n.t("Мониторинг сессий"));
    monitor.href="#session-monitor";
    return put(root,monitor);
}
function worksBlock(liveRows){
    const section=put(el("section","home-group"),el("h2","",DeskI18n.t("Твои сессии Claude и Codex")));
    const works=(workList||[]).slice(0,3);
    section.dataset.state="outside";
    if(workError)section.append(el("p","mini",DeskI18n.t("Не удалось обновить список сессий.")));
    put(section,...liveBesideWorks(liveRows,works).map(x=>homeRow(x)),...works.map(work=>workCard(work)));
    if(workList?.length>3){
        const more=el("a","home-history",DeskI18n.t("Все сессии")+" · "+workList.length);
        more.href="#sessions";
        section.append(more);
    }
    return section;
}
function monitorOff(){
    return put(el("div","home-line"),el("span","",DeskI18n.t("Сессии вне Agentenda не показываются")),btn(DeskI18n.t("Включить"),"home-action",()=>{
        go("settings");const panel=$("#monitor-settings");panel.scrollIntoView({block:"center"});panel.querySelector("input").focus({preventScroll:true});
    }));
}
function homeStart(){
    const box=el("section","home-start");
    if(!data.projects.length)return put(box,el("strong","",DeskI18n.t("Добавь проект, чтобы поручить первую задачу.")),btn(DeskI18n.t("Добавить проект"),"primary",()=>go("projects")));
    const goal=el("textarea");goal.id="start-goal";goal.dataset.agent="start-goal";goal.maxLength=1200;goal.rows=3;goal.value=startDraft.goal;goal.placeholder=DeskI18n.t("Например: добавь восстановление подписки и проверь ошибки");
    const label=el("label","",DeskI18n.t("Что нужно сделать?"));label.htmlFor=goal.id;
    const error=el("p","home-error");error.id="start-error";error.setAttribute("aria-live","polite");goal.setAttribute("aria-describedby",error.id);
    goal.oninput=()=>{startDraft.goal=goal.value;error.textContent="";};
    const p=choice("start_project",data.projects.map(x=>[x.id,x.name]),project(startDraft.project)?startDraft.project:data.projects[0].id);
    p.setAttribute("aria-label",DeskI18n.t("Проект"));p.onchange=()=>{startDraft.project=p.value;};
    const worker=workerSelect(workerFields(startDraft.worker));
    worker.name="start_worker";worker.setAttribute("aria-label",DeskI18n.t("Кто выполнит"));worker.onchange=()=>{startDraft.worker=worker.value;};
    // The ordinary window does the work, so its checks and errors stay in one place.
    const plan=btn(DeskI18n.t("Показать план"),"primary",()=>{
        if(!goal.value.trim()){error.textContent=DeskI18n.t("Напиши, что нужно сделать.");goal.focus();return;}
        createPlan(p.value,{goal:goal.value,...workerFields(worker.value)});$("#modal-form").requestSubmit();
    });
    return put(box,label,goal,error,put(el("div","home-start-row"),p,worker,plan),el("p","mini",DeskI18n.t("Без твоего согласия ничего не запустится.")));
}
function live(){
    if(location.hash==="#graph"||revealTeam||location.hash==="#session-monitor")return sessionDashboard();
    const root=el("section","home-board");
    const clock=el("span","mini");clock.id="live-checked";
    const sessions=el("a","home-history",DeskI18n.t("Все сессии"));sessions.href="#sessions";
    root.append(put(el("div","home-top"),el("h1","home-heading",DeskI18n.t("Работа сейчас")),put(el("div","home-tools"),clock,sessions)));
    const items=homeTasks();
    if(liveError||managedError)for(const item of items)if(item.stale)item.details.unshift(DeskI18n.t("Снимок устарел"));
    const groups=[
        ["attention",DeskI18n.t("Нужно твоё решение")],
        ["failed",DeskI18n.t("Остановлено")],
        ["active",DeskI18n.t("В работе")],
        ["outside",DeskI18n.t("Запущено вне Agentenda")],
        ["done",DeskI18n.t("Завершено")]
    ];
    if(liveError||managedError)root.append(el("p","warn-box",DeskI18n.t("Снимок устарел")));
    if(managedReading?.truncated||liveReport?.limited)root.append(el("p","mini",DeskI18n.t("Список может быть неполным")));
    if(!liveReport||!managedReading)root.append(el("p","mini",DeskI18n.t("Загрузка задач…")));
    else if(!items.some(x=>!x.outside&&x.state!=="done"))root.append(homeStart());
    let main=true;   // one bright button on the screen
    for(const [state,label] of groups){
        if(state==="outside"&&liveReport&&!liveReport.claude_enabled&&!liveReport.codex_enabled)root.append(monitorOff());
        const rows=items.filter(x=>homeGroup(x)===state).sort((a,b)=>!!b.flow-!!a.flow);
        if(state==="outside"&&(rows.length||workList?.length||workError)){root.append(worksBlock(rows));continue;}
        if(!rows.length)continue;
        const section=el("section","home-group"),list=rows.map((item,i)=>homeRow(item,!i&&(main||state!=="failed")));
        section.dataset.state=state;
        if(main&&rows[0].flow&&["attention","failed"].includes(state)){list[0].querySelector(".home-action").classList.add("home-main");main=false;}
        if(state==="done")root.append(put(fold(label+" · "+rows.length,"home-done"),put(section,...list)));
        else root.append(put(section,el("h2","",label),...list));
        if(state==="active"&&rows[0].flow&&noticesOffered()){
            const ask=btn(DeskI18n.t("Сообщить, когда закончится"),"work-link",()=>setNotices(true));
            ask.dataset.agent="notices-on";section.append(ask);
        }
    }
    if(liveReport)clock.textContent=DeskI18n.t("Обновлено в ")+currentTime(liveReport.checked_at);
    return root;
}

function sessionDashboard(){
    const root=el("div","live-dashboard"),r=liveReport;
    const head=put(el("div","dashboard-heading"),put(el("div"),el("h1","page-title",DeskI18n.t("Работа сейчас")),el("p","sub",DeskI18n.t("Сводка по всем проектам и провайдерам"))),put(el("div","dashboard-heading-actions"),put(el("div","live-connection"+(liveError?" stale":r&&!r.claude_enabled&&!r.codex_enabled?" disabled":"")),el("span","pulse-dot"),el("span","",liveError?DeskI18n.t("Снимок устарел"):r&&!r.claude_enabled&&!r.codex_enabled?DeskI18n.t("Внешнее наблюдение выключено"):DeskI18n.t("Автообновление")),el("span","live-muted",r?DeskI18n.t("Обновлено в ")+currentTime(r.checked_at):DeskI18n.t("Подключение…"))),r&&!liveError&&!r.claude_enabled&&!r.codex_enabled?btn(DeskI18n.t("Настроить"),"secondary",()=>go("settings")):btn(DeskI18n.t("↻ Обновить"),"secondary",loadLive)));
    head.querySelector(".live-connection .live-muted").id="live-checked";root.append(head);
    if(liveError)root.append(el("div","warn-box",DeskI18n.t("Не удалось обновить статусы: ")+liveError));
    if(!r)return put(root,managedLivePanel(),el("div","empty",DeskI18n.t("Загружаем данные о внешних сессиях…")));
    if(location.hash==="#graph")return orbitWorkspace(r);
    if(!r.claude_enabled&&!r.codex_enabled&&!liveError){
        head.querySelector(".dashboard-heading-actions button")?.remove();
        head.querySelector(".sub").remove();
        liveProject=liveProvider="all";
        root.append(managedLivePanel(),monitorSetup(),currentAgentsPanel(lifecycleReading));
        if((systemReading||r.system)?.enabled===true)root.append(systemPanel(systemReading||r.system));
        const links=el("div","desk-links");
        const shortcuts=[
            ["projects",DeskI18n.t("Проекты"),DeskI18n.t("Добавить проект"),data.projects,()=>addWorkspaceFolder(true)],
            ["session",DeskI18n.t("Процессы"),DeskI18n.t("Начать процесс"),data.runs,()=>createPlan()],
            ["agents",DeskI18n.t("Агенты"),DeskI18n.t("Каталог агентов"),data.agents,()=>go("agents")]
        ];
        for(const [icon,label,empty,items,start] of shortcuts){
            const target=icon==="session"?"overview":icon;
            const link=btn("","desk-link",items.length?()=>go(target):start);
            links.append(put(link,symbol(icon),el("span","",items.length?label:empty),
                items.length?el("strong","",String(items.length)):null));
        }
        root.append(links);
        return root;
    }
    const projectChoices=new Map(data.projects.map(p=>[p.id,p.name]));for(const p of r.projects)projectChoices.set(p.project_id,p.name);for(const j of managedReading?.jobs||[])if(j.project_id&&!projectChoices.has(j.project_id))projectChoices.set(j.project_id,j.project_name);
    if(liveProject!=="all"&&!projectChoices.has(liveProject))liveProject="all";
    const scoped=r.projects.flatMap(p=>p.sessions.map(s=>({p,s}))).filter(({p,s})=>
        (liveProject==="all"||p.project_id===liveProject)&&(liveProvider==="all"||s.provider===liveProvider));
    const sessions=scoped.map(({s})=>s);
    const needsReview=s=>isLiveAttention(s)||isLiveCheck(s);
    const attention=sessions.filter(isLiveAttention).length,check=sessions.filter(isLiveCheck).length;
    const unresolved=sessions.filter(isLiveRelevant).flatMap(s=>s.agents).filter(a=>!agentTerminal(a)).length;
    const review=statLive(DeskI18n.t("Проверить →"),attention+check,DeskI18n.t("Внимание: ")+attention+DeskI18n.t(" · неясно: ")+check,"attention","attention");
    const jump=btn("","review-link",()=>{
        liveScope="check";render();
        const target=$(".segment.selected");
        target.focus({preventScroll:true});
        target.scrollIntoView({block:"center"});
    });
    jump.setAttribute("aria-label",DeskI18n.t("Проверить сессии с текущими фильтрами: ")+(attention+check));
    review.append(jump);
    const stats=put(el("div","live-kpi-strip"),review);
    let missingSource=false;
    function sourceMetric(name,enabled,available,match,note,kind,icon){
        if(liveProvider!=="all"&&liveProvider!==name)return;
        const count=sessions.filter(s=>s.provider===name&&match(s)).length;
        if(enabled&&!available)missingSource=true;
        const metric=statLive(name,enabled&&available?count:"—",
            !enabled?DeskI18n.t("Выключен"):!available?DeskI18n.t("Данные недоступны"):liveError?DeskI18n.t("Снимок"):note,
            enabled&&available&&!liveError?kind:"",icon);
        if(!enabled||!available){
            const configure=btn("","review-link",()=>{
                go("settings");
                const panel=$("#monitor-settings");
                panel.scrollIntoView({block:"center"});
                panel.querySelector('input[aria-label='+JSON.stringify(DeskI18n.t('Наблюдение за ')+name)+']')?.focus({preventScroll:true});
            });
            configure.setAttribute("aria-label",DeskI18n.t("Настроить наблюдение за ")+name);
            metric.querySelector(".live-kpi-label").append(" ↗");
            metric.append(configure);
        }
        stats.append(metric);
    }
    sourceMetric("Claude Code",r.claude_enabled,r.claude_available,isLiveWorking,DeskI18n.t("Активные процессы"),"working","session");
    sourceMetric("Codex",r.codex_enabled,r.codex_supported,isLiveRecorded,DeskI18n.t("Недавние записи"),"","projects");
    stats.append(statLive(DeskI18n.t("Субагенты"),unresolved,DeskI18n.t("Без финального статуса"),"","agents"));
    if(liveProvider!=="all")stats.classList.add("one-provider");
    const subtitle=head.querySelector(".sub");
    if(subtitle&&(liveProvider!=="all"||liveProject!=="all"))subtitle.textContent=DeskI18n.t("Сводка с учётом выбранных фильтров");
    const filters=el("div","live-toolbar"),segments=el("div","segmented");
    for(const [key,title,count] of [["current",DeskI18n.t("Текущие"),scoped.filter(({s})=>isLiveRelevant(s)).length],["check",DeskI18n.t("Проверить"),scoped.filter(({s})=>needsReview(s)).length],["all",DeskI18n.t("Все"),scoped.length]]){
        const button=btn(title+" · "+count,"segment"+(liveScope===key?" selected":""),()=>{liveScope=key;render();});button.dataset.scope=key;button.setAttribute("aria-pressed",String(liveScope===key));segments.append(button);
    }
    filters.append(el("strong","",DeskI18n.t("Фильтры")));
    const selector=choice("live_project",[["all",DeskI18n.t("Все проекты")],...projectChoices],liveProject);
    selector.setAttribute("aria-label",DeskI18n.t("Фильтр по проекту"));selector.onchange=()=>{liveProject=selector.value;render();};filters.append(selector);
    const provider=choice("live_provider",[["all",DeskI18n.t("Все провайдеры")],["Claude Code","Claude Code"],["Codex","Codex"],["Local",DeskI18n.t("Локально")]],liveProvider);provider.setAttribute("aria-label",DeskI18n.t("Фильтр по провайдеру"));provider.onchange=()=>{liveProvider=provider.value;render();};filters.append(provider);
    if(liveProject!=="all"||liveProvider!=="all")filters.append(btn(DeskI18n.t("Сбросить"),"small-btn",()=>{liveProject="all";liveProvider="all";render();}));
    root.append(filters,managedLivePanel());
    const tree=fold(DeskI18n.t("Активность внешних агентов"),"agent-signals",true);
    tree.classList.add("agent-signals");
    root.append(put(tree,currentAgentsPanel(lifecycleReading)));
    root.append(put(el("div","live-list-header"),el("h2","",DeskI18n.t("Внешние сессии")),segments));
    if(missingSource)root.append(el("div","warn-box",DeskI18n.t("Не все источники доступны. Отсутствие сессии не доказывает отсутствие работы.")));
    if(r.limited)root.append(el("div","warn-box",DeskI18n.t("Достигнут предел проверки; список может быть неполным.")));
    const visible=scoped.filter(({s})=>liveScope==="all"||(liveScope==="check"?needsReview(s):isLiveRelevant(s)));
    visible.sort((a,b)=>Number(isLiveAttention(b.s))-Number(isLiveAttention(a.s))||Number(isLiveWorking(b.s))-Number(isLiveWorking(a.s))||Number(isLiveRecorded(b.s))-Number(isLiveRecorded(a.s))||String(b.s.updated_at).localeCompare(String(a.s.updated_at)));
    const list=el("div","live-list");
    if(!visible.length&&!scoped.length&&(liveProject!=="all"||liveProvider!=="all")&&(r.claude_enabled||r.codex_enabled))list.append(put(el("div","live-empty"),el("div","empty-icon","⌕"),el("h2","",DeskI18n.t("Нет сессий по выбранным фильтрам")),el("p","sub",DeskI18n.t("Проверь проект, провайдера или включи все сохраненные сессии.")),btn(DeskI18n.t("Сбросить фильтры"),"secondary",()=>{liveProject="all";liveProvider="all";render();})));
    else if(!visible.length)list.append(put(el("div","live-empty"),el("div","empty-icon","✓"),el("h2","",!r.claude_enabled&&!r.codex_enabled?DeskI18n.t("Наблюдение выключено"):liveScope==="all"?DeskI18n.t("Нет обнаруженных сессий"):liveScope==="check"?DeskI18n.t("Нет сессий для проверки"):DeskI18n.t("Нет подтвержденной текущей работы")),el("p","sub",!r.claude_enabled&&!r.codex_enabled?DeskI18n.t("Выбери провайдера в настройках, чтобы наблюдать за его сессиями."):liveScope==="all"?DeskI18n.t("Для выбранного проекта нет записей включенного провайдера."):liveScope==="check"?DeskI18n.t("В доступных метаданных нет устаревших статусов."):DeskI18n.t("Активные процессы и свежие записи появятся здесь. История не доказывает текущее выполнение.")),!r.claude_enabled&&!r.codex_enabled?btn(DeskI18n.t("Настроить провайдеры"),"secondary",()=>go("settings")):scoped.length&&liveScope!=="all"?btn(DeskI18n.t("Посмотреть все сессии"),"secondary",()=>{liveScope="all";render();}):null));
    else for(const {p,s} of visible)list.append(liveSession(p,s));
    root.append(list);
    if(revealTeam){
        revealTeam=false;
        const team=list.querySelector(".crew-grid");
        if(team){
            team.closest("details").open=true;
            requestAnimationFrame(()=>team.scrollIntoView({block:"start"}));
        }
    }
    if((systemReading||r.system)?.enabled===true)root.append(systemPanel(systemReading||r.system));
    const footer=put(el("div","live-source"),put(el("div"),statusDot(r.claude_available?DeskI18n.t("Claude Code · метаданные"):r.claude_enabled?DeskI18n.t("Claude Code · данные недоступны"):DeskI18n.t("Claude Code · выключен"),r.claude_available?"working":"idle"),el("span","live-muted",DeskI18n.t("PID и время запуска сверяются локально. Статус работы сообщает Claude."))),put(el("div"),statusDot(r.codex_supported?DeskI18n.t("Codex · метаданные"):r.codex_enabled?DeskI18n.t("Codex · данные недоступны"):DeskI18n.t("Codex · выключен"),r.codex_supported?"working":"idle"),el("span","live-muted",DeskI18n.t("Время хода и событий; реальное выполнение не подтверждено."))));
    root.append(put(fold(DeskI18n.t("Диагностика подключения и статусов"),"status-help"),stats,footer));return root;
}
// Restore only controls with stable identities. Row positions can change during polling.
// Browsers drop a click when its target is replaced between press and release.
let viewPressed=false,viewPending=false,viewTimer=0;
function flushView(){
    viewPressed=false;
    if(!viewPending||$("#modal").open)return;
    // Never redraw a field in use; clearing the fingerprints makes the next poll do it.
    if(document.activeElement?.matches("#content input,#content select,#content textarea")){stateFingerprint=lastLiveFingerprint="";return;}
    viewPending=false;render();
}
document.addEventListener("pointerdown",e=>{if(e.button===0&&!e.target.closest?.("select")){clearTimeout(viewTimer);viewPressed=true;}},true);
document.addEventListener("click",()=>{viewPressed=false;},true);
// On touch screens the click arrives slightly after the pointer is released.
for(const type of ["pointerup","pointercancel","contextmenu"])document.addEventListener(type,()=>{clearTimeout(viewTimer);viewTimer=setTimeout(flushView,100);},true);
$("#modal").addEventListener("close",flushView);
function replaceView(previous,next){
    if(viewPressed){viewPending=true;return;}
    const active=document.activeElement;
    let replacement;
    if(active&&previous.contains(active)){
        if(active.matches("summary")&&active.parentElement.dataset.key){
            replacement=Array.from(next.querySelectorAll("details[data-key] > summary"))
                .find(item=>item.parentElement.dataset.key===active.parentElement.dataset.key);
        }else if(active.matches("select[name],input[name]")){
            replacement=next.querySelector(active.localName+'[name="'+CSS.escape(active.name)+'"]');
        }else if(active.dataset.agent){
            replacement=next.querySelector('[data-agent="'+CSS.escape(active.dataset.agent)+'"]');
        }else if(active.dataset.scope){
            replacement=next.querySelector('[data-scope="'+CSS.escape(active.dataset.scope)+'"]');
        }else if(active.matches(".dashboard-heading-actions button")){
            replacement=next.querySelector(".dashboard-heading-actions button");
        }
    }
    previous.replaceWith(next);
    if(!replacement)return;
    replacement.focus({preventScroll:true});
    if(active.selectionStart!=null)replacement.setSelectionRange(active.selectionStart,active.selectionEnd);
}
function render(){if(!data)return;const content=$("#content");const views={overview,agents,projects,workflows,activity,live,settings,sessions,review,launch};replaceView(content.firstElementChild,views[page]());}
let revealTeam=false;
function requestedPage(){
    if(graphRunId()){revealTeam=false;runGraphError="";runGraphData=null;return "activity";}
    if(location.hash==="#session-monitor"){revealTeam=false;return "live";}
    if(location.hash==="#graph"){
        revealTeam=false;orbitSession=history.state?.session||"";
        return "live";
    }
    revealTeam=["#team","#timeline"].includes(location.hash);
    if(revealTeam){liveScope="all";liveProvider=liveProject="all";return "live";}
    const [target,query]=location.hash.slice(1).split("?");
    if(target==="overview"&&query){const run=new URLSearchParams(query).get("run");if(data.runs.some(r=>r.id===run))activeRun=run;}
    return Object.hasOwn(labels,target)?target:(data.workspace?.initialized?"live":"settings");
}
window.addEventListener("popstate",()=>{
    if(!data)return;
    document.querySelector(".agent-drawer")?.close();
    closeModal();
    go(requestedPage(),{fromHistory:true});
});
refresh().then(()=>go(requestedPage(),{fromHistory:true})).catch(e=>{$("#content").replaceChildren(el("div","placeholder",DeskI18n.t("Не удалось загрузить: ")+e.message));});

setInterval(()=>{if(data&&!$("#modal").open&&page==="overview"&&(data.runs.some(r=>r.provider_auto?.state==="active")||[...(data.execution_jobs||[]),...(data.local_jobs||[]),...(data.provider_jobs||[]),...(data.worktree_bindings||[])].some(j=>["queued","running","cancelling","preparing"].includes(j.status))))refresh({passive:true}).catch(()=>{});},1500);

setInterval(()=>{if(page==="live"&&!$("#modal").open)loadLive();},5000);
setInterval(loadManagedLive,2000);
setInterval(loadWorks,10000);setTimeout(loadWorks,500);
setInterval(loadHistory,15000);

setInterval(()=>{if(data&&["projects","overview","live"].includes(page)&&!$("#modal").open)refresh({passive:true}).catch(()=>{});},10000);

async function loadSystem(){if(systemLoading||page!=="live"||$("#modal").open||data?.workspace?.system_monitor!==true)return;systemLoading=true;try{const next=await api("/api/system");if(!systemReading||next.enabled!==systemReading.enabled||String(next.checked_at)>=String(systemReading.checked_at)){systemReading=next;paintSystem();}}catch(e){if(systemReading){systemReading={...systemReading,stale:true};paintSystem();}}finally{systemLoading=false;}}
setInterval(loadSystem,2000);

window.addEventListener("focus",loadSystem);document.addEventListener("visibilitychange",()=>{if(document.visibilityState==="visible")loadSystem();});

// Search the current workspace snapshot without sending queries to the server.
function openDeskSearch(){
    if(!data||document.querySelector("dialog[open]"))return;
    const dialog=el("dialog","desk-search-dialog");
    dialog.setAttribute("aria-label",DeskI18n.t("Быстрый поиск"));
    const query=input("desk-query","",DeskI18n.t("Раздел, проект, процесс или агент"));
    query.setAttribute("aria-label",DeskI18n.t("Поиск по рабочему пространству"));
    query.autocomplete="off";
    const list=el("div","desk-results");
    const entries=[];
    function add(label,group,open){entries.push({label,group,open});}
    for(const [id,title] of Object.entries(labels))if(!["review","launch"].includes(id))add(title,DeskI18n.t("Раздел"),()=>go(id));
    for(const p of data.projects)add(p.name,DeskI18n.t("Проект"),()=>{
        projectFilter="";
        go("projects");
        const row=Array.from(document.querySelectorAll(".project-row")).find(c=>c.dataset.project===String(p.id));
        row?.querySelector(".project-open").focus({preventScroll:true});
        row?.scrollIntoView({block:"center"});
    });
    for(const run of data.runs)add(run.title,DeskI18n.t("Процесс"),()=>{activeRun=run.id;go("overview");});
    for(const name of new Set(data.agents.map(a=>a.name)))add(name,DeskI18n.t("Агент"),()=>{
        searchText=name;providerFilter=scopeFilter="all";effectiveProject="";go("agents");
        $(".role-catalog input")?.focus();
    });
    function update(){
        const term=query.value.trim().toLowerCase();
        list.replaceChildren();
        for(const entry of entries){
            if(!entry.label.toLowerCase().includes(term))continue;
            const result=btn("","desk-result",()=>{dialog.close();entry.open();});
            list.append(put(result,el("span","",entry.label),el("small","",entry.group)));
        }
        if(!list.childElementCount)list.append(el("p","empty",DeskI18n.t("Ничего не найдено")));
        list.scrollTop=0;
    }
    query.oninput=update;
    dialog.onkeydown=e=>{
        if(e.key==="Enter"&&e.target===query){e.preventDefault();list.querySelector("button")?.click();}
        if(!["ArrowUp","ArrowDown"].includes(e.key))return;
        e.preventDefault();
        const controls=[query,...list.querySelectorAll("button")];
        const index=controls.indexOf(e.target)+(e.key==="ArrowDown"?1:-1);
        controls[(index+controls.length)%controls.length].focus();
    };
    dialog.onclose=()=>dialog.remove();
    dialog.onclick=e=>{if(e.target===dialog)dialog.close();};
    dialog.append(put(el("div","search-heading"),query,btn("Esc","small-btn",()=>dialog.close())),list);
    document.body.append(dialog);
    update();
    dialog.showModal();
}
$("#desk-search")?.addEventListener("click",openDeskSearch);
document.addEventListener("keydown",event=>{
    if((event.metaKey||event.ctrlKey)&&event.code==="KeyK"&&!event.altKey){
        event.preventDefault();
        openDeskSearch();
    }
});

let orbitSession="";
const cameras=new Map();
function openOrbit(s){
    orbitSession=s.session_id;
    history.pushState({session:orbitSession},"","#graph");
    go(requestedPage(),{fromHistory:true});
}
function mainAgent(s){
    const panel=el("dialog","agent-drawer");
    const dismiss=btn("×","drawer-close",()=>panel.close());
    dismiss.setAttribute("aria-label",DeskI18n.t("Закрыть"));
    panel.setAttribute("aria-label",DeskI18n.t("Главный агент"));
    const info=el("dl","drawer-info");
    for(const [label,value] of [[DeskI18n.t("Модель"),s.model!=="unknown"&&s.model],[DeskI18n.t("Субагенты"),String(s.agents.length)],[DeskI18n.t("Начало сессии"),timeLabel(s.started_at)],[DeskI18n.t("Сигнал"),timeLabel(s.evidence_at||s.updated_at)]])
        if(value)info.append(el("dt","",label),el("dd","",value));
    panel.append(put(el("div","drawer-bar"),el("span","",DeskI18n.t("Главный агент")),dismiss),
        put(el("div","drawer-body"),agentSeal(s.session_id),el("h2","",s.provider),el("p","drawer-task",s.title),info,
            el("p","mini",DeskI18n.t("Статус при открытии · ")+(liveError?DeskI18n.t("Нет свежих данных"):liveStatuses[s.provider_status]||DeskI18n.t("Нет данных")))),
        btn(DeskI18n.t("Открыть команду"),"secondary",()=>{panel.close();leaveOrbit(s,"cards");}));
    panel.onclose=()=>panel.remove();
    panel.onclick=e=>{if(e.target===panel&&e.clientX<panel.getBoundingClientRect().left)panel.close();};
    document.body.append(panel);panel.showModal();
}
function leaveOrbit(s,mode){
    detailPreferences.set("layout:"+s.session_id,mode);
    detailPreferences.set(s.session_id+":agents",true);
    liveScope="all";liveProvider=liveProject="all";
    history.pushState({},"","#session-monitor");
    go("live",{fromHistory:true});
    const target=Array.from(document.querySelectorAll(".crew-grid")).find(t=>t.dataset.session===s.session_id);
    target?.scrollIntoView({block:"start"});
}
function adaptiveChart(jobs){
    const fmt=n=>Number.isInteger(n)?n.toLocaleString("ru-RU"):"—";
    const tokens=j=>j.tokens.input_tokens+j.tokens.output_tokens;
    const sum=items=>items.reduce((n,j)=>n+tokens(j),0);
    const chart=el("div","adaptive-chart");
    const parents=new Set(jobs.map(j=>j.escalated_from).filter(Boolean));
    const finals=jobs.filter(j=>!parents.has(j.id)&&j.checks);
    const score=items=>items.reduce((n,j)=>n+j.checks.filter(Boolean).length,0);
    const summary=el("div","adaptive-summary");
    for(const [text,value] of [[DeskI18n.t("Токены"),fmt(sum(jobs))],[DeskI18n.t("Проверки"),score(finals)+" / "+finals.reduce((n,j)=>n+j.checks.length,0)],[DeskI18n.t("Вызовы"),jobs.length+" / "+jobs[0].call_budget]]){
        summary.append(put(el("div"),el("span","",text),el("strong","",value)));
    }
    chart.append(summary);
    const levels=[["simple",DeskI18n.t("Простая")],["medium",DeskI18n.t("Средняя")],["complex",DeskI18n.t("Сложная")]];
    for(const [level,title] of levels){
        const group=jobs.filter(j=>j.adaptive===level).sort((a,b)=>Number(!!a.escalated_from)-Number(!!b.escalated_from));
        if(!group.length)continue;
        const section=el("section","adaptive-step");
        section.append(put(el("div","adaptive-step-title"),el("strong","",group[0].task_title),el("span","",title),el("b","",fmt(sum(group)))));
        const path=el("div","adaptive-path");
        for(const j of group){
            if(j.escalated_from&&group.some(p=>p.id===j.escalated_from)){
                const arrow=el("span","adaptive-arrow","→");
                arrow.title=DeskI18n.t("Передача после ошибки проверки");path.append(arrow);
            }
            const card=btn("","adaptive-job",()=>openManaged(j));
            const passed=j.checks?.filter(Boolean).length;
            const label=j.model==="gpt-6-luna"?"GPT-6 Luna":j.model==="gpt-6.3-astra"?"GPT-6.3 Astra":j.model;
            card.dataset.agent="adaptive-"+j.id;
            const grade=el("b",passed===j.checks?.length?"pass":"partial",j.checks?passed+"/"+j.checks.length:managedLabels[j.status]?.[0]||j.status);
            card.append(put(el("div","bench-score"),el("strong","",label),grade),
                put(el("div","adaptive-usage"),el("b","",fmt(tokens(j))),el("span","",DeskI18n.t("токенов"))),
                el("span","",DeskI18n.t("Вход")+" "+fmt(j.tokens.input_tokens)+" · "+DeskI18n.t("Выход")+" "+fmt(j.tokens.output_tokens)));
            if(j.answer_value!=null)card.append(el("strong","answer-value","tokens = "+fmt(j.answer_value)));
            card.title=DeskI18n.t("из них в кэше")+" "+fmt(j.tokens.cached_input_tokens);
            path.append(card);
        }
        section.append(path);
        if(group.some(j=>j.escalated_from))section.append(el("p","bench-hint",DeskI18n.t("Передача после ошибки проверки")+" · "+DeskI18n.t("Расход обеих попыток включён")));
        chart.append(section);
    }
    return chart;
}

function benchmarkChart(jobs){
    const fmt=n=>Number.isInteger(n)?n.toLocaleString("ru-RU"):"—";
    const total=j=>j.tokens.input_tokens+j.tokens.output_tokens;
    const cases=[
        ["buttons",DeskI18n.t("Простая"),DeskI18n.t("Три строки и точность каждого перевода")],
        ["events",DeskI18n.t("Средняя"),DeskI18n.t("Формат JSON, 2 успеха, 160 токенов, 2 ошибки")],
        ["assignment",DeskI18n.t("Сложная"),DeskI18n.t("Назначения, ограничения, расчёт стоимости, оптимум 19 и формат")]
    ];
    const models=[["gpt-6-luna","GPT-6 Luna"],["gpt-6.3-astra","GPT-6.3 Astra"]];
    const chart=el("section","bench-chart");
    const scale=Math.max(1,...jobs.map(total).filter(Number.isInteger));
    const summaries=el("div","bench-pair");
    for(const [model,label] of models){
        const group=jobs.filter(j=>j.model===model);
        const done=group.filter(j=>j.checks);
        const score=done.reduce((sum,j)=>sum+j.checks.filter(Boolean).length,0);
        const value=group.length===3?group.reduce((sum,j)=>sum+total(j),0):null;
        summaries.append(put(el("div","bench-summary"),el("b","",label),el("strong","",fmt(value)),
            el("span","",DeskI18n.t("токенов")+" · "+score+"/"+(done.length*4||"—")+" "+DeskI18n.t("проверок"))));
    }
    chart.append(summaries);
    for(const [key,difficulty,hint] of cases){
        const pair=jobs.filter(j=>j.benchmark===key);
        if(!pair.length)continue;
        chart.append(put(el("div","bench-title"),el("strong","",pair[0].task_title),el("span","",difficulty)));
        const row=el("div","bench-pair");
        for(const [model,label] of models){
            const j=pair.find(x=>x.model===model);
            if(!j){row.append(el("span","","—"));continue;}
            const t=j.tokens,score=j.checks?.filter(Boolean).length;
            const card=btn("","bench-result",()=>openManaged(j));
            const meter=el("div","bench-meter"),bar=el("div");
            bar.style.width=(Number.isInteger(total(j))?total(j)/scale*100:0)+"%";meter.append(bar);
            const grade=el("b",score===4?"pass":"partial",j.checks?score+"/4":managedLabels[j.status]?.[0]||j.status);
            card.append(put(el("div","bench-score"),el("span","",label),grade),el("strong","",fmt(total(j))),meter,
                el("span","",DeskI18n.t("Вход")+" "+fmt(t.input_tokens)+" · "+DeskI18n.t("Выход")+" "+fmt(t.output_tokens)),
                el("span","",DeskI18n.t("из них в кэше")+" "+fmt(t.cached_input_tokens)));
            if(j.checks&&score<4){
                const labels={
                    buttons:[DeskI18n.t("Формат"),"Retry","Cancel","Open report"],
                    events:["JSON","ok","tokens","failed"],
                    assignment:[DeskI18n.t("Назначения"),DeskI18n.t("Ограничения"),DeskI18n.t("Стоимость"),DeskI18n.t("Оптимум и формат")]
                };
                card.append(el("small","bench-miss",DeskI18n.t("Не пройдено · ")+labels[key].filter((_,i)=>!j.checks[i]).join(", ")));
            }
            card.dataset.agent="benchmark-"+j.id;
            row.append(card);
        }
        chart.append(row,el("p","bench-hint",hint));
    }
    return chart;
}

function providerGraph(s,caption){
    const jobs=s.jobs, root=el("section","orbit-space");
    const fmt=n=>Number.isInteger(n)?n.toLocaleString("ru-RU"):"—";
    const total=t=>Number.isInteger(t.input_tokens)&&Number.isInteger(t.output_tokens)?t.input_tokens+t.output_tokens:null;
    const amounts=jobs.map(j=>total(j.tokens));
    const sum=amounts.every(Number.isInteger)?amounts.reduce((x,y)=>x+y,0):null;
    const head=put(el("div","orbit-heading"),put(el("div"),el("h1","",DeskI18n.t("Команда Codex")),caption));
    const stage=el("div","orbit-stage token-map");
    const hub=put(el("div","token-hub"),el("span","","Agentenda"),el("strong","",fmt(sum)),el("span","",DeskI18n.t("токенов всего")));
    const branches=el("div","token-branches");
    for(const j of jobs){
        const t=j.tokens;
        const card=btn("","token-agent",()=>openManaged(j));
        const label=roleNames.get(j.role.replaceAll("-","_"))||j.role;
        const status=managedLabels[j.status]?.[0]||j.status;
        const model=["inherit","default",""].includes(j.model)?DeskI18n.t("Модель не указана"):j.model.replace(/^gpt-/i,"GPT-").replace(/-(astra|luna)$/i,(_,m)=>" "+m[0].toUpperCase()+m.slice(1));
        const line=(name,value)=>put(el("div","token-line"),el("span","",name),el("b","",fmt(value)));
        card.dataset.agent="provider-"+j.id;
        card.append(put(el("div","token-person"),agentSeal(j.id),el("strong","",label),el("span","","↗")),
            el("span","token-title",j.task_title),el("span","token-model",model),
            put(el("div","token-sum"),el("strong","",fmt(total(t))),el("span","",DeskI18n.t("токенов"))),
            line(DeskI18n.t("Вход"),t.input_tokens),line(DeskI18n.t("из них в кэше"),t.cached_input_tokens),
            line(DeskI18n.t("Выход"),t.output_tokens),el("span","token-state",status));
        branches.append(card);
    }
    caption.prepend(btn("← "+DeskI18n.t("К мониторингу"),"orbit-back",()=>go("live")));
    if(managedError)root.append(el("p","warn-box",DeskI18n.t("Снимок устарел")));
    caption.append(graphLink(jobs[0].run_id));
    if(jobs.every(j=>j.adaptive)){
        head.querySelector("h1").textContent=DeskI18n.t("Адаптивный маршрут");
        stage.classList.add("benchmark");
        stage.append(adaptiveChart(jobs));
    }else if(jobs.every(j=>j.benchmark)){
        head.querySelector("h1").textContent=DeskI18n.t("Расход и качество");
        stage.classList.add("benchmark");
        stage.append(benchmarkChart(jobs));
    }else stage.append(hub,branches);
    return put(root,head,stage,el("p","mini",DeskI18n.t("Модели из команд запуска. Кэш входит во входные токены. Нажми на агента, чтобы открыть ответ.")));
}

const teamGroups=[
    ["attention",DeskI18n.t("Внимание"),["failed","stale"]],
    ["active",DeskI18n.t("В работе"),["recorded"]],
    ["done",DeskI18n.t("Готово"),["finished"]],
    ["idle",DeskI18n.t("Прочие"),["stopped","not_finished"]]
];
let teamFilter={session:"",group:""};
function shownAgents(agents,group){
    const states=teamGroups.find(([key])=>key===group)?.[2]||[],some=agents.filter(a=>states.includes(a.status));
    return (some.length?some:[...agents]).sort((a,b)=>a.id.localeCompare(b.id));
}
// The closest visible agent above, or null for the main one.
function shownParent(agent,agents,shown){
    const seen=new Set([agent.id]);
    for(let id=agent.parent_id;id&&!seen.has(id);id=agents.find(a=>a.id===id)?.parent_id){
        if(shown.some(a=>a.id===id))return id;
        seen.add(id);
    }
    return null;
}
// A small team stands in a circle; a bigger one in rows that follow the shape of the window.
function teamLayout(n,width,height,[cw,ch],[mw,mh]){
    if(n<10){
        const coords=Array.from({length:n},(_,i)=>i*2*Math.PI/n).map(angle=>[Math.sin(angle)*Math.max(.7,Math.min(1.9,width/height)),-Math.cos(angle)]);
        const near=(a,b,w,h)=>Math.abs(a[0]-b[0])<w&&Math.abs(a[1]-b[1])<h;
        let r=180;
        while(coords.some((a,i)=>near(a,[0,0],((cw+mw)/2+30)/r,((ch+mh)/2+30)/r)||coords.slice(i+1).some(b=>near(a,b,(cw+14)/r,(ch+14)/r))))r*=1.05;
        const halfW=Math.max(mw/2,...coords.map(([x])=>Math.abs(x)*r+cw/2))+14,halfH=Math.max(mh/2,...coords.map(([,y])=>Math.abs(y)*r+ch/2))+14;
        return {width:halfW*2,height:halfH*2,main:{x:halfW,y:halfH},points:coords.map(([x,y])=>({x:halfW+x*r,y:halfH+y*r}))};
    }
    const stepX=cw+16,stepY=ch+34,mainY=mh+34;
    let best;
    // An even row leaves a free gutter in the middle for the line from the main agent.
    for(let cols=2;cols-2<=n;cols+=2){
        const other=Math.ceil((n-cols+2)/cols),w=cols*stepX+12,h=other*stepY+mainY+12,fit=Math.min(width/w,height/h);
        if(!best||fit>best.fit)best={cols,other,w,h,fit};
    }
    const {cols,other,w,h}=best,above=Math.floor(other/2),cx=w/2,cy=6+above*stepY+mainY/2,points=[];
    for(let row=0;row<=other;row++){
        if(row===above){
            for(let i=0;i<cols-2;i++)points.push({x:cx+(i-(cols-1)/2+(i<cols/2-1?0:2))*stepX,y:cy,gate:cy+mainY/2});
            continue;
        }
        const y=row<above?6+(row+.5)*stepY:cy+mainY/2+(row-above-.5)*stepY,count=Math.min(cols,n-points.length);
        for(let i=0;i<count;i++)points.push({x:cx+(i-(count-1)/2)*stepX,y,gate:y+(row<above?1:-1)*stepY/2});
    }
    return {width:w,height:h,main:{x:cx,y:cy},points};
}
function teamWire(from,to){
    if(to.gate===undefined){const mid=(from.y+to.y)/2;return `M${from.x} ${from.y} C${from.x} ${mid} ${to.x} ${mid} ${to.x} ${to.y}`;}
    const side=Math.sign(to.x-from.x),r=Math.min(12,Math.abs(to.x-from.x)/2),up=Math.sign(to.gate-from.y),on=Math.sign(to.y-to.gate);
    return side?`M${from.x} ${from.y} V${to.gate-up*r} Q${from.x} ${to.gate} ${from.x+side*r} ${to.gate} H${to.x-side*r} Q${to.x} ${to.gate} ${to.x} ${to.gate+on*r} V${to.y}`
        :`M${from.x} ${from.y} V${to.y}`;
}
function orbitWorkspace(r){
    const sessions=r.projects.flatMap(p=>p.sessions.map(s=>({p,s}))).filter(({s})=>s.agents.length);
    const runs=new Map();
    for(const j of managedReading?.jobs||[]){
        if(j.kind!=="provider"||j.provider!=="codex")continue;
        if(!runs.has(j.run_id))runs.set(j.run_id,{p:{name:j.project_name},s:{session_id:"jobs-"+j.run_id,title:data.runs.find(x=>x.id===j.run_id)?.title||j.task_title,jobs:[]}});
        runs.get(j.run_id).s.jobs.push(j);
    }
    sessions.unshift(...runs.values());
    if(!sessions.length)return put(el("div","live-empty"),el("h2","",DeskI18n.t("Пока нет команд")),el("p","sub",liveError||DeskI18n.t("Карта появится, когда источник передаст связи субагентов.")),btn(DeskI18n.t("К мониторингу"),"secondary",()=>go("live")));
    const {p,s}=sessions.find(item=>item.s.session_id===orbitSession)||sessions[0];
    if(managedReading)orbitSession=s.session_id;
    const root=el("section","orbit-space");
    const caption=el("div","orbit-caption");
    if(sessions.length>1){
        const select=choice("orbit_session",sessions.map(({p,s})=>[s.session_id,p.name+" · "+s.title]),s.session_id);
        select.setAttribute("aria-label",DeskI18n.t("Сессия на карте"));
        select.onchange=()=>{orbitSession=select.value;history.replaceState({session:orbitSession},"","#graph");render();};
        caption.append(select);
    }else caption.append(el("span","",p.name+"  /  "+s.title));
    if(s.jobs)return providerGraph(s,caption);
    const clock=el("span","",DeskI18n.t("Обновлено в ")+currentTime(r.checked_at));clock.id="live-checked";
    caption.append(clock);
    const modes=el("div","crew-modes");
    for(const [mode,label] of [["cards",DeskI18n.t("Карточки")],["list",DeskI18n.t("Список")],["graph",DeskI18n.t("Граф")]]){
        const b=btn(label,"",()=>{if(mode!=="graph")leaveOrbit(s,mode);});
        b.setAttribute("aria-pressed",String(mode==="graph"));modes.append(b);
    }
    const head=put(el("div","orbit-heading"),put(el("div"),el("h1","",DeskI18n.t("Команда ")+s.provider),caption),modes);
    const stage=el("div","orbit-stage");
    // Safari misplaces HTML inside SVG, so the cards lie beside the lines on one moving plane.
    const view=el("div","orbit-svg"),plane=el("div","orbit-plane"),svg=inkShape(plane,"svg",{class:"orbit-lines","aria-hidden":"true"});
    view.setAttribute("role","group");stage.append(put(view,plane));
    const stats=el("div","orbit-stats");
    const preview=btn("","orbit-preview",()=>previewAgent?showAgent(previewAgent,s):mainAgent(s));
    let previewAgent;
    function inspect(a){
        previewAgent=a;
        const name=a?agentIdentity(a).name:s.provider;
        const status=liveError?DeskI18n.t("Снимок устарел"):a?agentState(a):DeskI18n.t("Главный агент");
        const task=a?(a.task_label||a.task||a.activity||agentIdentity(a).role):s.title;
        preview.replaceChildren(el("strong","",name),el("span","orbit-result",status),el("span","orbit-task",task),el("span","","↗"));
        preview.title=[name,status,task].filter(Boolean).join(" · ");
        for(const [id,{node}] of buttons)node.classList.toggle("inspected",id===(a?.id||s.session_id));
    }
    // An emptied group shows everybody again and does not switch itself back on later.
    if(!s.agents.some(a=>teamGroups.find(([key])=>key===teamFilter.group)?.[2].includes(a.status)))teamFilter={session:"",group:""};
    const chosen=!liveError&&teamFilter.session===s.session_id?teamFilter.group:"",ordered=shownAgents(s.agents,chosen);
    for(const [key,label,states] of teamGroups){
        const count=s.agents.filter(a=>states.includes(a.status)).length;
        if(!count)continue;
        const on=chosen===key,chip=btn("","orbit-chip",()=>{teamFilter={session:s.session_id,group:on?"":key};render();});
        chip.dataset.state=key;chip.dataset.agent="team-filter:"+key;
        chip.setAttribute("aria-pressed",String(on));
        chip.title=on?DeskI18n.t("Показать всю команду"):DeskI18n.t("Показать только этих агентов");
        chip.append(el("b","",String(count)),el("span","",label));
        stats.append(chip);
    }
    if(liveError)stats.replaceChildren(DeskI18n.t("Снимок устарел"));
    const controls=el("div","orbit-tools");
    const percent=el("output");
    let camera;
    for(const [title,mark,action] of [[DeskI18n.t("Уменьшить"),"−",()=>camera.zoomBy(.8)],[DeskI18n.t("Вся команда"),"",()=>camera.reset()],[DeskI18n.t("Увеличить"),"+",()=>camera.zoomBy(1.25)]]){
        const control=btn(mark,"",action);
        control.title=title;control.dataset.agent="camera:"+title;control.setAttribute("aria-label",title);
        if(!mark)control.append(percent);
        controls.append(control);
    }
    const help=el("span","orbit-help",DeskI18n.t("Перетаскивай карту · Нажми на агента, чтобы открыть задачу"));
    const bar=put(el("div","orbit-bar"),stats,help,controls);
    const back=btn("← "+ DeskI18n.t("К мониторингу"),"orbit-back",()=>go("live"));
    caption.prepend(back);
    const timeline=teamTimeline(s);
    root.append(head,bar,stage,timeline);
    stage.prepend(preview);
    const points=new Map(),buttons=new Map();
    const lines=inkShape(svg,"g",{class:"orbit-wires"});
    const compact=window.innerWidth<820&&ordered.length>=10,cardSize=compact?[82,68]:[144,92],mainSize=compact?[140,110]:[174,118];
    view.classList.toggle("compact",compact);
    for(const a of [null,...ordered]){
        const id=a?.id||s.session_id,[w,h]=a?cardSize:mainSize;
        const node=radialNode(a,s);
        node.dataset.agent="map:"+id;
        node.setAttribute("aria-haspopup","dialog");
        node.onclick=()=>a?showAgent(a,s):mainAgent(s);
        node.addEventListener("focus",()=>inspect(a));
        node.addEventListener("pointerenter",e=>{if(e.pointerType==="mouse"&&!e.buttons)inspect(a);});
        node.style.width=w+"px";node.style.height=h+"px";
        plane.append(node);
        buttons.set(id,{node,w,h});
    }
    camera=bindOrbit(view,plane,zoom=>{percent.textContent=Math.round(zoom*100)+"%";});
    function layout(){
        const {clientWidth:width,clientHeight:height}=view;
        if(!width||!height)return;
        const map=teamLayout(ordered.length,width,height,cardSize,mainSize);
        points.clear();points.set(s.session_id,map.main);
        ordered.forEach((a,i)=>points.set(a.id,map.points[i]));
        for(const [id,{node,w,h}] of buttons){
            const {x,y}=points.get(id);
            node.style.left=x-w/2+"px";node.style.top=y-h/2+"px";
        }
        svg.setAttribute("width",map.width);svg.setAttribute("height",map.height);
        lines.replaceChildren();
        for(const a of ordered){
            if(a.relationship==="unlinked")continue;
            const parent=shownParent(a,s.agents,ordered),start=points.get(parent||s.session_id),end=points.get(a.id);
            const path=inkShape(lines,"path",{d:teamWire(start,parent?{x:end.x,y:end.y}:end),
                class:!liveError&&a.status==="recorded"?"flow":""});
            if(["failed","stale"].includes(a.status))path.classList.add("problem");
            // Neighbours share a stretch of line, so the lit one goes on top.
            const highlight=on=>{path.classList.toggle("lit",on);if(on)lines.append(path);};
            const {node}=buttons.get(a.id);
            node.onpointerenter=node.onfocus=()=>highlight(true);
            node.onpointerleave=node.onblur=()=>highlight(false);
        }
        lines.append(...lines.querySelectorAll(".problem,.flow"));
        const key=[s.session_id,chosen,ordered.length,Math.round(map.width),Math.round(map.height)].join(":");
        if(!cameras.has(key))cameras.set(key,{zoom:1,x:0,y:0});
        camera.show(map.width,map.height,cameras.get(key));
    }
    inspect(ordered.find(a=>["failed","stale"].includes(a.status))||ordered.find(a=>a.status==="recorded")||null);
    queueMicrotask(layout);                      // as soon as the page has it, then on every resize
    new ResizeObserver(layout).observe(view);
    return root;
}


// A central engraved medallion and individual deterministic seals.
function radialNode(a,s){
    const node=el("button",a?"orbit-node":"orbit-node orbit-main");
    node.type="button";
    const {name,role}=a?agentIdentity(a):{name:s.provider,role:DeskI18n.t("Главный агент")};
    const state=liveError?DeskI18n.t("Снимок"):a?agentState(a):liveStatuses[s.provider_status]||DeskI18n.t("Нет статуса");
    const active=a?a.status==="recorded":["working","recorded"].includes(s.observation);
    const alert=a?["failed","stale"].includes(a.status):["attention","stale"].includes(s.observation);
    const done=a?a.status==="finished":["completed","recorded_completed"].includes(s.provider_status);
    node.dataset.state=liveError?"idle":alert?"attention":active?"active":done?"done":"idle";
    const task=a?(a.task_label||a.task||a.activity):s.title;
    const model=(a||s).model;
    const modelLabel=model&&model!=="unknown"?model.replace(/^gpt-/i,"GPT-").replace(/-astra$/i," Astra"):DeskI18n.t("Модель не указана");
    const shortRoles=new Map([
        [DeskI18n.t("Дизайнер интерфейса"),DeskI18n.t("UI-дизайнер")],
        [DeskI18n.t("Продакт-менеджер"),DeskI18n.t("Продакт")],
        [DeskI18n.t("Продуктовый дизайнер"),DeskI18n.t("Дизайнер")],
        [DeskI18n.t("Взаимодействие"),DeskI18n.t("UX-дизайнер")]
    ]);
    node.title=[name,role,modelLabel,state,task,a?.relationship==="unlinked"?DeskI18n.t("Родитель неизвестен"):null].filter(Boolean).join(" · ");
    node.setAttribute("aria-label",node.title);
    const dot=el("span","orbit-indicator");
    dot.setAttribute("aria-hidden","true");
    let mark;
    if(a)mark=agentSeal(a.id);
    else{
        mark=inkShape(null,"svg",{class:"orbit-insignia",viewBox:"-24 -24 48 48","aria-hidden":"true",fill:"none",stroke:"currentColor","stroke-width":1.55});
        for(let i=0;i<6;i++)inkShape(mark,"ellipse",{rx:7,ry:21,transform:"rotate("+i*30+")"});
        inkShape(mark,"circle",{r:4.2,stroke:"none",fill:"currentColor"});
    }
    const label=role||DeskI18n.t("Субагент");
    return put(node,dot,mark,el("strong","orbit-name",name),
        el("span","orbit-role",a&&window.innerWidth<820&&s.agents.length>=10?shortRoles.get(label)||label:label),
        el("span","orbit-model",modelLabel));
}

// The plane transform is the only camera. Pointer positions are in client pixels.
function bindOrbit(view,plane,changed){
    let baseWidth=1,baseHeight=1,state={zoom:1,x:0,y:0};
    const points=new Map();
    const clamp=(n,lo,hi)=>Math.max(lo,Math.min(hi,n));
    const limit=z=>clamp(z,.5,4);
    let dragging=false,blockClick=false;
    view.setAttribute("tabindex","0");
    if(!view.hasAttribute("aria-label"))view.setAttribute("aria-label",DeskI18n.t("Карта команды. Стрелки перемещают карту, плюс и минус меняют масштаб, ноль возвращает исходный вид."));
    function draw(x,y,z){
        const w=baseWidth/z,h=baseHeight/z;
        // Keep enough of the map within reach even after a large fling.
        state.zoom=z;
        state.x=clamp(x,-.75*w,baseWidth-.25*w);
        state.y=clamp(y,-.75*h,baseHeight-.25*h);
        const scale=fit()*z;
        plane.style.transform=`translate(${view.clientWidth/2-(state.x+w/2)*scale}px,${view.clientHeight/2-(state.y+h/2)*scale}px) scale(${scale})`;
        plane.style.setProperty("--scale",scale);
        changed(z);
    }
    // A small team is not blown up to fill a large window.
    const fit=()=>Math.min(1.15,view.clientWidth/baseWidth,view.clientHeight/baseHeight);
    function show(width,height,next){baseWidth=width;baseHeight=height;state=next;draw(state.x,state.y,state.zoom);}
    function reset(){draw(0,0,1);}
    function zoomBy(factor){
        const z=limit(state.zoom*factor);
        const delta=.5/state.zoom-.5/z;
        draw(state.x+baseWidth*delta,state.y+baseHeight*delta,z);
    }
    function move(from,to,factor){
        const r=view.getBoundingClientRect();
        const scale=fit();
        if(!scale)return;
        const cx=r.left+r.width/2,cy=r.top+r.height/2;
        const z=limit(state.zoom*factor);
        const x=state.x+(baseWidth/2+(from.x-cx)/scale)/state.zoom;
        const y=state.y+(baseHeight/2+(from.y-cy)/scale)/state.zoom;
        draw(x-(baseWidth/2+(to.x-cx)/scale)/z,y-(baseHeight/2+(to.y-cy)/scale)/z,z);
    }
    function gesture(){
        const [a,b]=points.values();
        if(!b)return a;
        return {x:(a.x+b.x)/2,y:(a.y+b.y)/2,distance:Math.max(4,Math.hypot(a.x-b.x,a.y-b.y))};
    }
    view.addEventListener("pointerdown",e=>{
        if(e.button!==0||points.size>=2)return;
        if(!points.size)blockClick=false;
        points.set(e.pointerId,{x:e.clientX,y:e.clientY});
        // Capture on the button itself so a tap still activates its native click.
        const target=e.target.closest(".orbit-node")||view;
        target.setPointerCapture(e.pointerId);
        if(points.size===2)dragging=blockClick=true;
    });
    view.addEventListener("pointermove",e=>{
        if(!points.has(e.pointerId))return;
        const before=gesture();
        if(!dragging&&Math.hypot(e.clientX-before.x,e.clientY-before.y)<5)return;
        dragging=blockClick=true;
        view.classList.add("is-panning");
        points.set(e.pointerId,{x:e.clientX,y:e.clientY});
        const after=gesture();
        move(before,after,points.size===2?after.distance/before.distance:1);
    });
    function release(e){
        if(!points.delete(e.pointerId)||points.size)return;
        dragging=false;
        view.classList.remove("is-panning");
    }
    for(const type of ["pointerup","pointercancel","lostpointercapture"])view.addEventListener(type,release);
    view.addEventListener("click",e=>{
        if(blockClick&&e.detail!==0){e.preventDefault();e.stopImmediatePropagation();}
    },true);
    view.addEventListener("wheel",e=>{
        if(!e.ctrlKey&&!e.metaKey)return;
        e.preventDefault();
        const unit=e.deltaMode===1?16:e.deltaMode===2?view.clientHeight:1;
        const at={x:e.clientX,y:e.clientY};
        move(at,at,Math.exp(-clamp(e.deltaY*unit,-200,200)*.005));
    },{passive:false});
    view.addEventListener("keydown",e=>{
        if(e.ctrlKey||e.metaKey||e.altKey)return;
        const step=.09/state.zoom;
        switch(e.key){
            case "+":case "=":zoomBy(1.25);break;
            case "-":case "_":zoomBy(.8);break;
            case "0":reset();break;
            case "ArrowLeft":draw(state.x-baseWidth*step,state.y,state.zoom);break;
            case "ArrowRight":draw(state.x+baseWidth*step,state.y,state.zoom);break;
            case "ArrowUp":draw(state.x,state.y-baseHeight*step,state.zoom);break;
            case "ArrowDown":draw(state.x,state.y+baseHeight*step,state.zoom);break;
            default:return;
        }
        e.preventDefault();
    });
    view.addEventListener("focusin",e=>{
        if(points.size||!e.target.matches(".orbit-node:focus-visible"))return;
        view.scrollTo(0,0);                      // the browser scrolls to a focused card by itself
        const b=e.target.getBoundingClientRect(),r=view.getBoundingClientRect();
        if(b.left<r.left||b.top<r.top||b.right>r.right||b.bottom>r.bottom){
            move({x:b.left+b.width/2,y:b.top+b.height/2},{x:r.left+r.width/2,y:r.top+r.height/2},1);
        }
    });
    return {zoomBy,reset,show};
}

// Compare observed intervals on one local time axis. Never extrapolate to now.
function teamTimeline(s){
    const panel=fold(DeskI18n.t("Шкала времени"),s.session_id+":time");
    panel.classList.add("crew-timeline");
    const parse=value=>value?Date.parse(value):NaN;
    const rows=s.agents.map(agent=>{
        const start=parse(agent.started_at),end=parse(agent.completed_at),signal=parse(agent.updated_at);
        const first=Number.isFinite(start)?start:Number.isFinite(end)?end:signal;
        const last=Number.isFinite(end)?end:signal;
        return {agent,first,last:Number.isFinite(last)&&last>=first?last:first,
            hasStart:Number.isFinite(start),hasEnd:Number.isFinite(end)&&end>=first,
            hasSignal:Number.isFinite(signal)&&signal>=first};
    }).sort((a,b)=>(a.first||Infinity)-(b.first||Infinity));
    const dated=rows.filter(r=>Number.isFinite(r.first));
    if(!dated.length)return put(panel,el("p","live-muted",DeskI18n.t("Время работы агентов недоступно.")));
    const min=dated[0].first,max=Math.max(...dated.map(r=>r.last));
    const multiDay=new Date(min).toDateString()!==new Date(max).toDateString();
    const clock=new Intl.DateTimeFormat(DeskI18n.locale,{...(multiDay?{day:"numeric",month:"short"}:{}),hour:"2-digit",minute:"2-digit",second:"2-digit"});
    const position=time=>2+96*(time-min)/Math.max(1,max-min)+"%";
    const axis=put(el("div","crew-axis"),el("span","",clock.format(min)),el("span","",max>min?clock.format(max):""));
    panel.append(axis);
    for(const {agent,first,last,hasStart,hasEnd,hasSignal} of rows){
        const {name,role}=agentIdentity(agent);
        const button=btn("","crew-interval",()=>showAgent(agent,s));
        button.dataset.agent="time:"+agent.id;
        const track=inkShape(null,"svg",{width:"100%",height:16,"aria-hidden":"true"});
        inkShape(track,"line",{x1:"2%",x2:"98%",y1:8,y2:8,stroke:"var(--line)","stroke-width":1});
        let range=DeskI18n.t("Нет времени");
        if(Number.isFinite(first)){
            const x1=position(first),x2=position(last);
            const stop=hasEnd?DeskI18n.t("Финиш"):hasSignal?DeskI18n.t("Сигнал"):DeskI18n.t("Старт");
            range=(hasStart&&last>first?clock.format(first)+" – ":"")+
                (hasEnd&&hasStart&&last>first?"":stop+" ")+clock.format(last);
            if(last>first)inkShape(track,"line",{x1,x2,y1:8,y2:8,stroke:"currentColor","stroke-linecap":"round","stroke-width":6});
            inkShape(track,"circle",{cx:x2,cy:8,r:3.5,stroke:"currentColor","stroke-width":2,fill:hasEnd?"currentColor":"var(--surface)"});
            if(!hasEnd)button.classList.add("no-end");
        }
        button.title=[name,role,range].filter(Boolean).join(" · ");
        button.setAttribute("aria-label",button.title+DeskI18n.t(". Открыть детали"));
        panel.append(put(button,el("span","interval-person",name),track,el("span","interval-time",range)));
    }
    panel.append(el("p","live-muted",DeskI18n.t("Последний запуск каждого агента по местному времени. Пустая точка означает, что время завершения неизвестно.")));
    return panel;
}


// Workspace preferences are independent of project data.
(()=>{
    const root=document.documentElement;
    const theme=document.getElementById("desk-theme");
    const toggle=document.getElementById("toggle-nav");
    const dark=matchMedia("(prefers-color-scheme: dark)");
    const desktop=matchMedia("(min-width: 651px)");
    const get=key=>{try{return localStorage.getItem("desk."+key);}catch{return null;}};
    const save=(key,value)=>{try{localStorage.setItem("desk."+key,value);}catch{}};
    const stored=get("theme");
    theme.value=["dark","light"].includes(stored)?stored:"system";
    function applyTheme(){
        root.dataset.theme=theme.value==="system"?(dark.matches?"dark":"light"):theme.value;
        theme.parentElement.title=DeskI18n.t("Тема · ")+theme.selectedOptions[0].textContent;
    }
    theme.onchange=()=>{save("theme",theme.value);applyTheme();};
    dark.addEventListener("change",applyTheme);
    applyTheme();

    let compact=get("compact")==="true",mobileProjectsOpen=false;
    const links=document.querySelectorAll("#nav .nav");
    for(const link of links){
        const text=Array.from(link.childNodes).find(node=>node.nodeType===Node.TEXT_NODE&&node.textContent.trim());
        if(text)link.title=text.textContent.trim();
    }
    function applyNavigation(){
        const mobileProjects=!desktop.matches&&["projects","sessions","review","launch"].includes(page);
        const collapsed=desktop.matches?compact:mobileProjects&&!mobileProjectsOpen;
        root.classList.toggle("compact-nav",desktop.matches&&collapsed);
        root.classList.toggle("mobile-project-nav",mobileProjects);
        root.classList.toggle("mobile-project-nav-open",mobileProjects&&mobileProjectsOpen);
        toggle.title=collapsed?DeskI18n.t("Развернуть меню"):DeskI18n.t("Свернуть меню");
        toggle.setAttribute("aria-label",toggle.title);
        toggle.setAttribute("aria-expanded",String(!collapsed));
    }
    toggle.onclick=()=>{
        if(!desktop.matches)mobileProjectsOpen=!mobileProjectsOpen;
        else{compact=!compact;save("compact",String(compact));}
        applyNavigation();
    };
    updateNavigation=applyNavigation;
    desktop.addEventListener("change",applyNavigation);
    applyNavigation();
})();

matchMedia("(max-width:819px)").addEventListener("change",()=>{if(page==="live"&&location.hash==="#graph")render();});
