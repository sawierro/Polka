const assert=require('node:assert/strict'),vm=require('node:vm');
const source=require('fs').readFileSync('ui/app.js','utf8');
const sandbox={structuredClone,crypto};
vm.runInNewContext(source.slice(source.indexOf('function mergeDesk'),source.indexOf('async function loadDesk')),sandbox);
const base={draft:'a',quotes:[{entryId:'1',translation:'t'}]};
const both=sandbox.mergeDesk(base,{...base,draft:'b'},{...base,turns:[{entryId:'2'}]},()=>assert.fail());
assert.equal(both.draft,'b');
assert.equal(both.turns[0].entryId,'2');
assert.equal(sandbox.mergeDesk(base,{...base,draft:'b'},{...base,draft:'c'},()=>false).draft,'c');
assert.equal(sandbox.mergeDesk(base,{...base,draft:'b'},{...base,draft:'c'},()=>true).draft,'b');
const quote={translation:'A',original:'original',entryId:'1'};
sandbox.quote=quote;
vm.runInNewContext('let desk={cards:[],quotes:[quote]},deskKey="p";'+source.slice(source.indexOf('const activeRuns'),source.indexOf('function field(')),sandbox);
const start=()=>sandbox.beginRun(quote,'translation',()=>quote.original);
const first=start();
sandbox.editField(quote,'translation','B');
assert.equal(first.state(),'changed');
assert.equal(quote.translation,'B');
const second=start();
assert.equal(first.state(),'obsolete');
assert.equal(second.state(),'current');
vm.runInNewContext('desk.quotes=[]',sandbox);
assert.equal(second.state(),'obsolete');
vm.runInNewContext(source.slice(source.indexOf('function recordGrade'),source.indexOf('function examPage')),sandbox);
const card={level:2,due:123,response:'A',attempts:[]};
for(const text of ['OK, ошибка','OK','RETRY\n','Отказ','OK\nRETRY']){
 assert.equal(sandbox.recordGrade(card,'A',text,'a',100),false);
 assert.equal(card.due,123);
 assert.equal(card.level,2);
}
assert.equal(sandbox.recordGrade(card,'A',{verdict:'correct'},'a',100),true);
assert.equal(card.due,100+7*86400000);
assert.equal(sandbox.recordGrade(card,'A',{verdict:'correct'},'a',100),false);
assert.equal(card.attempts.length,1);
vm.runInNewContext(source.slice(source.indexOf('function translationUnits'),source.indexOf('function aligned(')),sandbox);
const table='  Text\n| A | 5 |\n| B | 10 |\n';
const segments=sandbox.translationUnits(table);
assert.equal(segments.map(s=>s.separator+s.original).join(''),table);
assert.ok(segments.every(s=>table.slice(s.start,s.end)===s.original));
for(const verdict of ['partial','insufficient_evidence','ungradable','incorrect']){
 const c={level:5,due:123,response:'a',attempts:[]};
 sandbox.recordGrade(c,'a',{verdict},'one',100);
 assert.equal(c.due,verdict==='incorrect'?600100:123);
 sandbox.reviewGrade(c,c.attempts[0],'correct','proof');
 assert.equal(c.level,5);
 assert.equal(c.attempts.length,1);
}
const original={entryId:'q',translation:'A',translationRun:'old',original:'source'};
const auto={...original,translation:'C',generatedBy:'old',alignment:[{translation:'C'}]};
const manual={...original,translation:'B',manual:true,alignment:[],edits:{translation:1}};
function mergeQuotes(local,remote){
 return sandbox.mergeDesk({quotes:[original]},{quotes:[local]},{quotes:remote?[remote]:[]},()=>assert.fail('automatic conflicts must be resolved safely')).quotes;
}
assert.equal(mergeQuotes(auto,null).length,0);
for(const [local,remote] of [[manual,auto],[auto,manual]]){
 const q=mergeQuotes(local,remote)[0];
 assert.equal(q.translation,'B');
 assert.equal(q.proposal.text,'C');
 assert.equal(q.alignment.length,0);
}
assert.equal(mergeQuotes(auto,{...original,translationRun:'new'})[0].translation,'A');
const turns=[{entryId:'a',text:'large'},{entryId:'b',text:'small'}];
const patch=sandbox.workspacePatch({turns},{turns:[turns[0],{...turns[1],text:'changed'}]});
assert.equal(JSON.stringify(patch),JSON.stringify({changes:{},lists:{turns:{upsert:[{entryId:'b',text:'changed'}]}}}));
