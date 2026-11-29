"""Isolated native producer cases used by the existing presentation test entry point."""
import copy,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(os.environ.get('FLIGHTCHECK_PRODUCT_ROOT',Path(__file__).resolve().parents[1])).resolve()
def product_module(name,folder='status-card'):
    sys.path.insert(0,str(ROOT/folder))
    return __import__(name)
class ProducerCases(unittest.TestCase):
    def browser(self,mode):
        r=subprocess.run(['node',str(ROOT/'tests/presentation_dom.cjs'),str(ROOT),mode],capture_output=True,text=True,timeout=20)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
    def test_review_producer_identity(self):
        maintainer=product_module('maintainer')
        sys.path.insert(0,str(ROOT/'workflow/scripts'));import flight_associations,checkout_guard
        with tempfile.TemporaryDirectory(prefix='identity-producer-',dir=os.environ['FLIGHTCHECK_REPORT_DIR']) as folder:
            home=Path(folder);publisher=home/'publisher';publisher.mkdir();flight=home/'flight';flight.mkdir()
            def init(path):
                for args in (('init','-q','-b','fixture'),('config','core.hooksPath','/dev/null'),('config','user.name','Fixture'),('config','user.email','fixture@example.invalid')):
                    subprocess.run(['git','-C',str(path),*args],check=True,capture_output=True)
                (path/'README').write_text('Synthetic owned fixture');subprocess.run(['git','-C',str(path),'add','.'],check=True,capture_output=True);subprocess.run(['git','-C',str(path),'commit','-qm','Fixture'],check=True,capture_output=True)
            init(publisher);init(flight);subprocess.run(['git','-C',str(flight),'checkout','--detach','-q'],check=True,capture_output=True)
            actual=checkout_guard.observe(flight);record={'card':'displayed-flight','repository':{'git_common_dir':actual['git_common_dir']},'checkout':{'path':str(flight),'branch':None,'commit':actual['commit'],'execution_host':actual['execution_host']},'lifecycle':{'state':'active'},'checkout_guard':{'anchors':{str(flight):{'git_dir':actual['git_dir'],'execution_host':actual['execution_host']}}}}
            class FixtureRegistry:
                def read(self):return {'records':[record] if record else []}
                def get(self,key):return record
            registry=FixtureRegistry();binding={'registry':str(home/'private-registry'),'flight':'displayed-flight'}
            with patch.object(flight_associations,'Registry',return_value=registry),patch.object(checkout_guard,'default_registry',return_value=registry):
                verified=maintainer.checkout_details(flight,'displayed-flight',binding,'fixture-candidate')['execution']
                self.assertEqual(verified['state'],'verified');self.assertEqual(verified['path'],str(flight));self.assertIsNone(verified['branch']);self.assertEqual(verified['commit'],actual['commit'])
                with self.subTest('active publisher mismatch'):
                    mismatch=maintainer.checkout_details(publisher,'displayed-flight',binding,'fixture-candidate')['execution'];self.assertNotIn('path',mismatch);self.assertNotIn('host',mismatch)
                record['lifecycle']['state']='closed';record['checkout']['execution_host']='recorded-history.example'
                with self.subTest('historical identity from different publisher'):
                    closed=maintainer.checkout_details(publisher,'displayed-flight',binding,'fixture-candidate')['execution'];self.assertTrue(closed.get('historical'),'Closed identity must come from displayed flight, not publisher');self.assertEqual(closed['path'],str(flight));self.assertEqual(closed['host'],'recorded-history.example');self.assertEqual(closed['commit'],actual['commit'])
                record=None
                with self.subTest('missing unbound record cannot substitute caller'):
                    missing=maintainer.checkout_details(publisher,'displayed-flight',None,'fixture-candidate')['execution'];self.assertNotIn('path',missing,'No observed flight record may expose publisher checkout as flight identity');self.assertNotIn('host',missing);self.assertNotIn('branch',missing)

    def test_review_monitor_eligibility_race(self):
        sys.path.insert(0,str(ROOT/'tests'))
        from test_progress import ProgressTests
        fixture=ProgressTests('test_long_silent_check_and_controller_activity');fixture.setUp();self.addCleanup(fixture.doCleanups)
        import progress,maintainer
        row={'kind':'issue','label':'#73','url':'https://github.com/example/project/issues/73','title':'Recorded title','work_status':{'state':'active','candidate':fixture.candidate,'basis':'started','observed_at':'2027-01-15T08:00:00+00:00'}}
        fixture.publish({'links':[row]});published=fixture.read();pending=copy.deepcopy(row);pending['work_status'].update(state='pending',basis='not_started',observed_at='2027-01-15T08:00:01+00:00')
        source=fixture.root/'details.json';source.write_text(json.dumps({'links':[pending]}))
        config={'token':'fixture','task':'test-change','checkout':str(fixture.checkout),'details_source':str(source),'source_value':{'links':[row]},'started_at':fixture.clock}
        maintainer.write_json(fixture.directory/'monitor.json',config)
        prepared=copy.deepcopy(row);prepared['title']='Fresh metadata title'
        class FinishedMetadata:
            key='same-source';started_at=fixture.clock-1
            def poll(self,*args,**kwargs):
                if self.key is None:return None
                self.key=None;return [prepared]
        metadata=FinishedMetadata();observations=[]
        for tick in (0,1):
            self.assertTrue(progress.monitor_step(fixture.directory,'fixture',now=fixture.clock+tick,probe=False,metadata=metadata))
            observed=fixture.read();observations.append(observed)
            with self.subTest(tick=tick):self.assertEqual(observed['links'][0]['work_status']['state'],'pending','Completed metadata must not restore prior qualification on the first changed-source tick or the next tick')
        (Path(os.environ['FLIGHTCHECK_REPORT_DIR'])/'monitor-observations.json').write_text(json.dumps(observations,indent=2)+'\n')
        self.assertEqual(maintainer.read_json(fixture.directory/'monitor.json')['source_value']['links'][0]['work_status']['state'],'pending')

    def test_review_work_link_order_and_names(self):
        details=product_module('task_details')
        rows=[]
        for number,title,stamp in [(71,'Earlier issue name','2026-01-01T00:00:00Z'),(72,'Recent issue name','2026-01-02T00:00:00Z')]:
            rows.append({'kind':'issue','label':'#'+str(number),'title':title,'url':'https://github.com/example/project/issues/'+str(number),'work_status':{'state':'active','candidate':'candidate-one','basis':'started','observed_at':stamp}})
        rows.append({'kind':'pr','label':'#81','title':'Completed delivery name','url':'https://github.com/example/project/pull/81','work_status':{'state':'completed','candidate':'candidate-one','basis':'merged','observed_at':'2026-01-02T00:00:00Z'}})
        normalized=details.normalize_details({'links':rows,'candidate':'candidate-one','task':'test-change'})['links']
        with self.subTest('shared producer activity order'):self.assertEqual([x['label'] for x in normalized if x['kind']=='issue'],['#72','#71'])
        with patch.dict(os.environ,FLIGHTCHECK_REVIEW_LINKS=json.dumps(normalized)):self.browser('review-order')

if __name__=='__main__':
    name=sys.argv[1]
    with tempfile.TemporaryDirectory(prefix='presentation-producer-') as reports:
        os.environ['FLIGHTCHECK_REPORT_DIR']=reports
        result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([ProducerCases(name)]))
        raise SystemExit(not result.wasSuccessful())
