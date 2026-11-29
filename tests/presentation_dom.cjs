const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const base=__dirname,root=process.argv[2],mode=process.argv[3];
const harnessSource=fs.readFileSync(root+'/tests/progress_dom.cjs','utf8').split('async function run(')[0].replace("const fs = require('node:fs');",'').replace("const vm = require('node:vm');",'').replace("const assert = require('node:assert/strict');",'');
// Execute the retained existing harness plus current shipped product in one lexical context.
const script=fs.readFileSync(root+'/status-card/task.js','utf8'),html=fs.readFileSync(root+'/status-card/task.html','utf8'),css=fs.readFileSync(root+'/status-card/card.css','utf8')+'\n'+fs.readFileSync(root+'/status-card/shared.css','utf8');
const run=async()=>{
 const context=vm.createContext({fs,vm,assert,require,URL,Intl,AbortController,console,process,script,html,css,mode});
 vm.runInContext(harnessSource+String.raw`
 function all(n,tag){return [n,...n.children.filter(x=>typeof x!=='string').flatMap(x=>all(x,tag))].filter(x=>!tag||x.tagName===tag)}
 function button(n,text){const b=all(n,'button').find(x=>x.textContent.includes(text));assert.ok(b,'Expected selectable '+text);return b;}
 const candidate='candidate-one',stamp='2026-01-01T00:00:00Z';
 const work=(kind,label,state,url)=>({kind,label,title:kind==='epic'?'Improve the flight lifecycle':label+' detail',description:'Recorded useful context '+label,url:'https://github.com/example/project/'+(kind==='pr'?'pull/':'issues/')+url,work_status:{state,candidate,basis:state==='completed'?(kind==='pr'?'merged':'accepted'):'started',observed_at:stamp}});
 const links=mode==='review-order'?JSON.parse(process.env.FLIGHTCHECK_REVIEW_LINKS):[work('epic','#84','active',84),work('issue','#83','active',83),work('issue','#80','completed',80),work('pr','#134','completed',134),{kind:'issue',label:'#998',url:'https://github.com/example/project/issues/998',metadata:{provider_state:'open'}},{kind:'pr',label:'#999',url:'https://github.com/example/project/pull/999',metadata:{provider_state:'closed'}}];
 const order=['Plan','Interactive UI Approval','Implement','Cheap Tests','Independent Code Review','Authoritative Gates','Skeptical Evidence Review','Final Verdict','PR & Merge'];
 const names={'Interactive UI Approval':'UI Approval','Independent Code Review':'Code Review','Skeptical Evidence Review':'Evidence Review'};
 const initial=snapshot({links,workflow_version:'ui-after-plan-v1',stage_labels:names,stages:Object.fromEntries(order.map((k,i)=>[k,i===0?'completed':i===1?'current':i===4?'skipped':'pending'])),execution:{state:'verified',candidate,path:'/workspace/flight-one/SpringDev',kind:'worktree',branch:'codex/card',commit:'0123456789abcdef',host:'buildbox.example',historical:false}});
 (async()=>{
 const h=await harness(script,html);await h.start(initial);
 const update=async(data)=>{h.queue.push({data});await h.advance(5000)};
 if(mode==='review-stale'){
  assert.equal(h.byId('verdict').dataset.state,'recorded');
  const stale={...initial,freshness:{...initial.freshness,heartbeat_age_seconds:31}};
  await update(stale);assert.match(h.byId('connection-status').textContent,/Paused/);
  const defects=[];if(!/recorded|unverified|unknown|stale|unavailable/i.test(h.byId('checkout-name').textContent))defects.push('Received stale response restored verified header');
  await update(initial);assert.equal(h.byId('verdict').dataset.state,'recorded');
  h.queue.push({disconnect:true});await h.advance(5000);
  assert.equal(h.byId('verdict').textContent,'Pending');if(h.byId('verdict').dataset.state==='recorded')defects.push('Pending verdict retained recorded success state');
  await update(initial);assert.equal(h.byId('verdict').dataset.state,'recorded');assert.doesNotMatch(h.byId('checkout-name').textContent,/Last recorded|unverified|unavailable/);assert.deepEqual(defects,[],'All intermediate stale/transport defects must clear');
 }else if(mode==='review-heartbeat'){
  button(h.byId('links'),'#83').dispatch('click');const arrow=()=>h.byId('work-link-destination').children[0]?.href;const destination=arrow();
  const meaningful={...initial,freshness:{...initial.freshness,activity_at:'2026-01-01T00:01:00Z',activity_age_seconds:10}};
  await update(meaningful);assert.match(h.byId('progress-summary').textContent,/Last progress 10s ago/);assert.equal(arrow(),destination);
  const heartbeat={...meaningful,freshness:{...meaningful.freshness,publisher_heartbeat_at:'2026-01-01T00:01:15Z',heartbeat_age_seconds:0,activity_age_seconds:15}};
  await update(heartbeat);assert.match(h.byId('progress-summary').textContent,/Last progress 15s ago/,'Heartbeat alone cannot reset meaningful progress clock');assert.equal(arrow(),destination);
  h.queue.push({ok:false});await h.advance(5000);assert.match(h.byId('connection-status').textContent,/Connected.*Unavailable/);assert.match(h.byId('progress-summary').textContent,/Updates paused/);assert.equal(arrow(),destination);
  h.queue.push({disconnect:true});await h.advance(5000);assert.match(h.byId('connection-status').textContent,/Disconnected/);assert.equal(arrow(),destination);
  await update({...heartbeat,freshness:{...heartbeat.freshness,heartbeat_age_seconds:31,activity_age_seconds:25}});assert.match(h.byId('connection-status').textContent,/Paused/);assert.equal(arrow(),destination);
  await update({...heartbeat,freshness:{...heartbeat.freshness,activity_age_seconds:30}});assert.match(h.byId('connection-status').textContent,/Connected.*Live/);assert.match(h.byId('progress-summary').textContent,/Last progress 30s ago/);assert.equal(arrow(),destination);
  await update({...heartbeat,links:links.map(x=>x.label==='#83'?{...x,work_status:{...x.work_status,state:'pending',basis:'not_started'}}:x)});assert.equal(h.byId('work-link-detail').hidden,true);assert.equal(h.byId('work-link-destination').children.length,0);
 }else if(mode==='review-order'){
  const defects=[];const buttons=all(h.byId('links'),'button');
  if(!buttons[0].textContent.startsWith('#72'))defects.push('Recorded Work Link activity order was ignored');
  for(const [label,name] of [['#72','Recent issue name'],['#71','Earlier issue name'],['#81','Completed delivery name']]){
   const b=button(h.byId('links'),label);assert.equal(b.tagName,'button');
   if(!b.textContent.includes(name))defects.push('Visible number/name omitted for '+label);
  }
  button(h.byId('links'),'#72').dispatch('click');assert.equal(h.byId('work-link-detail').hidden,false);assert.equal(h.byId('work-link-destination').children[0].href,'https://github.com/example/project/issues/72');
  assert.deepEqual(defects,[]);
 }else if(mode==='review-ci'){
  const ci=[1,2].map(n=>({name:'CI '+n,kind:'pr',candidate,commit:'0123456789abcdef',state:n===1?'passed':'running',attempt:n,observed_at:stamp,url:'https://github.com/example/project/actions/runs/'+n}));
  await update({...initial,ci});button(h.byId('ci'),'CI 1').dispatch('click');button(h.byId('ci'),'CI 2').dispatch('click');
  const open=all(h.byId('ci')).filter(n=>n.className==='observation-detail'&&!n.hidden);
  assert.equal(open.length,1,'Changing CI selection must collapse previous panel immediately');
  assert.equal(all(h.byId('ci'),'a').length,1);assert.equal(all(h.byId('ci'),'a')[0].href,ci[1].url);assert.equal(all(h.byId('ci'),'a')[0].target,'_blank');assert.equal(all(h.byId('ci'),'a')[0].rel,'noopener noreferrer');
 }else if(mode==='identity'){
  assert.match(h.byId('checkout-line').textContent,/flight-one\/SpringDev/);assert.match(h.byId('checkout-line').textContent,/codex\/card/);assert.match(h.byId('checkout-line').textContent,/buildbox.example/);
  assert.ok(all(h.document).some(x=>x.textContent==='/workspace/flight-one/SpringDev'),'Full authorized path accessible');
  await update({...initial,execution:{...initial.execution,path:'/workspace/flight-two/SpringDev',branch:null,commit:'abcdef1234567890'}});
  assert.match(h.byId('checkout-line').textContent,/flight-two\/SpringDev/);assert.match(h.byId('checkout-line').textContent,/Detached.*abcdef/);
  h.queue.push({disconnect:true});await h.advance(5000);assert.match(h.byId('checkout-line').textContent,/flight-two\/SpringDev/);assert.match(h.byId('checkout-line').textContent,/recorded|unverified|unknown|stale/i);
  await update({...initial,execution:{...initial.execution,historical:true,path:'/workspace/closed/SpringDev',branch:'codex/closed'}});assert.match(h.byId('checkout-line').textContent,/closed\/SpringDev/);assert.match(h.byId('checkout-line').textContent,/historical|recorded/i);
  await update({...initial,execution:{...initial.execution,candidate:'wrong'}});assert.match(h.byId('checkout-line').textContent,/unknown|unavailable|mismatch/i);assert.doesNotMatch(h.byId('checkout-line').textContent,/main/);
 }else if(mode==='links'){
  assert.equal(h.byId('link-count').textContent,'4 visible');assert.match(h.byId('links').children[0].textContent,/Epic.*#84.*Improve/);assert.doesNotMatch(h.byId('links').textContent,/#998|#999/);
  const b=button(h.byId('links'),'#83');b.dispatch('click');assert.equal(b.attributes['aria-expanded'],'true');assert.equal(h.byId('work-link-detail').hidden,false);assert.match(h.byId('work-link-description').textContent,/Recorded useful/);
  assert.equal(h.byId('work-link-destination').children[0].href,links[1].url);
  await update({...initial,links:links.map(x=>x.label==='#83'?{...x,work_status:{...x.work_status,state:'pending',basis:'not_started'}}:x)});assert.equal(h.byId('work-link-detail').hidden,true);assert.equal(h.byId('work-link-destination').children.length,0);assert.equal(h.byId('link-count').textContent,'3 visible');
 }else if(mode==='status'){
  await update({...initial,checks:[{name:'Required check',state:'pending',candidate,observed_at:stamp,counts:{}}]});assert.equal(h.byId('checks-panel').hidden,true);assert.equal(initial.stages['Implement'],'pending');
  await update({...initial,checks:['running','passed','failed','unavailable','interrupted'].map(state=>({name:state+' check',state,candidate,observed_at:stamp,counts:{}}))});assert.equal(h.byId('checks-panel').hidden,false);assert.equal(h.byId('checks').children.length,5);assert.deepEqual(h.byId('checks').children.map(x=>x.dataset.state),['running','passed','failed','unavailable','interrupted']);
  assert.match(css,/font-weight:\s*400/);assert.match(css,/font-weight:\s*700/);assert.match(css,/:focus-visible/);assert.match(css,/\[aria-expanded="true"\][^{]*\{[^}]*border-color/);
  assert.match(css,/--active/);assert.match(css,/--success/);assert.equal(h.byId('stages').children.length,9);assert.ok(h.byId('stages').children.some(x=>x.dataset.state==='pending'&&!x.hidden));
 }else if(mode==='destinations'){
  const before=h.byId('work-link-destination').children.length;assert.equal(before,0);button(h.byId('links'),'#83').dispatch('click');const a=h.byId('work-link-destination').children[0];assert.equal(a.target,'_blank');assert.equal(a.rel,'noopener noreferrer');
  await update({...initial,ci:[{name:'CI run',kind:'pr',candidate,commit:'fedcba9876543210',state:'running',attempt:2,observed_at:stamp,url:'https://github.com/example/project/actions/runs/123'}]});const select=button(h.byId('ci'),'CI run');assert.equal(all(h.byId('ci'),'a').length,0,'No actionable arrow before selection');select.dispatch('click');const arrow=all(h.byId('ci'),'a')[0];assert.equal(arrow.target,'_blank');assert.equal(arrow.rel,'noopener noreferrer');assert.match(h.byId('ci').textContent,/fedcba987654/);assert.match(h.byId('ci').textContent,/candidate-one/);assert.match(h.byId('ci').textContent,/Attempt 2/);
  await update({...initial,ci:[{name:'CI run',kind:'pr',candidate:'older',commit:'fedcba9876543210',state:'passed',attempt:2,observed_at:stamp}]});assert.match(h.byId('ci').textContent,/stale/i);assert.doesNotMatch(h.byId('ci').textContent,/verified/i);
 }else if(mode==='display'){
  assert.equal(h.byId('stages').children.length,9);const skipped=h.byId('stages').children.find(x=>x.dataset.state==='skipped');assert.ok(skipped);assert.equal(skipped.children[1].children[0].className,'visually-hidden');assert.match(css,/text-overflow:\s*ellipsis/);assert.match(css,/white-space:\s*nowrap/);assert.match(css,/columns:\s*2/);
 }else if(mode==='freshness'){
  button(h.byId('links'),'#83').dispatch('click');const destination=h.byId('work-link-destination').children[0].href;
  await update({...initial,freshness:{...initial.freshness,activity_age_seconds:600}});assert.match(h.byId('progress-summary').textContent,/10m/);assert.equal(h.byId('work-link-destination').children[0].href,destination);
  h.queue.push({disconnect:true});await h.advance(5000);assert.match(h.byId('connection-status').textContent,/Disconnected/);assert.equal(h.byId('work-link-detail').hidden,false);assert.equal(h.byId('notice'),null);assert.match(h.byId('progress-summary').textContent,/Updates paused/);
  await update({...initial,freshness:{...initial.freshness,heartbeat_age_seconds:31}});assert.match(h.byId('connection-status').textContent,/Paused/);
  await update(initial);assert.match(h.byId('connection-status').textContent,/Live/);assert.equal(h.byId('work-link-destination').children[0].href,destination);
  const main=all(h.document,'main')[0],footer=all(h.document,'footer')[0];assert.equal(h.byId('notice'),null);assert.ok(main.children.indexOf(footer)>main.children.indexOf(h.byId('task-details')));
  await update({...initial,freshness:undefined});assert.match(h.byId('progress-summary').textContent,/Update freshness unknown/);assert.equal(h.byId('status-diagnostics').dataset.attention,'true');assert.equal(all(h.document,'footer').length,1);
  await update({...initial,links:[]});assert.equal(h.byId('work-link-detail').hidden,true);assert.equal(h.byId('work-link-destination').children.length,0);
 }
 console.log('Native #83 browser contract passed: '+mode);
 })().catch(e=>{console.error(e);process.exitCode=1});`,context);
};run().catch(e=>{console.error(e);process.exitCode=1});
