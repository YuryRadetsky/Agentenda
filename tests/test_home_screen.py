"""Run the shipped home-screen code in Node; no browser or network is used."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentdesk.adaptive import cancel_route, custom_plan, execute, fingerprint
from agentdesk.provider_transport import binary_identity
from agentdesk.store import Store

APP = Path(__file__).resolve().parents[1] / 'agentdesk' / 'static' / 'app.js'


def section(start, end):
    source = APP.read_text()
    first = source.index(start)
    return source[first:source.index(end, first)]


@unittest.skipUnless(shutil.which('node'), 'Node is not installed')
class HomeScreenTests(unittest.TestCase):
    def node(self, script):
        done = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_every_refusal_explained_on_screen_is_a_real_server_message(self):
        parts = self.node('const DeskI18n={t:x=>x};' + section('const startReasons=[', 'function startReason(')
                          + section('const resultReasons=[', 'function resultReason(')
                          + section('const workReasons=[', '// What one press does')
                          + 'console.log(JSON.stringify([...startReasons,...resultReasons,...localReasons,...workReasons].map(x=>x[0])))')
        server = ''.join(p.read_text() for p in APP.parents[1].glob('*.py'))
        self.assertEqual([p for p in parts if p not in server], [])

    def flow(self, route, state, jobs=()):
        route = {'step': 'edit', 'stage': 'editing', 'status': 'running', 'reserved': 1, 'limit': 3, 'seconds_left': 601, 'job_id': 'a1'} | route
        return self.node('const DeskI18n={t:x=>x};' + section('const named=', 'function createPlan(') + section('const localSteps=', 'function stopTask(')
                         + section('const stepNames=', 'function stepList(')
                         + 'console.log(JSON.stringify(taskFlow(' + json.dumps([route, state, list(jobs)])[1:-1] + ')))')

    def test_task_shows_its_step_and_the_reason_it_stopped(self):
        marks = lambda flow: [s[1] for s in flow['steps']]
        editing = self.flow({'agent': 'claude'}, 'active')
        self.assertEqual(marks(editing), ['now', '', '', ''])
        self.assertIn('Claude Code', editing['note'])
        self.assertIn('1', editing['usage'])
        self.assertIn('11', editing['usage'])                       # a limit, rounded up to minutes
        self.assertIn('Тесты не прошли', self.flow({'stage': 'repairing'}, 'active')['note'])
        checking = {'step': 'tests', 'stage': 'checking'}
        self.assertEqual(marks(self.flow(checking, 'active', [{'id': 'a1', 'review': []}])), ['ok', 'now', '', ''])
        self.assertEqual(marks(self.flow(checking, 'active', [{'id': 'a1', 'review': [{'status': 'running'}]}])), ['ok', 'ok', 'now', ''])
        self.assertEqual(marks(self.flow({'step': 'decision', 'status': 'awaiting_owner'}, 'attention')), ['ok', 'ok', 'ok', 'now'])
        stopped = {'step': 'tests', 'stage': 'stopped', 'status': 'needs_attention', 'error': 'Quality check did not pass; budget'}
        failed = self.flow(stopped, 'failed', [{'id': 'a1', 'adoption_status': 'not_started'}])
        self.assertEqual(marks(failed), ['ok', 'bad', '', ''])
        self.assertIn('Проект не изменён', failed['note'])
        self.assertNotIn('ревью', failed['note'])                   # the step is known, so the reason names it
        self.assertIn('Ревью', self.flow(stopped | {'step': 'review'}, 'failed')['note'])
        # An application that was started may have changed the project already.
        self.assertNotIn('Проект не изменён', self.flow(stopped, 'failed', [{'id': 'a1', 'adoption_status': 'interrupted_unknown'}])['note'])

    def test_background_refresh_keeps_menus_and_typing(self):
        script = """
        let page='overview',activeRun='r',drawn=0,managedSignature='s',flow={steps:[['Edit','now']],note:'n',usage:'17'},focused=false;
        const location={hash:''},line={textContent:''},document={activeElement:{matches:()=>focused}};
        const $=id=>id==='#modal'?{open:false}:id==='.selected-run .task-flow .mini'?line:id==='.home-board'?{}:null;
        const homeTasks=()=>[{run:'r',flow,action:'Stop'}],render=()=>{drawn++;taskSignature=flowState(shownTask());};
        """ + section('let taskSignature=', 'async function loadManagedLive(') + """
        const seen=[];render();paintManaged();seen.push(drawn);
        flow={...flow,usage:'16'};paintManaged();seen.push(drawn,line.textContent);      // only the time left changed
        flow={...flow,steps:[['Edit','ok']]};paintManaged();seen.push(drawn);             // the step changed
        page='live';focused=true;paintManaged();seen.push(drawn,managedSignature);        // typing; the next poll retries
        focused=false;paintManaged();seen.push(drawn);
        console.log(JSON.stringify(seen));
        """
        self.assertEqual(self.node(script), [1, 1, '16', 2, 2, '', 3])

    def test_a_session_that_waits_for_the_owner_is_never_hidden_below(self):
        groups = self.node(section('const homeGroup=', '\n') + ';console.log(JSON.stringify(' + json.dumps([
            {'state': 'attention', 'outside': True}, {'state': 'attention', 'outside': True, 'check': True}, {'state': 'active', 'outside': True},
            {'state': 'recorded', 'outside': True}, {'state': 'done', 'outside': True}, {'state': 'active'}, {'state': 'recorded'}, {'state': 'failed'}]) + '.map(homeGroup)))')
        self.assertEqual(groups, ['attention', 'outside', 'outside', 'outside', 'done', 'active', 'active', 'failed'])

    def test_claude_tasks_are_never_described_as_codex(self):
        lines = self.node('const DeskI18n={t:x=>x};' + section('const named=', 'function createPlan(')
                          + section('const localSteps=', 'function stopTask(')
                          + 'const m="Editor did not complete; no automatic retry";'
                          'console.log(JSON.stringify([resultReason(m,null,"claude"),resultReason(m),named("Codex","claude")]))')
        self.assertIn('Claude Code', lines[0])
        self.assertNotIn('Codex', lines[0])
        self.assertIn('Codex', lines[1])
        self.assertEqual(lines[2], 'Claude Code')

    def test_refresh_waits_until_the_press_becomes_a_click(self):
        script = '''
        const document=Object.assign(new EventTarget(),{activeElement:null}),modal=Object.assign(new EventTarget(),{open:false}),drawn=[],seen=[];
        const previous={contains:()=>false,replaceWith:next=>drawn.push(next)},content={firstElementChild:previous};
        const $=id=>id==="#modal"?modal:content;let data={},stateFingerprint="s",lastLiveFingerprint="l",page="live",tick=0;
        const [overview,agents,projects,workflows,activity,settings,sessions,review,launch]=Array(9).fill(()=>0),live=()=>++tick;
        const fire=(type,extra={})=>document.dispatchEvent(Object.assign(new Event(type),{button:0},extra));
        const wait=()=>new Promise(done=>setTimeout(done,200));
        ''' + section('let viewPressed=false', 'let revealTeam=false;') + '''
        (async()=>{
          render();seen.push(drawn.length);                                  // idle: immediate
          fire("pointerdown");render();render();seen.push(drawn.length);     // pressed: held back
          fire("pointerup");seen.push(drawn.length);                         // the click has not arrived yet
          document.addEventListener("click",()=>{render();seen.push(drawn.length);},{once:true});
          fire("click");await wait();seen.push(drawn.length);                // handler renders now, held refresh follows
          fire("pointerdown");render();fire("pointercancel");await wait();seen.push(drawn.length);   // scrolling by touch
          fire("pointerdown",{button:2});render();seen.push(drawn.length);   // context menu never blocks refreshes
          fire("pointerdown");render();modal.open=true;fire("pointerup");await wait();seen.push(drawn.length);
          modal.open=false;modal.dispatchEvent(new Event("close"));seen.push(drawn.length);
          const field={matches:()=>true,closest:()=>field};
          document.activeElement=field;fire("pointerdown");render();fire("pointerup");await wait();
          seen.push(drawn.length,stateFingerprint+lastLiveFingerprint);      // typing is kept; the next poll redraws
          document.activeElement=null;flushView();seen.push(drawn.length);
          Object.defineProperty(document,"closest",{value:()=>document});    // native menus may never report the release
          fire("pointerdown");render();seen.push(drawn.length);
          console.log(JSON.stringify(seen));
        })();
        '''
        self.assertEqual(self.node(script), [1, 1, 1, 2, 3, 4, 5, 5, 6, 6, '', 7, 8])

    def steps(self, runs, jobs, workflows=()):
        script = 'let data=' + json.dumps({'runs': runs, 'workflows': list(workflows)}) + ',managedReading=' + json.dumps(jobs and {'jobs': jobs[0]}) + ''';
        const managedActive=new Set(["running"]),managedAttention=new Set(["needs_review","obsolete"]);
        ''' + section('const routeOf=', 'function latestAttempt(') + '''
        console.log(JSON.stringify(nextSteps().map(({run,task,state})=>[run.id,task.id,state])));
        '''
        return self.node(script)

    def test_task_is_listed_from_creation_until_an_attempt_takes_over(self):
        task = lambda name, status, ready=False: {'id': name, 'status': status, 'ready': ready}
        run = lambda *tasks: [{'id': 'r', 'tasks': list(tasks)}]
        job = lambda status: ([{'id': 'j', 'run_id': 'r', 'task_id': 'a', 'status': status}],)
        fresh = run(task('a', 'pending', True), task('b', 'pending'))
        self.assertEqual(self.steps(fresh, ([],)), [['r', 'a', 'attention']])
        self.assertEqual(self.steps(fresh, None), [])
        for status in ('prepared', 'running', 'needs_review'):
            self.assertEqual(self.steps(fresh, job(status)), [], status)
        # A finished or cancelled attempt must not hide the step that comes next.
        self.assertEqual(self.steps(run(task('a', 'done'), task('b', 'pending', True)), job('applied')), [['r', 'b', 'attention']])
        self.assertEqual(self.steps(fresh, job('cancelled')), [['r', 'a', 'attention']])
        self.assertEqual(self.steps(run(task('a', 'awaiting_approval'), task('b', 'pending', True)), ([],)), [['r', 'a', 'attention']])
        self.assertEqual(self.steps(run(task('a', 'failed'), task('b', 'pending')), ([],)), [['r', 'a', 'failed']])
        self.assertEqual(self.steps(run(task('a', 'running')), ([],)), [['r', 'a', 'recorded']])
        self.assertEqual(self.steps(run(task('a', 'done'), task('b', 'cancelled')), ([],)), [])

        # An outdated copy keeps its own row and must not hide another step.
        self.assertEqual(self.steps(run(task('a', 'done'), task('b', 'pending', True)), job('obsolete')), [['r', 'b', 'attention']])
        self.assertEqual(self.steps(fresh, job('obsolete')), [])
        # Parallel work must not hide a step that waits for approval.
        waiting = run(task('a', 'running'), task('b', 'awaiting_approval'), task('c', 'pending', True))
        self.assertEqual(self.steps(waiting, job('running')), [['r', 'b', 'attention']])

    def test_code_task_keeps_one_row_until_the_owner_decides(self):
        run = [{'id': 'r', 'tasks': [{'id': 'a', 'status': 'pending', 'ready': True}]}]
        job = lambda name, status, route=None, **extra: {'id': name, 'run_id': 'r', 'task_id': 'a', 'status': status, 'route': route} | extra
        route = lambda status, target: {'status': status, 'job_id': target, 'one_approval': True}

        def state(*jobs, open=True):
            return self.node('const managedActive=new Set(),managedAttention=new Set();' + section('const routeOf=', 'function nextSteps(')
                             + 'const jobs=' + json.dumps(jobs) + ';console.log(JSON.stringify(routeState(jobs[0],routeOf(jobs[0],jobs),' + json.dumps(open) + ')))')
        cases = {
            'active': [(job('a1', 'released', route('running', 'a1')),),                       # between two attempts
                       (job('a2', 'prepared'), job('a1', 'released', route('running', 'a2')))],
            'attention': [(job('a2', 'needs_review'), job('a1', 'released', route('awaiting_owner', 'a2'))),
                          (job('a1', 'applied', route('awaiting_owner', 'a1'), pending_action='record_task_result'),)],
            'failed': [(job('a1', 'cancelled', route('cancelled', 'a1')),),
                       (job('a1', 'needs_review', route('needs_attention', 'a1')),),
                       (job('a1', 'interrupted_unknown', route('interrupted_unknown', 'a1')),),
                       (job('a1', 'released', route('needs_attention', 'a1')),)],                 # the repair copy was never made
        }
        for expected, examples in cases.items():
            for jobs in examples:
                self.assertEqual(state(*jobs), expected)
                self.assertEqual(self.steps(run, (list(jobs),)), [], jobs)   # no duplicate "next step" row
        for closed in (job('a1', 'released', route('awaiting_owner', 'a1')), job('a1', 'applied', route('awaiting_owner', 'a1')),
                       job('a1', 'needs_review', route('awaiting_owner', 'a1') | {'one_approval': False}), job('a1', 'needs_review')):
            self.assertEqual(state(closed), '')
        self.assertEqual(state(job('a1', 'released', route('needs_attention', 'a1')), open=False), '')

    def test_repaired_result_replaces_the_released_first_attempt(self):
        def latest(*jobs):
            return self.node('const managedActive=new Set(["running"]);' + section('function latestAttempt(', '\n}\n')
                             + '\n}\nconsole.log(JSON.stringify(latestAttempt(' + json.dumps(jobs) + ',new Map()).id))')
        first = {'id': 'first', 'status': 'released', 'route': {'status': 'awaiting_owner'}}
        self.assertEqual(latest({'id': 'final', 'status': 'needs_review'}, first), 'final')
        self.assertEqual(latest({'id': 'final', 'status': 'running'}, first), 'final')
        self.assertEqual(latest({'id': 'old', 'status': 'needs_review'}, first | {'status': 'needs_review'}), 'first')

    def test_a_transfer_asks_only_when_it_must(self):
        steps = self.node(section('function workStep(', '// A session shown') + """console.log(JSON.stringify([
            workStep({project:null},{}),workStep({project:null},{folder:'/a'}),workStep({project:'/a',busy:true},{}),
            workStep({project:'/a',busy:true},{sure:true}),workStep({project:'/a'},{})]))""")
        self.assertEqual(steps, ['folder', 'move', 'busy', 'move', 'move'])

    def test_a_separate_copy_is_named_after_its_project(self):
        names = self.node('const DeskI18n={t:x=>x};' + section('function folderName(', '// A session shown') + """console.log(JSON.stringify(
            ['/a/Shop','/a/Shop/.claude/worktrees/brave-name-1','/b/.codex/worktrees/1f/Shop'].map(folderName)))""")
        self.assertEqual(names, ['Shop', 'Shop (отдельная копия)', 'Shop (отдельная копия)'])

    def test_history_shows_each_known_session_once(self):
        found = self.node(section('function historyWorks(', 'function activity(') + """
            const works=[{session_id:'b',ids:['a','b']},{session_id:'c',ids:['c']}],seen='session_observed';
            const rows=[{action:seen,session_id:'a'},{action:seen,session_id:'b'},{action:seen,session_id:'x'},{action:'done',session_id:'c'},{action:seen,session_id:'c'}];
            console.log(JSON.stringify([historyWorks(rows,works).map(w=>w&&w.session_id),historyWorks(rows,null).length]))""")
        self.assertEqual(found, [['b', None, None, None, 'c'], 5])

    def test_launch_requires_a_current_approval_and_never_uses_preliminary_data(self):
        decisions = self.node(section('function launchReady(', 'async function confirmLaunch(') + """
            const ready={request_id:"id",fingerprint:"approved",manifest:{}};
            console.log(JSON.stringify([
                launchReady({plan:ready}),launchReady({plan:{...ready,blocked:"signed out"}}),
                launchReady({plan:{files:["file.py"],limits:{max_model_calls:3}}}),
                launchReady({plan:ready,checking:true}),launchReady({plan:ready,saving:true})
            ]))""")
        self.assertEqual(decisions, [True, False, False, False, False])

    def test_a_started_task_reloads_the_task_list_so_it_shows_its_own_name(self):
        calls = self.node('const DeskI18n={t:x=>x};' + section('function launchReady(', 'function launchLimits(') + """
            const calls=[],render=()=>{},toast=()=>{},named=x=>x,startDraft={};let activeRun=null;
            const api=async path=>{calls.push(path);return {run_id:"r",status:"running"};},closeReplaced=async()=>()=>{};
            const go=page=>calls.push(page),refresh=async()=>calls.push("refresh"),loadManagedLive=()=>{};
            let launchState={plan:{request_id:"id",fingerprint:"f",manifest:{}},request:{},again:{}};
            confirmLaunch(launchState).then(()=>console.log(JSON.stringify(calls)));""")
        self.assertEqual(calls, ['/api/worktrees/task-start', 'live', 'refresh'])

    def test_review_groups_diffs_by_file_and_counts_only_hunk_lines(self):
        diff = ("diff --git a/main.py b/main.py\n--- a/main.py\n+++ b/main.py\n"
                "@@ -10,2 +10,3 @@\n-old\n+new\n+extra\n context\n"
                "diff --git a/new file.py b/new file.py\n--- /dev/null\n+++ b/new file.py\n"
                "@@ -0,0 +1 @@\n+test\n")
        files = self.node(section('function reviewFiles(', 'async function loadReview(')
                          + 'console.log(JSON.stringify(reviewFiles(' + json.dumps(diff)
                          + ', [{path:"main.py"},{path:"new file.py"}])))')
        self.assertEqual([(f['path'], f['added'], f['deleted']) for f in files],
                         [('main.py', 2, 1), ('new file.py', 1, 0)])
        self.assertEqual([(r.get('before'), r.get('after')) for r in files[0]['lines'][-4:]],
                         [(10, None), (None, 10), (None, 11), (11, 12)])

    def test_sessions_search_project_names_and_match_both_apps(self):
        found = self.node('const DeskI18n={t:x=>x};' + section('function folderName(', '// A session shown')
                          + section('function workProjectName(', 'function workCard(') + """
            const projects=[{name:"Example Store",path:"/a/shop"}];
            const work={title:"Checkout retry",project:"/a/shop",provider:"codex",copies:{claude:"one",codex:"two"}};
            console.log(JSON.stringify([
                sessionMatches(work,"store RETRY","claude",projects),
                sessionMatches(work,"store unrelated","all",projects),
                sessionMatches({...work,copies:{codex:"two"}},"shop","claude",projects)
            ]))""")
        self.assertEqual(found, [True, False, False])

    def test_existing_session_links_only_target_native_apps(self):
        links = self.node(section('function sessionLink(', 'function existingSessionActions(') + """
            const id="a1234567-0000-4000-8000-0123456789ab";
            console.log(JSON.stringify([sessionLink("codex",id),sessionLink("claude",id),
                sessionLink("other",id),sessionLink("codex","../anything")]))""")
        self.assertEqual(links, ['codex://threads/a1234567-0000-4000-8000-0123456789ab',
                                 'claude://resume?session=a1234567-0000-4000-8000-0123456789ab', '', ''])

    def notices(self, script):
        return self.node("""
            const DeskI18n={t:x=>x},shown=[],opened=[],saved={},modal={open:false},$=()=>modal;
            const localStorage={getItem:k=>saved[k]??null,setItem:(k,v)=>{saved[k]=v;}},window={focus:()=>opened.push("focus")};
            const document={hasFocus:()=>focused};let focused=false,page="projects",answer="granted";
            class Notification{constructor(title,o){Object.assign(this,o,{title});shown.push(this);}close(){}
                static requestPermission(){return Promise.resolve(Notification.permission=answer);}}
            Notification.permission="default";window.Notification=Notification;const toast=()=>{},render=()=>{};
            const task=(state,more={})=>({key:"run/task",title:"Export",state,flow:{note:"Note"},open:()=>opened.push(state),...more});
            """ + section('const noticesOn=', 'async function loadManagedLive(') + script)

    def test_a_task_that_was_running_is_announced_once_when_it_needs_the_owner(self):
        shown = self.notices("""
            Notification.permission="granted";saved["desk.notices"]="on";
            notifyTasks([task("attention")]);                    // already waiting when the page opened
            const early=shown.length;
            notifyTasks([task("active")]);notifyTasks([task("attention")]);notifyTasks([task("attention")]);
            shown[0].onclick();
            notifyTasks([task("active")]);notifyTasks([task("failed")]);
            notifyTasks([task("active")]);notifyTasks([task("failed",{stopped:true})]);   // the owner pressed Stop
            notifyTasks([task("active",{flow:null})]);notifyTasks([task("attention",{flow:null})]);
            console.log(JSON.stringify([early,shown.map(n=>[n.title,n.body,n.tag]),opened]));""")
        self.assertEqual(shown, [0, [['Нужно твоё решение', 'Export', 'run/task'], ['Задача остановилась', 'Export. Note', 'run/task']],
                                 ['focus', 'attention']])

    def test_no_notice_without_consent_or_while_the_owner_is_looking(self):
        shown = self.notices("""
            const finish=()=>{notifyTasks([task("active")]);notifyTasks([task("attention")]);return shown.length;};
            const counts=[finish()];
            Notification.permission="granted";counts.push(finish());
            saved["desk.notices"]="on";focused=true;page="live";counts.push(finish());
            page="projects";counts.push(finish());
            modal.open=true;shown[0].onclick();
            console.log(JSON.stringify([counts,opened]));""")
        self.assertEqual(shown, [[0, 0, 0, 1], ['focus']])                 # an open window is never replaced

    def test_turning_notices_on_asks_the_browser_and_respects_a_refusal(self):
        found = self.notices("""
            (async()=>{answer="denied";const refused=await setNotices(true),kept=noticesOn();
            answer="granted";const allowed=await setNotices(true),on=noticesOn();
            await setNotices(false);console.log(JSON.stringify([refused,kept,allowed,on,noticesOn(),shown.length]));})();""")
        self.assertEqual(found, [False, False, True, True, False, 1])

    def test_the_team_map_fits_any_number_of_agents_and_any_window(self):
        bad = self.node(section('function teamLayout(', 'function orbitWorkspace(') + """
            const bad=[];
            for(const [w,h] of [[1500,700],[930,585],[600,900],[360,480]])for(let n=1;n<=70;n++){
                const small=w<700&&n>=10,card=small?[82,68]:[144,92],main=small?[140,110]:[174,118];
                const map=teamLayout(n,w,h,card,main),where=[w,h,n].join();
                const boxes=[{...map.main,w:main[0],h:main[1]},...map.points.map(p=>({...p,w:card[0],h:card[1]}))];
                if(map.points.length!==n)bad.push(where+" count");
                boxes.forEach((a,i)=>{
                    if(a.x-a.w/2<0||a.y-a.h/2<0||a.x+a.w/2>map.width||a.y+a.h/2>map.height)bad.push(where+" outside");
                    boxes.slice(i+1).forEach(b=>{if(Math.abs(a.x-b.x)<(a.w+b.w)/2+8&&Math.abs(a.y-b.y)<(a.h+b.h)/2+8)bad.push(where+" overlap");});
                });
                // In rows a line runs between the cards, never behind somebody else's.
                for(const p of map.points)if(p.gate!==undefined)for(const b of boxes.slice(1)){
                    const inside=(x1,x2,y1,y2)=>Math.max(x1,x2)>b.x-b.w/2&&Math.min(x1,x2)<b.x+b.w/2&&Math.max(y1,y2)>b.y-b.h/2&&Math.min(y1,y2)<b.y+b.h/2;
                    if(inside(map.main.x,map.main.x,map.main.y,p.gate)||inside(map.main.x,p.x,p.gate,p.gate)||(b.x!==p.x||b.y!==p.y)&&inside(p.x,p.x,p.gate,p.y))bad.push(where+" hidden line");
                }
            }
            const wide=teamLayout(32,1500,700,[144,92],[174,118]),tall=teamLayout(32,600,900,[144,92],[174,118]);
            if(Math.min(930/teamLayout(32,930,585,[144,92],[174,118]).width,585/teamLayout(32,930,585,[144,92],[174,118]).height)<.7)bad.push("32 agents are unreadable");
            if(wide.width/wide.height<1.5||tall.width/tall.height>1)bad.push("does not follow the window");
            console.log(JSON.stringify([...new Set(bad)].slice(0,12)));""")
        self.assertEqual(bad, [])

    def test_the_team_map_can_show_one_group_of_agents(self):
        found = self.node('const DeskI18n={t:x=>x};' + section('const teamGroups=', '// A small team stands in a circle') + """
            const agents=[{id:"c",status:"recorded",parent_id:"b"},{id:"b",status:"finished",parent_id:"a"},{id:"a",status:"recorded",parent_id:"main"},
                {id:"d",status:"stale",parent_id:"gone"},{id:"e",status:"recorded",parent_id:"f"},{id:"f",status:"finished",parent_id:"e"}];
            const ids=group=>shownAgents(agents,group).map(a=>a.id).join("");
            const above=(id,group)=>shownParent(agents.find(a=>a.id===id),agents,shownAgents(agents,group));
            console.log(JSON.stringify([ids(""),ids("active"),ids("idle"),above("c",""),above("c","active"),above("a","active"),above("d","attention"),above("e","done"),above("f","done")]));""")
        # An empty group shows everybody; a hidden parent gives way to the next visible one, then to the main agent.
        self.assertEqual(found, ['abcdef', 'ace', 'abcdef', 'b', 'a', None, None, 'f', None])

    def test_a_running_session_is_not_listed_twice(self):
        rows = self.node(section('function liveBesideWorks(', 'async function loadWorks(') + """console.log(JSON.stringify(
            liveBesideWorks([{key:'a'},{key:'b',team:true},{key:'c'}],[{session_id:'a'},{session_id:'b'}]).map(x=>x.key)))""")
        self.assertEqual(rows, ['b', 'c'])

    def test_cancelled_adaptive_route_asks_for_nothing(self):
        with tempfile.TemporaryDirectory() as folder, patch('agentdesk.adaptive.available', return_value=True), \
                patch('agentdesk.provider_execution.available', return_value=True):
            store = Store(Path(folder) / 'test.db')
            store.provider_execution.discovery = lambda p: {'identity': binary_identity(sys.executable), 'version': 'fixture'}
            project = store.add_project('Example Store')
            plan = custom_plan(project, {'title': 'Total', 'level': 'medium', 'brief': 'Compute 2+3',
                                         'required': {'total': 'integer'}, 'expected': {'total': 5}}, 2)
            execute(store, plan, fingerprint(plan),
                    lambda queue, job, stop: queue.finish(job['id'], job['fence'], {'draft': '{"total":5}', 'usage': {}}))
            state = store.state()
            run = state['runs'][0]
            self.assertEqual(run['tasks'][0]['status'], 'pending')
            cancel_route(store, run['id'])
            state = json.loads(json.dumps(store.state(), default=str))
            self.assertTrue(state['runs'][0]['tasks'][0]['ready'])
            self.assertEqual(self.steps(state['runs'], ([],), state['workflows']), [])


if __name__ == '__main__':
    unittest.main()
