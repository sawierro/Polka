'use strict';

(() => {
 const settingsDialog=$('cloudSettings'),sendDialog=$('cloudSendDialog');
 const textExtensions=['.txt','.md','.markdown','.rst','.csv','.tsv','.json','.yaml','.yml'];
 const cloudRoutes={answer:'summary',synthesis:'summary',explain:'explain',tutor:'tutor'};
 let settings,loading,active=null;

 function load(force=false){
  if(loading)return loading;
  if(settings&&!force)return Promise.resolve(settings);
  loading=call('cloud').then(value=>settings=value).finally(()=>{loading=null});
  return loading;
 }

 window.cloudProvider=async(route)=>{
  try{return (await load()).selected[cloudRoutes[route]]||'local'}
  catch(error){
   // A previous choice is not silently overridden after an error.
   if(settings)return settings.selected[cloudRoutes[route]]||'local';
   throw error;
  }
 };

 function renderSettings(config){
  const choices=$('cloudChoices'),clients=$('cloudClients');
  choices.replaceChildren();
  clients.replaceChildren();
  for(const [task,title] of Object.entries(config.tasks)){
   const select=make('select');
   select.id='cloudChoice-'+task;
   const label=make('label',title);
   label.htmlFor=select.id;
   select.add(new Option('Локально', 'local'));
   for(const [key,provider] of Object.entries(config.providers)){
    select.add(new Option(provider.label+(provider.installed?'':' · CLI не найден'),key));
   }
   select.value=config.selected[task]||'local';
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
 }

 $('openCloudSettings').onclick=async()=>{
  $('settings').close();
  $('cloudSettingsStatus').textContent='Проверяю установленные CLI…';
  $('cloudSettingsSave').disabled=true;
  settingsDialog.showModal();
  try{
   renderSettings(await load(true));
   $('cloudSettingsStatus').textContent='';
   $('cloudSettingsSave').disabled=false;
  }catch(error){$('cloudSettingsStatus').textContent=error.message}
 };
 $('cloudSettingsClose').onclick=()=>settingsDialog.close();
 $('cloudSettingsSave').onclick=async()=>{
  if(!settings)return;
  const providers=Object.fromEntries(Object.keys(settings.tasks).map(task=>[task,$('cloudChoice-'+task).value]));
  $('cloudSettingsSave').disabled=true;
  try{
   settings.selected=(await call('cloud',{action:'save',providers})).selected;
   settingsDialog.close();
  }catch(error){$('cloudSettingsStatus').textContent=error.message}
  finally{$('cloudSettingsSave').disabled=false}
 };

 function resetReview(){
  $('cloudAttachments').hidden=false;
  $('cloudReview').hidden=true;
  $('cloudSendStatus').textContent='';
  $('cloudPrompt').value='';
 }
 function discard(job){
  if(job?.token){
   call('cloud',{action:'discard',token:job.token}).catch(()=>{});
   job.token=null;
  }
 }
 function closeJob(){
  if(!active?.sending)sendDialog.close();
 }
 $('cloudSendClose').onclick=closeJob;
 sendDialog.addEventListener('cancel',event=>{
  if(active?.sending)event.preventDefault();
 });
 sendDialog.addEventListener('close',()=>{
  if(sendDialog.open)return;
  const job=active;
  active=null;
  discard(job);
  $('cloudPrompt').value='';
  $('cloudBooks').replaceChildren();
  $('cloudFiles').value='';
  if(job)job.resolve(null);
 });
 $('cloudBack').onclick=()=>{
  discard(active);
  resetReview();
 };
 $('cloudPrepare').onclick=async()=>{
  const job=active;
  if(!job)return;
  const control=$('cloudPrepare');
  control.disabled=true;
  const status=$('cloudSendStatus');
  status.textContent='Готовлю предпросмотр на этом компьютере…';
  try{
   const books=Array.from($('cloudBooks').selectedOptions,
    option=>({id:Number(option.value),signature:option.dataset.signature}));
   const selected=Array.from($('cloudFiles').files);
   if(books.length+selected.length>6)throw Error('Выберите не более 6 приложений.');
   const suffix=file=>file.name.slice(Math.max(0,file.name.lastIndexOf('.'))).toLowerCase();
   const isBinary=file=>job.binary.includes(suffix(file));
   if(selected.filter(isBinary).reduce((total,file)=>total+file.size,0)>8*1024*1024)throw Error('Оригиналы должны занимать не более 8 МБ.');
   if(selected.filter(file=>!isBinary(file)).reduce((total,file)=>total+file.size,0)>130000)throw Error('Уменьшите суммарный размер текстовых файлов до 130 КБ.');
   const files=await Promise.all(selected.map(async file=>{
    if(!isBinary(file))return {name:file.name,text:await file.text()};
    const base64=await new Promise((resolve,reject)=>{
     const reader=new FileReader();
     reader.onload=()=>resolve(String(reader.result).split(',',2)[1]);
     reader.onerror=()=>reject(Error('Не удалось прочитать файл '+file.name));
     reader.readAsDataURL(file);
    });
    return {name:file.name,base64};
   }));
   if(active!==job)return;
   const prepared=await call('cloud',{action:'prepare',route:job.route,provider:job.provider,data:job.data,books,files});
   if(active!==job){
    call('cloud',{action:'discard',token:prepared.token}).catch(()=>{});
    return;
   }
   job.token=prepared.token;
   $('cloudPrompt').value=prepared.prompt;
   $('cloudFileList').textContent=prepared.files.length?
    'Приложения: '+prepared.files.map(f=>f.name+' ('+(f.bytes===undefined?f.characters+' симв.':f.bytes.toLocaleString('ru')+' байт оригинала')+')').join(', '):'';
   $('cloudSend').textContent='Отправить в '+prepared.provider;
   $('cloudAttachments').hidden=true;
   $('cloudReview').hidden=false;
   status.textContent='';
   $('cloudPrompt').focus();
  }catch(error){if(active===job)status.textContent=error.message}
  finally{control.disabled=false}
 };
 $('cloudSend').onclick=async()=>{
  const job=active;
  if(!job?.token||job.sending)return;
  job.sending=true;
  const token=job.token;
  job.token=null;
  for(const id of ['cloudSend','cloudBack','cloudSendClose'])$(id).disabled=true;
  const status=$('cloudSendStatus');
  status.textContent='Жду ответ официального CLI…';
  try{
   const result=await call('cloud',{action:'send',token});
   if(active!==job)return;
   active=null;
   sendDialog.close();
   job.resolve(result);
  }catch(error){
   if(active===job){
    resetReview();
    status.textContent=error.message;
   }
  }finally{
   job.sending=false;
   for(const id of ['cloudSend','cloudBack','cloudSendClose'])$(id).disabled=false;
  }
 };

 window.cloudRun=async(route,data,selected)=>{
  const key=selected||await cloudProvider(route);
  if(key==='local'){
   if(route!=='tutor')return call(route,data);
   const {items,...local}=data;
   return call(route,local);
  }
  const provider=(await load()).providers[key];
  if(!provider?.installed)throw Error('Клиент '+(provider?.cli||key)+' не найден. Установите CLI и выполните «'+provider?.login+'».');
  if(active)throw Error('Закройте предыдущий облачный запрос.');
  return new Promise(resolve=>{
   active={route,provider:key,data,resolve,sending:false,binary:provider.binary||[]};
   resetReview();
   $('cloudRecipient').textContent='Получатель: '+provider.label+'. Используется вход в этом CLI. Клиент может сохранять свою историю.';
   $('cloudBooks').replaceChildren(...state.books.filter(book=>book.signature).map(book=>{
    const option=new Option(book.path,book.id);
    option.dataset.signature=book.signature;
    return option;
   }));
   $('cloudBooks').disabled=!$('cloudBooks').options.length;
   $('cloudFiles').value='';
   $('cloudFiles').accept=[...textExtensions,...active.binary].join(',');
   $('cloudFileHelp').textContent='Книги из библиотеки передаются как извлечённый текст. '+(
    active.binary.length?'Оригиналы '+active.binary.join(', ')+' можно приложить отдельно.':'Можно приложить отдельные текстовые файлы.');
   sendDialog.showModal();
  });
 };
})();
