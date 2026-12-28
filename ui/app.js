'use strict';
const $=id=>document.getElementById(id);
let key=location.hash.slice(1)||sessionStorage.getItem('shelf')||'';
if(location.hash){sessionStorage.setItem('shelf',key);history.replaceState(null,'','/')}
let state={books:[],notes:[],status:{},vectors:0,total:0},models={models:[]},selected=null,result=null,busy=false,importing=false,cancelled=false;
function make(tag,txt='',cls=''){let el=document.createElement(tag);el.className=cls;el.textContent=txt;return el}
function hint(text=''){$('hint').textContent=text;$('hint').hidden=!text}
async function call(url,data={},file=null){
 if(['answer','synthesis','tutor','write','exam','tutor-query','explain'].includes(url)||(url==='cloud'&&data.action==='run')){
  data={...data,operation:data.operation||crypto.randomUUID()};
 }
 const headers={'X-Shelf':key,'Content-Type':'application/json'};
 if(file){headers['X-Name']=encodeURIComponent(file.name);headers['Content-Type']='application/octet-stream'}
 const r=await fetch('/'+url,{method:'POST',headers,body:file||JSON.stringify(data),cache:'no-store'});
 const out=await r.json();if(!r.ok)throw Object.assign(Error(out.error||'Ошибка сервера'),{status:out.status,conflict:r.status===409?out:null});return out;
}
const fail=e=>hint(e.message);
function toggle(on){document.body.classList.toggle('show',on)}
$('open').onclick=()=>toggle(true);$('close').onclick=$('shade').onclick=()=>toggle(false);
const enabled=()=>state.books.filter(b=>b.n);
function picked(){return enabled().filter(b=>selected===null||selected.has(b.id))}

