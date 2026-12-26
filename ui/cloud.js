'use strict';

(() => {
 const dialog=$('cloudSettings');
 const textExtensions=['.txt','.md','.markdown','.rst','.csv','.tsv','.json','.yaml','.yml'];
 const cloudRoutes={answer:'summary',synthesis:'summary',explain:'explain',tutor:'tutor'};
 const attachmentRoutes={answer:'Ответ по книгам',synthesis:'Саммари',explain:'Объяснение',tutor:'Репетитор'};
 const queued=new Map();
 let settings,loading,editing;

 function summary(){
  const target=$('cloudSummary');
  target.replaceChildren();
  for(const [route,title] of Object.entries(attachmentRoutes)){
   const key=settings?.selected[cloudRoutes[route]],provider=settings?.providers[key];
   if(!provider)continue;
   const pending=queued.get(route);
   const names=pending?[...pending.books.map(b=>b.name),...pending.files.map(f=>f.name)]:[];
   const history=route==='tutor'?' · исходная задача и до трёх последних ходов':'';
   target.append(make('p',title+' · '+provider.label+history+' · вложений '+names.length+
    (names.length?' · '+names.join(', '):'')));
  }
  target.hidden=!target.childElementCount;
 }

 function load(force=false){
  if(loading)return loading;
  if(settings&&!force)return Promise.resolve(settings);
  loading=call('cloud').then(value=>{settings=value;summary();return value}).finally(()=>{loading=null});
  return loading;
 }

 window.cloudProvider=async(route)=>(await load()).selected[cloudRoutes[route]]||'local';

 function makePickerOptions(){
  const task=$('cloudAttachmentTask');
  const current=task.value;
  task.replaceChildren(...Object.entries(attachmentRoutes).map(([id,title])=>new Option(title,id)));
  if(attachmentRoutes[current])task.value=current;
  $('cloudBooks').replaceChildren(...state.books.filter(book=>book.signature).map(book=>{
   const option=new Option(book.path,book.id);
   option.dataset.signature=book.signature;
   return option;
  }));
 }

 function showAttachments(){
  const task=$('cloudAttachmentTask').value;
  const provider=$('cloudChoice-'+cloudRoutes[task]).value;
  const client=settings.providers[provider];
  const pending=editing.get(task);
  const same=pending?.provider===provider;
  const selected=new Set(same?pending.books.map(book=>book.id):[]);
  const binary=client?.binary||[];
  const books=$('cloudBooks'),files=$('cloudFiles');
  books.disabled=!client||!books.options.length;
  for(const option of books.options)option.selected=selected.has(Number(option.value));
  files.value='';
  files.disabled=!client;
  files.accept=[...textExtensions,...binary].join(',');
  $('cloudFileHelp').textContent=client?
   'Книги передаются как текст. '+(binary.length?'Можно также выбрать оригиналы '+binary.join(', ')+'.':'Можно выбрать отдельные текстовые файлы.'):
   'Сначала выберите облачного провайдера для этой задачи.';
  showQueuedFiles();
 }

 function showQueuedFiles(){
  const task=$('cloudAttachmentTask').value;
  const pending=editing.get(task);
  const info=$('cloudQueuedFiles');
  const files=(pending?.files||[]).map(file=>file.name);
  info.textContent=files.join(', ');
  info.hidden=!files.length;
  $('cloudClearAttachments').disabled=!(files.length||pending?.books.length);
 }

 function editAttachments(editFiles=false){
  const task=$('cloudAttachmentTask').value;
  const provider=$('cloudChoice-'+cloudRoutes[task]).value;
  const books=Array.from($('cloudBooks').selectedOptions,
   option=>({name:option.text,id:Number(option.value),signature:option.dataset.signature,format:option.text.toLowerCase().match(/\.fb2\.zip$|\.[^.]+$/)?.[0]}));
  const current=editing.get(task);
  const files=editFiles?[...$('cloudFiles').files]:(current?.provider===provider?current.files:[]);
  editing.set(task,{provider,books,files});
  showQueuedFiles();
 }

 function renderSettings(config){
  const choices=$('cloudChoices'),clients=$('cloudClients');
  choices.replaceChildren();
  clients.replaceChildren();
  for(const [task,title] of Object.entries(config.tasks)){
   const select=make('select');
   select.id='cloudChoice-'+task;
   const label=make('label',title);
   label.htmlFor=select.id;
   select.add(new Option('Локально','local'));
   for(const [key,provider] of Object.entries(config.providers)){
    select.add(new Option(provider.label+(provider.installed?'':' · CLI не найден'),key));
   }
   select.value=config.selected[task]||'local';
   select.onchange=()=>{
    for(const route of editing.keys()){
     if(cloudRoutes[route]===task&&editing.get(route).provider!==select.value)editing.delete(route);
    }
    if(cloudRoutes[$('cloudAttachmentTask').value]===task)showAttachments();
   };
   choices.append(label,select);
  }
  for(const provider of Object.values(config.providers)){
   const row=make('p');
   const docs=make('a',provider.label);
   docs.href=provider.docs;
   docs.target='_blank';
   docs.rel='noopener noreferrer';
   row.append(docs,document.createTextNode(provider.installed?' · CLI найден. Вход: ':' · установите CLI. Вход: '),
    make('code',provider.login));
   clients.append(row);
  }
  editing=new Map(queued);
  makePickerOptions();
  showAttachments();
 }

 $('openCloudSettings').onclick=async()=>{
  $('settings').close();
  $('cloudSettingsStatus').textContent='Проверяю установленные CLI…';
  $('cloudSettingsSave').disabled=true;
  $('cloudAttachments').hidden=true;
  dialog.showModal();
  try{
   renderSettings(await load(true));
   $('cloudAttachments').hidden=false;
   $('cloudSettingsStatus').textContent='';
   $('cloudSettingsSave').disabled=false;
  }catch(error){$('cloudSettingsStatus').textContent=error.message}
 };
 $('cloudSettingsClose').onclick=()=>dialog.close();
 $('cloudAttachmentTask').onchange=showAttachments;
 $('cloudBooks').onchange=()=>editAttachments();
 $('cloudFiles').onchange=()=>editAttachments(true);
 $('cloudClearAttachments').onclick=()=>{
  editing.delete($('cloudAttachmentTask').value);
  showAttachments();
 };
 $('cloudSettingsSave').onclick=async()=>{
  const providers=Object.fromEntries(Object.keys(settings.tasks).map(task=>[task,$('cloudChoice-'+task).value]));
  $('cloudSettingsSave').disabled=true;
  try{
   for(const [task,pending] of editing){
    if(pending.provider===providers[cloudRoutes[task]]&&pending.books.length+pending.files.length>6)throw Error('Для одной задачи можно выбрать до 6 приложений.');
   }
   Object.assign(settings,await call('cloud',{action:'save',providers}));
   queued.clear();
   for(const [task,pending] of editing){
    if(pending.provider===providers[cloudRoutes[task]]&&(pending.books.length||pending.files.length))queued.set(task,pending);
   }
   summary();
   dialog.close();
  }catch(error){$('cloudSettingsStatus').textContent=error.message}
  finally{$('cloudSettingsSave').disabled=false}
 };

 async function readFiles(files,provider){
  const suffix=file=>file.name.slice(Math.max(0,file.name.lastIndexOf('.'))).toLowerCase();
  const isBinary=file=>(provider.binary||[]).includes(suffix(file));
  if(files.filter(isBinary).reduce((total,file)=>total+file.size,0)>8*1024*1024)throw Error('Оригиналы должны занимать не более 8 МБ.');
  if(files.filter(file=>!isBinary(file)).reduce((total,file)=>total+file.size,0)>130000)throw Error('Уменьшите суммарный размер текстовых файлов до 130 КБ.');
  return Promise.all(files.map(async file=>{
   if(!isBinary(file))return {name:file.name,text:await file.text()};
   const base64=await new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(String(reader.result).split(',',2)[1]);
    reader.onerror=()=>reject(Error('Не удалось прочитать файл '+file.name));
    reader.readAsDataURL(file);
   });
   return {name:file.name,base64};
  }));
 }

 async function runCloud(route,key,data,attachments={}){
  try{return await call('cloud',{action:'run',operation:data.operation,route,provider:key,revision:settings?.revision,data,...attachments})}
  catch(error){
   // Reload the saved provider on the next action if another tab changed it.
   settings=null;
   throw error;
  }
 }

 window.cloudRun=async(route,data,selected)=>{
  const key=selected||await cloudProvider(route);
  const pending=queued.get(route);
  if(pending&&pending.provider!==key)throw Error('Получатель изменился. Заново выберите вложения или очистите подборку.');
  if(key==='local'){
   if(route!=='tutor')return call(route,data);
   const {items,...local}=data;
   return call(route,local);
  }
  let provider=(await load()).providers[key];
  if(!provider?.installed)provider=(await load(true)).providers[key];
  if(!provider?.installed)throw Error('Клиент '+(provider?.cli||key)+' не найден. Установите CLI и выполните «'+provider?.login+'».');
  if(!pending)return runCloud(route,key,data);
  const revision=settings.revision;
  const operation=data.operation||crypto.randomUUID();
  queued.delete(route);
  summary();
  let files;
  try{files=await readFiles(pending.files,provider)}
  catch(error){
   if(!queued.has(route))queued.set(route,pending);
   summary();
   throw error;
  }
  try{
   return await runCloud(route,key,{...data,operation},{revision,books:pending.books,files});
  }catch(error){
   const state=await call('job',{operation,action:'status'}).catch(()=>null);
   if(state?.delivery==='NOT_SENT'){
    if(!queued.has(route))queued.set(route,pending);
   summary();
    throw Error(error.message+' Отправки не было. Проверьте вложения в настройках.');
   }
   const names=[...pending.books.map(b=>'книга '+b.id),...pending.files.map(f=>f.name)];
   throw Error(error.message+' Материалы могли быть отправлены ('+names.join(', ')+'). Для повтора выберите их заново.');
  }
 };
 load().catch(fail);
})();
