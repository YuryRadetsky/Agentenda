(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const token = document.querySelector('meta[name=agentdesk-token]').content;
  const languageKey = 'agentdesk-language';
  let language = navigator.language?.toLowerCase().startsWith('ru') ? 'ru' : 'en';
  try { const saved = localStorage.getItem(languageKey); if (['ru','en'].includes(saved)) language = saved; } catch {}
  const copy = {
    codeLink:['Code workflow','Работа с кодом'], language:['Language','Язык'], eyebrow:['CONTROLLED EXECUTION','УПРАВЛЯЕМОЕ ВЫПОЛНЕНИЕ'], heading:['Adaptive text workflow','Адаптивные текстовые задачи'],
    intro:['Define a structured result, review the exact request, then follow each attempt until you accept a verified candidate.','Задай структуру результата, проверь точный план и следи за попытками до приемки проверенного кандидата.'],
    step1:['Define','Задача'], step2:['Review plan','План'], step3:['Execute & check','Выполнение и проверка'], step4:['Owner decision','Приемка владельцем'],
    newTask:['New text task','Новая текстовая задача'], virtualOnly:['This route works with a virtual project only. Repository files are not included.','Маршрут работает только с виртуальным проектом. Файлы репозитория не передаются.'], project:['Virtual project','Виртуальный проект'], noVirtual:['No virtual projects yet.','Пока нет виртуальных проектов.'], createProject:['Create a virtual project','Создать виртуальный проект'],
    title:['Task title','Название задачи'], titleHint:['Summarize a request','Кратко опиши задачу'], brief:['Instructions to the model','Инструкции для модели'], briefHint:['Describe the input, constraints and the result you expect. Do not include secrets.','Опиши исходные данные, ограничения и ожидаемый результат. Не указывай секреты.'],
    level:['Complexity','Сложность'], simple:['Simple','Простая'], medium:['Medium','Средняя'], complex:['Complex','Сложная'], budget:['Maximum model requests','Максимум запросов к моделям'], single:['1 request','1 запрос'], double:['2 requests, if needed','До 2 запросов при необходимости'],
    simpleBudget:['One lighter-model request. No automatic retry.','Один запрос к легкой модели. Без автоматического повтора.'], mediumBudget:['One initial request; optionally one transfer to a stronger model when local checks fail.','Один исходный запрос; при провале локальных проверок возможна одна передача более сильной модели.'], complexBudget:['One stronger-model request. No automatic retry.','Один запрос к более сильной модели. Без автоматического повтора.'],
    validation:['Validation rules','Правила проверки'], addField:['+ Add field','+ Поле'], validationHelp:['Require JSON field names and types. Optional expected values are compared locally; a matching type alone does not establish correctness.','Укажи имена и типы полей JSON. Необязательные эталонные значения сравниваются локально; совпадение типа само по себе не доказывает правильность ответа.'],
    name:['Field name','Имя поля'], type:['Type','Тип'], expected:['Expected value (JSON)','Эталон (JSON)'], expectedHint:['Optional','Необязательно'], removeField:['Remove field','Удалить поле'],
    privacy:['Only text, no repository files. A confirmed request uses your signed-in Codex allowance or configured billing. Preview and local validation use no model calls.','Только текст, без файлов репозитория. Подтвержденный запрос использует лимит или оплату настроенного аккаунта Codex. Предпросмотр и локальная проверка не расходуют запросы к моделям.'],
    preview:['Review execution plan','Проверить план выполнения'], reviewPlan:['Review the execution plan','Проверь план выполнения'], notStarted:['Not started','Не запущено'], planInfo:['Check the text, models, validation and request limit. This exact plan is what you authorize.','Проверь текст, модели, условия проверки и лимит запросов. Ты согласуешь именно этот план.'], planRisk:['No repository access. Model calls may consume your allowance or incur charges. The request count and duration are limits, not a guaranteed monetary or token cap.','Без доступа к репозиторию. Запросы могут использовать лимит подписки или тарифицироваться. Число запросов и время ограничены, но это не гарантированный предел стоимости или токенов.'], exactPlan:['Exact approved plan','Точный план для согласования'], confirmText:['I reviewed this plan and authorize up to the displayed number of model requests.','Я проверил план и разрешаю указанное максимальное количество запросов к моделям.'], confirm:['Confirm and start','Согласовать и запустить'], editPlan:['Edit task','Изменить задачу'],
    route:['Execution route','Маршрут выполнения'], openGraph:['Open run graph ↗','Открыть граф запуска ↗'], refresh:['Refresh','Обновить'], newRoute:['New task','Новая задача'], cancelRoute:['Cancel this route','Отменить маршрут'], cancelInfo:['No further requests will be started. A request already delivered to the provider may still consume allowance. Saved attempts remain in the history.','Новые запросы больше не будут запущены. Уже переданный провайдеру запрос может расходовать лимит. Сохраненные попытки останутся в истории.'], cancelConfirm:['Confirm cancellation','Подтвердить отмену'],
    attempts:['Attempts','Попытки'], attemptsInfo:['Provider response, validation and owner acceptance are separate. Open each attempt to inspect the saved draft.','Ответ провайдера, проверка и приемка владельцем разделены. Открой любую попытку, чтобы проверить сохраненный ответ.'], inspect:['Inspect attempt','Просмотр попытки'], close:['Close','Закрыть'], draft:['Saved model response','Сохраненный ответ модели'], comparison:['Previous attempt','Предыдущая попытка'], compareWith:['Compare with another attempt','Сравнить с другой попыткой'], compare:['Compare','Сравнить'], decision:['Owner decision','Решение владельца'], adoptInfo:['Adopting confirms this exact saved response. It does not start another model request.','Приемка подтверждает этот сохраненный ответ. Другой запрос к модели не запускается.'], reviewNote:['Review note','Заметка о проверке'], reviewHint:['Describe what you checked before accepting.','Опиши, что проверено перед приемкой.'], adoptCheck:['I reviewed the saved response and accept it as the result.','Я проверил сохраненный ответ и принимаю его как результат.'], acceptResponse:['Accept this response','Принять этот ответ'],
    history:['Recent routes','Недавние маршруты'], historyInfo:['Return to saved attempts after a restart. Each route has a stable link.','Возвращайся к сохраненным попыткам после перезапуска. У каждого маршрута есть постоянная ссылка.'], loading:['Loading…','Загрузка…'], noRoutes:['No routes yet.','Маршрутов пока нет.'], noAttempts:['No attempts have been reserved yet.','Попытки пока не зарезервированы.'],
    risk:['Estimated risk','Оценочный риск'], risk_low:['Low','Низкий'], risk_moderate:['Moderate','Средний'], risk_higher:['Higher','Повышенный'], structureOnly:['Structure only','Только структура'], structureValues:['Structure and values','Структура и значения'], replanNote:['No candidate passed the required checks. Inspect the saved attempts, cancel this route and review a new plan if needed. No further model request is authorized.','Ни один кандидат не прошел обязательные проверки. Посмотри попытки, отмени маршрут и при необходимости согласуй новый план. Другой запрос к модели не разрешен.'], models:['Models','Модели'], deadline:['Route deadline','Срок маршрута'], seconds:['sec','сек.'], calls:['Calls reserved / limit','Зарезервировано / лимит'], modelBudget:['Model request limit','Лимит запросов'], tokens:['Reported tokens','Токены по отчётам'], coverage:['Complete usage reports','Полные отчеты об использовании'], noUsage:['Usage not reported','Расход не указан'], noUsagePartial:['Incomplete usage; total is unknown','Неполные данные; общий расход неизвестен'], input:['Input','Вход'], output:['Output','Выход'], cache:['Cache read','Чтение кэша'], none:['None','Нет'],
    attempt:['Attempt','Попытка'], response:['Provider','Провайдер'], checks:['Validation','Проверка'], notChecked:['Not checked','Не проверено'], passed:['Checks passed','Проверки пройдены'], failedChecks:['Checks failed','Проверки не пройдены'], partialChecks:['Incomplete checks','Неполные проверки'], rejected:['Not accepted','Не принято'], available:['Ready for owner review','Доступно для приемки'], adopted:['Accepted by owner','Принято владельцем'], linked:['Transfer after attempt','Передача после попытки'], noDraft:['No saved response is available for this attempt.','Для этой попытки сохраненного ответа нет.'], noComparison:['There is no other saved attempt for this task yet.','Другой сохраненной попытки для этой задачи пока нет.'], notAdoptable:['This response cannot be adopted. Check the route state and validation result. It remains available for comparison.','Этот ответ нельзя принять. Проверь состояние маршрута и результаты проверки. Он доступен для сравнения.'], alreadyAccepted:['This response was accepted by the owner.','Этот ответ принят владельцем.'], oversized:['The saved response exceeds the acceptance report limit. It is not silently shortened.','Сохраненный ответ превышает допустимую длину отчета приемки. Он не сокращается автоматически.'],
    stoppedNote:['The route has stopped. No automatic replay. Saved attempts remain available for inspection.','Маршрут остановлен. Автоматического повтора нет. Сохраненные попытки доступны для проверки.'], unknownNote:['The provider outcome is unknown. Agentenda will not repeat this request automatically, and its allowance usage may be unknown.','Результат запроса неизвестен. Agentenda не повторит его автоматически; расход лимита также может быть неизвестен.'], ownerNote:['Validation and acceptance are separate. Inspect the saved response, then explicitly accept a valid candidate or cancel the route.','Проверка и приемка разделены. Посмотри сохраненный ответ, затем явно прими проверенного кандидата или отмени маршрут.'], acceptedNote:['This route was accepted by the owner. Its attempts and graph remain available.','Маршрут принят владельцем. Попытки и граф остаются доступны.'],
    active:['Active','Активен'], queued:['Queued','В очереди'], running:['Running','Выполняется'], recording:['Recording','Сохранение'], checking:['Checking','Проверка'], planned:['Planned','Запланировано'], ready:['Ready','Готово'], succeeded:['Response saved','Ответ сохранен'], failed:['Failed','Ошибка'], stopped:['Stopped','Остановлен'], expired:['Expired','Срок истек'], interrupted_unknown:['Outcome unknown','Исход неизвестен'], cancelled:['Cancelled','Отменен'], cancelling:['Cancellation requested','Запрошена отмена'], awaiting_owner:['Owner review','Приемка владельцем'], accepted:['Accepted','Принят'], completed:['Completed','Завершен'], done:['Completed','Завершен'], pending:['Pending','Ожидает'], inactive:['Inactive','Неактивен'],
    chooseProject:['Choose a virtual project','Выбери виртуальный проект'], invalidPlan:['Review a valid plan first.','Сначала проверь корректный план.'], invalidFields:['Use unique JSON field names starting with a letter (letters, digits, underscore; max 40 characters).','Имена JSON-полей должны быть уникальными, начинаться с буквы и содержать только буквы, цифры и подчеркивания (до 40 символов).'], invalidExpected:['Enter a valid JSON expected value matching the selected type for','Введи корректный JSON-эталон выбранного типа для поля'], invalidRequest:['The server did not return a valid route.','Сервер не вернул корректный маршрут.'], invalidResponse:['The server did not return a valid plan.','Сервер не вернул корректный план.'], failedRequest:['Unable to complete the request.','Не удалось выполнить запрос.'], uncertainConfirm:['Confirmation may already have reached the server. Check recent routes or retry the same plan; do not create a new request to try again.','Подтверждение могло дойти до сервера. Проверь недавние маршруты или повтори подтверждение того же плана; не создавай новый запрос для повтора.'], uncertainCancel:['Cancellation was not confirmed. Refresh the route before taking any other action.','Отмена не подтверждена. Обнови маршрут перед другими действиями.'], changed:['The route or draft changed. Reopen the attempt and review it again.','Маршрут или ответ изменился. Открой попытку и проверь заново.'], acceptedNotice:['Response accepted. The owner decision is saved.','Ответ принят. Решение владельца сохранено.'], cancelledNotice:['Cancellation recorded. No new model requests are authorized for this route.','Отмена записана. Новые запросы для этого маршрута не разрешены.'], requestId:['Run ID','ID запуска'], state:['Route state','Состояние маршрута']
  };
  const t = key => copy[key]?.[language === 'ru' ? 1 : 0] ?? String(key ?? '');
  const text = (id, value) => { $(id).textContent = String(value ?? ''); };
  const show = (id, yes = true) => { $(id).hidden = !yes; };
  function el(tag, value = '', className = '') { const x = document.createElement(tag); if (className) x.className = className; x.textContent = String(value); return x; }
  function localize() {
    document.documentElement.lang = language;
    document.title = t('heading') + ' · Agentenda';
    for (const x of document.querySelectorAll('[data-copy]')) x.textContent = t(x.dataset.copy);
    for (const x of document.querySelectorAll('[data-placeholder]')) x.placeholder = t(x.dataset.placeholder);
    $('language').value = language;
  }
  localize();
  $('language').onchange = () => { const selected = $('language').value; if (!['ru','en'].includes(selected)) return; try { localStorage.setItem(languageKey, selected); } catch {} location.reload(); };
  const validId = value => typeof value === 'string' && /^[a-f0-9]{16}$/.test(value);
  const number = value => Number.isSafeInteger(value) && value >= 0;
  const format = value => number(value) ? value.toLocaleString(language === 'ru' ? 'ru-RU' : 'en-GB') : '—';
  function badge(value, label) { const result = el('span', label || t(value), 'badge'); result.classList.add(['succeeded','accepted','passed','adopted','completed','done'].includes(value) ? 'ok' : ['failed','failedChecks','cancelled','stopped','expired'].includes(value) ? 'fail' : ['awaiting_owner','notChecked','interrupted_unknown','cancelling','partialChecks','rejected'].includes(value) ? 'warn' : ['active','queued','running','checking','available','ready'].includes(value) ? 'info' : 'neutral'); return result; }
  function metric(label, value) { const group = el('div','','metric'); group.append(el('dt',label),el('dd',value)); return group; }
  let currentRoute = '', route = null, reviewed = null, selected = null, busy = false, timer = null, routeEpoch = 0, requestSerial = 0, detailSerial = 0, compareSerial = 0, historySerial = 0, attemptsSignature = '', fieldSerial = 0, formRevision = 0;
  const terminal = new Set(['accepted','completed','done','cancelled','stopped','failed','expired','interrupted_unknown','awaiting_owner','rejected']);
  function step(index) { for (const node of document.querySelectorAll('[data-step]')) { if (node.dataset.step === String(index)) node.setAttribute('aria-current','step'); else node.removeAttribute('aria-current'); } }
  function notice(message = '', ok = false) { text('notice',message); show('notice',Boolean(message)); $('notice').classList.toggle('ok',ok); }
  async function api(path, body) {
    const options = {headers:{'X-AgentDesk-Token':token},cache:'no-store',credentials:'same-origin'};
    if (body !== undefined) { options.method = 'POST'; options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body); }
    let response, data;
    try { response = await fetch(path,options); data = await response.json(); } catch { throw Error(t('failedRequest')); }
    if (!response.ok) throw Error(typeof data?.error === 'string' ? data.error.slice(0,240) : t('failedRequest'));
    return data;
  }
  function syncButtons() {
    $('preview').disabled = busy || !$('project').value;
    $('confirm').disabled = busy || !reviewed || !$('confirm-plan').checked;
    $('edit-plan').disabled = busy;
    $('refresh').disabled = busy || !currentRoute;
    $('cancel').disabled = busy || !canCancel();
    $('new-task').disabled = busy;
    $('adopt').disabled = busy || !canAdopt() || !$('adopt-check').checked || !$('review-note').value.trim();
  }
  async function action(fn, fallback) { if (busy) return; busy = true; notice(); syncButtons(); stopPolling(); try { await fn(); } catch (error) { notice(fallback ? fallback(error) : error.message); } finally { busy = false; syncButtons(); schedulePoll(); } }
  function newRequestId() { const bytes = new Uint8Array(16); crypto.getRandomValues(bytes); return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join(''); }
  function budgetHint() {
    const level = $('level').value;
    $('budget').querySelector('[value="2"]').disabled = level !== 'medium';
    if (level !== 'medium') $('budget').value = '1';
    text('budget-hint', t(level === 'simple' ? 'simpleBudget' : level === 'complex' ? 'complexBudget' : 'mediumBudget'));
  }
  function invalidatePlan() { formRevision++; reviewed = null; show('plan-card',false); $('confirm-plan').checked = false; if (!currentRoute) step(1); syncButtons(); }
  function labeledField(tag, name, key, className) { const label = el('label',t(key),className || ''); const input = document.createElement(tag); input.className = name; input.id = name+'-'+fieldSerial; label.htmlFor = input.id; label.append(input); return [label,input]; }
  function addField(defaultName = '', defaultType = 'string', defaultValue = '') {
    if ($('fields').children.length >= 12) return;
    fieldSerial++;
    const row = el('div','','field-row');
    const [labelName,name] = labeledField('input','field-name','name'); name.required = true; name.maxLength = 40; name.pattern = '[A-Za-z][A-Za-z0-9_]{0,39}'; name.value = defaultName; name.autocomplete = 'off';
    const [labelType,type] = labeledField('select','field-type','type');
    for (const kind of ['string','integer','boolean','array']) { const o=el('option',kind); o.value=kind; type.append(o); } type.value=defaultType;
    const [labelExpected,expected] = labeledField('input','field-expected','expected','expected-field'); expected.maxLength=1000; expected.placeholder=t('expectedHint'); expected.value=defaultValue; expected.autocomplete='off';
    const remove = el('button','×','secondary remove-field'); remove.type='button'; remove.title=t('removeField'); remove.setAttribute('aria-label',t('removeField')); remove.onclick=()=>{ if ($('fields').children.length>1) { row.remove(); refreshFields(); invalidatePlan(); } };
    row.append(labelName,labelType,labelExpected,remove); $('fields').append(row); refreshFields();
  }
  function refreshFields() { const count=$('fields').children.length; $('add-field').disabled=count>=12; for (const node of $('fields').querySelectorAll('.remove-field')) node.disabled=count<=1; }
  function getTask() {
    const project_id=$('project').value;
    if (!project_id) throw Error(t('chooseProject'));
    const title=$('task-title').value.trim(), brief=$('brief').value.trim(), level=$('level').value, budget=Number($('budget').value);
    const required=Object.create(null), expected=Object.create(null);
    for (const row of $('fields').children) {
      const name=row.querySelector('.field-name').value.trim(), type=row.querySelector('.field-type').value, raw=row.querySelector('.field-expected').value.trim();
      if (!/^[A-Za-z][A-Za-z0-9_]{0,39}$/.test(name) || Object.hasOwn(required,name)) throw Error(t('invalidFields'));
      required[name]=type;
      if (raw) { let value; try { value=JSON.parse(raw); } catch { throw Error(t('invalidExpected')+' '+name); }
        if (type==='string' && typeof value!=='string' || type==='integer' && !Number.isSafeInteger(value) || type==='boolean' && typeof value!=='boolean' || type==='array' && !Array.isArray(value)) throw Error(t('invalidExpected')+' '+name);
        expected[name]=value;
      }
    }
    return {project_id,task:{title,brief,level,required,expected},budget,request_id:newRequestId()};
  }
  addField('answer'); budgetHint();
  $('add-field').onclick=()=>{ addField(); invalidatePlan(); };
  $('task-form').addEventListener('input',()=>invalidatePlan());
  $('task-form').addEventListener('change',()=>{budgetHint();invalidatePlan();});
  $('task-form').onsubmit = event => { event.preventDefault(); action(async()=>{
    const requested=getTask(), version=formRevision; const result=await api('/api/adaptive/preview',requested);
    if (version!==formRevision) throw Error(t('changed'));
    if (!result?.plan || typeof result.plan!=='object' || typeof result.approval!=='string' || !result.approval) throw Error(t('invalidResponse'));
    // Never use a preview to silently mutate or relax its request limit.
    const plan=result.plan;
    if (plan.project_id!==requested.project_id || !number(plan.max_calls) || plan.max_calls<1 || plan.max_calls>requested.budget || plan.files!==false) throw Error(t('invalidResponse'));
    reviewed={plan,approval:result.approval};
    const models=Array.isArray(plan.models)?plan.models.filter(x=>typeof x==='string').join(' → '):'—';
    $('plan-metrics').replaceChildren(metric(t('models'),models),metric(t('modelBudget'),format(plan.max_calls)),metric(t('deadline'),format(plan.deadline_seconds)+' '+t('seconds')),metric(t('risk'),['low','moderate','higher'].includes(result.summary?.risk)?t('risk_'+result.summary.risk):'—'));
    text('plan-json',JSON.stringify(plan,null,2));
    $('confirm-plan').checked=false;show('plan-card');step(2);$('plan-card').scrollIntoView({block:'start'});
  }); };
  $('confirm-plan').onchange=syncButtons;
  $('edit-plan').onclick=()=>{invalidatePlan();$('task-title').focus();};
  $('confirm').onclick=()=>action(async()=>{
    if (!reviewed || !$('confirm-plan').checked) throw Error(t('invalidPlan'));
    const exact=reviewed;
    const result=await api('/api/adaptive/confirm',exact);
    if (!validId(result?.run_id)) throw Error(t('invalidRequest'));
    reviewed=null;$('confirm-plan').checked=false;
    navigate(result.run_id,result);
    await loadHistory().catch(error=>notice(error.message));
  },error=>error.message+' '+t('uncertainConfirm'));
  function canCancel() { return route && ['active','queued','running','checking','planned','ready','awaiting_owner','pending'].includes(route.state); }
  function canAdopt() {
    if (!route || route.state!=='awaiting_owner' || !selected || selected.run_id!==currentRoute) return false;
    const a=route.attempts.find(a=>a.job_id===selected.id);
    return Boolean(a?.adoptable===true && selected.adoption_blocked===false && selected.task_current===true && number(selected.task_attempt) && typeof selected.draft==='string' && selected.draft.trim() && selected.draft.length<=4000);
  }
  function stopPolling() { if (timer!==null) { clearTimeout(timer); timer=null; } }
  function schedulePoll() {
    stopPolling(); if (busy || !currentRoute || route && terminal.has(route.state)) return;
    timer=setTimeout(async()=>{timer=null;if (busy) {schedulePoll();return;} try {await refreshRoute();} catch(error){notice(error.message);} finally {schedulePoll();}},1600);
  }
  function clearDetail() { detailSerial++;compareSerial++;selected=null;show('detail-card',false);show('comparison',false);show('adopt-form',false);$('review-note').value='';$('adopt-check').checked=false;syncButtons(); }
  function navigate(id, initial) {
    if (!validId(id)) throw Error(t('invalidRequest'));
    if (location.hash!=='#run='+id) history.pushState(null,'','#run='+id);
    openRoute(id,initial);
  }
  function openRoute(id, initial) {
    if (id===currentRoute&&!initial) return;
    stopPolling();routeEpoch++;requestSerial++;currentRoute=id;route=null;attemptsSignature='';reviewed=null;clearDetail();show('compose',false);show('plan-card',false);show('run-card');show('cancel-block',false);$('cancel-details').open=false;text('run-title',t('route'));text('run-state',t('loading'));$('run-state').className='badge neutral';text('run-phase',t('requestId')+' · '+id);$('run-metrics').replaceChildren();text('attempt-count','');$('attempt-list').replaceChildren(el('p',t('loading'),'sub'));show('run-note',false);$('graph-link').href='/#graph?run='+id;step(3);syncButtons();markHistory();
    if (initial) { try { presentRoute(initial); } catch (error) {notice(error.message);} schedulePoll(); }
    else refreshRoute().catch(error=>notice(error.message)).finally(schedulePoll);
  }
  function openNew() { stopPolling();routeEpoch++;requestSerial++;currentRoute='';route=null;reviewed=null;clearDetail();show('run-card',false);show('plan-card',false);show('compose');step(1);markHistory();syncButtons(); }
  function followHash() { const hash=new URLSearchParams(location.hash.slice(1)); const id=hash.get('run'); if (validId(id)) { if(id!==currentRoute) openRoute(id); } else if (currentRoute) openNew(); }
  addEventListener('hashchange',followHash);addEventListener('popstate',followHash);
  $('new-task').onclick=()=>{ if(busy)return;history.pushState(null,'',location.pathname);openNew();$('task-title').focus(); };
  $('refresh').onclick=()=>action(refreshRoute);
  $('cancel').onclick=()=>action(async()=>{
    if (!canCancel()) throw Error(t('changed'));
    const id=currentRoute,epoch=routeEpoch; requestSerial++;
    const result=await api('/api/adaptive/cancel',{run_id:id});
    if (epoch!==routeEpoch||id!==currentRoute)return;
    presentRoute(result);$('cancel-details').open=false;notice(t('cancelledNotice'),true);await loadHistory().catch(error=>notice(error.message));
  },error=>error.message+' '+t('uncertainCancel'));
  async function refreshRoute() {
    if (!currentRoute)return;
    const id=currentRoute,epoch=routeEpoch,serial=++requestSerial;
    const result=await api('/api/adaptive/status',{run_id:id});
    if (epoch===routeEpoch&&id===currentRoute&&serial===requestSerial)presentRoute(result);
  }
  function checkSummary(attempt) {
    let list=attempt.checks;
    if(typeof list==='string'){try{list=JSON.parse(list);}catch{list=null;}}
    if (Array.isArray(list)&&list.length) { const total=list.length,pass=list.filter(x=>x===true||x?.passed===true).length; const known=list.filter(x=>typeof x==='boolean'||typeof x?.passed==='boolean').length;
      const scope=attempt.validation?.scope;
      return {label:(known<total?t('partialChecks'):pass===total?t('passed'):t('failedChecks'))+' · '+pass+'/'+total+(scope==='structure_only'?' · '+t('structureOnly'):scope==='structure_and_values'?' · '+t('structureValues'):''),kind:known<total?'partialChecks':pass===total?'passed':'failedChecks'};
    }
    const v=typeof attempt.validation==='string'?attempt.validation:attempt.validation?.status;
    if (['failed','fail','invalid'].includes(v))return {label:t('failedChecks'),kind:'failedChecks'};
    if (['passed','pass','valid'].includes(v))return {label:t('passed'),kind:'passed'};
    return {label:t('notChecked'),kind:'notChecked'};
  }
  function usageLine(attempt) {
    const u=attempt.usage&&typeof attempt.usage==='object'?attempt.usage:{};
    const labels=[];if(number(u.input_tokens))labels.push(t('input')+' '+format(u.input_tokens));if(number(u.output_tokens))labels.push(t('output')+' '+format(u.output_tokens));if(number(u.cached_input_tokens))labels.push(t('cache')+' '+format(u.cached_input_tokens));
    if (!labels.length)return t('noUsage');
    // Codex cache reads are already part of reported input; never add them.
    return labels.join(' · ');
  }
  function presentRoute(result) {
    if (!result || result.run_id!==currentRoute || typeof result.state!=='string' || !Array.isArray(result.attempts))throw Error(t('invalidRequest'));
    route={...result, attempts:result.attempts.filter(a=>validId(a?.job_id))};
    text('run-title',typeof result.title==='string'&&result.title?result.title:t('route'));
    const label=badge(result.state);$('run-state').className=label.className; text('run-state',label.textContent);
    text('run-phase',t('requestId')+' · '+result.run_id+(result.phase&&result.phase!==result.state?' · '+t(result.phase):''));
    const budget=number(result.budget)?result.budget:undefined, remaining=number(result.remaining)?result.remaining:undefined;
    const complete=number(result.reported_attempts)?result.reported_attempts:route.attempts.filter(a=>number(a.usage?.input_tokens)&&number(a.usage?.output_tokens)).length;
    const counts=route.attempts.flatMap(a=>[a.usage?.input_tokens,a.usage?.output_tokens].filter(number));
    const reported=number(result.reported_tokens)?result.reported_tokens:counts.length?counts.reduce((sum,n)=>sum+n,0):null;
    let time='—';try{if(typeof result.deadline==='number'&&Number.isFinite(result.deadline))time=new Intl.DateTimeFormat(language==='ru'?'ru-RU':'en-GB',{dateStyle:'short',timeStyle:'short'}).format(new Date(result.deadline*1000));}catch{}
    $('run-metrics').replaceChildren(metric(t('calls'),format(budget!==undefined&&remaining!==undefined&&remaining<=budget?budget-remaining:undefined)+' / '+format(budget)),metric(t('tokens'),format(reported)),metric(t('coverage'),format(complete)+' / '+format(route.attempts.length)),metric(t('deadline'),time));
    let note=result.state==='interrupted_unknown'?t('unknownNote'):['cancelled','stopped','expired','failed'].includes(result.state)?t('stoppedNote'):result.state==='awaiting_owner'?(result.owner_decision==='reject_or_replan'?t('replanNote'):t('ownerNote')):result.state==='accepted'?t('acceptedNote'):'';
    if(complete!==route.attempts.length)note+=(note?' ':'')+t('noUsagePartial');text('run-note',note);show('run-note',Boolean(note));show('cancel-block',canCancel());
    if (result.state==='awaiting_owner'||terminal.has(result.state))step(4);else step(3);
    text('attempt-count',format(route.attempts.length));
    const signature=JSON.stringify(route.attempts);
    if(signature!==attemptsSignature) {attemptsSignature=signature;renderAttempts();}
    syncDetail();syncButtons();markHistory();
  }
  function renderAttempts() {
    const attempts=$('attempt-list');attempts.replaceChildren();if (!route.attempts.length){attempts.append(el('p',t('noAttempts'),'sub'));return;}
    for (const [index,a] of route.attempts.entries()) {
      const row=el('article','','attempt'), top=el('div','','attempt-top'), status=badge(a.outcome_unknown?'interrupted_unknown':a.status,t(a.outcome_unknown?'interrupted_unknown':a.status));
      const ordinal=number(a.ordinal)?a.ordinal:index+1;top.append(el('h3',t('attempt')+' '+ordinal+' · '+(typeof a.model==='string'?a.model:'—')),status);row.append(top);
      if(validId(a.parent_id)){const parent=route.attempts.find(x=>x.job_id===a.parent_id);row.append(el('p',t('linked')+' '+(parent?.ordinal??a.parent_id),'attempt-relation'));}
      const summary=checkSummary(a),checks=el('div','','attempt-checks');checks.append(badge(summary.kind,t('checks')+': '+summary.label),badge(a.adopted?'adopted':a.adoptable?'available':'rejected',a.adopted?t('adopted'):a.adoptable?t('available'):t('rejected')));row.append(checks);
      const footer=el('div','','attempt-footer'),button=el('button',t('inspect'),'secondary small');button.type='button';button.dataset.jobId=a.job_id;button.onclick=()=>inspectAttempt(a.job_id);footer.append(el('p',usageLine(a),'sub'),button);row.append(footer);attempts.append(row);
    }
  }
  function detailTitle(id) { const a=route?.attempts.find(a=>a.job_id===id);return a?t('attempt')+' '+(a.ordinal??'')+' · '+(a.model??''):t('draft'); }
  async function fetchDetail(id) { if (!validId(id) || !route?.attempts.some(a=>a.job_id===id))throw Error(t('changed'));const result=await api('/api/provider/'+id+'/detail',{});if(result?.id!==id||result.run_id!==currentRoute)throw Error(t('changed'));return result; }
  async function inspectAttempt(id) {
    const epoch=routeEpoch,serial=++detailSerial;compareSerial++;notice();selected=null;show('detail-card');show('comparison',false);show('adopt-form',false);show('compare-block',false);text('detail-status',t('loading'));text('draft','');text('detail-note','');show('detail-note',false);$('review-note').value='';$('adopt-check').checked=false;syncButtons();
    try {
      const detail=await fetchDetail(id);if(epoch!==routeEpoch||serial!==detailSerial)return;selected=detail;text('draft-title',detailTitle(id));text('detail-status',t(detail.status)+' · '+id);text('draft',typeof detail.draft==='string'&&detail.draft.trim()?detail.draft:t('noDraft'));
      const other=route.attempts.filter(a=>a.job_id!==id&&a.task_id===detail.task_id);const selector=$('compare-select');selector.replaceChildren();for(const a of other){const o=el('option',detailTitle(a.job_id));o.value=a.job_id;selector.append(o);}show('compare-block',Boolean(other.length));syncDetail();syncButtons();$('detail-card').scrollIntoView({block:'start'});
    } catch (error) {if(epoch===routeEpoch&&serial===detailSerial){text('detail-status',error.message);notice(error.message);}}
  }
  function syncDetail() {
    if(!selected)return;
    const a=route?.attempts.find(x=>x.job_id===selected.id);const already=Boolean(a?.adopted||selected.adopted_at);const eligible=canAdopt();
    let message=already?t('alreadyAccepted'):eligible?'':selected.draft?.length>4000?t('oversized'):t('notAdoptable');
    text('detail-note',message);show('detail-note',Boolean(message));show('adopt-form',eligible);
  }
  $('close-detail').onclick=clearDetail;
  $('compare').onclick=async()=>{
    if (!selected) return;
    const own=selected.id,id=$('compare-select').value,epoch=routeEpoch,serial=++compareSerial;notice();show('comparison');text('compare-title',detailTitle(id));text('compare-draft',t('loading'));
    try {const detail=await fetchDetail(id);if (epoch===routeEpoch&&serial===compareSerial&&selected?.id===own){text('compare-title',detailTitle(id));text('compare-draft',typeof detail.draft==='string'&&detail.draft.trim()?detail.draft:t('noDraft'));}}
    catch (error){if(epoch===routeEpoch&&serial===compareSerial){text('compare-draft',error.message);notice(error.message);}}
  };
  $('review-note').oninput=syncButtons;$('adopt-check').onchange=syncButtons;
  $('adopt-form').onsubmit=event=>{event.preventDefault();action(async()=>{
    if(!canAdopt()||!$('adopt-check').checked)throw Error(t('changed'));
    const original=selected,note=$('review-note').value.trim(),epoch=routeEpoch;
    const detail=await fetchDetail(original.id);
    if(epoch!==routeEpoch||selected?.id!==original.id||detail.adoption_blocked!==false||detail.task_current!==true||detail.task_attempt!==original.task_attempt||detail.draft!==original.draft||!note)throw Error(t('changed'));
    await api('/api/provider/'+detail.id+'/adopt',{report:detail.draft,review_note:note,verdict:'',expected_attempt:detail.task_attempt,approve_step:true});
    if(epoch!==routeEpoch)return;
    $('adopt-check').checked=false;$('review-note').value='';show('adopt-form',false);notice(t('acceptedNotice'),true);await refreshRoute().catch(error=>notice(t('acceptedNotice')+' '+error.message,true));await loadHistory().catch(error=>notice(t('acceptedNotice')+' '+error.message,true));
  });};
  function markHistory(){for(const link of $('history').querySelectorAll('[data-route-id]')) { const active=link.dataset.routeId===currentRoute;link.classList.toggle('active',active);if(active)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');}}
  async function loadHistory() {
    const serial=++historySerial; const result=await api('/api/adaptive/list',{});if(serial!==historySerial)return;if(!Array.isArray(result?.routes))throw Error(t('invalidRequest'));
    const list=$('history');list.replaceChildren();for(const item of result.routes){if(!validId(item?.run_id))continue;const a=el('a','','history-item');a.href='#run='+item.run_id;a.dataset.routeId=item.run_id;a.append(el('span',typeof item.title==='string'?item.title:item.run_id,'history-title'),badge(item.state));list.append(a);}if(!list.children.length)list.append(el('p',t('noRoutes'),'sub'));markHistory();
  }
  $('load-history').onclick=()=>loadHistory().catch(error=>notice(error.message));
  async function loadProjects(){const state=await api('/api/state');const projects=Array.isArray(state?.projects)?state.projects.filter(p=>p&&p.path===null&&typeof p.id==='string'):[];const project=$('project');project.replaceChildren();for(const p of projects){const o=el('option',p.name||p.id);o.value=p.id;project.append(o);}show('empty-projects',!projects.length);syncButtons();}
  async function initialize(){syncButtons();followHash();const results=await Promise.allSettled([loadProjects(),loadHistory()]);const error=results.find(x=>x.status==='rejected');if(error)notice(error.reason.message);}
  initialize();
})();