let folders=[],active='',branches=new Set(),excluded=new Set(),editing=false,ready=false;
const current=()=>folders.find(f=>f.id===active);
function descendants(roots){
 const ids=new Set(roots),children=new Map();
 for(const folder of folders){
  if(!children.has(folder.parent))children.set(folder.parent,[]);
  children.get(folder.parent).push(folder.id);
 }
 for(const id of ids)for(const child of children.get(id)||[])ids.add(child);
 return ids;
}
function members(id){
 const ids=descendants([id]);
 return folders.filter(f=>ids.has(f.id)).flatMap(f=>f.files);
}
function resolveFiles(files){
 const indexed=new Map(state.books.map(book=>[book.path,book.id]));
 return files.map(file=>typeof file==='string' ? indexed.get(file)??file : file);
}
function projectIds(availableOnly=true){
 const ids=descendants(branches);
 const members=new Set(resolveFiles(folders.filter(f=>ids.has(f.id)).flatMap(f=>f.files)));
 return new Set((availableOnly?enabled():state.books).filter(b=>members.has(b.id)).map(b=>b.id));
}
function projectSelection(){
 return new Set([...projectIds()].filter(id=>!excluded.has(id)));
}
function applyProjectScope(){
 editing=false;
 if(ready)persist();
 setScope(branches.size?projectSelection():null,true);
}
function openFolder(id){
 if(busy||importing)return;
 active=id;
 branches=new Set(id?[id]:[]);
 excluded.clear();
 applyProjectScope();
}
function toggleBranch(id,checked){
 if(busy||importing||editing)return;
 if(checked)branches.add(id);
 else branches.delete(id);
 if(!branches.has(active))active=branches.values().next().value||'';
 if(!branches.size)excluded.clear();
 applyProjectScope();
}
let saves=Promise.resolve();
function persist(){
 const data=structuredClone({folders,active,branches:[...branches],excluded:[...excluded]});
 saves=saves.then(()=>call('projects',data)).catch(e=>alert('Проекты не сохранены. '+e.message));
}
function createFolder(parent,files=[]){
 const name=prompt(parent?'Название подпапки':'Название проекта')?.trim();
 if(!name)return;
 if(folders.some(f=>f.parent===parent&&f.name===name))return alert('Такое название уже есть');
 const id=crypto.randomUUID();
 folders.push({id,parent,name,files});
 openFolder(id);
}
$('createProject').onclick=()=>createFolder('');
$('saveProject').onclick=()=>createFolder('',picked().map(b=>b.id));
function renderTree(){
 const tree=$('tree'),actions=$('actions');
 tree.replaceChildren();
 actions.replaceChildren();
 function action(container,title,handler){
  const button=make('button',title);
  button.onclick=handler;
  container.append(button);
  return button;
 }
 function branch(parent,prefix){
  for(const f of folders.filter(x=>x.parent===parent)){
   const row=make('div','','projectBranch'),check=make('input');
   check.type='checkbox';
   check.checked=branches.has(f.id);
   check.disabled=editing;
   check.setAttribute('aria-label','Включить ветвь '+prefix+f.name+' в поиск');
   check.onchange=()=>toggleBranch(f.id,check.checked);
   row.append(check);
   const name=action(row,prefix+f.name+' · '+new Set(members(f.id)).size,()=>openFolder(f.id));
   if(active===f.id)name.setAttribute('aria-current','true');
   tree.append(row);
   branch(f.id,prefix+'　↳ ');
  }
 }
 action(tree,'Вся библиотека',()=>openFolder(''));
 if(folders.length)tree.append(make('small','Отметьте ветви для общего поиска. У каждой отмеченной ветви учитываются подпапки.'));
 branch('','');
 const folder=current();
 if(!folder)return;
 if(editing){
  actions.append(make('p','Отметьте книги библиотеки для этой папки'));
  action(actions,'Сохранить состав',()=>{
   const indexed=new Set(enabled().map(b=>b.id));
   folder.files=[...new Set([...resolveFiles(folder.files).filter(id=>!indexed.has(id)),...picked().map(b=>b.id)])];
   applyProjectScope();
  });
  action(actions,'Отмена',applyProjectScope);
 }else{
  action(actions,'＋ Подпапка',()=>createFolder(active));
  action(actions,'Выбрать из библиотеки',()=>{
   editing=true;
   $('filter').value='';
   setScope(new Set(enabled().filter(b=>resolveFiles(folder.files).includes(b.id)).map(b=>b.id)),true);
  });
  action(actions,'Удалить папку',()=>{
   if(!confirm('Удалить «'+folder.name+'» со всеми подпапками? Книги останутся в библиотеке.'))return;
   const remove=descendants([active]);
   folders=folders.filter(f=>!remove.has(f.id));
   for(const id of remove)branches.delete(id);
   active=branches.values().next().value||folder.parent;
   if(active)branches.add(active);
   if(!branches.size)excluded.clear();
   applyProjectScope();
  });
 }
}
call('projects').then(data=>{
 folders=Array.isArray(data.folders)?data.folders:[];
 const valid=new Set(folders.map(f=>f.id));
 branches=new Set((Array.isArray(data.branches)?data.branches:[data.active]).filter(id=>valid.has(id)));
 active=branches.has(data.active)?data.active:branches.values().next().value||'';
 excluded=new Set(Array.isArray(data.excluded)?data.excluded.filter(Number.isInteger):[]);
 ready=true;
 setScope(branches.size?projectSelection():null,true);
}).catch(fail);
function setScope(paths,opening=false){
 if(busy)return;
 if(!opening&&!editing&&branches.size){
  if(paths===null)excluded.clear();
  else for(const id of projectIds()){
   if(paths.has(id))excluded.delete(id);
   else excluded.add(id);
  }
  paths=projectSelection();
  persist();
 }
 selected=paths;
 if(ready)loadDesk().catch(fail);
 // Keep the question but never present an older answer as belonging to a new selection.
 if(result){
  result=null;
  $('results').hidden=true;
  $('new').hidden=true;
  hint();
 }
 renderBooks();
 buttons();
}
function selectBooks(books,yes){
 const paths=new Set(picked().map(b=>b.id));
 for(const b of books){
  if(yes)paths.add(b.id);
  else paths.delete(b.id);
 }
 setScope(paths);
}
function renderScope(){
 const books=picked(),scope=$('scope');
 scope.replaceChildren();
 if(branches.size>1){
  scope.append(make('strong','Ветви для поиска: '+folders.filter(f=>branches.has(f.id)).map(f=>f.name).join(' · ')));
 }else if(current()){
  let names=[];
  for(let f=current();f;f=folders.find(x=>x.id===f.parent))names.unshift(f.name);
  scope.append(make('strong',names.join(' → ')));
 }
 if(selected===null){
  scope.textContent='Вся библиотека · '+books.length;
  return;
 }
 scope.append(make('strong',books.length?'Поиск в файлах: '+books.length:'Выберите файлы для поиска'));
 for(const b of books){
  const chip=make('button',b.path.split('/').at(-1)+' ×','chosen');
  chip.type='button';
  chip.title=b.path;
  chip.setAttribute('aria-label','Исключить '+b.path);
  chip.onclick=()=>selectBooks([b],false);
  scope.append(chip);
 }
 const reset=make('button',branches.size?'Восстановить книги ветвей':'Все файлы','resetScope');
 reset.type='button';
 reset.onclick=()=>setScope(null);
 scope.append(reset);
}
function renderBooks(){
 const list=$('bookList'),offset=list.scrollTop,groups=new Map();
 renderTree();
 list.replaceChildren();
 const filter=$('filter').value.toLowerCase().trim();
 const visible=branches.size&&!editing?projectIds(false):null;
 for(const b of state.books){
  if(visible&&!visible.has(b.id))continue;
  if(!b.path.toLowerCase().includes(filter))continue;
  const dir=b.path.includes('/')?b.path.split('/').slice(0,-1).join('/'):'Без папки';
  if(!groups.has(dir))groups.set(dir,[]);groups.get(dir).push(b)
 }
 const checked=b=>!!b.n&&(selected===null||selected.has(b.id));
 for(const [dir,books] of groups){
  let group=make('label','','group'),box=make('input'),valid=books.filter(b=>b.n);
  box.type='checkbox';box.disabled=!valid.length;
  box.checked=!!valid.length&&valid.every(checked);box.indeterminate=!box.checked&&valid.some(checked);
  box.onchange=()=>selectBooks(valid,box.checked);
  group.append(box,make('span',dir));list.append(group);
  for(const b of books){
   let row=make('div','','bookRow'),label=make('label','','book'),tick=make('input'),name=make('span',b.path.split('/').at(-1));
   tick.type='checkbox';tick.disabled=!b.n;tick.checked=checked(b);tick.onchange=()=>selectBooks([b],tick.checked);
   let status=b.error||b.n+' фрагм.'+(b.ocr?' · OCR '+b.ocr:'')+(b.thin?' · мало текста на '+b.thin+' стр.':'');
   name.append(make('small',status,b.error||b.thin?'fail':''));label.append(tick,name);
   row.append(label);
   if(b.signature){
    const read=make('button','Читать','readBook');
    read.type='button';
    read.setAttribute('aria-label','Читать '+b.path);
    read.onclick=()=>openReader(b);
    row.append(read);
   }
   if(b.n){
    const only=make('button','Только','only');
    only.type='button';
    only.title='Искать только в '+b.path;
    only.setAttribute('aria-label',only.title);
    only.onclick=()=>setScope(new Set([b.id]));
    row.append(only);
   }
   list.append(row)
  }
 }
 if(!groups.size)list.append(make('p',filter?'Ничего не найдено':'Добавь книги или обнови индекс.'))
 list.scrollTop=offset;
 $('number').textContent=enabled().length;renderScope();
}
$('filter').oninput=renderBooks;
$('all').onclick=()=>setScope(null);
$('clear').onclick=()=>setScope(new Set());
function tab(notes){
 $('books').hidden=notes;$('notelist').hidden=!notes;
 $('notes').classList.toggle('active',notes);$('library').classList.toggle('active',!notes)
}
$('library').onclick=()=>tab(false);$('notes').onclick=()=>tab(true);
function renderNotes(){
 let list=$('notelist');list.replaceChildren();$('nnotes').textContent=state.notes.length;
 if(!state.notes.length)list.append(make('p','Сохрани результат поиска, чтобы вернуться к нему позже.'));
 for(const n of state.notes){
  const button=make('button',n.question,'note');button.append(make('small',new Date(n.stamp*1000).toLocaleString('ru-RU')));
  button.onclick=async()=>{if(busy)return;try{let r=await call('note',{id:n.id});r.saved=n.id;$('query').value=r.question;display(r);toggle(false)}catch(e){fail(e)}};
  list.append(button)
 }
}
function buttons(){
  if(state.embed_ready&&state.vectors&&!$('semantic').dataset.changed)$('semantic').checked=true;
 const indexing=!!state.status.task||importing;
 $('projects').inert=busy||importing||!ready;
 $('compare').disabled=editing||busy||!picked().length;
 $('add').disabled=editing||busy||indexing;
 $('go').disabled=editing||busy||!picked().length;
 $('bookList').inert=$('scope').inert=busy;
 $('all').disabled=$('clear').disabled=busy;
 $('index').disabled=$('reload').disabled=busy||indexing;
 $('embed').disabled=busy||indexing||!state.total||!state.embed_ready;
 $('semantic').disabled=!state.vectors||!state.embed_ready||busy;
 $('synth').disabled=busy;
 $('strongModel').disabled=busy;
 $('strongModel').parentNode.title=models.models.includes(models.strong)?'Ответы и саммари на этом компьютере · GPU и ОЗУ':'Для запуска нужна локальная Qwen 14B';
 $('digest').disabled=busy||!result?.items.length;
 $('detail').disabled=busy;
 $('pin').disabled=busy||!result;
 $('ocr').disabled=!state.ocr;
 $('counts').textContent=state.total+' фрагм. · '+state.vectors+' с векторами';
 $('embedInfo').textContent=(state.embed_ready?'Qwen3 Embedding 8B · Q4_K_M. ':'Установи Qwen3 Embedding 8B через InstallEmbedding.cmd. ')+state.vectors+' из '+state.total+' фрагментов доступны для поиска по смыслу.';
 $('synth').parentNode.title=models.models.includes(models.chat)?'Сводка Qwen':'Выдержки с переводом';
 $('chatInfo').textContent=models.models.includes(models.chat)?'Модель готова: '+models.chat:'Доступны выдержки с переводом и ссылками на источники.';
 $('semantic').parentNode.title=$('semantic').disabled?'Настройки поиска → Построить смысловой индекс':'Поиск по смыслу и словам';

}
function renderProgress(s){
 const running=!!s.task;
 const waiting=!running&&s.waiting>0;
 $('progress').hidden=!running&&!waiting&&!s.recent&&!s.error;
 $('stop').hidden=!running;
 $('meter').hidden=!running&&!waiting;
 $('jobTitle').textContent=running?({auto:'Автоиндексация',embed:'Смысловой индекс',index:'Обновление библиотеки'}[s.task]||'Индексация')
  :waiting?'Обнаружены файлы':s.error?'Ошибка индексации':'Индексация';
 $('job').textContent=waiting?'Жду завершения копирования в books…':s.error&&!running?s.error:s.message;
 $('jobCount').textContent=waiting?'В очереди: '+s.waiting:'';
 if(running&&s.total){
  $('meter').max=s.total;
  $('meter').value=s.count;
  $('jobCount').textContent=Math.floor(100*s.count/s.total)+' %';
 }else $('meter').removeAttribute('value');
}
let last='',lastNotes='',polling=false;
async function refresh(){
 if(polling)return;polling=true;
 try{
  const prev=state.status.task;state=await call('state');
  let s=state.status,k=JSON.stringify(state.books),l=JSON.stringify(state.notes);
  if(last!==k){
   last=k;
   for(const folder of folders){
    const files=resolveFiles(folder.files);
    if(files.some((v,i)=>v!==folder.files[i])){
     folder.files=files;
     persist();
    }
   }
   if(result&&!result.saved){
    const books=new Map(state.books.map(b=>[b.id,b]));
    if(result.items.some(item=>!books.has(item.book)||books.get(item.book).signature!==item.signature)){
     result=null;
     $('results').hidden=true;
     $('new').hidden=true;
     hint('Источники изменились. Повторите поиск.');
    }else if(result.items.some(item=>books.get(item.book).path!==item.path)){
     for(const item of result.items)item.path=books.get(item.book).path;
     display(result);
    }
   }
   if(branches.size&&!editing)selected=projectSelection();
   else if(selected!==null)selected=new Set(picked().map(b=>b.id));
   renderBooks();
  }
  if(lastNotes!==l){lastNotes=l;renderNotes()}
  if(!importing){
   renderProgress(s);
   if(prev&&!s.task){
    if(s.error)hint(s.error);
    else if(prev==='embed'&&!$('semantic').dataset.changed)$('semantic').checked=true;
    else if(!enabled().length)hint('Пока нет доступных книг. Добавь файлы и обнови индекс.')
   }
  }
  $('intro').hidden=!!result||!state.books.some(b=>b.path==='Примеры/Дисперсия.md');
  buttons()
 }catch(e){fail(e)}finally{polling=false}
}
async function loadModels(){
 try{
  models=await call('models');
  buttons()
 }catch(e){fail(e)}
}
$('semantic').onchange=()=>{$('semantic').dataset.changed='yes'};
$('setup').onclick=()=>{toggle(false);$('settings').showModal();loadModels();loadVault()};
$('x').onclick=()=>$('settings').close();$('refresh').onclick=loadModels;
async function task(t){
 $('settings').close();toggle(false);hint();
 try{await call(t,{ocr:$('ocr').checked});await refresh()}catch(e){fail(e)}
}
$('index').onclick=$('reload').onclick=()=>task('index');$('embed').onclick=()=>task('embed');
$('stop').onclick=async()=>{if(importing)cancelled=true;else try{await call('cancel')}catch(e){fail(e)}};
$('add').onclick=()=>$('files').click();
$('files').onchange=async()=>{
 const files=Array.from($('files').files);$('files').value='';
 if(!files.length)return;
 let errors=[],count=0;importing=true;cancelled=false;buttons();toggle(false);hint();
 $('jobTitle').textContent='Добавление книг';
 $('jobCount').textContent='';
 $('stop').hidden=$('meter').hidden=$('progress').hidden=false;
 $('meter').max=files.length;
 for(let f of files){
  if(cancelled)break;$('job').textContent='Копирование · '+f.name;$('meter').value=count;
  try{const uploaded=await call('import',{},f);
   if(current()){
    current().files.push(uploaded.path);
    persist();
   }
   count++}catch(e){errors.push(e.message)}
 }
 importing=false;buttons();$('progress').hidden=true;
 if(count){
  $('jobTitle').textContent='Автоиндексация';
  $('progress').hidden=false;
  $('job').textContent='Проверяю новые файлы в books…';
  $('meter').removeAttribute('value');
  $('stop').hidden=true;
 }
 if(errors.length)hint(errors.join(' · '))
};
const expandedCards=new WeakMap();
const omitted=new WeakSet();
function selectedPassages(r){return r.items.filter(item=>!omitted.has(item))}
$('generateSelected').onclick=async()=>{
 if(!result||busy)return;
 const r={...result,items:selectedPassages(result)};
 if(!r.items.length)return;
 busy=true;
 buttons();
 try{
  const data=await cloudRun('answer',{result:r,strong:$('strongModel').checked});
  Object.assign(r,{answer:data.answer,answerModel:data.model,evidence:data.evidence});
  display(r);
 }catch(error){fail(error)}
 finally{busy=false;buttons()}
};
function display(r){
 if(!expandedCards.has(r))expandedCards.set(r,new Set(r.items.slice(0,1)));
 const expanded=expandedCards.get(r);
 result=r;$('intro').hidden=true;$('new').hidden=false;$('results').hidden=false;
 $('mode').textContent=r.mode+(r.saved?' · заметка':'');$('pin').textContent=r.saved?'Удалить заметку':'Сохранить';
 $('title').textContent=r.items.length?'Найденные фрагменты':'Нет совпадений';
 $('generateSelected').hidden=!!(r.answer||r.digest||r.saved);
 $('generateSelected').disabled=!selectedPassages(r).length;
 $('tools').hidden=!r.items.length;$('summary').hidden=!r.answer;
 for(const card of $('sources').children)card.observeBody?.disconnect();
 $('sources').replaceChildren();$('answer').replaceChildren();hint(r.warning);
 if(!r.items.length)hint((r.warning||'')+' Попробуй другое слово или расширь подборку книг.');
 for(const [i,x] of r.items.entries()){
  const a=make('article','','source');a.id='source'+(i+1);
  const head=make('div','','head'),ref=make('div');
  ref.append(make('div',x.path.split('/').at(-1),'ref'),make('div',(x.path.includes('/')?x.path.split('/').slice(0,-1).join('/')+' · ':'')+x.loc,'where'));
  if(x.matched)ref.append(make('small',x.matched.join(' · ')));
  head.append(make('span',i+1,'num'),ref);
  const body=make('div','','body'),acts=make('div','','acts');
  let terms=r.question.toLowerCase().match(/[а-яёa-z0-9]{4,}/gi)||[];
  const kw=new Set(terms.map(s=>s.slice(0,5)));
  for(const part of x.body.split(/([а-яёa-z0-9]+)/gi)){
   if(kw.has(part.toLowerCase().slice(0,5)))body.append(make('mark',part));else body.append(document.createTextNode(part))
  }
  body.id='excerpt-'+i;
  selectable.set(body,{origin:'book',title:x.path.split('/').at(-1),source:x.path+' · '+x.loc});
  const expand=make('button');
  expand.type='button';
  expand.setAttribute('aria-controls',body.id);
  function reveal(open){
   body.classList.toggle('fold',!open);
   expand.textContent=open?'Свернуть':'Показать отрывок';
   expand.setAttribute('aria-expanded',String(open));
   if(open)expanded.add(x);else expanded.delete(x);
  }
  reveal(expanded.has(x));
  expand.onclick=()=>reveal(!expanded.has(x));
  const observer=new ResizeObserver(()=>{
   const line=parseFloat(getComputedStyle(body).lineHeight);
   if(body.clientWidth)expand.hidden=body.scrollHeight<=Math.ceil(line*5)+1;
  });
  observer.observe(body);
  a.observeBody=observer;
  acts.append(expand);
  const book={id:x.book,signature:x.signature,path:x.path};
  const read=make('button','Читать');
  read.type='button';
  read.onclick=()=>openReader(book,{page:x.page,excerpt:x.body});
  acts.append(read);
  if(x.page){
   const original=make('button','Открыть PDF · '+x.page+' ↗');
   original.type='button';
   original.onclick=()=>openBookOriginal(book,x.page).catch(fail);
   acts.append(original);
  }
  let copy=make('button','Копировать');copy.onclick=async()=>{try{await navigator.clipboard.writeText(x.body+'\n\n'+x.path+' · '+x.loc);copy.textContent='Скопировано'}catch(e){fail(e)}};
  const translate=make('button','Перевести отрывок');
  translate.onclick=()=>{
   const selection=window.getSelection();
   const text=body.contains(selection.anchorNode)&&body.contains(selection.focusNode)?selection.toString().trim():'';
   translateText(text||x.body);
   $('translation').scrollIntoView({block:'start',behavior:'smooth'});
  };
  const quote=make('button','В цитаты');
  quote.disabled=!desk;
  quote.onclick=()=>{
   const range=window.getSelection();
   const original=body.contains(range.anchorNode)&&body.contains(range.focusNode)?range.toString().trim(): '';
   desk.quotes.push({...x,original:original||x.body,comment:'',translation:''});
   saveDesk();
   showPage('Цитаты');
   $('desk').scrollIntoView();
  };
  if(!r.saved&&!r.answer&&!r.digest){
   acts.append(button(omitted.has(x)?'Вернуть в ответ':'Исключить из ответа',()=>{
    if(busy)return;
    if(omitted.has(x))omitted.delete(x);else omitted.add(x);
    display(r);
   }),button('Закрепить первым',()=>{
    if(busy)return;
    omitted.delete(x);
    r.items=[x,...r.items.filter(item=>item!==x)];
    display(r);
   }));
  }
  acts.append(copy,translate,quote);a.append(head,body,acts);$('sources').append(a);
 }
 $('answerEvidence')?.remove();
 if(r.comparison&&r.items.length&&!r.answer){
  $('summary').hidden=false;
  const table=make('table');
  for(const [i,x] of r.items.entries()){
   const row=table.insertRow();
   row.insertCell().append(button('['+(i+1)+'] '+x.path+' · '+x.loc,()=>$('source'+(i+1)).scrollIntoView()));
   row.insertCell().textContent=x.body;
  }
  $('answer').append(table);
 }else renderReferences($('answer'),r.answer||'');
 if(r.answer){
  const proof=make('details');
  proof.append(make('summary',(r.answerModel||'Ответ')+' · '+(r.evidence?.length?'Цитаты к утверждениям':'Опора утверждений не проверена')));
  for(const item of r.evidence||[])proof.append(make('blockquote','['+item.source+'] '+item.quote));
  $('answer').after(proof);
  proof.id='answerEvidence';
 }
 if(r.answer)selectable.set($('answer'),responseOrigin(r.question,r.answerModel));
 else selectable.delete($('answer'));
 showDigest(r);
 buttons()
}
function renderReferences(container,value){
 container.replaceChildren();
 for(const part of value.split(/(\\?\[\d+\])/)){
  if(/^\\\[\d+\]$/.test(part)){
   container.append(document.createTextNode(part.slice(1)));
  }else if(/^\[\d+\]$/.test(part)){
   let n=Number(part.slice(1,-1)),a=make('button',part);
   a.onclick=()=>{let card=$('source'+n);if(!card)return;
    document.querySelectorAll('.hit').forEach(el=>el.classList.remove('hit'));
    card.classList.add('hit');if(card.querySelector('.fold'))card.querySelector('.acts button').click();
    card.scrollIntoView({behavior:'smooth',block:'start'})
   };container.append(a)
  }else container.append(document.createTextNode(part))
 }
}
function digestFrom(data,detail){
 return {title:detail==='full'?'Полное саммари':'Быстрое саммари',text:data.answer,model:data.model,
  coverage:data.coverage,detail,chapterId:data.chapter_id,sections:data.chapter?.sections.map(section=>section.title)};
}
const jobLabels={waiting:'В очереди',running:'Выполняется',paused:'Пауза',interrupted:'Прервано',
 failed:'Ошибка',done:'Готово',cancelled:'Остановлено'};
