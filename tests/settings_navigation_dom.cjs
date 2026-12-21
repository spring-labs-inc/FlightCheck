// Settings policy and persistent connector navigation under the shipped Status client.
const fs = require('node:fs'), assert = require('node:assert/strict');
const {harness,snapshot} = require('./progress_dom.cjs');
async function run() {
 const script=fs.readFileSync(process.argv[2],'utf8'),html=fs.readFileSync(process.argv[3],'utf8');
 const h=await harness(script,html),url='http://127.0.0.1:49189/project/fixture/settings/';
 await h.start(snapshot({browser_settings_enabled:true,browser_settings_url:url}));
 assert.equal(h.byId('settings-link').href,url);assert.equal(h.byId('settings-navigation').hidden,false);
 h.queue.push({data:snapshot({browser_settings_enabled:false,browser_settings_url:url})});await h.advance(5000);
 assert.equal(h.byId('settings-navigation').hidden,true);assert.equal(h.byId('settings-link').hidden,true);assert.equal(h.byId('verdict').textContent,'APPROVE');
 for (const bad of ['https://example.invalid/project/a/settings/','http://127.0.0.1:49189/project/a/settings/#cap=private','http://127.0.0.1:49189/task/a/settings/']) {
  h.queue.push({data:snapshot({browser_settings_enabled:true,browser_settings_url:bad})});await h.advance(5000);assert.equal(h.byId('settings-navigation').hidden,true);
 }
 h.queue.push({data:snapshot()});await h.advance(5000);assert.equal(h.byId('settings-link').hidden,true);assert.equal(h.byId('settings-navigation').hidden,true);
 h.queue.push({data:snapshot({browser_settings_enabled:false,settings_unavailable_reason:'Reconnect trusted Settings.'})});await h.advance(5000);assert.equal(h.byId('settings-navigation').hidden,false);assert.equal(h.byId('settings-unavailable').textContent,'Reconnect trusted Settings.');
 h.queue.push({disconnect:true});await h.advance(5000);assert.equal(h.byId('settings-navigation').hidden,true);
 process.stdout.write(JSON.stringify({passed:true,contract:'settings-navigation-policy-persistent-origin'}));
}
run().catch(error=>{console.error(error.stack);process.exit(1);});
