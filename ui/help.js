'use strict';
(()=>{
 const chat=$('helpChat'),log=$('helpLog'),form=$('helpForm'),query=$('helpQuery');
 function reset(){
  log.replaceChildren(make('p','просто напиши что ты хочешь сделать'));
 }
 reset();
 $('helpOpen').onclick=()=>{
  chat.showModal();
  query.focus();
 };
 $('helpClose').onclick=()=>chat.close();
 $('helpClear').onclick=()=>{
  reset();
  topics.open=false;
  query.value='';
  query.focus();
 };
 function render(reply,articles){
   for(const [index,entry] of articles.entries()){
    const item=make('details');
    item.open=index===0;
    item.append(make('summary',entry.title),make('p',entry.text));
    reply.append(item);
   }
 }
 const topics=$('helpTopics');
 topics.ontoggle=async()=>{
  const list=$('helpIndex');
  if(!topics.open||list.childElementCount)return;
  list.textContent='Загружаю справку…';
  try{
   const {articles}=await call('help-index');
   list.replaceChildren();
   for(const entry of articles){
    const link=make('button',entry.title);
    link.onclick=()=>{
     topics.open=false;
     const reply=make('section');
     render(reply,[entry]);
     log.append(reply);
     log.scrollTop=reply.offsetTop;
     query.focus();
    };
    list.append(link);
   }
  }catch(e){list.textContent=e.message}
 };
 form.onsubmit=async event=>{
  event.preventDefault();
  const question=query.value.trim();
  if(form.inert)return;
  if(!question){
   query.focus();
   return;
  }
  topics.open=false;
  const reply=make('section','Ищу в локальной справке…');
  log.append(make('p',question,'helpUser'),reply);
  log.scrollTop=log.scrollHeight;
  form.inert=true;
  $('helpClear').disabled=true;
  try{
   const {articles}=await call('help',{question});
   query.value='';
   reply.replaceChildren();
   if(!articles.length)reply.append(make('p','Не нашёл такой инструкции. Уточните действие или откройте «Все разделы справки».'));
   render(reply,articles);
  }catch(error){reply.textContent=error.message}
  finally{
   form.inert=false;
   $('helpClear').disabled=false;
   log.scrollTop=Math.min(log.scrollHeight,reply.offsetTop);
   if(chat.open)query.focus();
  }
 };
})();