async function refreshGenerationJobs(){
 const list=$('generationJobList');
 try{
  const {jobs}=await call('job',{action:'list'});
  list.replaceChildren();
  if(!jobs.length)list.append(make('p','Заданий пока нет.'));
  for(const job of jobs){
   const row=make('p');
   const name=job.question||({'/synthesis':'Саммари','/chapter-rebuild':'Раздел главы','/cloud':'Облачный запрос'}[job.route]||job.route);
   row.append(make('span',name+' · '+jobLabels[job.status]+' · обращений '+job.calls+' '));
   const control=(label,action)=>row.append(button(label,async()=>{
    await call('job',{operation:job.id,action});
    await refreshGenerationJobs();
   }));
   if(['waiting','running'].includes(job.status))control('Пауза','pause');
   if(job.status==='paused')control('Продолжить','resume');
   if(['waiting','running','paused','interrupted'].includes(job.status))control('Отменить','cancel');
   if(job.route==='/cloud'&&job.delivery==='UNKNOWN')row.append(make('span','Доставка неизвестна. Проверьте квоту перед новой отправкой.'));
   if(['/synthesis','/chapter-rebuild'].includes(job.route)&&['done','failed','interrupted'].includes(job.status)){
    row.append(button(job.status==='done'?'Открыть':'Повторить с сохранённого шага',async()=>{
     if(busy)return;
     busy=true;
     buttons();
     try{
      const data=await call('job',{operation:job.id,action:job.status==='done'?'result':'retry'});
      const materials=data.response.materials||data.result;
      display({...materials,mode:'Задание',digest:digestFrom(data.response,data.detail||'full')});
     }finally{
      busy=false;
      buttons();
      await refreshGenerationJobs();
     }
    }));
   }
   list.append(row);
  }
 }catch(error){list.textContent=error.message}
}
$('refreshGenerationJobs').onclick=refreshGenerationJobs;
$('generationJobs').ontoggle=()=>{if($('generationJobs').open)refreshGenerationJobs()};
async function rebuildSection(r,index){
 if(busy||result!==r)return;
 busy=true;
 buttons();
 try{
  const data=await call('chapter-rebuild',{operation:crypto.randomUUID(),chapter:r.digest.chapterId,section:index});
  if(result===r)display({...r,...data.materials,saved:undefined,answer:'',evidence:[],digest:digestFrom(data,'full')});
 }finally{busy=false;buttons();if($('generationJobs').open)refreshGenerationJobs()}
}
function showDigest(r){
 $('digestResult').hidden=!r.digest;
 $('digestInfo').textContent=r.items.length+' фрагм.';
 if(!r.digest)return;
 const c=r.digest.coverage;
 $('digestInfo').textContent=c?
  r.digest.model+' · источников '+c.sources+' · проверено по цитатам '+c.verified+' из '+c.parts+' · выдержок '+c.extracts+' · пропущено '+c.skipped:
  r.digest.model+' · нет данных о проверке частей';
 $('digestHeading').textContent=r.digest.title;
 const full=r.digest.detail==='full'||r.digest.title==='Подробное саммари';
 const body=make(full?'article':'div','',full?'digestLongread':'digestBrief');
 if(full){
  let sectionIndex=0;
  for(const block of r.digest.text.trim().split(/\n\s*\n/)){
   const heading=block.match(/^### ([^\n]+)$/);
   const node=make(heading?'h3':'p');
   if(heading)node.textContent=heading[1];
   else renderReferences(node,block);
   body.append(node);
   if(heading&&r.digest.chapterId&&sectionIndex<(r.digest.sections?.length||0)){
    const index=sectionIndex++;
    body.append(button('Пересобрать раздел',()=>rebuildSection(r,index)));
   };
  }
 }else if(r.digest.text.startsWith('- ')){
  const list=make('ul');
  for(const line of r.digest.text.split('\n')){
   const item=make('li');
   renderReferences(item,line.replace(/^- /,''));
   list.append(item);
  }
  body.append(list);
 }else renderReferences(body,r.digest.text);
 $('digestBody').replaceChildren(body);
 selectable.set(body,responseOrigin(r.question,r.digest.model));
 if(full){
  const original=make('button','Показать все исходные фрагменты');
  original.type='button';
  original.onclick=()=>{
   for(const card of $('sources').children){
    if(card.querySelector('.fold'))card.querySelector('.acts button').click();
   }
   $('sources').scrollIntoView();
  };
  $('digestBody').append(original);
 }
}
$('digest').onclick=async()=>{
 if(!result?.items.length||busy)return;
 const operation=crypto.randomUUID();
 const included=selectedPassages(result);
 if(!included.length)return hint('Выберите хотя бы один фрагмент.');
 if(included.length!==result.items.length)display({...result,items:included});
 const r=result,detail=$('detail').value,strong=$('strongModel').checked;
 busy=true;buttons();
 $('digestInfo').textContent=detail==='full'?'Собираю главу из источников…':'Выделяю главные тезисы…';
 try{
  const controls=$('jobControls');
  controls.replaceChildren(...[['Пауза','pause'],['Продолжить','resume'],['Отменить','cancel']].map(([label,action])=>
   button(label,async()=>{
    const job=await call('job',{operation,action});
    $('digestInfo').textContent=({paused:'Пауза после текущего шага',running:'Выполняется',cancelled:'Остановлено',waiting:'Ожидание'})[job.status]||job.status;
   })));
  const data=await cloudRun('synthesis',{operation,result:{question:r.question,items:r.items},detail,strong});
  if(r.saved){
   delete r.saved;
   $('pin').textContent='Сохранить копию';
  }
  r.digest=digestFrom(data,detail);
  if(result===r)showDigest(r);
 }catch(e){$('digestInfo').textContent=e.message}
 finally{$('jobControls').replaceChildren();busy=false;buttons();if($('generationJobs').open)refreshGenerationJobs()}
};
$('new').onclick=()=>{if(busy)return;result=null;$('results').hidden=true;$('query').value='';$('new').hidden=true;hint();$('intro').hidden=!state.books.some(b=>b.path==='Примеры/Дисперсия.md');$('query').focus()};
$('search').onsubmit=async ev=>{
 ev.preventDefault();if(busy||!picked().length)return;
 const q=$('query').value.trim();if(!q)return;
 if(q.length>750)return hint('Для поиска введите вопрос до 750 символов. Большой отрывок можно перевести.');
 const semantic=$('semantic').checked&&!$('semantic').disabled,synth=$('synth').checked&&!$('synth').disabled;
 busy=true;buttons();hint('Ищу в выбранных книгах…');$('go').textContent='Ищу…';
 try{
  if(editing||!picked().length)throw Error('Выберите источники для поиска');
  let r=$('each').checked?await byBook(q,semantic):await call('search',{q,ids:selected===null?[]:picked().map(b=>b.id),scoped:selected!==null,semantic,reranking:$('rerank').checked});
  rememberSearch(r);
  display(r);
  if(synth&&r.items.length){
   $('summary').hidden=false;$('answer').textContent='Модель читает фрагменты…';
   try{
    const strong=$('strongModel').checked;
    const data=await cloudRun('answer',{result:r,strong});
    r.answer=data.answer;
    r.answerModel=data.model;
    r.evidence=data.evidence;
   }
   catch(e){r.warning=(r.warning+' '+e.message).trim()}
   if(result===r)display(r)
  }
 }catch(e){fail(e)}finally{busy=false;$('go').textContent='Найти ↗';buttons()}
};
$('query').onkeydown=ev=>{if(ev.key==='Enter'&&!ev.shiftKey&&!ev.isComposing){ev.preventDefault();$('search').requestSubmit()}};
for(const b of document.querySelectorAll('.prompt'))b.onclick=()=>{$('query').value=b.textContent;$('search').requestSubmit()};
const noteOperations=new WeakMap();
$('pin').onclick=async()=>{
 if(!result||busy)return;
 const target=result;
 $('pin').disabled=true;
 try{
  if(target.saved){
   if(!confirm('Удалить сохранённую заметку?'))return;
   await call('delete',{id:target.saved});
   delete target.saved;
  }else{
   const operation=noteOperations.get(target)||crypto.randomUUID();
   noteOperations.set(target,operation);
   target.saved=(await call('save',{result:target,operation})).id;
  }
  noteOperations.delete(target);
  if(result===target)$('pin').textContent=target.saved?'Удалить заметку':'Сохранить';
  await refresh();
 }catch(e){fail(e)}
 finally{$('pin').disabled=false}
};
$('export').onclick=()=>{
 if(!result)return;
 let content='# '+result.question+'\n\n'+(result.answer||'')+(result.digest?'\n\n## '+result.digest.title+'\n\n'+result.digest.text:'')+'\n\n## Источники\n\n'+result.items.map((x,i)=>'### ['+(i+1)+'] '+x.path+' · '+x.loc+'\n\n'+x.body+'\n').join('\n');
 let a=make('a');a.href=URL.createObjectURL(new Blob([content],{type:'text/markdown;charset=utf-8'}));a.download='Полка — заметка.md';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)
};
buttons();refresh();loadModels();setInterval(()=>{if(!document.hidden)refresh()},1400);

