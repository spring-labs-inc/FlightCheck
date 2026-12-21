// Actual Settings client under a deterministic DOM/HTTP fixture, not browser or SSH proof.
const fs = require('node:fs'), vm = require('node:vm'), assert = require('node:assert/strict');
const setup = JSON.parse(fs.readFileSync(0, 'utf8'));
const source = fs.readFileSync(setup.script, 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));
const base = 'http://127.0.0.1:49189/project/fixture/settings/';
const fixed = {project:'fixture-project',task:'project-fixture',session:'fixture-session'};
const ownerKey = 'flightcheck-settings-owner:' + fixed.project;
const values = {browser_settings_enabled:true,resources:{},status_sync:{mode:'disabled',provider:null,project_id:null,field_id:null,options:{}},activation:'opt-in',checks:[{name:'Fast',command:['python3','-B'],phase:'cheap'}],preview:'Preview through the project connection',checkout_policy:{mode:'native-choice',git_fallback:false},protected_branches:['main'],default_branch:'main',cleanup_policy:{local_branches:false,remote_branches:false,temporary_worktrees:false,retained_artifacts:[]},evidence_dir:'/private/fixture-evidence',review_client:'Codex',delivery:'Prepare review only; no provider writes',nit_tracker:null,required_runtimes:[],reviewer_access:'Read only',policy_reference:'Fixture workflow'};
const activeReview = {flight:'issue-244',revision:'effective-revision',policy:{code_review:true,detailed_evidence:true,evidence_review:true},pending:null,editable:true};
const revisionCalls = [];
if(setup.case === 'active-review-policy') values.review_policy={code_review:true,detailed_evidence:false,evidence_review:false};
const deferredResults=[];
const store = new Map(), editors = new Map(), owners = new Map(), plans = new Map();
const state = {revision:'revision-one',generation:0,enabled:true,ownerCalls:0,editorCalls:0,openerCalls:0,probeCalls:0,applyCalls:0,previewCalls:0,lostApplyResponse:false,lostBeforeApply:false,reconcileCalls:0,deferReconcile:false,helperStopped:false,settingsDisconnected:false,reconcileStatus:'applied',reads:0,statusReads:0,statusRevision:null,statusProject:null,statusPending:false};
function ownerRecord(token='owner-one') {const record={capability:token,context:fixed,project:fixed.project,generation:state.generation,expires:Date.now()+3600000};owners.set(token,record);return record;}
function putOwner(token='owner-one') {const record=ownerRecord(token);store.set(ownerKey,JSON.stringify(record));return record;}
function reply(status,data) {return {ok:status>=200&&status<300,status,json:async()=>clone(data)};}
function auth(options) {return (options.headers?.Authorization||'').replace(/^Bearer /,'');}
async function transport(url, options={}) {
 if(String(url)==='../status.json') {state.statusReads++;assert.equal(options.credentials,'omit');assert.equal(options.cache,'no-store');assert.equal(options.headers?.Authorization,undefined);return reply(200,{project:state.statusProject||fixed.project,configuration_revision:state.statusRevision||state.revision,browser_settings_enabled:state.enabled,configuration_pending:state.statusPending});}

 if(String(url).startsWith('http:')) {
  assert.equal(url,'http://127.0.0.1:49190/settings/open');assert.equal(options.credentials,'omit');
  if(state.helperStopped) throw new TypeError('Connection refused');
  if(options.method==='POST'){state.openerCalls++;assert.equal(options.body,'{}');assert.equal(options.headers['X-FlightCheck-Settings-Open'],'1');return reply(200,{status:'opening_requested'});}
  state.probeCalls++;return reply(200,{status:'ready'});
 }
 if(state.settingsDisconnected) throw new TypeError('Settings SSH forward interrupted');
 const action=String(url).slice(4), data=options.body?JSON.parse(options.body):{};
 if(!state.enabled) return reply(403,{status:'browser_settings_disabled',error:'Browser Settings disabled'});
 if(action==='context') return reply(200,{status:'editing_locked',project:fixed.project,project_name:'Fixture',host:'Host',context:fixed,browser_settings_enabled:true,generation:state.generation,recovery:{url:'http://127.0.0.1:49190/settings/open',state:'ready'}});
 if(action==='exchange') {state.ownerCalls++;assert.equal(data.bootstrap,'one-use-bootstrap');const o=putOwner('owner-exchanged');return reply(200,{status:'browser_context',owner_capability:o.capability,context:fixed,project:fixed.project,generation:o.generation,expires_at:o.expires/1000});}
 if(['enable','renew'].includes(action)) {state.editorCalls++;const o=owners.get(auth(options));if(!o||o.expires<=Date.now()||o.generation!==state.generation)return reply(403,{status:'context_revoked',error:'Browser context was revoked'});assert.equal(data.confirmed,true);const token='editor-'+state.editorCalls;editors.set(token,{generation:state.generation,expires:Date.now()+1800000});return reply(200,{status:'editing_enabled',capability:token,context:fixed,generation:state.generation,expires_at:(Date.now()+1800000)/1000});}
 const editor=editors.get(auth(options));if(!editor||editor.expires<=Date.now()||editor.generation!==state.generation)return reply(403,{status:'editing_expired',error:'Editing session expired'});
 if(action==='read'){state.reads++;return reply(200,{status:'configuration',revision:state.revision,values:clone(values),authorization_scope:'project',context:fixed,repository:{checkout:'/fixture/project'},runtime:{status:'ready'},active_review_policies:setup.case==='active-review-policy'?[activeReview]:[]});}
 if(action==='review-policy'){
  revisionCalls.push(data);assert.equal(data.flight,activeReview.flight);assert.equal(data.expected_revision,activeReview.revision);assert.equal(data.confirmed,true);
  activeReview.pending={revision:'pending-revision',policy:clone(data.policy)};activeReview.editable=false;return reply(200,activeReview);
 }
 if(action==='preview'){state.previewCalls++;if(data.expected_revision!==state.revision)return reply(409,{status:'conflict',error:'Stale configuration revision'});const id='plan-'+state.previewCalls;plans.set(id,{changes:data.changes,revision:data.expected_revision});return reply(200,{status:'configuration_preview',plan_id:id,target_revision:'revision-'+(state.applyCalls+2)});}
 if(action==='apply'){state.applyCalls++;if(state.lostBeforeApply)throw new TypeError('Response lost after definite before-commit failure');const plan=plans.get(data.plan_id);assert(plan);assert.equal(plan.revision,state.revision);Object.assign(values,plan.changes);state.revision='revision-'+(state.applyCalls+1);if(values.browser_settings_enabled===false){state.enabled=false;state.generation++;}if(state.lostApplyResponse)throw new TypeError('Lost after commit');return reply(200,{status:'configuration_applied'});}
 if(action==='reconcile'){state.reconcileCalls++;const result=reply(200,{status:state.reconcileStatus,revision:state.revision});if(state.deferReconcile)return new Promise(resolve=>deferredResults.push({resolve,result}));return result;}
 if(action==='revoke'){editors.delete(auth(options));return reply(200,{status:'editing_revoked'});}
 throw new Error('Unexpected action '+action);
}
async function load({hash='',sessions=new Map()}={}) {
 const ids=new Map(),root={};let active;
 class Element {
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.handlers={};this.attrs={};this.value='';this.disabled=false;this.checked=false;this.hidden=false;this.inert=false;this.parent=root;}
  set id(v){this._id=v;ids.set(v,this);}get id(){return this._id;}
  set textContent(v){this._text=String(v);this.children=[];}get textContent(){return(this._text||'')+this.children.map(e=>e.textContent).join('');}
  append(...items){this.children.push(...items);for(const item of items)if(typeof item==='object')item.parent=this;}
  replaceChildren(...items){for(const item of this.children)if(typeof item==='object')item.parent=null;this.children=[];this.append(...items);}
  setAttribute(k,v){this.attrs[k]=String(v);}addEventListener(k,fn){(this.handlers[k]||=[]).push(fn);}focus(){active=this;}showModal(){this.open=true;}close(){this.open=false;}
  async emit(k){if(k==='click'){assert.equal(this.disabled,false,this.id+' disabled');let e=this;while(e&&e!==root){assert.equal(e.inert,false,this.id+' ancestor inert');e=e.parent;}}for(const fn of this.handlers[k]||[])await fn({preventDefault(){}});await flush();}
 }
 for(const [id,spec]of Object.entries(setup.elements)){const e=new Element(spec.tag);e.id=id;e.hidden='hidden'in spec.attrs;e.disabled='disabled'in spec.attrs;e.attrs=spec.attrs;}
 const events={},navigations=[],replacements=[];
 const window={addEventListener(k,fn){(events[k]||=[]).push(fn);}};
 const document={getElementById:id=>ids.get(id),createElement:tag=>new Element(tag),visibilityState:'visible',addEventListener(k,fn){(events[k]||=[]).push(fn);}};
 const sandbox={document,window,URL,URLSearchParams,Date,Set,location:{href:base,origin:new URL(base).origin,pathname:new URL(base).pathname,hash,assign:target=>navigations.push(new URL(target,base).href)},history:{replaceState(...args){replacements.push(args);}},sessionStorage:{getItem:k=>sessions.get(k)||null,setItem:(k,v)=>sessions.set(k,v),removeItem:k=>sessions.delete(k)},localStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)},fetch:transport};
 vm.runInNewContext(source,sandbox,{filename:setup.script});await flush();
 return {ids,sandbox,sessions,navigations,replacements,active:()=>active,async event(k,data){for(const fn of events[k]||[])await fn(data);await flush();}};
}
async function flush(){for(let n=0;n<12;n++)await Promise.resolve();await new Promise(resolve=>setImmediate(resolve));}
async function click(w,id){await w.ids.get(id).emit('click');}
async function enter(w){await click(w,'enable-editing');assert.equal(w.ids.get('editing-confirmation').hidden,false);await click(w,'confirm-editing');assert(w.ids.has('field-checkout-prefix'));}
async function run(){
 const mode=setup.case;
 if(mode==='bootstrap'){const w=await load({hash:'#bootstrap=one-use-bootstrap'});assert.equal(state.ownerCalls,1);assert.equal(state.editorCalls,0);assert.equal(w.replacements.length,1);assert.equal(w.replacements[0][2],new URL(base).pathname);await click(w,'cancel-editing');assert.equal(w.ids.get('editing-confirmation').hidden,true);assert.equal(w.ids.get('settings').hidden,true);assert.equal(w.ids.get('settings').inert,true);assert.equal(w.ids.get('save').disabled,true);assert.equal(w.ids.has('field-checkout-prefix'),false);assert.equal(state.editorCalls,0,'Cancel confirmation cannot enable editing');assert.equal(state.applyCalls,0);await click(w,'enable-editing');assert.equal(w.ids.get('editing-confirmation').hidden,false);assert.equal(state.editorCalls,0);await click(w,'confirm-editing');assert.equal(state.editorCalls,1);assert.equal(w.ids.get('settings').hidden,false);assert(store.has(ownerKey));for(const e of editors.values())e.expires=0;await assert.rejects(()=>w.sandbox.reload());await w.sandbox.initializeAccess();assert.equal(state.ownerCalls,1,'Consumed bootstrap must never be retried on renewal');assert.equal(w.ids.get('enable-editing').hidden,false);return;}
 putOwner();const w=await load();await enter(w);
 if(mode==='active-review-policy'){
  const code=w.ids.get('field-review-code_review'),details=w.ids.get('field-review-detailed_evidence'),evidence=w.ids.get('field-review-evidence_review');
  assert.equal(code.checked,true);assert.equal(details.checked,false);assert.equal(evidence.disabled,true);
  code.checked=false;await code.emit('change'); // Unsaved future draft survives switching scopes.
  await w.ids.get('review-scope-1').emit('change');assert.equal(code.checked,true);assert.equal(evidence.checked,true);
  details.checked=false;await details.emit('change');assert.equal(evidence.checked,false);assert.equal(evidence.disabled,true);
  await click(w,'apply-active-review-policy');assert.equal(revisionCalls.length,0);assert.equal(w.ids.get('active-policy-confirmation').hidden,false);
  await click(w,'cancel-active-policy-confirmation');assert.equal(revisionCalls.length,0);assert.equal(details.checked,false);
  await click(w,'apply-active-review-policy');await click(w,'confirm-active-review-policy');assert.equal(revisionCalls.length,1);assert.deepEqual(revisionCalls[0].policy,{code_review:true,detailed_evidence:false,evidence_review:false});
  assert.equal(w.ids.get('active-policy-pending').hidden,false);assert.equal(details.checked,true,'Pending proposal retains effective policy');assert.equal(details.disabled,true);
  await w.ids.get('review-scope-0').emit('change');assert.equal(code.checked,false,'Independent future draft retained');assert.equal(state.applyCalls,0);
  await w.ids.get('review-scope-1').emit('change');activeReview.policy=activeReview.pending.policy;activeReview.revision=activeReview.pending.revision;activeReview.pending=null;activeReview.editable=true;
  await click(w,'check-active-policy-status');assert.equal(details.checked,false);assert.equal(evidence.checked,false);assert.equal(w.ids.get('active-policy-pending').hidden,true);assert.equal(revisionCalls.length,1);assert.equal(state.applyCalls,0);return;
 }
 if(mode==='policy-default'){
  function assertPolicy(page){const control=page.ids.get('field-browser_settings_enabled');assert(control,'Enable browser Settings must be rendered');assert.equal(control.checked,true);let controls=0;function visit(element){if(element.dataset?.key==='browser_settings_enabled')controls++;for(const child of element.children||[])if(typeof child==='object')visit(child);}visit(page.ids.get('groups'));assert.equal(controls,1,'Exactly one policy checkbox');assert.match(page.ids.get('groups').textContent,/Enable browser Settings/);}
  assertPolicy(w);delete values.browser_settings_enabled;const missing=await load();await enter(missing);assertPolicy(missing);assert.equal(state.editorCalls,2);assert.equal(state.applyCalls,0);return;
 }
 const prefix=w.ids.get('field-checkout-prefix'),policy=w.ids.get('field-browser_settings_enabled');prefix.value='draft/';policy.checked=false;const revision='revision-one';
 if(mode==='renewal'){
  for(const e of editors.values())e.expires=0;await assert.rejects(()=>w.sandbox.reload());assert.equal(prefix.value,'draft/');assert.equal(policy.checked,false);assert.equal(w.ids.get('settings').inert,true);await click(w,'enable-editing');await click(w,'confirm-editing');assert.equal(w.ids.get('field-checkout-prefix'),prefix);assert.equal(prefix.value,'draft/');assert.equal(policy.checked,false);assert.equal(state.reads,1);assert.equal(state.applyCalls,0);assert.equal(state.revision,revision);assert.equal(w.ids.get('settings').inert,false);return;
 }
 if(mode==='recovery'){
  owners.clear();store.clear();editors.clear();await assert.rejects(()=>w.sandbox.reload());assert.equal(w.ids.get('reconnect-editing').hidden,false);await click(w,'reconnect-editing');assert.equal(state.openerCalls,1);assert.equal(state.editorCalls,1);assert.match(w.ids.get('editing-help').textContent,/opening the trusted browser context/);assert.equal(prefix.value,'draft/');const o=putOwner('owner-recovered');await w.event('storage',{key:ownerKey,newValue:JSON.stringify(o)});assert.equal(w.ids.get('editing-confirmation').hidden,false);await click(w,'confirm-editing');assert.equal(w.ids.get('field-checkout-prefix'),prefix);assert.equal(policy.checked,false);assert.equal(state.reads,1);assert.equal(state.applyCalls,0);return;
 }
 if(mode==='stopped'){
  owners.clear();store.clear();editors.clear();await assert.rejects(()=>w.sandbox.reload());state.helperStopped=true;await click(w,'reconnect-editing');assert.match(w.ids.get('editing-help').textContent,/no supported native action/);assert.equal(w.ids.get('reconnect-editing').hidden,true);assert.equal(w.ids.get('check-connection').hidden,false);await click(w,'check-connection');assert.equal(state.openerCalls,0);assert.equal(state.editorCalls,1);assert.equal(prefix.value,'draft/');assert.equal(policy.checked,false);return;
 }
 if(mode==='interrupted'){
  state.settingsDisconnected=true;await assert.rejects(()=>w.sandbox.reload());assert.equal(w.ids.get('reconnect-editing').hidden,false);assert.equal(w.ids.get('settings').inert,true);assert.equal(prefix.value,'draft/');
  // The running opener acknowledges only the request; it does not grant a context.
  state.settingsDisconnected=false;await click(w,'reconnect-editing');assert.equal(state.openerCalls,1);assert.equal(state.editorCalls,1);await click(w,'confirm-editing');assert.equal(w.ids.get('field-checkout-prefix'),prefix);assert.equal(policy.checked,false);assert.equal(state.reads,1);return;
 }
 if(mode==='navigation'){
  const again=await load({sessions:w.sessions});assert(again.ids.has('field-checkout-prefix'));assert.equal(state.editorCalls,1);const tab=await load();assert.equal(tab.ids.has('field-checkout-prefix'),false);await enter(tab);assert.equal(state.editorCalls,2);assert.equal(tab.ids.get('field-checkout-prefix').value,'');assert.equal(prefix.value,'draft/');assert.equal(policy.checked,false);const persisted=clone(values),beforeRevision=state.revision;await click(w,'reload');assert.equal(w.navigations.at(-1),new URL('../',base).href);assert.equal(state.previewCalls,0,'Cancel changes must not preview the mixed draft');assert.equal(state.applyCalls,0,'Cancel changes must not apply either draft edit');assert.equal(state.revision,beforeRevision);assert.deepEqual(values,persisted);assert.equal(state.enabled,true);assert.equal(values.browser_settings_enabled,true);const afterCancel=await load();await enter(afterCancel);assert.equal(afterCancel.ids.get('field-browser_settings_enabled').checked,true);assert.equal(afterCancel.ids.get('field-checkout-prefix').value,tab.ids.get('field-checkout-prefix').value);assert.equal(state.applyCalls,0);assert.equal(state.revision,beforeRevision);return;
 }
 if(mode==='concurrent-save-results'){
  state.lostBeforeApply=true;state.reconcileStatus='not_applied';await w.ids.get('settings').emit('submit');await click(w,'confirm-disable-settings');assert.equal(state.applyCalls,1);assert.equal(state.enabled,true);state.deferReconcile=true;
  const handler=w.ids.get('check-save-result').handlers.click[0];const first=handler();await flush();const disabledDuringFirst=w.ids.get('check-save-result').disabled;const second=handler();await flush();assert(deferredResults.length>=1);deferredResults[0].resolve(deferredResults[0].result);await first;await flush();assert.equal(w.ids.get('save').disabled,false);
  state.deferReconcile=false;state.lostBeforeApply=false;state.lostApplyResponse=true;await w.ids.get('settings').emit('submit');await click(w,'confirm-disable-settings');assert.equal(state.applyCalls,2);assert.equal(state.enabled,false);assert.equal(w.ids.get('save').disabled,true);const committed=state.revision;
  if(deferredResults[1])deferredResults[1].resolve(deferredResults[1].result);await second;await flush();
  assert.equal(w.ids.get('save').disabled,true,'Late old not_applied result cannot unlock the newer unknown Save');assert.equal(w.ids.get('save-reconciliation').hidden,false,'Newer pending outcome must remain available');assert.equal(w.navigations.length,0);assert.equal(state.revision,committed);assert.equal(state.applyCalls,2);assert.equal(state.previewCalls,2);assert.equal(disabledDuringFirst,true,'Check save result must be disabled while checking');assert.equal(deferredResults.length,1,'Queued second check must not start another request');
  await w.ids.get('settings').emit('submit');assert.equal(state.applyCalls,2);assert.equal(state.previewCalls,2);await click(w,'check-save-result');assert.equal(w.navigations.at(-1),new URL('../',base).href);assert.equal(state.applyCalls,2);return;
 }
 if(mode==='lost-disable-not-applied' || mode==='lost-disable-not-applied-direct'){
  const persisted=clone(values);state.lostBeforeApply=true;state.reconcileStatus='not_applied';await w.ids.get('settings').emit('submit');await click(w,'confirm-disable-settings');assert.equal(state.applyCalls,1);assert.equal(state.enabled,true);assert.equal(state.revision,revision);assert.deepEqual(values,persisted);assert.equal(prefix.value,'draft/');assert.equal(policy.checked,false);
  // Retained authorization can be renewed after a transport interruption; it
  // never submits the original draft or resolves its pending result itself.
  if(mode==='lost-disable-not-applied'){await click(w,'reconnect-editing');await click(w,'confirm-editing');assert.equal(w.ids.get('field-checkout-prefix'),prefix);assert.equal(state.applyCalls,1);assert.equal(w.ids.get('save').disabled,true);}
  await click(w,'check-save-result');assert.equal(state.reconcileCalls,1,'Enabled unchanged Status must allow protected not-applied reconciliation');assert.equal(w.ids.get('save-reconciliation').hidden,true);assert.match(w.ids.get('message').textContent,/not applied/);assert.equal(w.ids.get('save').disabled,false);assert.equal(state.applyCalls,1);assert.equal(state.previewCalls,1);assert.equal(w.navigations.length,0);assert.equal(prefix.value,'draft/');assert.equal(policy.checked,false);assert.equal(state.revision,revision);assert.deepEqual(values,persisted);return;
 }
 if(mode==='lost-disable' || mode==='lost-disable-mismatch'){
  state.lostApplyResponse=true;await w.ids.get('settings').emit('submit');await click(w,'confirm-disable-settings');assert.equal(state.applyCalls,1);assert.equal(state.enabled,false);assert.equal(values.browser_settings_enabled,false);assert.equal(values.checkout_policy.branch_prefix,'draft/');const committed=state.revision;assert.notEqual(committed,revision);assert.equal(w.ids.get('save').disabled,true);assert.equal(w.ids.get('save-reconciliation').hidden,false);
  assert.equal((await transport('api/reconcile',{method:'POST',body:JSON.stringify({plan_id:'plan-1'})})).status,403,'Settings reconcile remains denied while off');
  assert.equal(w.ids.get('check-save-result').disabled,false,'Committed disable must still allow ordinary Status outcome readback');
  if(mode==='lost-disable-mismatch'){
   for(const [key,value]of [['statusRevision','other-committed-revision'],['statusProject','other-project'],['statusPending',true]]){state[key]=value;await click(w,'check-save-result');assert.equal(w.navigations.length,0,'Unverified status cannot claim this Save succeeded');assert.equal(state.applyCalls,1);assert.equal(w.ids.get('save').disabled,true);state[key]=key==='statusPending'?false:null;}
  }
  await click(w,'check-save-result');assert.equal(state.applyCalls,1);assert.equal(state.previewCalls,1);assert.equal(state.revision,committed);assert.equal(state.enabled,false);assert.equal(w.navigations.at(-1),new URL('../',base).href);assert(state.statusReads>=1);return;
 }
 if(mode==='disable'){
  await w.ids.get('settings').emit('submit');assert.equal(state.applyCalls,0);assert.equal(w.ids.get('disable-settings-confirmation').hidden,false);assert.equal(w.ids.get('settings').inert,false);assert.equal(w.ids.get('groups').inert,true);await click(w,'cancel-disable-settings');assert.equal(prefix.value,'draft/');assert.equal(policy.checked,false);await w.ids.get('settings').emit('submit');await click(w,'confirm-disable-settings');assert.equal(state.applyCalls,1);assert.equal(state.enabled,false);assert.equal(w.navigations.at(-1),new URL('../',base).href);const stale=await load();assert.equal(stale.ids.get('settings').hidden,true);assert.match(stale.ids.get('editing-help').textContent,/unavailable for everyone/);assert.equal(stale.ids.get('enable-editing').hidden,true);return;
 }
 if(mode==='uncertain'){
  policy.checked=true;state.lostApplyResponse=true;await w.ids.get('settings').emit('submit');assert.equal(state.applyCalls,1);assert.equal(w.ids.get('save').disabled,true);assert.equal(w.ids.get('save-reconciliation').hidden,false);for(const fn of w.ids.get('settings').handlers.submit)await fn({preventDefault(){}});assert.equal(state.applyCalls,1);assert.equal(prefix.value,'draft/');for(const e of editors.values())e.expires=0;await assert.rejects(()=>w.sandbox.reload());await click(w,'enable-editing');await click(w,'confirm-editing');assert.equal(w.ids.get('save').disabled,true);assert.equal(w.ids.get('field-checkout-prefix'),prefix);await click(w,'check-save-result');assert.equal(state.applyCalls,1);assert.equal(w.navigations.at(-1),new URL('../',base).href);return;
 }
 if(mode==='wrong-project'){
  const o=putOwner('foreign-owner');o.project='another-project';o.context={...fixed,project:'another-project'};store.set(ownerKey,JSON.stringify(o));await w.event('storage',{key:ownerKey,newValue:JSON.stringify(o)});assert.equal(w.ids.get('save').disabled,true);assert.equal(state.editorCalls,1);assert.equal(prefix.value,'draft/');return;
 }
 throw new Error('Unknown case '+mode);
}
run().then(()=>console.log(JSON.stringify({case:setup.case,passed:true,scope:'actual client DOM/event transport fixture; not native browser or SSH proof'}))).catch(error=>{console.error(error.stack);process.exit(1);});
