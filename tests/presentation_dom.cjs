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
 if(mode==='active-markers'){
  await update({...initial,checks:[{name:'Running check',state:'running',candidate,observed_at:stamp,counts:{}},{name:'Passed check',state:'passed',candidate,observed_at:stamp,counts:{}},{name:'Failed check',state:'failed',candidate,observed_at:stamp,counts:{}}],ci:[{name:'CI run',kind:'pr',candidate,commit:'0123456789abcdef',state:'running',attempt:1,observed_at:stamp,url:'https://github.com/example/project/actions/runs/1'}]});
  for(const id of ['links','stages','checks','ci'])assert.doesNotMatch(h.byId(id).textContent,/→\s*\[|->\s*\[/);
  const current=h.byId('stages').children.find(n=>n.dataset.state==='current');assert.equal(current.children[0].textContent,'[');assert.equal(current.children[0].attributes['aria-hidden'],'true');assert.equal(current.children[1].children[0].textContent,'UI Approval');assert.equal(current.children[1].children[1].textContent,']');assert.equal(current.children[1].children[1].attributes['aria-hidden'],'true');assert.equal(current.attributes['aria-current'],'step');assert.match(h.byId('checks').textContent,/\[ Running \]/);assert.match(h.byId('checks').textContent,/✓ Passed/);assert.match(h.byId('checks').textContent,/× Failed/);assert.match(h.byId('ci').textContent,/\[ Running \]/);assert.match(css,/data-state="running"/);assert.equal(h.byId('stages').children.length,9);
 }else if(mode==='worklinks'){
  const groups=h.byId('links').children;assert.equal(groups.length,3);assert.deepEqual(groups.map(g=>g.children[0].textContent),['Epic','Issue','PR']);assert.doesNotMatch(h.byId('links').textContent,/\|/);assert.equal(h.byId('link-count'),null);assert.deepEqual(all(h.byId('links'),'button').map(b=>b.textContent),['#84 Improve the flight lifecycle','#83','#80','#134']);assert.match(css,/work-link-group-label[^}]*color:var\(--heading\)/);
  for(const [savedLabels,legacy,expected] of [[['Saved filters','Saved pull filters'],false,'#42'],[['Issue #42 Refresh saved filters','PR #42 Refresh saved filters'],false,'#42'],[['Fix filters #42','Review filters #42'],false,'#42'],[['Issue #42 Saved filters','Review filters #42'],true,'#42'],[['Saved filters','Saved pull filters'],true,'#?']]){const collision=[work('issue',savedLabels[0],'active',42),work('pr',savedLabels[1],'completed',42)];collision[0].title='Distinct issue title';collision[1].title='Distinct PR title';if(legacy)for(const item of collision)item.url='https://tracker.example/saved/'+item.kind;if(expected==='#?')for(const item of collision)delete item.title;const original=JSON.stringify(collision);await update({...initial,links:collision});assert.equal(h.byId('links').children.length,2);assert.deepEqual(h.byId('links').children.map(g=>g.children[0].textContent),['Issue','PR']);const refs=all(h.byId('links'),'button');assert.deepEqual(refs.map(b=>b.textContent),[expected,expected]);for(let i=0;i<2;i++){refs[i].dispatch('click');const fullTitle=collision[i].title||collision[i].label;assert.equal(h.byId('work-link-title').textContent,fullTitle);assert.equal(h.byId('work-link-description').textContent,collision[i].description);const destination=h.byId('work-link-destination').children[0];assert.equal(destination.href,collision[i].url);assert.equal(destination.target,'_blank');assert.equal(destination.rel,'noopener noreferrer');assert.ok(refs[i].attributes['aria-label'].includes(fullTitle))}assert.equal(JSON.stringify(collision),original);}
  await update({...initial,links:[work('pr','#55','completed',55)]});assert.equal(h.byId('links').children.length,1);assert.match(h.byId('links').children[0].textContent,/^PR/);await update({...initial,links:[work('issue','#55','pending',55)]});assert.equal(h.byId('links-panel').hidden,true);assert.equal(h.byId('links').children.length,0);
 }else if(mode==='identity-summary'){
  const panel=h.byId('identity-panel'),main=all(h.document,'main')[0];assert.ok(panel);assert.equal(h.byId('identity-title'),null);assert.equal(panel.attributes['aria-label'],'Candidate and checkout');assert.ok(main.children.indexOf(panel)>main.children.indexOf(h.byId('task-details')));assert.ok(main.children.indexOf(panel)<main.children.indexOf(h.byId('update-surface')));assert.equal(all(panel,'button').length,4);assert.doesNotMatch(panel.textContent,/buildbox.example|Main execution checkout/);assert.equal(h.byId('execution-details'),null);assert.equal(h.byId('branch-name').textContent,'codex/card');assert.equal(h.byId('execution-path').textContent,initial.execution.path);assert.equal(h.byId('candidate').dataset.copyValue,candidate);assert.match(css,/identity-label[^}]*color:var\(--heading\)/);
  for(const kind of ['checkout','worktree']){await update({...initial,execution:{...initial.execution,kind}});assert.equal(h.byId('checkout-label').textContent,'Worktree');assert.equal(h.byId('checkout-name').textContent,'flight-one/SpringDev');assert.equal(h.byId('execution-path').textContent,initial.execution.path);assert.deepEqual(all(panel,'span').filter(n=>n.attributes.class==='identity-label').map(n=>n.textContent),['Candidate','Worktree','Branch','Checkout'])}
  await update({...initial,links:[],checks:[],ci:[],history:[],stages:{}});assert.equal(h.byId('task-details').hidden,true);assert.equal(panel.hidden,false);assert.equal(h.byId('candidate').disabled,false);await update({...initial,execution:{...initial.execution,historical:true}});assert.match(h.byId('identity-context').textContent,/Historical/);await update({...initial,execution:{...initial.execution,state:'unverified'}});assert.match(h.byId('identity-context').textContent,/Last recorded/);await update({...initial,execution:{...initial.execution,candidate:'unrelated'}});for(const id of ['checkout-name','branch-name','execution-path']){assert.equal(h.byId(id).disabled,true);assert.equal(h.byId(id).dataset.copyValue,'')}
 }else if(mode==='copy'){
  const writes=[],mock={clipboard:{writeText:async value=>writes.push(value)}},c=await harness(script,html,{navigator:mock});await c.start(initial);const layer=c.byId('copy-feedback-layer'),toast=()=>layer.children[0],click=(id,event={detail:1,clientX:100,clientY:80})=>c.byId(id).dispatch('click',event);
  c.byId('candidate').dispatch('mouseenter');await c.flush();assert.equal(writes.length,0);for(const [id,value]of[['candidate',candidate],['checkout-name','flight-one/SpringDev'],['branch-name','codex/card'],['execution-path',initial.execution.path]]){click(id);await c.flush();assert.equal(writes.at(-1),value);assert.equal(toast().textContent,'Copied');assert.equal(toast().style.left,'125px');assert.equal(toast().style.top,'80px')}assert.match(css,/identity-copy-toast[^}]*pointer-events:none/);assert.match(css,/identity-value:hover[^}]*text-decoration:underline/);assert.doesNotMatch(css,/cursor:copy/);await c.sleep(2000);assert.equal(toast().dataset.fading,'true');await c.sleep(200);assert.equal(layer.children.length,0);
  c.window.innerWidth=300;c.window.innerHeight=180;click('candidate',{detail:1,clientX:280,clientY:80});await c.flush();assert.equal(toast().style.left,'75px');c.byId('branch-name').getBoundingClientRect=()=>({left:45,bottom:60});click('branch-name',{detail:0});await c.flush();assert.equal(toast().style.left,'45px');assert.equal(toast().style.top,'66px');
  const pending=[];mock.clipboard.writeText=()=>new Promise(resolve=>pending.push(resolve));click('candidate');await c.flush();assert.equal(layer.children.length,0);click('branch-name');await c.flush();pending[1]();await c.flush();const current=toast();assert.equal(current.textContent,'Copied');pending[0]();await c.flush();assert.equal(toast(),current);await c.sleep(2200);assert.equal(layer.children.length,0);
  mock.clipboard.writeText=async()=>{throw Error('Denied')};click('candidate');await c.flush();assert.equal(toast().textContent,'could not copy');delete mock.clipboard;click('candidate');await c.flush();assert.equal(toast().textContent,'clipboard unavailable');assert.equal(c.byId('identity-copy-feedback'),null);assert.equal(c.byId('candidate-copy-feedback'),null);
  c.queue.push({data:{...initial,execution:{...initial.execution,branch:null,commit:'abcdef1234567890abcdef1234567890abcdef1234'}}});await c.advance(5000);assert.equal(c.byId('branch-name').dataset.copyValue,'abcdef1234567890abcdef1234567890abcdef1234');assert.match(c.byId('branch-name').textContent,/Detached/);c.queue.push({data:{...initial,execution:{...initial.execution,candidate:'unrelated'}}});await c.advance(5000);for(const id of ['checkout-name','branch-name','execution-path'])assert.equal(c.byId(id).disabled,true);
  for(const outcome of ['resolve','reject']){
   let settle;const deferred={clipboard:{writeText:()=>new Promise((resolve,reject)=>{settle=outcome==='resolve'?resolve:()=>reject(Error('Denied'))})}},roundTrip=await harness(script,html,{navigator:deferred});await roundTrip.start(initial);roundTrip.byId('execution-path').dispatch('click',{detail:1,clientX:100,clientY:80});await roundTrip.flush();assert.equal(roundTrip.byId('copy-feedback-layer').children.length,0);
   roundTrip.queue.push({data:{...initial,execution:{...initial.execution,candidate:'unrelated'}}});await roundTrip.advance(5000);assert.equal(roundTrip.byId('execution-path').disabled,true);roundTrip.queue.push({data:initial});await roundTrip.advance(5000);assert.equal(roundTrip.byId('execution-path').disabled,false);settle();await roundTrip.flush();assert.equal(roundTrip.byId('copy-feedback-layer').children.length,0,'Invalidated pending '+outcome+' cannot revive feedback');assert.equal(roundTrip.byId('identity-copy-live').textContent,'');
   deferred.clipboard.writeText=async()=>{};roundTrip.byId('execution-path').dispatch('click',{detail:1,clientX:100,clientY:80});await roundTrip.flush();assert.equal(roundTrip.byId('copy-feedback-layer').children[0].textContent,'Copied');
  }
  console.log('Clipboard outcomes above are deterministic DOM mocks; actual browser readback is a separate native gate.');
 }else if(mode==='review-stale'){
  assert.equal(h.byId('verdict').dataset.state,'recorded');
  const stale={...initial,freshness:{...initial.freshness,heartbeat_age_seconds:31}};
  await update(stale);assert.match(h.byId('connection-status').textContent,/Paused/);
  const defects=[];if(!/recorded|unverified|unknown|stale|unavailable/i.test(h.byId('identity-context').textContent))defects.push('Received stale response restored verified header');
  await update(initial);assert.equal(h.byId('verdict').dataset.state,'recorded');
  h.queue.push({disconnect:true});await h.advance(5000);
  assert.equal(h.byId('verdict').textContent,'Pending');if(h.byId('verdict').dataset.state==='recorded')defects.push('Pending verdict retained recorded success state');
  await update(initial);assert.equal(h.byId('verdict').dataset.state,'recorded');assert.doesNotMatch(h.byId('identity-context').textContent,/Last recorded|unverified|unavailable/);assert.deepEqual(defects,[],'All intermediate stale/transport defects must clear');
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
   if(b.textContent!==label||!b.attributes['aria-label'].includes(name)||b.title!==name)defects.push('Number-only label lost full accessible name for '+label);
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
  assert.match(h.byId('checkout-line').textContent,/flight-one\/SpringDev/);assert.equal(h.byId('branch-name').textContent,'codex/card');assert.doesNotMatch(h.byId('identity-panel').textContent,/buildbox.example/);
  assert.ok(all(h.document).some(x=>x.textContent==='/workspace/flight-one/SpringDev'),'Full authorized path accessible');
  await update({...initial,execution:{...initial.execution,path:'/workspace/flight-two/SpringDev',branch:null,commit:'abcdef1234567890'}});
  assert.match(h.byId('checkout-line').textContent,/flight-two\/SpringDev/);assert.match(h.byId('branch-name').textContent,/Detached.*abcdef/);
  h.queue.push({disconnect:true});await h.advance(5000);assert.match(h.byId('checkout-line').textContent,/flight-two\/SpringDev/);assert.match(h.byId('identity-context').textContent,/recorded|unverified|unknown|stale/i);
  await update({...initial,execution:{...initial.execution,historical:true,path:'/workspace/closed/SpringDev',branch:'codex/closed'}});assert.match(h.byId('checkout-line').textContent,/closed\/SpringDev/);assert.match(h.byId('identity-context').textContent,/historical|recorded/i);
  await update({...initial,execution:{...initial.execution,candidate:'wrong'}});assert.match(h.byId('checkout-line').textContent,/unknown|unavailable|mismatch/i);assert.doesNotMatch(h.byId('checkout-line').textContent,/main/);
 }else if(mode==='links'){
  assert.equal(h.byId('link-count'),null);assert.equal(all(h.byId('links'),'button').length,4);assert.match(h.byId('links').children[0].textContent,/Epic.*#84.*Improve/);assert.doesNotMatch(h.byId('links').textContent,/#998|#999/);
  const b=button(h.byId('links'),'#83');b.dispatch('click');assert.equal(b.attributes['aria-expanded'],'true');assert.equal(h.byId('work-link-detail').hidden,false);assert.match(h.byId('work-link-description').textContent,/Recorded useful/);
  assert.equal(h.byId('work-link-destination').children[0].href,links[1].url);
  await update({...initial,links:links.map(x=>x.label==='#83'?{...x,work_status:{...x.work_status,state:'pending',basis:'not_started'}}:x)});assert.equal(h.byId('work-link-detail').hidden,true);assert.equal(h.byId('work-link-destination').children.length,0);assert.equal(h.byId('link-count'),null);assert.equal(all(h.byId('links'),'button').length,3);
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
  assert.equal(h.byId('stages').children.length,9);const skipped=h.byId('stages').children.find(x=>x.dataset.state==='skipped');assert.ok(skipped);assert.ok(all(skipped,'span').some(node=>node.className==='visually-hidden'&&node.textContent===' (skipped)'));assert.match(css,/text-overflow:\s*ellipsis/);assert.match(css,/white-space:\s*nowrap/);assert.match(css,/columns:\s*2/);
  const reviewPolicy={code_review:false,detailed_evidence:false,evidence_review:false};
  const disposition={...initial,review_policy:reviewPolicy,verdict:'CHECKS_PASSED',verdict_candidate:candidate,stages:Object.fromEntries(order.map(k=>[k,k.endsWith('Review')?'skipped':k==='Final Verdict'?'current':k==='PR & Merge'?'pending':'completed']))};
  await update(disposition);assert.equal(h.byId('verdict-label').textContent,'Recorded Verdict');assert.equal(h.byId('verdict').textContent,'CHECKS PASSED');assert.equal(h.byId('review-policy'),null);
  await update({...disposition,verdict:'APPROVE'});assert.equal(h.byId('verdict').textContent,'Pending');
  const codeOnly={...disposition,review_policy:{code_review:true,detailed_evidence:false,evidence_review:false},verdict:'APPROVE_WITH_NITS'};await update(codeOnly);assert.equal(h.byId('verdict').textContent,'APPROVE_WITH_NITS');await update({...codeOnly,verdict:'CHECKS_PASSED'});assert.equal(h.byId('verdict').textContent,'Pending');
 }else if(mode==='appearance'){
  const root=all(h.document,'html')[0], colors={};
  root.style.setProperty=(key,value)=>{colors[key]=value};root.style.removeProperty=key=>{delete colors[key]};h.document.documentElement=root;
  h.document.activeElement=null;
  const link=button(h.byId('links'),'#83');link.focus=()=>{h.document.activeElement=link};link.dispatch('click');link.focus();
  const section=h.byId('work-link-detail'), selection=h.byId('work-link-title').textContent;
  const scheme=(mode,color)=>({mode,colors:Object.fromEntries(["canvas","panel","raised","ink","muted","cyan","warn","good","attention","failed","selection","frame","line"].map(key=>[key,color]))});
  await update({...initial,card_appearance:scheme("dark","#112233")});
  assert.equal(colors["--canvas"],"#112233"); assert.equal(root.style.colorScheme,"dark");
  await update({...initial,card_appearance:scheme("light","#eeeeee")});
  assert.equal(colors["--canvas"],"#eeeeee"); assert.equal(root.style.colorScheme,"light");
  await update(initial); assert.equal(colors["--canvas"],"#eeeeee");
  await update({...initial,card_appearance:null});assert.equal(colors["--canvas"],undefined);assert.equal(root.style.colorScheme,"dark");
  assert.equal(button(h.byId('links'),'#83'),link);assert.equal(h.document.activeElement,link);
  assert.equal(section.hidden,false);assert.equal(h.byId('work-link-title').textContent,selection);
  assert.equal(h.byId('candidate').dataset.copyValue,candidate);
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