call('topics').then(r=>{
 $('profile').value=Array.from($('profile').options).some(option=>option.value===localStorage.getItem('translationProfile'))
  ?localStorage.getItem('translationProfile'):(r.chrome&&'Translator' in self?'chrome':'general');
 for(const name of r.topics)$('topic').add(new Option(name,name));
 $('topic').value=r.topics.includes(localStorage.getItem('translationTopic'))?localStorage.getItem('translationTopic'):'';
}).catch(fail);

$('profile').onchange=()=>localStorage.setItem('translationProfile',$('profile').value);
$('topic').onchange=()=>localStorage.setItem('translationTopic',$('topic').value);
const englishRussian={sourceLanguage:'en',targetLanguage:'ru'};
let browserTranslator;
async function chromeTranslation(text,body){
 if(!('Translator' in self))throw Error('Для этого профиля запусти Chrome.cmd или выбери общий перевод.');
 if(!browserTranslator){
  const status=await Translator.availability(englishRussian);
  if(status==='unavailable')throw Error('Chrome не поддерживает перевод EN → RU в этом профиле.');
  body.textContent='Подготовка языкового пакета Chrome…';
  let timer;
  const controller=new AbortController();
  const watchdog=()=>{
   clearTimeout(timer);
   timer=setTimeout(()=>controller.abort(),90000);
  };
  watchdog();
  try{
   browserTranslator=await Translator.create({...englishRussian,signal:controller.signal,monitor(m){
    m.addEventListener('downloadprogress',event=>{
     watchdog();
     body.textContent='Пакет Chrome · '+Math.round(event.loaded*100)+' %';
    });
   }});
  }catch(error){
   if(controller.signal.aborted)throw Error('Chrome не загрузил пакет. Проверьте подключение или выберите Argos.');
   throw error;
  }finally{clearTimeout(timer)}
 }
 return browserTranslator.translate(text);
}
function passages(text){
 const parts=[];
 let rest=text.trim();
 while(rest.length>750){
  const windowText=rest.slice(0,750);
  const breaks=[...windowText.matchAll(/[.?!]\s+|\n/g)];
  let cut=breaks.length?breaks.at(-1).index+1:0;
  if(cut<300)cut=windowText.lastIndexOf(' ');
  if(cut<1)cut=750;
  parts.push(rest.slice(0,cut).trim());
  rest=rest.slice(cut).trim();
 }
 if(rest)parts.push(rest);
 return parts;
}
$('translate').onclick=()=>{
 const selectedText=window.getSelection().toString().trim();
 const query=$('query');
 const text=selectedText||query.value.slice(query.selectionStart,query.selectionEnd).trim()||query.value.trim();
 translateText(text);
};

function translationUnits(text){
 const units=[];
 const segmenter=new Intl.Segmenter('en',{granularity:'sentence'});
 let separator='',cursor=0;
 function add(original,verbatim=false){
  separator+=original.match(/^\s*/)[0];
  const value=original.trim();
  if(!value)return;
  const start=cursor+separator.length,end=start+value.length;
  units.push({id:start+'-'+end,start,end,original:value,separator,verbatim});
  cursor=end;
  separator=original.match(/\s*$/)[0];
 }
 function addProse(value){
  for(const piece of value.split(/([|\t])/)){
   if(piece==='|'||piece==='\t')add(piece,true);
   else for(const entry of segmenter.segment(piece))add(entry.segment,!/[a-zа-яё]/i.test(entry.segment));
  }
 }
 const blocks=/```[\s\S]*?```|~~~[\s\S]*?~~~|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]/g;
 let offset=0;
 for(const match of text.matchAll(blocks)){
  addProse(text.slice(offset,match.index));
  add(match[0],true);
  offset=match.index+match[0].length;
 }
 addProse(text.slice(offset));
 if(separator)units.push({id:'end',start:text.length,end:text.length,original:'',verbatim:true,separator});
 return units;
}
function aligned(target,translated,original,after=' '){
 const phrase=make('span',translated,'aligned');
 phrase.tabIndex=0;
 phrase.setAttribute('aria-label',translated+' · Оригинал: '+original);
 function show(event){
  const tip=$('originalTip');
  tip.textContent=original;
  tip.hidden=false;
  tip.owner=phrase;
  const rect=Array.from(phrase.getClientRects()).find(r=>event?.clientY>=r.top&&event?.clientY<=r.bottom)
   ||phrase.getBoundingClientRect();
  tip.style.left=Math.max(8,Math.min(rect.left,innerWidth-tip.offsetWidth-8))+'px';
  tip.style.top=Math.max(8,rect.top>tip.offsetHeight+12?rect.top-tip.offsetHeight-8:
    Math.min(rect.bottom+8,innerHeight-tip.offsetHeight-8))+'px';
 }
 function hide(){if($('originalTip').owner===phrase)$('originalTip').hidden=true}
 phrase.onmouseenter=phrase.onfocus=show;
 phrase.onmouseleave=phrase.onblur=hide;
 phrase.onclick=event=>{phrase.focus();show(event)};
 phrase.onkeydown=e=>{if(e.key==='Escape')hide()};
 target.append(phrase);
 if(after)target.append(document.createTextNode(after));
}
document.addEventListener('scroll',()=>{$('originalTip').hidden=true},true);
document.addEventListener('pointerdown',e=>{if(!e.target.closest('.aligned'))$('originalTip').hidden=true});
async function translatedUnit(unit,settings,progress){
 const {profile,topic,glossaryVersion,translationCache,budget}=settings;
 if(unit.verbatim)return {...unit,translation:unit.original};
 if(settings.budgetError)throw settings.budgetError;
 const pieces=[];
 let unchanged=false;
 for(const piece of passages(unit.original)){
  const cacheKey=JSON.stringify([deskKey,profile,topic,glossaryVersion,piece]);
  let value=glossaryVersion===null?null:translationCache.get(cacheKey);
  if(!value){
   const text=profile==='chrome'?await chromeTranslation(piece,progress):null;
   try{
    value=text===null?await call('translate',{text:piece,profile,topic,budget}):
     await call('check-translation',{text:piece,translated:text,topic});
   }catch(error){
    if(error.status==='LIMIT')settings.budgetError=error;
    throw error;
   }
   if(glossaryVersion!==null&&!value.original_used){
    if(translationCache.size>=400)translationCache.delete(translationCache.keys().next().value);
    translationCache.set(cacheKey,value);
   }
  }
  unchanged||=value.original_used;
  pieces.push(value.text);
 }
 return {...unit,unchanged,translation:pieces.join(' ')};
}
function appendTranslation(target,unit){
 if(unit.separator)target.append(document.createTextNode(unit.separator));
 if(unit.verbatim)target.append(document.createTextNode(unit.translation));
 else aligned(target,unit.translation,unit.original,'');
}
async function translateText(text){
 if($('translate').disabled)return;
 if(!text)return hint('Выделите текст книги или введите его в поле вопроса.');
 const progress=make('small','Перевожу…','translationStatus');
 const body=make('p');
 const settings={budget:crypto.randomUUID(),translationCache:new Map(),profile:$('profile').value,topic:$('topic').value};
 $('translation').replaceChildren(body,progress);
 $('translate').disabled=true;
 let skipped=0,firstError='';
 try{
  settings.glossaryVersion=await call('topics').then(data=>data.glossary_version).catch(()=>null);
  for(const unit of translationUnits(text)){
   try{
    const translated=await translatedUnit(unit,settings,progress);
    if(translated.unchanged)skipped++;
    appendTranslation(body,translated);
   }catch(error){
    firstError||=error.message;
    skipped++;
    appendTranslation(body,{...unit,translation:unit.original});
   }
   progress.textContent='Перевожу…';
  }
  progress.textContent=skipped?'Часть текста оставлена в оригинале. '+firstError:'';
  progress.hidden=!skipped;
 }finally{$('translate').disabled=false}
}

