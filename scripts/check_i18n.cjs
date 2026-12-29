/* Development QA: every explicitly localized UI string must have an English entry. */
const fs=require('fs');let acorn;
try{acorn=require('acorn')}catch{acorn=require('internal/deps/acorn/acorn/dist/acorn')}
const src=fs.readFileSync('agentdesk/static/i18n-en.js','utf8');
const dict=JSON.parse(src.match(/Object\.freeze\((\{[\s\S]*\})\);/)[1]);
const missing=new Set(),covered=new Set();
for(const path of ['agentdesk/static/app.js','agentdesk/static/worktrees.js']){
 const tree=acorn.parse(fs.readFileSync(path,'utf8'),{ecmaVersion:'latest',sourceType:'script'});
 function walk(n){if(!n||typeof n!=='object')return;
  if(n.type==='CallExpression'&&n.callee.type==='MemberExpression'&&n.callee.object.name==='DeskI18n'&&n.callee.property.name==='t'&&n.arguments[0]?.type==='Literal'){
    const k=n.arguments[0].value;if(typeof k==='string'&&/[А-Яа-яЁё]/.test(k)){covered.add(k);if(!Object.hasOwn(dict,k)||!dict[k].trim())missing.add(k);}
  }
  for(const v of Object.values(n)){if(Array.isArray(v))v.forEach(walk);else if(v&&typeof v==='object'&&v.type)walk(v);}
 }
 walk(tree);
}
if(missing.size){console.error([...missing].join('\n'));process.exitCode=1;}
console.log(covered.size+' JavaScript strings, '+missing.size+' missing translations');
// Test the display projection in isolation; no API, network or provider call.
const vm=require('vm'),assert=require('node:assert/strict');
const app=fs.readFileSync('agentdesk/static/app.js','utf8');
const ast=acorn.parse(app,{ecmaVersion:'latest',sourceType:'script'});
const fn=ast.body.find(n=>n.type==='FunctionDeclaration'&&n.id.name==='localizedState');
assert.ok(fn);
const sandbox={DeskI18n:{language:'en',t:s=>Object.hasOwn(dict,s)?dict[s]:s}};
vm.createContext(sandbox);vm.runInContext(app.slice(fn.start,fn.end),sandbox);
const synthetic={runs:[
 {id:'built',workflow_id:'general-development',title:'Задачи',orchestration:{kind_label:'Разработка',goal:'Задачи',constraints:'Настройки'},tasks:[{id:'one',spec:{title:'План задачи',deliverable:'Результат и список изменений'},result:'История'}]},
 {id:'custom',workflow_id:'custom',title:'Агенты',tasks:[{id:'two',spec:{title:'План задачи',deliverable:'Настройки'},result:'История'}]}
],workflows:[{id:'general-development',name:'Универсальная задача',steps:[{title:'План задачи',deliverable:'Результат и список изменений'}]}],builtin_roles:[]};
const before=JSON.stringify(synthetic),english=sandbox.localizedState(synthetic);
assert.notEqual(english.runs[0].tasks[0].spec.title,synthetic.runs[0].tasks[0].spec.title);
assert.equal(english.runs[0].title,'Задачи');assert.equal(english.runs[0].orchestration.goal,'Задачи');assert.equal(english.runs[0].orchestration.constraints,'Настройки');assert.equal(english.runs[0].tasks[0].result,'История');
assert.equal(english.runs[1],synthetic.runs[1]);assert.equal(JSON.stringify(synthetic),before);
sandbox.DeskI18n.language='ru';assert.equal(sandbox.localizedState(synthetic),synthetic);
console.log('Display-only projection preserves user content and stored data');
