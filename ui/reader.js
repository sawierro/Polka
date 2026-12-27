'use strict';

(() => {
 const dialog=$('reader'), view=$('readerViewport'), body=$('readerText'), image=$('readerImage');
 const status=$('readerStatus'), side=$('readerSide'), noteForm=$('readerNoteForm');
 const READ_MS=45000;
 let active=null, panel='', scrollTimer, readTimer, selection=null, draft=null, toolbarSelection=null;
 let writes=Promise.resolve();

 function request(book,action,data={}){
  return call('reader',{id:book.id,signature:book.signature,action,...data});
 }

 window.openBookOriginal=async(book,page=0)=>{
  const popup=window.open('about:blank','_blank');
  if(!popup)throw Error('Разрешите открывать вкладки, чтобы просмотреть оригинал.');
  popup.opener=null;
  try{
   const {url}=await call('link',{id:book.id,signature:book.signature,original:true});
   popup.location.replace(url+(page?'#page='+page:''));
  }catch(error){popup.close();throw error}
 };

 function showPanel(name=''){
  panel=name;
  side.hidden=!name;
  $('readerContents').setAttribute('aria-expanded',String(name==='contents'));
  $('readerMarks').setAttribute('aria-expanded',String(name==='marks'));
  $('readerList').hidden=name==='note';
  noteForm.hidden=name!=='note';
  $('readerPanelTitle').textContent={contents:'Оглавление',marks:'Закладки',note:'Закладка'}[name]||'';
  if(name==='contents')renderContents();
  if(name==='marks')renderMarks();
  syncReadTimer();
 }

 function control(label,action,className=''){
  const button=make('button',label,className);
  button.type='button';
  button.onclick=action;
  return button;
 }

 function renderContents(){
  const list=$('readerList'), session=active;
  list.replaceChildren();
  if(session?.pdf&&!session.native_toc){
   if(!session.tocScanned)list.append(control(session.tocJob?'Остановить поиск':'Найти заголовки во всём PDF',()=>{
    if(session.tocJob){
     session.tocJob=null;
     session.tocStatus='Поиск остановлен.';
     renderContents();
    }else scanContents(session);
   }));
   if(session.tocStatus)list.append(make('p',session.tocStatus));
  }
  if(!session?.toc.length){
   list.append(make('p','Заголовки не найдены. Перейдите к нужной странице по номеру.'));
   return;
  }
  for(const item of session.toc){
   const link=control(item.title,()=>{
    showPanel();
    goTo(item.page,{offset:item.offset,heading:item.title});
   },'readerListLink');
   link.dataset.depth=String(Math.min(item.depth,5));
   if(item.page===session.page)link.setAttribute('aria-current','page');
   link.append(make('small',String(item.page)));
   list.append(link);
  }
 }

 async function scanContents(session){
  const job=Symbol('contents');
  session.tocJob=job;
  const current=()=>active===session&&session.tocJob===job;
  try{
   for(let page=1;page<=session.total&&current();page++){
    session.tocStatus='Поиск заголовков · '+page+' из '+session.total;
    if(panel==='contents')renderContents();
    const response=await request(session.book,'headings',{page});
    if(current())mergeHeadings(session,response.headings);
   }
   if(current()){
    session.tocScanned=true;
    session.tocStatus='Поиск заголовков завершён.';
   }
  }catch(error){if(current())session.tocStatus=error.message}
  finally{
   if(current()){
    session.tocJob=null;
    if(panel==='contents')renderContents();
   }
  }
 }

 function renderMarks(){
  const list=$('readerList'), session=active;
  list.replaceChildren();
  if(!session?.marks.length){
   list.append(make('p','Выделите фразу для закладки или добавьте закладку на страницу.'));
   return;
  }
  for(const mark of session.marks){
   const card=make('div','','readerMarkCard');
   const label=mark.quote?mark.quote.slice(0,125)+(mark.quote.length>125?'…':''):'Страница '+mark.page;
   card.append(control(label,()=>{
    showPanel();
    goTo(mark.page,{offset:mark.start,anchor:mark});
   },'readerListLink'),make('small',mark.quote?'Страница '+mark.page:''));
   if(mark.note)card.append(make('p',mark.note));
   card.append(control('Править заметку',()=>editMark(mark)));
   list.append(card);
  }
 }

 function stopReadTimer(){
  clearTimeout(readTimer);
  readTimer=null;
 }
 function canMarkRead(session){
  return active===session&&dialog.open&&session.ready&&panel!=='note'
    &&document.visibilityState==='visible'&&document.hasFocus();
 }
 function syncReadTimer(){
  const session=active;
  if(!session||!canMarkRead(session)||session.seen.has(session.page)){
   stopReadTimer();return;
  }
  if(readTimer)return;
  const page=session.page;
  readTimer=setTimeout(async()=>{
   readTimer=null;
   if(!canMarkRead(session)||session.page!==page)return;
   try{
    await request(session.book,'seen',{page});
    session.seen.add(page);
    if(active===session&&session.page===page)$('readerEye').hidden=false;
   }catch(error){
    if(active===session&&session.page===page)status.textContent=error.message;
   }
  },READ_MS);
 }

 function progress(){
  const session=active;
  if(!session?.ready)return null;
  const height=view.scrollHeight-view.clientHeight;
  const scroll=height>0?Math.round(Math.min(1,Math.max(0,view.scrollTop/height))*100000):0;
  return {book:session.book,page:session.page,scroll,session};
 }
 function queueProgress(position){
  if(!position)return;
  const {book,page,scroll,session}=position;
  writes=writes.then(()=>request(book,'position',{page,scroll})).catch(error=>{
   if(active===session)status.textContent=error.message;
  });
 }
 function flush(){
  clearTimeout(scrollTimer);
  queueProgress(progress());
 }

 function quoteOffset(text,mark){
  if(!mark.quote)return mark.start;
  if(text.slice(mark.start,mark.end)===mark.quote)return mark.start;
  let best=-1;
  for(let offset=text.indexOf(mark.quote);offset!==-1;offset=text.indexOf(mark.quote,offset+mark.quote.length)){
   if(best===-1||Math.abs(offset-mark.start)<Math.abs(best-mark.start))best=offset;
  }
  return best;
 }

 function paintText(session){
  const text=session.text;
  const marks=session.marks.filter(mark=>mark.page===session.page&&mark.quote)
   .map(mark=>{
    const start=quoteOffset(text,mark);
    return {...mark,start,end:start+mark.quote.length};
   }).filter(mark=>mark.start>=0);
  body.replaceChildren();
  let end=0;
  for(const mark of marks.sort((a,b)=>a.start-b.start||b.end-a.end)){
   if(mark.start<end)continue;
   body.append(document.createTextNode(text.slice(end,mark.start)));
   const highlight=make('mark',text.slice(mark.start,mark.end),'readerHighlight');
   highlight.tabIndex=0;
   highlight.title=mark.note||'Закладка';
   highlight.onclick=()=>{if(window.getSelection()?.isCollapsed)editMark(mark)};
   highlight.onkeydown=event=>{
    if(event.key==='Enter'||event.key===' '){event.preventDefault();editMark(mark)}
   };
   body.append(highlight);
   end=mark.end;
  }
  body.append(document.createTextNode(text.slice(end)));
 }

 function goOffset(offset){
  if(!Number.isInteger(offset)||offset<=0)return;
  const nodes=document.createTreeWalker(body,NodeFilter.SHOW_TEXT);
  let length=0,node;
  while((node=nodes.nextNode())){
   if(length+node.length>offset){
    const range=document.createRange(), start=offset-length;
    range.setStart(node,start);
    range.setEnd(node,start+1);
    view.scrollTop=Math.max(0,range.getBoundingClientRect().top-view.getBoundingClientRect().top+view.scrollTop-48);
    return;
   }
   length+=node.length;
  }
 }

 function syncControls(){
  const session=active, ready=!!session?.ready;
  $('readerPrev').disabled=!ready||session.page<=1;
  $('readerNext').disabled=!ready||session.page>=session.total;
  $('readerPage').disabled=!ready;
  $('readerAdd').disabled=!ready;
  $('readerContents').disabled=$('readerMarks').disabled=!session?.total;
  $('readerOriginal').hidden=!session?.total;
  $('readerMode').hidden=!session?.pdf||!ready||!session.text;
  $('readerMode').textContent=session?.mode==='image'?'Текст':'Изображение страницы';
  $('readerEye').hidden=!ready||!session.seen.has(session.page);
  if(session?.total){
   $('readerPage').value=session.page||1;
   $('readerPage').max=session.total;
   $('readerTotal').textContent='из '+session.total;
  }else $('readerTotal').textContent='';
 }

 function mergeHeadings(session,headings=[]){
  if(session.native_toc||!headings.length)return;
  for(const item of headings){
   const prior=session.toc.find(x=>x.page===item.page&&x.title===item.title);
   if(prior)prior.offset=item.offset;
   else session.toc.push(item);
  }
  session.toc.sort((a,b)=>a.page-b.page||a.offset-b.offset);
  if(panel==='contents')renderContents();
 }

 function pageTextStatus(session){
  return session.partial?'Доступна часть текста. Сверить её можно с оригиналом.':
   session.ocr?'Текст распознан автоматически.':'';
 }
 function imageFor(session,number){
  if(session.image?.page===number)return Promise.resolve(session.image.url);
  return request(session.book,'image',{page:number}).then(data=>{
   if(active===session&&session.page===number)session.image={page:number,url:data.image};
   return data.image;
  });
 }

 async function goTo(number,{scroll=0,offset=0,anchor=null,excerpt='',heading=''}={}){
  const session=active;
  if(!session?.total||!Number.isInteger(number)||number<1||number>session.total)return;
  flush();
  stopReadTimer();
  selection=toolbarSelection=null;
  $('readerAdd').textContent='Добавить закладку';
  const version=++session.version;
  session.loading=true;
  session.page=number;
  session.ready=false;
  session.text='';
  session.mode='text';
  body.replaceChildren();
  body.hidden=false;
  image.hidden=true;
  view.scrollTop=0;
  status.textContent='Готовлю текст страницы…';
  syncControls();
  try{
   const result=await request(session.book,'page',{page:number});
   if(active!==session||version!==session.version)return;
   session.text=result.text||'';
   session.scan=result.scan;
   session.ocr=result.ocr;
   session.partial=result.partial;
   mergeHeadings(session,result.headings);
   paintText(session);
   if(result.scan&&session.pdf){
    const url=await imageFor(session,number);
    if(active!==session||version!==session.version)return;
    image.src=url;
    await image.decode().catch(()=>{});
    if(active!==session||version!==session.version)return;
    session.mode='image';
    body.hidden=true;
    image.alt='Изображение страницы '+number;
    image.hidden=false;
    await new Promise(resolve=>requestAnimationFrame(resolve));
    if(active!==session||version!==session.version)return;
   }
   status.textContent=result.scan?'Не найден читаемый текст. Показано изображение страницы.':
    pageTextStatus(session);
   const headingOffset=heading?result.headings?.find(item=>item.title===heading)?.offset:undefined;
   const anchorOffset=anchor?quoteOffset(session.text,anchor):(headingOffset??offset);
   if(anchorOffset>0)goOffset(anchorOffset);
   else if(excerpt){
    const start=session.text.indexOf(excerpt.trim().split(/\s+/).slice(0,6).join(' '));
    if(start>0)goOffset(start);
   }else view.scrollTop=(view.scrollHeight-view.clientHeight)*scroll/100000;
   session.ready=true;
   session.last=progress();
   syncControls();
   if(panel==='contents')renderContents();
   queueProgress(session.last);
   syncReadTimer();
  }catch(error){
   if(active===session&&version===session.version){
    status.textContent=error.message;
    $('readerPrev').disabled=number<=1;
    $('readerNext').disabled=number>=session.total;
    $('readerPage').disabled=false;
   }
  }finally{
   if(version===session.version)session.loading=false;
  }
 }

 window.openReader=async(book,{page=0,excerpt=''}={})=>{
  if(dialog.open)flush();
  stopReadTimer();
  const session={book,version:0,toc:[],marks:[],seen:new Set()};
  active=session;
  selection=draft=toolbarSelection=null;
  $('readerTitle').textContent=book.path.split('/').at(-1);
  body.replaceChildren();
  image.hidden=true;
  status.textContent='Открываю книгу…';
  showPanel();
  syncControls();
  if(!dialog.open)dialog.showModal();
  try{
   await writes;
   const data=await request(book,'open',{excerpt:excerpt.slice(0,350)});
   if(active!==session||!dialog.open)return;
   Object.assign(session,data,{seen:new Set(data.seen)});
   dialog.dataset.theme=$('readerTheme').value=data.theme;
   $('readerOriginal').textContent=data.browser?'Открыть в браузере ↗':'Скачать оригинал ↗';
   await goTo(Math.max(1,Math.min(session.total,page||data.target||data.position?.page||1)),
    {scroll:page||excerpt?0:data.position?.scroll||0,excerpt:excerpt.slice(0,350)});
   if(active===session&&dialog.open)view.focus({preventScroll:true});
  }catch(error){if(active===session)status.textContent=error.message}
 };

 function selectedRange(){
  if(!active?.ready||active.mode==='image')return null;
  const selected=window.getSelection();
  if(!selected?.rangeCount||selected.isCollapsed)return null;
  const range=selected.getRangeAt(0);
  if(!body.contains(range.startContainer)||!body.contains(range.endContainer))return null;
  const pre=range.cloneRange();
  pre.selectNodeContents(body);
  pre.setEnd(range.startContainer,range.startOffset);
  const quote=range.toString(),start=pre.toString().length;
  return quote.trim()?{page:active.page,start,end:start+quote.length,quote}:null;
 }

 function editMark(mark){
  const session=active;
  if(!session?.total)return;
  draft={...mark};
  $('readerQuote').textContent=draft.quote;
  $('readerQuote').hidden=!draft.quote;
  $('readerNote').value=draft.note||'';
  $('readerNoteStatus').textContent='';
  $('readerSave').disabled=false;
  $('readerDelete').disabled=false;
  $('readerDelete').hidden=!draft.id;
  showPanel('note');
  $('readerNote').focus();
 }

 document.addEventListener('selectionchange',()=>{
  if(!dialog.open)return;
  selection=selectedRange();
  $('readerAdd').textContent=selection?'В закладки выделенное':'Добавить закладку';
 });
 $('readerAdd').addEventListener('pointerdown',()=>{toolbarSelection=selectedRange()||selection});
 $('readerAdd').addEventListener('mousedown',event=>event.preventDefault());
 $('readerAdd').onclick=()=>{
  if(!active?.ready)return;
  const quote=selectedRange()||toolbarSelection||selection;
  toolbarSelection=null;
  editMark(quote?.page===active.page?quote:{page:active.page,start:0,end:0,quote:''});
 };
 noteForm.onsubmit=async event=>{
  event.preventDefault();
  const session=active, mark=draft;
  if(!session||!mark)return;
  $('readerSave').disabled=true;
  try{
   const result=await request(session.book,'mark',{...mark,mark:mark.id,note:$('readerNote').value});
   session.marks=session.marks.filter(item=>item.id!==result.id).concat(result);
   if(active!==session||draft!==mark)return;
   if(session.page===result.page)paintText(session);
   showPanel('marks');
  }catch(error){if(active===session&&draft===mark)$('readerNoteStatus').textContent=error.message}
  finally{if(active===session&&draft===mark)$('readerSave').disabled=false}
 };
 $('readerDelete').onclick=async()=>{
  const session=active, mark=draft;
  if(!session||!mark?.id)return;
  $('readerDelete').disabled=true;
  try{
   await request(session.book,'delete',{mark:mark.id});
   session.marks=session.marks.filter(item=>item.id!==mark.id);
   if(active!==session||draft!==mark)return;
   if(session.page===mark.page)paintText(session);
   showPanel('marks');
  }catch(error){if(active===session&&draft===mark)$('readerNoteStatus').textContent=error.message}
  finally{if(active===session&&draft===mark)$('readerDelete').disabled=false}
 };

 $('readerContents').onclick=()=>showPanel(panel==='contents'?'':'contents');
 $('readerMarks').onclick=()=>showPanel(panel==='marks'?'':'marks');
 $('readerPanelClose').onclick=()=>showPanel();
 $('readerTheme').onchange=()=>{
  const theme=$('readerTheme').value;
  dialog.dataset.theme=theme;
  writes=writes.then(()=>call('reader',{action:'theme',theme})).catch(error=>{status.textContent=error.message});
 };
 $('readerOriginal').onclick=()=>{if(active)openBookOriginal(active.book,active.pdf?active.page:0).catch(error=>{status.textContent=error.message})};
 $('readerMode').onclick=async()=>{
  const session=active;
  if(!session?.ready)return;
  const version=session.version, mode=$('readerMode');
  mode.disabled=true;
  try{
   if(session.mode==='image'){
    session.mode='text';
    image.hidden=true;
    body.hidden=false;
    status.textContent=pageTextStatus(session);
   }else{
    const url=await imageFor(session,session.page);
    if(active!==session||version!==session.version)return;
    image.src=url;
    image.alt='Изображение страницы '+session.page;
    session.mode='image';
    body.hidden=true;
    image.hidden=false;
   }
   view.scrollTop=0;
   syncControls();
  }catch(error){if(active===session)status.textContent=error.message}
  finally{mode.disabled=false}
 };
 $('readerPrev').onclick=()=>goTo(active.page-1);
 $('readerNext').onclick=()=>goTo(active.page+1);
 $('readerJump').onsubmit=event=>{
  event.preventDefault();
  const number=$('readerPage').valueAsNumber;
  if(number!==active?.page||(!active?.ready&&!active?.loading))goTo(number);
 };
 $('readerPage').onchange=()=>{
  const number=$('readerPage').valueAsNumber;
  if(number!==active?.page&&$('readerPage').reportValidity())goTo(number);
 };
 view.addEventListener('scroll',()=>{
  const position=progress();
  if(!position)return;
  position.session.last=position;
  clearTimeout(scrollTimer);
  scrollTimer=setTimeout(()=>queueProgress(position),220);
 });
 dialog.addEventListener('keydown',event=>{
  if(event.defaultPrevented||!active?.ready||event.target.closest('button,input,textarea,select')||selectedRange())return;
  if(event.key==='ArrowRight'||event.key==='ArrowLeft'){
   event.preventDefault();
   goTo(active.page+(event.key==='ArrowRight'?1:-1));
  }
 });
 $('readerClose').onclick=()=>{flush();dialog.close()};
 dialog.addEventListener('cancel',flush);
 dialog.addEventListener('close',()=>{
  stopReadTimer();
  clearTimeout(scrollTimer);
  active=null;
 });
 document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState==='hidden')flush();
  syncReadTimer();
 });
 window.addEventListener('focus',syncReadTimer);
 window.addEventListener('blur',syncReadTimer);
 window.addEventListener('pagehide',()=>{
  const position=active?.last;
  if(!position)return;
  const {book,page,scroll}=position;
  fetch('/reader',{method:'POST',headers:{'X-Shelf':key,'Content-Type':'application/json'},
   body:JSON.stringify({id:book.id,signature:book.signature,action:'position',page,scroll}),keepalive:true}).catch(()=>{});
 });
})();