let desk,deskKey,page='Цитаты';
const pages={'Поиски':historyPage,'Цитаты':quotesPage,'Репетитор':tutorPage,'Редактор':editorPage,'Экзамен':examPage};
const sessions=new Map();
function mergeDesk(base,mine,theirs,choose){
 const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
 function merge(a,b,c,path){
  if(same(a,b))return c;
  if(same(a,c)||same(b,c))return b;
  if(a?.entryId&&path.startsWith('/quotes/')){
   // Obsolete completions must not restore a deleted quote or an older run.
   if(!c&&(b?.generatedBy||b?.proposal||b?.translationRun))return undefined;
   if(!b&&(c?.generatedBy||c?.proposal||c?.translationRun))return undefined;
   if(b&&c){
    if(b.manual&&same({...a,translationRun:c.translationRun},c))return {...b,translationRun:c.translationRun};
    if(c.manual&&same({...a,translationRun:b.translationRun},b))return {...c,translationRun:b.translationRun};
    const machine=q=>q.generatedBy&&q.generatedBy!==a.generatedBy;
    if(machine(b)&&c.translationRun!==a.translationRun)return c;
    if(machine(c)&&b.translationRun!==a.translationRun)return b;
    if(machine(b)&&c.manual||machine(c)&&b.manual){
     const [generated,edited]=machine(b)?[b,c]:[c,b];
     if(generated.original!==edited.original)return edited;
     return {...edited,proposal:{run:generated.generatedBy,text:generated.translation,
      pairs:generated.alignment,settings:generated.translationSettings}};
    }
    if(b.proposal?.run&&b.proposal.run!==a.proposal?.run&&c.translationRun!==a.translationRun)return c;
   }
  }
  // Keep the text, edit counter and alignment of a record together.
  if(a?.entryId&&b?.entryId&&c?.entryId)return choose(path,b,c)?b:c;
  if([a,b,c].every(x=>x&&typeof x==='object'&&!Array.isArray(x))){
   const entries=[];
   for(const k of new Set([...Object.keys(b),...Object.keys(c)])){
    const value=merge(a[k],b[k],c[k],path+'/'+k);
    if(value!==undefined)entries.push([k,value]);
   }
   return Object.fromEntries(entries);
  }
  if([a,b,c].every(x=>Array.isArray(x)&&x.every(y=>y?.entryId))){
   const byId=list=>Object.fromEntries(list.map(x=>[x.entryId,x]));
   return Object.values(merge(byId(a),byId(b),byId(c),path));
  }
  return choose(path,b,c)?b:c;
 }
 return merge(base,mine,theirs,'');
}
function workspacePatch(base,live){
 const changes={},lists={};
 for(const [key,value] of Object.entries(live)){
  if(JSON.stringify(base[key])===JSON.stringify(value))continue;
  if(!['quotes','cards','turns','searches'].includes(key)){
   changes[key]=value;
   continue;
  }
  const old=new Map(base[key].map(item=>[item.entryId,item]));
  const upsert=value.filter(item=>JSON.stringify(old.get(item.entryId))!==JSON.stringify(item));
  const order=value.map(item=>item.entryId);
  lists[key]={upsert};
  if(JSON.stringify(order)!==JSON.stringify([...old.keys()]))lists[key].order=order;
 }
 return {changes,lists};
}
function defaults(data){
 return {searches:[],quotes:[],turns:[],entries:{},cards:[],english:true,...data};
}
async function loadDesk(){
 const key=active;
 if(key===deskKey&&desk)return;
 deskKey=key;
 desk=null;
 $('sheet').replaceChildren();
 $('pages').replaceChildren();
 $('saveStatus').replaceChildren();
 let s=sessions.get(key);
 if(s&&!s.busy&&!s.error){sessions.delete(key);s=null}
 if(!s){
  const {data,revision}=await call('workspace',{folder:key});
  if(key!==deskKey)return;
  s=sessions.get(key)||{folder:key,revision,live:defaults(data),base:structuredClone(defaults(data))};
  sessions.set(key,s);
 }
 desk=s.live;
 statusDesk(s);
 showPage(page,false);
}
function statusDesk(s){
 if(desk!==s.live)return;
 const node=$('saveStatus');
 node.textContent=s.error?'Не сохранено. '+s.error:s.busy?'Сохраняется…':s.saved?'Сохранено':'';
 if(s.error)node.append(button('Повторить',saveDesk));
}
function saveDesk(){
 const s=sessions.get(deskKey);
 for(const key of ['quotes','turns','cards','searches']){
  for(const entry of s.live[key])entry.entryId??=crypto.randomUUID();
 }
 if(!s.busy)s.writing=flushDesk(s);
 return s.writing;
}
async function flushDesk(s){
 s.busy=true;
 s.error='';
 statusDesk(s);
 try{
  while(true){
   if(!s.pending){
    const {changes,lists}=workspacePatch(s.base,s.live);
    if(!Object.keys(changes).length&&!Object.keys(lists).length)break;
    s.pending=structuredClone({folder:s.folder,changes,lists,operation:crypto.randomUUID(),expected_revision:s.revision});
    s.after=structuredClone(s.live);
   }
   try{
    const reply=await call('workspace',s.pending);
    s.revision=reply.revision;
    s.base=s.after;
    s.after=null;
    s.pending=null;
    s.saved=true;
   }catch(e){
    if(!e.conflict||s.live!==desk)throw e;
    const remote=defaults(e.conflict.data);
    const merged=mergeDesk(s.base,s.live,remote,(path,mine,theirs)=>
     confirm('Конфликт '+path+'\nМоя версия\n'+JSON.stringify(mine)+'\nВерсия на сервере\n'+JSON.stringify(theirs)+'\nОК — оставить мою, Отмена — принять серверную.'));
    s.base=structuredClone(remote);
    s.live=desk=merged;
    s.revision=e.conflict.revision;
    s.pending=null;
    s.saved=false;
    showPage(page,false);
   }
  }
 }catch(e){s.error=e.message}
 finally{s.busy=false;statusDesk(s)}
}
window.addEventListener('beforeunload',event=>{
 if([...sessions.values()].some(s=>s.busy||s.error)){event.preventDefault();event.returnValue=true}
});
function button(label,fn){
 const b=make('button',label);
 b.type='button';
 b.onclick=async()=>{b.disabled=true;try{await fn()}catch(e){alert(e.message)}finally{b.disabled=false}};
 return b;
}
const activeRuns=new WeakMap();
function beginRun(obj,key,source){
 const project=deskKey,session=desk,id=crypto.randomUUID();
 const snapshot=()=>JSON.stringify([source(),obj[key],obj.edits?.[key]]);
 const initial=snapshot();
 const runs=activeRuns.get(obj)||new Map();
 activeRuns.set(obj,runs);
 runs.set(key,id);
 return {id,state(){
  if(project!==deskKey||session!==desk||runs.get(key)!==id||
    (obj!==desk&&!desk.quotes.includes(obj)&&!desk.cards.includes(obj)))return 'obsolete';
  return initial===snapshot()?'current':'changed';
 }};
}
function editField(obj,key,value){
 obj[key]=value;
 obj.edits??={};
 obj.edits[key]=(obj.edits[key]||0)+1;
 if(key==='translation'){
  obj.manual=true;
  obj.generatedBy=null;
  obj.alignment=[];
  obj.translationWarnings=[];
 }
}
async function registerTranslation(x,run){
 const session=sessions.get(deskKey);
 x.translationRun=run.id;
 await saveDesk();
 if(session.error)throw Error('Сначала сохраните тетрадь.');
 return run.state()!=='obsolete'&&x.translationRun===run.id;
}
function acceptTranslation(x,proposal){
 if(!desk.quotes.includes(x)||x.history?.some(v=>v.run===proposal.run))return;
 (x.history??=[]).push({run:proposal.run,translation:x.translation,manual:x.manual||false,alignment:x.alignment||[]});
 x.translation=proposal.text;
 x.manual=false;
 x.generatedBy=proposal.run;
 x.alignment=proposal.pairs;
 x.translationSettings=proposal.settings;
 x.translationWarnings=proposal.pairs.some(unit=>unit.unchanged)?['Часть текста оставлена в оригинале.']:[];
 x.proposal=null;
 saveDesk();
 showPage(page);
}
function field(key,placeholder,obj=desk,rows=3){
 const input=make('textarea');
 input.rows=rows;
 input.placeholder=placeholder;
 input.setAttribute('aria-label',placeholder);
 input.value=obj[key]||'';
 input.oninput=()=>{editField(obj,key,input.value);saveDesk()};
 return input;
}
function showPage(name,open=true){
 page=name;
 if(open)$('desk').open=true;
 $('pages').replaceChildren(...Object.keys(pages).map(n=>{
  const tab=button(n,()=>showPage(n));
  if(n===page)tab.setAttribute('aria-current','page');
  return tab;
 }));
 $('sheet').replaceChildren(make('h3',name));
 pages[name]($('sheet'));
}
function translationText(pairs){
 return pairs.map((pair,index)=>(pair.separator??(index?' ':''))+pair.translation).join('');
}
function quotesPage(sheet){
 if(!desk.quotes.length)sheet.append(make('p','Выделите текст в результатах поиска и нажмите «В цитаты».'));
 desk.quotes.forEach((x,i)=>{
  const card=make('article','','source');
  const places=make('div');
  card.append(button('Проверить место цитаты',async()=>{
   const data=await call('quote-location',{book:x.book,signature:x.signature,original:x.original});
   places.replaceChildren(make('p',({
    unavailable:'Подтверждённый текст недоступен.',
    ambiguous:'Найдено несколько мест. Сравните контекст.',
    proposed:'В новой редакции есть точное совпадение. Проверьте контекст.',
    verified:'Точное совпадение в исходной редакции.'
   })[data.status]));
   for(const hit of data.matches){
    const details=make('details');
    const chars=Array.from(hit.context);
    const start=chars.slice(0,hit.prefix).join('').length;
    const end=start+x.original.length;
    const preview=make('blockquote');
    preview.append(hit.context.slice(0,start),make('mark',hit.context.slice(start,end)),hit.context.slice(end));
    details.append(make('summary',hit.locator.label+' · '+hit.start+'–'+hit.end),preview);
    places.append(details);
   }
  }),places);
  card.append(make('strong','['+(i+1)+'] '+x.path+' · '+x.loc),make('blockquote',x.original),
   field('translation','Перевод',x),field('comment','Комментарий',x),
   button('Перевести',async()=>{
    const run=beginRun(x,'translation',()=>[x.original,$('profile').value,$('topic').value,desk.glossary]);
    const profile=$('profile').value,topic=$('topic').value;
    if(!await registerTranslation(x,run))return;
    const version=()=>call('topics').then(data=>data.glossary_version);
    const settings={budget:run.id,translationCache:new Map(),profile,topic,glossaryVersion:await version()};
    const progress=make('small'),pairs=[];
    for(const unit of translationUnits(x.original)){
     if(run.state()==='obsolete')return;
     try{pairs.push(await translatedUnit(unit,settings,progress))}
     catch(error){pairs.push({...unit,translation:unit.original,unchanged:true,warning:error.message})}
    }
    const glossary=await version();
    if(run.state()==='obsolete')return;
    const proposal={run:run.id,text:translationText(pairs),pairs,settings:{profile,topic,glossaryVersion:settings.glossaryVersion}};
    if(run.state()==='current'&&!x.manual&&settings.glossaryVersion===glossary){
     acceptTranslation(x,proposal);
    }else{
     x.proposal=proposal;
     saveDesk();
     showPage(page);
    }
   }),
   button('Открыть источник',()=>{display({question:'',items:[x],mode:'Цитата'});$('sources').scrollIntoView()}));
  const versions=make('details');
  versions.append(make('summary','История перевода'));
  const history=make('div');
  versions.append(history);
  const folder=deskKey;
  versions.ontoggle=async()=>{
   if(!versions.open)return;
   try{
    const reply=await call('workspace-history',{folder,quote:x.entryId});
    history.replaceChildren();
    for(const version of reply.versions){
     history.append(make('p','Ревизия '+version.revision),make('blockquote',version.translation||version.proposal?.text||''));
    }
    if(!reply.versions.length)history.textContent='Сохранённых версий пока нет.';
   }catch(error){history.textContent=error.message}
  };
  card.append(versions);
  if(x.proposal){
   const proposal=x.proposal,preview=make('blockquote',proposal.text);
   preview.hidden=true;
   card.append(make('p','Есть другой вариант перевода'),button('Сравнить',()=>preview.hidden=!preview.hidden),
    preview,button('Применить',()=>acceptTranslation(x,proposal)),
    button('Оставить моё',()=>{x.proposal=null;saveDesk();showPage(page)}));
  }
  if(x.alignment?.length&&x.translation===translationText(x.alignment)){
   if(x.alignment.some(unit=>unit.unchanged)&&x.translationSettings){
    card.append(button('Повторить проблемные места',async()=>{
     const run=beginRun(x,'translation',()=>[x.original,x.alignment]);
     if(!await registerTranslation(x,run))return;
     const settings={...x.translationSettings,budget:run.id,translationCache:new Map()};
     if((await call('topics')).glossary_version!==settings.glossaryVersion)throw Error('Словарь изменился. Запустите полный перевод.');
     const pairs=[];
     for(const unit of x.alignment){
      if(run.state()==='obsolete')return;
      if(!unit.unchanged){pairs.push(unit);continue}
      try{pairs.push(await translatedUnit(unit,settings,make('small')))}
      catch{pairs.push(unit)}
     }
     if(run.state()==='current')acceptTranslation(x,{run:run.id,pairs,text:translationText(pairs),settings:x.translationSettings});
    }));
   }
   for(const warning of x.translationWarnings||[])card.append(make('p',warning,'translationWarning'));
   const preview=make('p');
   x.alignment.forEach((pair,index)=>appendTranslation(preview,{...pair,separator:pair.separator??(index?' ':'')}));
   card.querySelector('blockquote').after(preview);
   card.querySelector('textarea').addEventListener('input',()=>preview.remove());
  }
  sheet.append(card);
 });
}
async function byBook(q,semantic){
 const reranking=$('rerank').checked;
 const items=[],missing=[];
 for(const b of picked()){
  hint('Поиск · '+b.path);
  const r=await call('search',{q,ids:[b.id],semantic,reranking});
  if(r.items.length)items.push(r.items[0]);
  else missing.push(b.path);
 }
 return {items,question:q,mode:'По каждой книге',warning:missing.length?'Нет совпадений: '+missing.join(', '):'',answer:''};
}
$('compare').onclick=async()=>{
 if(busy||editing||!picked().length)return;
 const q=$('query').value.trim();
 if(!q)return hint('Введите тему сравнения');
 busy=true;
 buttons();
 try{
  const r=await byBook(q,$('semantic').checked);
  r.comparison=true;
  rememberSearch(r);
  display(r);
 }catch(e){fail(e)}finally{busy=false;buttons()}
};
function choice(key,values){
 const select=make('select');
 for(const [value,name] of Object.entries(values))select.add(new Option(name,value));
 select.value=desk[key]||Object.keys(values)[0];
 select.onchange=()=>{desk[key]=select.value;saveDesk()};
 return select;
}
function tutorPage(sheet){
 const model=choice('model',{'tutorrl:7b':'TutorRL 7B · подсказки','qwen3-tutor:4b':'Qwen3 4B Tutor · подсказки','qwen2.5:3b':'Qwen 2.5 3B · общий'});
 for(const option of model.options){
  if(!models.tutors?.includes(option.value))option.textContent+=' · недоступна';
 }
 if(!desk.model&&models.tutors?.length)model.value=models.tutors.includes('tutorrl:7b')?'tutorrl:7b':models.tutors[0];
 const english=make('input');
 english.type='checkbox';
 english.checked=desk.english;
 english.onchange=()=>{desk.english=english.checked;saveDesk()};
 const label=make('label',' Перевод RU ↔ EN');
 label.prepend(english);
 const toolbar=make('div','','tutorBar');
 model.setAttribute('aria-label','Модель репетитора');
 const dictionary=make('details');
 dictionary.append(make('summary','Словарь проекта'),field('glossary','Термин и перевод на каждой строке, например power = мощность критерия',desk,3));
 const reset=button('Новое занятие',()=>{
  desk.start=desk.turns.length;
  desk.lesson=null;
  desk.help='1';
  saveDesk();
  showPage(page);
  $('attempt').focus();
 });
 const help=choice('help',{'1':'Наводящий вопрос','2':'Термин','3':'Правило','4':'Следующий шаг','5':'Аналогичный пример'});
 toolbar.append(model,label,help,reset);
 sheet.append(toolbar,dictionary);
 const thread=make('div','','thread');
 const past=make('details');
 past.append(make('summary','Предыдущие занятия'));
 for(const [index,t] of desk.turns.entries()){
  const card=make('article','','turn');
  const user=make('div','','attempt');
  user.append(make('small','Вы'),make('p',t.question));
  const reply=make('div','','reply');
  const hintBody=make('p');
  if(t.output&&t.output!==t.text)aligned(hintBody,t.text,t.output);
  else hintBody.textContent=t.text;
  reply.append(make('small',t.model),hintBody);
  selectable.set(hintBody,responseOrigin(t.question,t.model));
  if(t.warnings?.length)reply.append(make('p',t.warnings.join(' '),'notice'));
  const original=make('details');
  original.append(make('summary','Оригинал'),make('p',t.input+'\n'+t.output));
  const links=make('div','','references');
  links.append(original,button('Копировать',async()=>{
   await navigator.clipboard.writeText(t.text);
   links.querySelector('button').textContent='Скопировано';
  }));
  reply.append(links);
  const sources=make('details','','referencesList');
  sources.append(make('summary','Источники · '+t.sources.length));
  t.sources.forEach((x,i)=>sources.append(button('['+(i+1)+'] '+x.path+' · '+x.loc,()=>{
   display({items:[x],question:t.question,mode:'Занятие'});
   $('sources').scrollIntoView();
  })));
  if(t.sources.length)reply.append(sources);
  card.append(user,reply);
  (index<(desk.start||0)?past:thread).append(card);
 }
 if(desk.start)sheet.append(past);
 sheet.append(thread);
 if(!thread.childElementCount)thread.append(make('p','Запишите условие и покажите, на каком шаге возник вопрос.','emptyTutor'));
 const box=field('question','Задача, попытка решения или ответ на подсказку');
 box.id='attempt';
 box.maxLength=750;
 const status=make('p');
 status.setAttribute('role','status');
 async function ask(check){
  if(!box.value.trim()||busy)return;
  const question=box.value.trim(),session=desk;
  const run=beginRun(desk,'question',()=>[desk.start,desk.glossary,model.value,english.checked,picked().map(b=>b.signature)]);
  if(question.length>750)throw Error('Введите до 750 символов');
  busy=true;
  buttons();
  sheet.inert=true;
  status.textContent='Подбираю материалы и готовлю ответ…';
  try{
   const provider=await cloudProvider('tutor');
   const translated=provider==='local'&&english.checked&&/[а-яё]/i.test(question)?
    (await call('tutor-query',{question,glossary:session.glossary,budget:run.id})).text:question;
   const items=[];
   const ids=picked().map(b=>b.id);
   if(ids.length){
    for(const q of new Set([question,translated.slice(0,750)])){
     const hits=await call('search',{q,ids,semantic:$('semantic').checked});
     const hit=hits.items.find(x=>!items.some(y=>y.id===x.id));
     if(hit)items.push(hit);
    }
   }
   const sources=items.slice(0,2);
   if(run.state()!=='current')return;
   const lesson=session.lesson||{id:crypto.randomUUID(),original:session.turns[session.start||0]?.question||question};
   const answer=await cloudRun('tutor',{budget:run.id,original:lesson.original,help:help.value,question,translated,model:model.value,guide:model.value!=='qwen2.5:3b',check,
    glossary:session.glossary,english:english.checked,history:session.turns.slice(session.start||0).slice(-3).map(({input,output})=>({input,output})),sources:sources.map(x=>x.body),items:sources},provider);
   if(run.state()!=='current')return;
   session.lesson=lesson;
   if(session.turns.length-(session.start||0)>3)answer.warnings.push('Переданы последние три хода и исходная задача.');
   session.turns.push({...answer,question,sources,lessonId:lesson.id,help:help.value,check,model:answer.model||model.value});
   session.question='';
   saveDesk();
   showPage(page);
  }catch(error){
   status.textContent=error.message;
   status.className='notice';
  }finally{sheet.inert=false;busy=false;buttons();update()}
 }
 const send=button('Отправить',()=>ask(false));
 send.className='sendHint';
 const check=button('Проверить решение',()=>ask(true));
 const counter=make('small');
 function update(){
  counter.textContent=box.value.length+' / 750';
  send.disabled=check.disabled=!box.value.trim();
 }
 box.addEventListener('input',update);
 box.onkeydown=e=>{
  if(e.key==='Enter'&&(e.ctrlKey||e.metaKey)){
   e.preventDefault();
   send.click();
  }
 };
 const composer=make('div','','composer');
 const controls=make('div','','sendRow');
 controls.append(counter,check,send);
 composer.append(box,controls,status);
 sheet.append(composer);
 update();
 if(thread.lastElementChild?.matches('article')){
  thread.scrollTop=thread.scrollHeight;
 }

}
function bibliography(style){
 const used=new Set([...(desk.draft||'').matchAll(/\[(\d+)\]/g)].map(m=>Number(m[1])));
 const books=new Map();
 for(const n of used){
  const x=desk.quotes[n-1];
  if(!x){books.set(n,'['+n+'] Цитата отсутствует');continue}
  const entry=desk.entries[x.book]||{};
  const {author='[автор]',title=x.path,year='[год]',publisher='[издательство]',city='[город]'}=entry;
  const line=style==='APA'?author+' ('+year+'). '+title+'. '+publisher+'.':
   author+' '+title+'. — '+city+' : '+publisher+', '+year+'.';
  if(!books.has(x.book))books.set(x.book,{line,refs:[]});
  books.get(x.book).refs.push('['+n+'] '+x.loc);
 }
 return [...books.values()].map(item=>typeof item==='string'?item:item.refs.join(', ')+' — '+item.line).join('\n');
}
function editorPage(sheet){
 const plan=field('plan','План раздела',desk,4);
 const draft=field('draft','Черновик. Для ссылки вставьте номер цитаты в квадратных скобках.',desk,10);
 const report=make('p',desk.report||'');
 const citations=make('div');
 const metadata=make('details');
 metadata.append(make('summary','Данные об изданиях'));
 const seen=new Set();
 desk.quotes.forEach((x,i)=>{
  const ref='['+(i+1)+']';
  const insert=text=>{
   draft.setRangeText(text,draft.selectionStart,draft.selectionEnd,'end');
   draft.oninput();
   draft.focus();
  };
  citations.append(button(ref+' '+x.path+' · '+x.loc,()=>insert('«'+x.original+'» '+ref)),button('Ссылка '+ref,()=>insert(ref)));
  if(seen.has(x.book))return;
  seen.add(x.book);
  const entry=desk.entries[x.book]??={};
  metadata.append(make('h4',x.path));
  for(const [k,name] of Object.entries({author:'Автор',title:'Название',city:'Город',publisher:'Издательство',year:'Год'})){
   metadata.append(field(k,name,entry,1));
  }
 });
 const history=make('details');
 function drawReports(){
  history.replaceChildren(make('summary','Предложения и версии'));
  for(const item of [...(desk.reports||[])].reverse()){
   const row=make('article');
   const label={plan:'План',draft:'Черновик',verify:'Проверка',compare:'Сравнение'}[item.action];
   row.append(make('strong',label+' · '+new Date(item.date).toLocaleString('ru')+(item.stale?' · прежняя версия':'')),
     make('pre',item.output));
   if(['plan','draft'].includes(item.action)&&!item.dismissed){
    const target=item.action==='draft'?draft:plan;
    row.append(button('Применить',()=>{
     if(item.refs.some((id,i)=>desk.quotes[i]?.entryId!==id))throw Error('Состав цитат изменился.');
     if(target.value&&!confirm('Заменить текущий текст? Прежняя версия останется в истории.'))return;
     item.previous=target.value;
     item.dismissed=true;
     target.value=item.output;
     target.oninput();
     drawReports();
    }),button('Отклонить',()=>{item.dismissed=true;saveDesk();drawReports()}));
   }
   if(item.previous!==undefined)row.append(button('Восстановить предыдущую версию',()=>{
    const target=item.action==='draft'?draft:plan;
    [target.value,item.previous]=[item.previous,target.value];
    target.oninput();
   }));
   history.append(row);
  }
 }
 drawReports();
 async function run(action){
  const job=beginRun(desk,'editor-'+action,()=>[desk.draft,desk.plan,desk.edits,desk.quotes]);
  const sources=desk.quotes.map((x,i)=>({id:x.entryId,ref:'['+(i+1)+']',text:x.original,comment:x.comment}));
  if(!sources.length)throw Error('Сохраните цитаты или проверьте номера ссылок');
  const snapshot={plan:plan.value,draft:draft.value,refs:sources.map(x=>x.id)};
  const text=JSON.stringify({plan:plan.value,draft:action==='verify'?draft.value:'',sources});
  report.textContent='Читаю цитаты…';
  const output=(await call('write',{operation:job.id,action,text})).text;
  if(job.state()==='obsolete')return;
  const stale=job.state()==='changed';
  (desk.reports??=[]).push({...snapshot,action,id:job.id,date:Date.now(),stale,output});
  report.textContent=stale?'Материалы изменились. Отчёт сохранён для прежней версии.':output;
  history.open=true;
  drawReports();
  saveDesk();
 }
 const style=choice('style',{'ГОСТ':'ГОСТ · книги','APA':'APA · книги'});
 const refs=make('p');
 sheet.append(citations,plan,button('План из заметок',()=>run('plan')),draft,
  button('Написать раздел',()=>run('draft')),button('Проверить тезисы',()=>run('verify')),
  button('Сравнить цитаты',()=>run('compare')),report,history,metadata,style,
  button('Список литературы',()=>{refs.textContent=bibliography(style.value)||'Добавьте ссылки в черновик'}),refs,
  button('Скачать .md',()=>{
   const bib=bibliography(style.value);
   if(bib.includes('Цитата отсутствует'))throw Error('Исправьте ссылки перед экспортом.');
   if(/\[(автор|год|издательство|город)\]/.test(bib)&&!confirm('В библиографии есть пропуски. Скачать с пометками?'))return;
   const a=make('a');
   a.href=URL.createObjectURL(new Blob([draft.value+'\n\n'+bibliography(style.value)],{type:'text/markdown'}));
   a.download=(current()?.name||'Полка')+'.md';
   a.click();
   setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }));
}
function recordGrade(card,answer,grade,id,now){
 if(!grade||!['correct','partial','incorrect','insufficient_evidence','ungradable'].includes(grade.verdict)||
  card.response!==answer||card.attempts.some(a=>a.id===id))return false;
 const a={...grade,id,answer,date:now,before:{level:card.level,due:card.due},reviews:[],policy:1};
 card.attempts.push(a);
 applyVerdict(card,a);
 if(['correct','incorrect'].includes(a.verdict))card.response='';
 return true;
}
function applyVerdict(card,a){
 a.ok=a.verdict==='correct';
 if(!a.ok&&a.verdict!=='incorrect')return;
 card.level=a.ok?Math.min(card.level+1,5):0;
 card.due=a.date+[600000,86400000,259200000,604800000,1209600000,2592000000][card.level];
}
function reviewGrade(card,a,verdict,reason){
 if(!reason?.trim()||!['correct','partial','incorrect','ungradable'].includes(verdict))return;
 a.reviews.push({previous:a.verdict,verdict,reason,date:Date.now()});
 a.verdict=verdict;
 Object.assign(card,a.before);
 for(const later of card.attempts.slice(card.attempts.indexOf(a))){
  later.before={level:card.level,due:card.due};
  applyVerdict(card,later);
 }
}
function examPage(sheet){
 const topics=field('topics','Темы по одной на строку. Можно указать названия глав.',desk,3);
 const status=make('p');
 const plan=make('div');
 const cards=desk.cards.filter(c=>picked().some(b=>b.id===c.source.book));
 const due=cards.filter(c=>c.due<=Date.now());
 const sessionKey=()=>JSON.stringify([topics.value,picked().map(b=>[b.id,b.signature]),$('semantic').checked]);
 const renderSteps=()=>status.textContent=(desk.diagnostic?.steps||[]).map((s,i)=>(i+1)+'. '+s.topic+' — '+s.status).join(' · ');
 renderSteps();
 sheet.append(topics,button('Создать или продолжить диагностику',async()=>{
  const job=beginRun(desk,'topics',sessionKey);
  const lines=topics.value.split('\n').map(s=>s.trim()).filter(Boolean);
  if(!lines.length||!picked().length)throw Error('Введите темы и выберите книги');
  if(desk.diagnostic?.key!==sessionKey()){
   desk.diagnostic={id:crypto.randomUUID(),key:sessionKey(),steps:lines.map((topic,position)=>({topic,position,id:crypto.randomUUID(),status:'Ожидает'}))};
   saveDesk();
  }
  const budget=crypto.randomUUID();
  for(const step of desk.diagnostic.steps){
   if(job.state()!=='current')return;
   if(desk.cards.some(c=>c.entryId===step.id))continue;
   const topic=step.topic;
   try{
    if(!step.source){
     const r=await call('search',{q:topic,ids:picked().map(b=>b.id),scoped:true,semantic:$('semantic').checked});
     if(job.state()!=='current')return;
     if(!r.items.length){step.status='Нет материалов';saveDesk();renderSteps();continue}
     step.source=r.items[0];
     saveDesk();
    }
    const source=step.source;
    const quiz=await call('exam',{operation:step.id,budget,action:'quiz',source,topic});
    if(job.state()!=='current')return;
    const at=desk.cards.findIndex(c=>c.diagnostic===desk.diagnostic.id&&c.position>step.position);
    desk.cards.splice(at<0?desk.cards.length:at,0,{entryId:step.id,diagnostic:desk.diagnostic.id,position:step.position,
     source,topic,quiz,question:quiz.question,due:0,level:0,attempts:[]});
    step.status='Готово';
   }catch(error){
    if(job.state()!=='current')return;
    step.status='Ошибка · '+error.message;
    if(error.status==='LIMIT'){
     saveDesk();
     break;
    }
   }
   saveDesk();
   renderSteps();
  }
  showPage(page);
 }),status,make('h4','План занятий · к повторению '+due.length+' из '+cards.length),plan);
 const ordered=[...cards].sort((a,b)=>a.level-b.level||a.due-b.due);
 for(const c of ordered){
  const failed=c.attempts.filter(a=>a.verdict?a.verdict==='incorrect':!a.ok).length;
  const next=c.due<=Date.now()?'сегодня':new Date(c.due).toLocaleDateString('ru');
  plan.append(make('p',c.topic+' · ошибок '+failed+' · '+next),
   button('Прочитать раздел · '+c.source.loc,()=>{
    display({items:[c.source],question:c.topic,mode:'Повторение'});
    $('sources').scrollIntoView();
   }),button('Повторить сейчас',()=>exercise(c)));
 }
 const task=make('div');
 sheet.append(task);
 function exercise(c){
  const response=field('response','Ваш ответ',c);
  task.replaceChildren(make('h4',c.question),response,button('Оценить ответ',async()=>{
   if(!response.value.trim())return;
   const job=beginRun(c,'response',()=>[c.question,c.source,c.attempts]);
   const answer=response.value;
   if(!c.quiz)throw Error('У старого вопроса нет критериев. Создайте новую диагностику.');
   let grade;
   try{grade=await call('exam',{operation:job.id,action:'grade',quiz:c.quiz,source:c.source,answer})}
   catch(e){throw Error('Не оценено. '+e.message)}
   if(job.state()==='obsolete'||!response.isConnected)return;
   if(job.state()!=='current'||!recordGrade(c,answer,grade,job.id,Date.now())){
    task.append(make('p','Не оценено. Расписание сохранено без изменений. Ответ для проверки — '+answer));
    return;
   }
   saveDesk();
   showPage(page);
   $('sheet').append(make('p',grade.feedback),make('strong',['correct','incorrect'].includes(grade.verdict)?
    'Повторение · '+new Date(c.due).toLocaleString('ru'):'Расписание не изменено'));
  }));
  const history=make('details');
  history.append(make('summary','Попытки · '+c.attempts.length));
  for(const a of c.attempts){
   history.append(make('p',a.answer+'\n'+a.feedback));
   if(!a.reviews)continue;
   history.append(make('p',c.quiz.criteria.join(' · ')),make('blockquote',c.quiz.quote),
    make('p',a.verdict+' · '+a.reviews.map(r=>r.reason).join(' · ')),
    button('Оспорить оценку',()=>{
     const verdict=prompt('Новая оценка — correct, partial, incorrect или ungradable');
     if(!verdict)return;
     reviewGrade(c,a,verdict,prompt('Почему меняется оценка?'));
     saveDesk();
     showPage(page);
    }));
  }
  task.append(history);
 }
 if(due.length)exercise(due[0]);
}
function rememberSearch(r){
 if(!desk)return;
 desk.searches.unshift({q:r.question,when:Date.now(),ids:picked().map(b=>b.id)});
 desk.searches=desk.searches.slice(0,100);
 saveDesk();
}
function historyPage(sheet){
 sheet.append(make('p',current()?.name||'Вся библиотека'));
 for(const item of desk.searches){
  sheet.append(button(new Date(item.when).toLocaleDateString('ru')+' · '+item.q,()=>{
   const ids=item.ids.filter(id=>!active||projectIds().has(id));
   setScope(new Set(ids),true);
   $('query').value=item.q;
   $('desk').open=false;
   $('search').requestSubmit();
  }));
 }
 if(!desk.searches.length)sheet.append(make('p','Здесь появятся вопросы по выбранным книгам.'));
}

