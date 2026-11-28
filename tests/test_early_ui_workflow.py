"""Bounded public-entrypoint witnesses for captured early UI approval routing."""
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import unittest

PRODUCT = Path(os.environ.get('FLIGHTCHECK_PRODUCT_ROOT', Path(__file__).resolve().parents[1])).resolve()
SCRIPTS = PRODUCT / 'workflow/scripts'
CARD = PRODUCT / 'status-card'
NEW = 'ui-after-plan-v1'
OLD = ('Plan', 'Implement', 'Cheap Tests', 'Interactive UI Approval', 'Independent Code Review',
       'Authoritative Gates', 'Skeptical Evidence Review', 'Final Verdict', 'PR & Merge')
ORDER = (OLD[0], OLD[3], *OLD[1:3], *OLD[4:])
LABELS = ('Plan', 'UI Approval', 'Implement', 'Cheap Tests', 'Code Review', 'Authoritative Gates',
          'Evidence Review', 'Final Verdict', 'PR & Merge')


class EarlyUIWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.area = tempfile.TemporaryDirectory(prefix='early-ui-')
        self.addCleanup(self.area.cleanup)
        self.root = Path(self.area.name)
        self.project = self.root / 'project'; self.project.mkdir()
        self.evidence = self.root / 'evidence'; self.evidence.mkdir(mode=0o700)
        self.taskfile = self.root / 'task.json'
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
        for key in ('FLIGHTCHECK_FLIGHT', 'FLIGHTCHECK_CHECKOUT_REGISTRY', 'FLIGHTCHECK_REGISTRY'):
            self.env.pop(key, None)
        self.env['FLIGHTCHECK_STATE_DIR'] = str(self.root / 'isolated-state')

    def module(self, name, base=SCRIPTS):
        # Isolate similarly named vendored/source modules from other test classes.
        code = 'import sys,json;sys.path.insert(0,sys.argv[1]);import ' + name
        return code

    def cli(self, task, mode='brief', expected=0):
        self.taskfile.write_text(json.dumps(task))
        result = subprocess.run([sys.executable, '-B', str(SCRIPTS / 'handoff.py'), mode,
                                 '--task', str(self.taskfile), '--evidence-dir', str(self.evidence)],
                                cwd=self.project, env=self.env, capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def task(self):
        return {'scope': 'Synthetic bounded UI flight', 'acceptance': [{'id': 'fixture', 'kind': 'policy', 'description': 'Synthetic routing fixture', 'proofs': [{'kind': 'check', 'gate': 'fixture', 'assertion': 'Synthetic brief configuration'}]}], 'delivery': 'No provider writes',
                'candidate': 'A', 'saved_candidate': 'A', 'gates': [{'id': 'fixture', 'request': {'scope': 'Synthetic configuration', 'command': ['python3', '-c', 'pass'], 'fingerprint_command': ['python3', '-c', "print('fixture')"], 'artifacts': []}}], 'workflow_version': NEW,
                'plan': {'complete': True, 'prototype_ready': True, 'loading_checks_passed': True},
                'preview': {'surface': 'prototype-v1'}}

    def test_plan_routes_before_implementation(self):
        task = self.task()
        pending = self.cli(task, expected=1)
        self.assertFalse(pending['implementation_allowed'])
        self.assertEqual(pending['stage'], 'Interactive UI Approval')
        self.assertEqual(pending['next_action'], 'ui_approval')
        # Cheap/project checks cannot be planned ahead of the owner decision.
        self.assertEqual(self.cli(task, mode='checks', expected=1)['next_action'], 'ui_approval')
        task['plan']['loading_checks_passed'] = False
        self.assertEqual(self.cli(task, expected=1)['stage'], 'Plan')
        task['plan']['loading_checks_passed'] = True
        task['preview'].update(approved_surface='prototype-v1', decision_reference='actual-synthetic-owner')
        approved = self.cli(task)
        self.assertTrue(approved['implementation_allowed'])
        self.assertEqual(approved['ui_approval']['outcome'], 'approved')
        task['preview']['approval_reused'] = True
        self.assertEqual(self.cli(task)['ui_approval']['outcome'], 'reused')
        task['preview'] = {'surface': 'prototype-v1', 'waiver': 'explicit-scoped-owner', 'waived_surface': 'prototype-v1'}
        self.assertEqual(self.cli(task)['ui_approval']['outcome'], 'waived')
        task['preview']['waived_surface'] = 'other'
        self.assertFalse(self.cli(task, expected=1)['implementation_allowed'])
        task['preview'] = None
        self.assertFalse(self.cli(task, expected=1)['implementation_allowed'])
        task['preview'] = {'applicable': False, 'reason': 'No UI change'}
        self.assertEqual(self.cli(task)['ui_approval']['status'], 'not-applicable')

    def test_material_change_preserves_unaffected_approval(self):
        task = self.task()
        approved = {'surface': 'stable', 'approved_surface': 'stable', 'decision_reference': 'retained-owner'}
        task['preview'] = {'decision_reference': 'composite-owner', 'components': {
            'unchanged': copy.deepcopy(approved), 'affected': {'surface': 'new', 'approved_surface': 'old'}}}
        packet = self.cli(task, expected=1)
        self.assertEqual(packet['ui_approval']['affected_components'], ['affected'])
        self.assertEqual(packet['ui_approval']['components']['unchanged']['approved_surface'], 'stable')
        task['preview']['components']['affected'].update(approved_surface='new', decision_reference='affected-owner')
        self.assertTrue(self.cli(task)['implementation_allowed'])
        self.assertEqual(task['preview']['components']['unchanged'], approved)

    def test_new_snapshot_transitions_and_rendering(self):
        script = '''import sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1]);import task_status
path=Path(sys.argv[2]);out=[]
order=json.loads(sys.argv[3])
for current in ['Plan','Interactive UI Approval','Implement']:
 details={'stages':{name:'completed' if order.index(name)<order.index(current) else 'current' if name==current else 'pending' for name in order},'check_plan':[],'checks_unavailable':'Prototype only','links_unavailable':{'issue':'Fixture','pr':'Fixture'}}
 task_status.publish(path,{'task':'early-ui','title':'Synthetic','mode':'flight','candidate':'A'},details)
 out.append(task_status.read_task(path))
print(json.dumps(out))'''
        result = subprocess.run([sys.executable, '-B', '-c', script, str(CARD), str(self.evidence / 'status.json'), json.dumps(ORDER)],
                                env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshots = json.loads(result.stdout)
        dom = '''const fs=require('fs'),vm=require('vm');class N{constructor(){this.children=[];this.textContent='';this.dataset={}}append(...x){this.children.push(...x)}replaceChildren(...x){this.children=x}setAttribute(){}addEventListener(){}};const ns={};const get=id=>ns[id]||(ns[id]=new N());const c=vm.createContext({document:{getElementById:get,createElement:()=>new N(),addEventListener(){},visibilityState:'visible'},window:{addEventListener(){}},location:{pathname:'/task/early-ui/',port:'12345'},URL,Intl,AbortController,performance:{now:()=>0},setTimeout:()=>0,clearTimeout(){},fetch:()=>new Promise(()=>{})});vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),c);c.input=JSON.parse(fs.readFileSync(process.argv[2],'utf8'));vm.runInContext('renderDetails(input)',c);console.log(JSON.stringify(get('stages').children.map(n=>({state:n.dataset.state,label:n.children[1].textContent}))));'''
        for snapshot, current in zip(snapshots, ['Plan', 'Interactive UI Approval', 'Implement']):
            self.assertEqual(tuple(snapshot['stages']), ORDER)
            self.assertEqual(snapshot.get('workflow_version'), NEW)
            self.assertEqual([n for n,s in snapshot['stages'].items() if s=='current'], [current])
            fixture=self.root/'render.json';fixture.write_text(json.dumps(snapshot))
            rendered=subprocess.run(['node','-e',dom,str(CARD/'task.js'),str(fixture)],env=self.env,capture_output=True,text=True,timeout=10)
            self.assertEqual(rendered.returncode,0,rendered.stderr)
            rows=json.loads(rendered.stdout)
            self.assertEqual(tuple(row['label'].removeprefix('[ ').removesuffix(' ]') for row in rows),LABELS)
            self.assertEqual([i for i,row in enumerate(rows) if row['state']=='current'],[ORDER.index(current)])
        self.assertIn('columns: 2;', (CARD/'card.css').read_text())

    def test_legacy_resume_and_saved_bindings(self):
        request={'command':[sys.executable,'-B','-c',"print('legacy gate')"],'scope':'Legacy gate','summary':None,
                 'fingerprint_command':[sys.executable,'-B','-c',"print('unchanged-inputs')"],'artifacts':[]}
        acceptance=[{'id':'legacy','kind':'policy','description':'Preserve a saved policy flight','proofs':[{'kind':'check','gate':'legacy','assertion':'Actual legacy command succeeds'}]}]
        task={'candidate':'saved-A','saved_candidate':'saved-A','gates':[{'id':'legacy','request':request}],
              'acceptance':acceptance,'preview':{'surface':'saved-ui','approved_surface':'saved-ui','decision_reference':'saved-owner'},
              'review_validation':{'candidate':'saved-A','legacy_review_reference':'retained-native-review','accepted_evidence_sha256':'a'*64},
              'resume_state':{'phase':'awaiting_final_review','pending_work':False,'pending_decisions':False,'active_processes':False}}
        contract={'acceptance':acceptance,'required_gates':['legacy'],'gates':{'legacy':{'request':request,'coverage':None,'phase':'authoritative'}},'baseline_candidate':'saved-A'}
        contractfile=self.evidence/'acceptance-contract.json';contractfile.write_text(json.dumps(contract))
        recorded=subprocess.run([sys.executable,'-B',str(SCRIPTS/'capture_check.py'),'--evidence-dir',str(self.evidence),'--candidate','saved-A','--gate','legacy','--scope',request['scope'],'--fingerprint-command',json.dumps(request['fingerprint_command']),'--',*request['command']],cwd=self.project,env=self.env,capture_output=True,text=True,timeout=15)
        self.assertEqual(recorded.returncode,0,recorded.stdout+recorded.stderr)
        pointer=json.loads((self.evidence/'gate-legacy.json').read_text());run=self.evidence/pointer['directory'] if 'directory' in pointer else None
        originals={str(p.relative_to(self.evidence)):p.read_bytes() for p in self.evidence.rglob('*') if p.is_file()}
        packet=self.cli(task,'resume')
        self.assertEqual(json.loads(self.taskfile.read_text()),task)
        self.assertEqual(packet['route'],'final_review');self.assertEqual(packet['preview']['status'],'current');self.assertEqual(packet['checks'][0]['status'],'reusable')
        for name,raw in originals.items():self.assertEqual((self.evidence/name).read_bytes(),raw)
        # Markerless saved card must retain order, stage times and accepted evidence identity.
        code='''import sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1]);import task_status
p=Path(sys.argv[2]);old=json.loads(sys.argv[3]);p.write_text(json.dumps(old));before=task_status.read_task(p);task_status.publish(p,{k:old[k] for k in ['task','title','candidate','mode','verdict','verdict_candidate','verdict_evidence']},{})
after=task_status.read_task(p);print(json.dumps({'order':list(after['stages']),'before':before,'after':after}))'''
        saved={'task':'saved','title':'Saved','candidate':'saved-A','mode':'flight','stages':{n:'completed' for n in OLD},'check_plan':[],'checks_unavailable':'No native checks','links_unavailable':{'issue':'Fixture','pr':'Fixture'},'verdict':'APPROVE','verdict_candidate':'saved-A'}
        identity={'candidate':'saved-A','check_plan':[],'checks_unavailable':'No native checks','checks':None,'ci':None};saved['verdict_evidence']=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        r=subprocess.run([sys.executable,'-B','-c',code,str(CARD),str(self.evidence/'saved-status.json'),json.dumps(saved)],env=self.env,capture_output=True,text=True,timeout=10);self.assertEqual(r.returncode,0,r.stderr);v=json.loads(r.stdout)
        self.assertEqual(tuple(v['order']),OLD);self.assertEqual(v['after']['verdict_evidence'],v['before']['verdict_evidence']);self.assertEqual(v['after']['verdict'],'APPROVE');self.assertNotIn('workflow_version',v['after'])

    def test_new_capture_is_immutable(self):
        task={'scope':'Synthetic capture fixture','delivery':'Local only','candidate':'A','acceptance':[{'id':'policy','kind':'policy','description':'Fixture','proofs':[{'kind':'check','gate':'p','assertion':'Fixture gate'}]}],
              'gates':[{'id':'p','request':{'command':['python3','-c','pass'],'fingerprint_command':['python3','-c',"print('x')"],'scope':'Fixture','artifacts':[]}}]}
        script='''import sys,json
from pathlib import Path
sys.path.insert(0,sys.argv[1]);import proof
t=json.loads(sys.argv[3]);root=Path(sys.argv[2]);proof.freeze(t,root);c=json.loads((root/'acceptance-contract.json').read_text());print(json.dumps(c));t['workflow_version']='legacy-v1'
try:proof.freeze(t,root)
except ValueError:print('IMMUTABLE')
'''
        r=subprocess.run([sys.executable,'-B','-c',script,str(SCRIPTS),str(self.evidence),json.dumps(task)],env=self.env,capture_output=True,text=True,timeout=10);self.assertEqual(r.returncode,0,r.stderr)
        lines=r.stdout.splitlines();self.assertEqual(json.loads(lines[0]).get('workflow_version'),NEW);self.assertIn('IMMUTABLE',lines)
        # The normal brief command without --evidence-dir must find its captured contract.
        path=self.evidence/'task.json';path.write_text(json.dumps(task))
        route=subprocess.run([sys.executable,'-B',str(SCRIPTS/'handoff.py'),'brief','--task',str(path)],cwd=self.project,env=self.env,capture_output=True,text=True,timeout=10)
        self.assertEqual(route.returncode,1,route.stdout+route.stderr)
        self.assertFalse(json.loads(route.stdout)['implementation_allowed'])

    def test_current_adoption_and_readme_contracts(self):
        readme=(PRODUCT/'README.md').read_text();art=readme.split('```text\n',1)[1].split('\n```',1)[0]
        stage_rows=[line for line in art.splitlines() if re.match(r'\s+\d\d ',line)]
        self.assertEqual(stage_rows,['    '+str(i).zfill(2)+' '+name.upper() for i,name in enumerate(LABELS,1)])
        self.assertIn('\n'.join(stage_rows),art)
        workflow=readme.split('## The workflow\n',1)[1].split('\n## ',1)[0]
        self.assertEqual(re.findall(r'^- \*\*\d\d ([^:]+):',workflow,re.M),[n.upper() for n in LABELS])
        self.assertRegex(workflow,r'PR & MERGE[^\n]*\n\n\| Verdict \|')
        self.assertTrue(workflow.strip().split('\n\n')[-1].startswith('Handoffs carry'))
        instructions=(PRODUCT/'workflow/docs/development-workflow.md').read_text()
        self.assertIn('Plan → UI Approval → Implement → Cheap Tests',instructions)
        self.assertIn('loading_checks_passed',instructions)
        status=(PRODUCT/'workflow/skills/develop-change/references/task-status.md').read_text()
        self.assertLess(status.index('"Interactive UI Approval": "pending"'),status.index('"Implement": "pending"'))
        setup=runpy.run_path(str(PRODUCT/'setup/install.py'))
        config={'activation':'opt-in','python':sys.executable,'evidence_dir':str(self.evidence),'default_branch':'main','nit_tracker':None,'resources':{}}
        generated=setup['desired_files'](PRODUCT,setup['load_manifest'](),'codex',config)
        output=generated[0] if isinstance(generated,tuple) else generated
        guidance=output['.flightcheck/docs/status.md'][1].decode()
        self.assertIn('during Plan, then UI Approval precedes full Implement and Cheap Tests',guidance)
        self.assertIn('explicit non-UI Not applicable',guidance)
        agent=setup['instruction_block']('codex',config).decode()
        self.assertIn('.flightcheck/docs/development-workflow.md',agent)
