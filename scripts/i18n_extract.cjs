/* Dev-only: parse static UI string literals, never user data. */
const fs=require('fs'),cp=require('child_process');let acorn;
try{acorn=require('acorn')}catch{acorn=require('internal/deps/acorn/acorn/dist/acorn')}
const CYR=/[А-Яа-яЁё]/;
function literals(source){const found=[];const tree=acorn.parse(source,{ecmaVersion:'latest',sourceType:'script'});function walk(node,parent,key){if(!node||typeof node!=='object')return;if(node.type==='Literal'&&typeof node.value==='string'&&CYR.test(node.value)){
 const propertyKey=(parent?.type==='Property'&&key==='key'&&!parent.computed)||(parent?.type==='MemberExpression'&&key==='property');const semanticComparison=parent?.type==='BinaryExpression'&&['===','!==','==','!='].includes(parent.operator);const switchLabel=parent?.type==='SwitchCase'&&key==='test';const already=parent?.type==='CallExpression'&&parent.callee?.type==='MemberExpression'&&parent.callee.object?.name==='DeskI18n'&&parent.callee.property?.name==='t';if(!propertyKey&&!semanticComparison&&!switchLabel&&!already)found.push({start:node.start,end:node.end,value:node.value});}
 for(const [k,v] of Object.entries(node)){if(k==='start'||k==='end'||k==='loc')continue;if(Array.isArray(v))v.forEach(x=>walk(x,node,k));else if(v&&typeof v==='object'&&v.type)walk(v,node,k)}}walk(tree,null,'');return found;}
function wrap(source){let values=literals(source);for(const n of values.sort((a,b)=>b.start-a.start))source=source.slice(0,n.start)+'DeskI18n.t('+source.slice(n.start,n.end)+')'+source.slice(n.end);return source;}
module.exports={literals,wrap};
if(require.main===module){let out=new Set();for(const f of ['agentdesk/static/app.js','agentdesk/static/worktrees.js'])for(const s of [fs.readFileSync(f,'utf8'),cp.execFileSync('git',['show','HEAD:'+f],{encoding:'utf8'})])for(const x of literals(s))out.add(x.value);process.stdout.write(JSON.stringify([...out]));}