const selectable=new WeakMap();
function responseOrigin(question,model){
 return {origin:'generated',title:question,source:'Вопрос: '+question+'\nМодель: '+(model||'не указана в истории')};
}

let selectionAction=null, selectionContextMenu=false, actionVersion=0, previewVault='',previewOperation;
const selectionMenu=$('selectionActions'), selectionDialog=$('selectionDialog');
function passageSelection(){
 const selection=window.getSelection();
 if(!selection?.rangeCount||selection.isCollapsed)return null;
 const range=selection.getRangeAt(0);
 let body=range.commonAncestorContainer;
 if(body.nodeType!==Node.ELEMENT_NODE)body=body.parentElement;
 while(body&&!selectable.has(body))body=body.parentElement;
 if(!body)return null;
 const text=range.toString();
 if(!text.trim())return null;
 const before=range.cloneRange(),after=range.cloneRange();
 before.selectNodeContents(body);
 before.setEnd(range.startContainer,range.startOffset);
 after.selectNodeContents(body);
 after.setStart(range.endContainer,range.endOffset);
 return {
  ...selectable.get(body),text,offset:before.toString().length,before:before.toString().slice(-1800),after:after.toString().slice(0,1800),
  strong:$('strongModel').checked
 };
}
function hideSelectionActions(){
 selectionMenu.hidden=true;
 selectionContextMenu=false;
 selectionAction=null;
}
function showSelectionActions(action,x,y){
 selectionAction=action;
 selectionMenu.hidden=false;
 const width=selectionMenu.offsetWidth,height=selectionMenu.offsetHeight;
 selectionMenu.style.left=Math.max(8,Math.min(x,innerWidth-width-8))+'px';
 selectionMenu.style.top=Math.max(8,Math.min(y,innerHeight-height-8))+'px';
}
document.addEventListener('selectionchange',()=>{
 if(selectionDialog.open||$('settings').open||$('modelSetup').open)return hideSelectionActions();
 const action=passageSelection();
 if(!action)return hideSelectionActions();
 if(selectionContextMenu)return;
 const rect=window.getSelection().getRangeAt(0).getBoundingClientRect();
 showSelectionActions(action,rect.left,rect.bottom+8);
});
document.addEventListener('contextmenu',event=>{
 if(selectionDialog.open||$('settings').open||$('modelSetup').open)return;
 const action=passageSelection();
 if(!action)return;
 const range=window.getSelection().getRangeAt(0);
 const body=range.commonAncestorContainer;
 const target=event.target;
 if(!target.closest?.('#sources, #answer, #digestBody, .reply'))return;
 if(event.clientX||event.clientY){
  const overSelection=Array.from(range.getClientRects()).some(rect=>
   event.clientX>=rect.left&&event.clientX<=rect.right&&event.clientY>=rect.top&&event.clientY<=rect.bottom);
  if(!overSelection)return;
 }else if(!target.contains(body)&&!body.contains(target))return;
 event.preventDefault();
 selectionContextMenu=true;
 const rect=range.getBoundingClientRect();
 showSelectionActions(action,event.clientX||rect.left,event.clientY||rect.bottom);
});
selectionMenu.addEventListener('mousedown',event=>event.preventDefault());
document.addEventListener('pointerdown',event=>{
 if(!selectionMenu.contains(event.target))hideSelectionActions();
});
document.addEventListener('keydown',event=>{
 if(event.key==='Escape')hideSelectionActions();
 if(event.shiftKey&&event.key==='F10'&&!selectionMenu.hidden){
  event.preventDefault();
  $('toObsidian').focus();
 }
});
window.addEventListener('resize',hideSelectionActions);
window.addEventListener('scroll',hideSelectionActions,true);

async function loadVault(){
 const status=$('vaultStatus');
 $('vaultApply').disabled=true;
 status.textContent='Читаю настройки…';
 try{
  $('vaultPath').value=(await call('obsidian-config')).path;
  status.textContent='';
 }catch(error){status.textContent=error.message}
 finally{$('vaultApply').disabled=false}
}
$('vaultApply').onclick=async()=>{
 const status=$('vaultStatus');
 $('vaultApply').disabled=true;
 try{
  const {path}=await call('obsidian-config',{path:$('vaultPath').value});
  $('vaultPath').value=path;
  status.textContent=path?'Хранилище выбрано.':'Путь удалён из настроек.';
 }catch(error){status.textContent=error.message}
 finally{$('vaultApply').disabled=false}
};

$('selectionClose').onclick=()=>selectionDialog.close();
let explanationJob;
selectionDialog.addEventListener('close',()=>{
 actionVersion++;
 if(explanationJob)call('job',{operation:explanationJob,action:'cancel'}).catch(fail);
 explanationJob=null;
});
async function openSelectionAction(obsidian){
 const action=selectionAction;
 if(!action)return;
 hideSelectionActions();
 const version=++actionVersion;
 const current=()=>selectionDialog.open&&version===actionVersion;
 const status=$('selectionStatus');
 $('selectionTitle').textContent=obsidian?'В Obsidian':'Объяснение фрагмента';
 $('notePreview').hidden=$('explanation').hidden=true;
 $('explanation').textContent='';
 $('writeObsidian').disabled=false;
 status.textContent=obsidian?'Готовлю предпросмотр…':'Готовлю объяснение…';
 selectionDialog.showModal();
 try{
  if(!obsidian){
   explanationJob=crypto.randomUUID();
   const provider=await cloudProvider('explain');
   if(!current())return;
   const local=provider==='local',limit=local?750:2400;
   if(action.source.length>limit)throw Error('Поле «Источник» превышает '+limit+' символов.');
   if(action.text.length>3500)throw Error('Выделите до 3500 символов.');
   status.textContent=local?'Локально · до 650 символов с каждой стороны, при необходимости до 1800':
    'Облако · один запрос с контекстом до 1800 символов с каждой стороны';
   const response=await cloudRun('explain',{...action,operation:explanationJob},provider);
   if(!current())return;
   status.textContent=[response.model,local?'Соседний текст · '+response.context_chars+' симв.':'Один облачный запрос · соседний текст '+(action.before.length+action.after.length)+' симв.',response.context_expanded?'Контекст расширен':'',response.warning]
    .filter(Boolean).join(' · ');
   $('explanation').textContent=response.text;
   $('explanation').hidden=false;
   return;
  }
  const {path}=await call('obsidian-config');
  if(!current())return;
  if(!path){
   status.textContent='Выберите локальное хранилище Obsidian.';
   const settings=make('button','Открыть настройки Obsidian');
   settings.type='button';
   settings.onclick=()=>{selectionDialog.close();$('setup').click();$('vaultPath').focus()};
   status.append(' ',settings);
   return;
  }
  const {text,source,title,strong}=action;
  const preview=await call('obsidian-preview',{text,source,title,strong,vault:path});
  if(!current())return;
  previewVault=path;
  previewOperation=crypto.randomUUID();
  $('noteTitle').value=preview.title;
  $('noteFolder').value=preview.folder;
  $('vaultFolders').replaceChildren(...preview.folders.filter(Boolean).map(folder=>new Option(folder,folder)));
  $('noteMarkdown').value=preview.markdown;
  status.textContent=[path,preview.warning].filter(Boolean).join(' · ');
  $('notePreview').hidden=false;
 }catch(error){if(current())status.textContent=error.message}
}
$('toObsidian').onclick=()=>openSelectionAction(true);
$('explainSelection').onclick=()=>openSelectionAction(false);
$('writeObsidian').onclick=async()=>{
 const save=$('writeObsidian'),status=$('selectionStatus'),version=actionVersion;
 save.disabled=true;
 status.textContent='Сохраняю заметку…';
 try{
  const saved=await call('obsidian-save',{operation:previewOperation,vault:previewVault,title:$('noteTitle').value,
   folder:$('noteFolder').value,markdown:$('noteMarkdown').value});
  if(selectionDialog.open&&version===actionVersion){
   status.textContent='Сохранено в Obsidian · '+saved.path;
   $('notePreview').hidden=true;
  }
 }catch(error){
  if(selectionDialog.open&&version===actionVersion){
   status.textContent=error.message;
   save.disabled=false;
  }
 }
};

const setupDialog=$('modelSetup'), recommendations=$('modelRecommendations');
let setupChoices={}, reviewedProfile=null, setupVersion=0;
function drawModelSetup(data){
 const profile=data.profile;
 $('machineVram').value=profile?.vram??'';
 $('machineRam').value=profile?.ram??'';
 $('modelRouter').replaceChildren(...Object.entries(data.routers).map(([id,label])=>new Option(label,id)));
 if(profile)$('modelRouter').value=profile.router;
 setupChoices=profile?.overrides||{};
 invalidateModelReview();
}
function invalidateModelReview(){
 setupVersion++;
 reviewedProfile=null;
 recommendations.hidden=$('saveModelSetup').hidden=true;
 $('modelSetupStatus').textContent='';
}
$('modelSetupClose').onclick=()=>setupDialog.close();
for(const id of ['machineVram','machineRam','modelRouter'])$(id).addEventListener('input',invalidateModelReview);
$('openModelSetup').onclick=async()=>{
 $('settings').close();
 try{
  drawModelSetup(await call('model-setup'));
  setupDialog.showModal();
 }catch(error){fail(error)}
};
$('recommendModels').onclick=async()=>{
 if(!$('machineVram').reportValidity()||!$('machineRam').reportValidity())return;
 const version=++setupVersion;
 const memory={vram:$('machineVram').valueAsNumber,ram:$('machineRam').valueAsNumber,
  router:$('modelRouter').value};
 const status=$('modelSetupStatus');
 status.textContent='Подбираю совместимые варианты…';
 $('recommendModels').disabled=true;
 try{
  const data=await call('model-setup',{...memory,action:'recommend'});
  if(!setupDialog.open||version!==setupVersion)return;
  recommendations.replaceChildren();
  reviewedProfile=memory;
  setupChoices={...setupChoices};
  for(const [task,label] of Object.entries(data.tasks)){
   const select=make('select'), group=make('section');
   select.setAttribute('aria-label',label);
   const recommended=data.catalog[data.recommended[task]];
   select.add(new Option(recommended?'Авто · '+recommended.name:'Нет рекомендации',''));
   for(const tag of data.compatible){
    const model=data.catalog[tag];
    if(model.tasks.includes(task))select.add(new Option(model.name+(model.installed?' · установлена':' · нужна установка'),tag));
   }
   if([...select.options].some(option=>option.value===setupChoices[task]))select.value=setupChoices[task];
   else delete setupChoices[task];
   select.onchange=()=>{
    if(select.value)setupChoices[task]=select.value;
    else delete setupChoices[task];
   };
   group.append(make('h3',label),select);
   recommendations.append(group);
  }
  for(const [tag,model] of Object.entries(data.catalog)){
   const summary=model.quantization+' · VRAM от '+model.vram+' ГБ · RAM от '+model.ram+' ГБ · '+model.launch;
   const details=make('details');
   details.append(make('summary',model.name+(model.installed?' · установлена':' · нужна установка')),
    make('p',summary),make('p',model.purpose),make('small',tag+' · Ollama '+(model.profile.server||'версия неизвестна')+' · совместимость не проверена'));
   recommendations.append(details);
  }
  recommendations.hidden=$('saveModelSetup').hidden=false;
  status.textContent=data.compatible.length?'Требования к памяти ориентировочные. В режиме «Авто» используется установленная совместимая модель, если рекомендованной нет.':
   'Для этой конфигурации нет проверенной рекомендации. Существующий режим Полки остаётся доступен.';
 }catch(error){if(version===setupVersion)status.textContent=error.message}
 finally{$('recommendModels').disabled=false}
};
$('saveModelSetup').onclick=async()=>{
 if(!reviewedProfile)return;
 const version=setupVersion;
 $('saveModelSetup').disabled=true;
 try{
  await call('model-setup',{...reviewedProfile,action:'save',overrides:setupChoices});
  if(version===setupVersion&&setupDialog.open)setupDialog.close();
 }catch(error){if(version===setupVersion)$('modelSetupStatus').textContent=error.message}
 finally{$('saveModelSetup').disabled=false}
};
call('model-setup').then(data=>{
 if(!data.profile&&!document.querySelector('dialog[open]')){
  drawModelSetup(data);
  setupDialog.showModal();
 }
}).catch(fail);

$('reviewLog').onclick=async()=>{
 try{
  const log=await call('diagnostics');
  $('logPreview').textContent=JSON.stringify(log.events,null,2);
  $('logPreview').hidden=$('saveLog').hidden=false;
 }catch(error){fail(error)}
};
$('saveLog').onclick=()=>{
 const link=make('a');
 link.download='polka-events.json';
 link.href=URL.createObjectURL(new Blob([$('logPreview').textContent],{type:'application/json'}));
 link.click();
 setTimeout(()=>URL.revokeObjectURL(link.href),1000);
};
