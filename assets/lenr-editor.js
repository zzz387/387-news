(() => {
  const base='/api/lenr/';
  const node=(name,text)=>{const part=document.createElement(name); if(text!==undefined)part.textContent=text; return part;};
  const link=(text,href)=>{const part=node('a',text); part.href=href; return part;};
  const announce=(target,text)=>{target.textContent=text;};
  const errors={
    ADMIN_REQUIRED:'Войдите как администратор.',
    EDITOR_NOT_CONFIGURED:'Сервер записи ещё не подключён.',
    INVALID_PUBLIC_URL:'Введите общедоступную ссылку HTTP или HTTPS.',
    PRIVATE_URL:'Удалите из ссылки параметры доступа.',
    RATE_LIMIT:'Лимит отправки исчерпан. Повторите позже.',
    NO_METADATA:'Источник не вернул метаданные. Заполните карточку вручную.',
    REVISION_CONFLICT:'Карточка изменилась. Откройте свежую редакцию и сравните поля.',
    OPERATION_FAILED:'Действие завершилось ошибкой. Проверьте ссылку и поля.',
    TOPIC_CONFIRMATION_REQUIRED:'Подтвердите тематическую связь.',
    INVALID_TRANSLATION_REQUEST:'Заполните исходный заголовок или аннотацию для выбранного перевода.',
    TRANSLATION_PROVIDER_UNAVAILABLE:'Переводчик недоступен. Запрос сохранён и будет повторён. Поля можно заполнить вручную.',
  };
  Object.assign(errors,{INVALID_DOI:'Проверьте DOI.',INVALID_DATE:'Проверьте дату публикации.',INVALID_TEXT:'Проверьте длину и формат полей.'});
  const message=(code)=>errors[code]||'Операция пока недоступна.';
  async function api(path,data) {
    const response=await fetch(base+path,data===undefined?undefined:{
      method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)
    });
    let content;
    try { content=await response.json(); } catch { throw Error('EDITOR_NOT_CONFIGURED'); }
    if (!response.ok) throw Error(content.error||'EDITOR_UNAVAILABLE');
    return content;
  }
  function button(label,fn) {
    const control=node('button',label);
    control.type='button';
    control.onclick=fn;
    return control;
  }
  function external(label,url) {
    try {
      const target=new URL(url);
      if (!['https:','http:'].includes(target.protocol)) return node('span',label);
      const entry=link(label,target.href);
      entry.rel='noreferrer noopener'; entry.target='_blank';
      return entry;
    } catch { return node('span',label); }
  }
  const suggestion=document.querySelector('#lenr-suggest');
  if (suggestion) {
    const form=suggestion.querySelector('form');
    const status=suggestion.querySelector('[role=status]');
    suggestion.addEventListener('toggle',async()=>{
      if (!suggestion.open) return;
      const submit=form.querySelector('button');
      try { submit.disabled=!(await api('health')).suggestions; }
      catch { submit.disabled=true; }
      if(submit.disabled)announce(status,'Приём предложений пока недоступен.');
    });
    form.onsubmit=async event=>{
      event.preventDefault();
      const submit=form.querySelector('button');
      submit.disabled=true;
      try {
        const response=await api('suggest',Object.fromEntries(new FormData(form)));
        if (response.status==='duplicate') {
          status.replaceChildren('Материал уже опубликован. ',link('Открыть карточку',response.url));
        } else {
          announce(status,'Спасибо. Материал передан на обработку');
          form.reset();
        }
      } catch (error) {announce(status,message(error.message));}
      finally {submit.disabled=false;}
    };
  }

  const root=document.querySelector('#lenr-editor');
  if (!root) return;
  root.querySelector('#lenr-editor-login').onclick=()=>location.assign(base+'admin/login');
  const navigation=root.querySelector('nav');
  const panel=root.querySelector('.editor-panel');
  const status=root.querySelector('[role=status]');
  const names={
    url:'Ссылка на оригинал',original_title:'Оригинальный заголовок',title_ru:'Заголовок на русском языке',
    original_description:'Оригинальная аннотация',teaser_ru:'Аннотация на русском языке',
    source:'Идентификатор источника',source_display:'Название источника',published_at:'Дата публикации (ГГГГ-ММ-ДД)',
    authors:'Авторы',language:'Язык оригинала',doi:'DOI',reference_id:'Другой идентификатор',
    type:'Тип материала',categories:'Тематические категории',tags:'Теги',alternatives:'Дополнительные ссылки',
  };
  const listFields=new Set(['authors','categories','tags','alternatives']);
  const multiline=new Set(['original_description','teaser_ru','authors','categories','tags','alternatives']);
  const captions={save:'Сохранить изменения',publish:'Опубликовать',hide:'Снять с публикации',restore:'Восстановить'};
  const statuses={
    queued:'Ожидает обработки',saved:'Сохранено',delivering:'Выполняется доставка',
    published:'Опубликовано / публичная версия проверена',delivery_error:'Доставка задерживается. Повторите проверку позже.',
    delivery_check_unavailable:'Публичная проверка временно недоступна',superseded:'Сохранена более новая редакция.',
    preview:'Данные готовы к предпросмотру',translation_wait:'Ожидает переводчика',pending:'Ожидает обработки',
    needs_review:'Требует проверки',review:'Метаданные получены',rejected:'Отклонено',duplicate:'Найден дубль',
    merged:'Объединено',accepted:'Принято',
  };
  const protectedCall=async action=>{
    try { await action(); } catch(error) {announce(status,message(error.message));}
  };
  const tabs=new Map();
  let pane=0;
  let generation=0;
  function select(index,render) {
    generation++;
    pane=index;
    for (const [i,control] of tabs) control.setAttribute('aria-pressed',String(i===index));
    panel.replaceChildren();
    announce(status,'');
    if(render)void protectedCall(render);
  }
  async function operation(input,onResult) {
    const command=await api('admin/operations',input);
    const current=generation;
    const block=node('div');
    const caption=node('p','Запрос принят. Ожидает обработки.');
    block.append(caption);
    const update=async ()=>{
      const row=await api('admin/operations/'+command.id);
      if (current!==generation) return;
      const result=row.result;
      caption.textContent=statuses[row.status]||message(result?.reason);
      if (row.status==='translation_wait') caption.textContent=message(result?.reason);
      if (result?.matches) for (const match of result.matches) {
        if (!block.querySelector('[data-id="'+CSS.escape(match)+'"]')) {
          const item=button('Открыть совпадающую карточку',()=>open(match));
          item.dataset.id=match; block.append(item);
        }
      }
      if (['preview','published','error','duplicate','possible_duplicate','translation_wait'].includes(row.status)) onResult?.(row);
      return row.status;
    };
    const refresh=button('Проверить состояние',()=>protectedCall(update));
    block.append(refresh);
    panel.prepend(block);
    for(let i=0;i<60 && current===generation;i++) {
      await new Promise(resolve=>setTimeout(resolve,5000));
      if(current!==generation)return;
      try {
        if (!['queued','delivering','saved','delivery_check_unavailable'].includes(await update())) break;
      } catch { break; }
    }
  }
  function fieldControl(label,key,type='text') {
    const wrapper=node('label',label+' ');
    const control=node(multiline.has(key)?'textarea':'input');
    if(control.tagName==='INPUT')control.type=type;
    control.name=key;
    control.maxLength=key==='url'?2000:key==='original_description'?1600:key==='teaser_ru'?900:1200;
    if(control.tagName==='TEXTAREA')control.rows=3;
    wrapper.append(control);
    return [wrapper,control];
  }
  async function open(id,proposal) {
    select(1);
    await protectedCall(async()=>form(await api('admin/cards/'+encodeURIComponent(id)),proposal));
  }
  function form(record={},proposal) {
    generation++;
    const {id,fields={},locks=[],expected,auto={},draft_patch={}}=record;
    const container=node('form');
    const grid=node('div'); grid.className='editor-grid';
    const controls={};
    const beforeLocks=new Set(locks);
    for(const [key,label] of Object.entries(names)) {
      const [wrapper,control]=fieldControl(label,key,key==='url'?'url':'text');
      const area=node('div'); area.append(wrapper);
      const stringify=value=>Array.isArray(value)?value.join('\n'):value??'';
      const original=stringify(fields[key]);
      control.value=Object.hasOwn(draft_patch,key)?stringify(draft_patch[key]):original;
      const lock=node('input'); lock.type='checkbox'; lock.checked=beforeLocks.has(key);
      const lockLabel=node('label','Защита от автообновления '); lockLabel.append(lock); area.append(lockLabel);
      if(Object.hasOwn(auto,key)) {
        area.append(button('Восстановить значение автоматики',()=>{
          control.value=Array.isArray(auto[key])?auto[key].join('\n'):auto[key]??'';
          lock.checked=false; controls[key].auto=true;
        }));
      }
      control.addEventListener('input',()=>{lock.checked=true;controls[key].auto=false;controls[key].translationId=null;});
      controls[key]={control,lock,initial:original,auto:false};
      grid.append(area);
    }
    const [memo,comment]=fieldControl('Служебный комментарий','comment');
    comment.maxLength=1000;
    const [topic,relevant]=fieldControl('Подтверждена связь с LENR','relevant','checkbox');
    const [different,distinct]=fieldControl('Совпадение заголовка относится к другой публикации','distinct','checkbox');
    container.append(grid,memo);
    if(!id)container.append(topic,different);
    const preview=node('div'); preview.className='editor-preview';
    const data=()=>{
      const values={}, protections={}, fill=[], translations={};
      for(const [key,{initial,control,lock,auto,translationId}] of Object.entries(controls)) {
        if(auto) fill.push(key);
        else if(control.value!==initial || !id && control.value) values[key]=listFields.has(key)?control.value.split('\n').map(x=>x.trim()).filter(Boolean):control.value;
        if(translationId)translations[key]=translationId;
        if(lock.checked!==beforeLocks.has(key)||lock.checked && control.value!==initial) protections[key]=lock.checked;
      }
      return {record_id:id,fields:values,locks:protections,auto:fill,translation_from:translations,expected,proposal,comment:comment.value,
        relevant:relevant.checked,distinct:distinct.checked};
    };
    const bar=node('div'); bar.className='editor-bar';
    const metadata=()=>protectedCall(()=>operation({operation:'metadata',url:controls.url.control.value,proposal},row=>{
      const values=row.result?.fields||{};
      preview.replaceChildren(node('h3','Полученные метаданные'));
      for(const [key,value] of Object.entries(values)) if(value && controls[key]) {
        preview.append(node('p',names[key]+' — '+(Array.isArray(value)?value.join(', '):value)));
      }
      preview.append(button('Вставить данные в пустые поля',()=>{
        for(const [key,value] of Object.entries(values)) if(value && controls[key] && !controls[key].control.value) {
          controls[key].control.value=Array.isArray(value)?value.join('\n'):value;
        }
      }));
    }));
    bar.append(button('Получить метаданные',metadata));
    for (const [label,which] of [['Перевести заголовок','title'],['Перевести аннотацию','abstract'],['Перевести всё','both']]) {
      bar.append(button(label,()=>protectedCall(()=>operation({operation:'translate',selection:which,
        original_title:controls.original_title.control.value,original_description:controls.original_description.control.value,
        record_id:id,proposal,comment:comment.value},row=>{
        const result=row.result?.translation;
        if(!result)return;
        preview.replaceChildren(node('h3','Предпросмотр перевода'));
        for(const key of ['title_ru','teaser_ru']) if(result[key]) {
          preview.append(node('p',result[key]),button('Принять '+names[key].toLowerCase(),()=>{
            controls[key].control.value=result[key];controls[key].lock.checked=true;controls[key].translationId=row.id;
          }));
        }
      }))));
    }
    bar.append(button('Предпросмотр',()=>{
      preview.replaceChildren(node('h3',controls.title_ru.control.value||controls.original_title.control.value||'Без заголовка'),
        node('p',controls.teaser_ru.control.value),external('Первоисточник',controls.url.control.value));
    }));
    bar.append(button('Сохранить черновик',()=>protectedCall(async()=>{
      const result=await api('admin/drafts',{...data(),draft_id:record.draft_id});
      record.draft_id=result.id;
      announce(status,'Черновик сохранён.');
    })));
    const write=op=>protectedCall(()=>operation({...data(),operation:op},result=>{
      if(result.status==='published')announce(status,op==='hide'?'Материал снят с публикации.':'Изменения доступны в ленте.');
    }));
    bar.append(button(id?captions.save:captions.publish,()=>write(id?'update':'publish')));
    if(id)bar.append(button(record.hidden?captions.restore:captions.hide,()=>write(record.hidden?'restore':'hide')));
    bar.append(button('Отмена',()=>select(pane,pane===1?browse:add)));
    container.onsubmit=event=>event.preventDefault();
    container.append(bar,preview);
    panel.replaceChildren(container);
  }

  async function add() {
    form();
    const drafts=await api('admin/drafts');
    if(drafts.length) {
      const block=node('details'); block.append(node('summary','Сохранённые черновики'));
      for(const draft of drafts) block.append(button(draft.content.fields?.original_title||new Date(draft.modified).toLocaleString('ru-RU'),()=>protectedCall(async()=>{
        const id=draft.content.record_id;
        const live=id?await api('admin/cards/'+encodeURIComponent(id)):{};
        form({...live,expected:draft.content.expected,draft_patch:draft.content.fields,draft_id:draft.id},draft.content.proposal);
      })));
      panel.prepend(block);
    }
  }
  function browse() {
    const filter=node('form'); filter.className='editor-grid';
    for (const [key,label,type] of [
      ['q','Поиск или ID','search'],['from','С даты','date'],['to','По дату','date'],['source','ID источника'],
      ['theme','Тема'],['language','Язык'],['type','Тип'],['translation','Перевод (yes/no)'],['abstract','Аннотация (yes/no)'],
      ['method','Способ обработки'],['manual','Ручная редакция (yes/no)'],['status','Статус (published/hidden)'],
    ]) filter.append(fieldControl(label,key,type)[0]);
    const submit=node('button','Найти'); submit.type='submit'; filter.append(submit);
    const results=node('div');
    panel.replaceChildren(filter,results);
    const load=page=>protectedCall(async()=>{
      const query=new URLSearchParams(new FormData(filter)); query.set('page',page);
      const response=await api('admin/cards?'+query.toString());
      results.replaceChildren(node('p','Найдено: '+response.total));
      for(const record of response.rows){
        const article=node('article');
        article.append(node('h3',record.fields.title_ru||record.fields.original_title),
          node('p',[record.fields.source_display||record.fields.source,record.date,
            record.fields.title_ru?'Перевод есть':'Оригинальный заголовок'].filter(Boolean).join(' · ')),
          button('Редактировать',()=>form(record)));
        results.append(article);
      }
      if(page>0)results.append(button('Назад',()=>load(page-1)));
      if((page+1)*20<response.total)results.append(button('Далее',()=>load(page+1)));
    });
    filter.onsubmit=event=>{event.preventDefault();void load(0);};
    void load(0);
  }
  async function proposals(page=0) {
    const records=await api('admin/proposals?page='+page);
    panel.replaceChildren();
    for (const row of records) {
      const article=node('article');
      const origin=external(row.url,row.url);
      const result=row.result||{};
      article.append(origin,node('p',new Date(row.created).toLocaleString('ru-RU')+' · '+(statuses[row.status]||row.status)),
        node('p',row.comment),node('p',result.reason?message(result.reason):result.fields?.original_title||''));
      const read=()=>protectedCall(()=>operation({operation:'metadata',proposal:row.id},r=>{
        if(r.status==='preview')form({fields:r.result.fields},row.id);
      }));
      article.append(button('Получить данные',read),button('Повторить обработку',read),
        button('Редактировать',()=>form({fields:result.fields||{url:row.url}},row.id)),
        button('Опубликовать после проверки',()=>form({fields:result.fields||{url:row.url}},row.id)),
        button('Отклонить',()=>protectedCall(async()=>{await api('admin/proposals/reject',{id:row.id});await proposals(page);})));
      const [target,input]=fieldControl('ID существующей карточки','merge_id');
      article.append(target,button('Объединить',()=>protectedCall(async()=>{
        const card=await api('admin/cards/'+encodeURIComponent(input.value));
        await operation({operation:'merge',proposal:row.id,record_id:card.id,expected:card.expected});
      })));
      panel.append(article);
    }
    if(page>0)panel.append(button('Назад',()=>protectedCall(()=>proposals(page-1))));
    if(records.length===25)panel.append(button('Далее',()=>protectedCall(()=>proposals(page+1))));
    if(!records.length)panel.append(node('p','Предложений пока нет.'));
  }
  async function history(id='') {
    const rows=await api('admin/history?id='+encodeURIComponent(id));
    panel.replaceChildren();
    const [label,input]=fieldControl('ID карточки','history_id');input.value=id;
    panel.append(label,button('Показать историю',()=>protectedCall(()=>history(input.value))));
    for (const row of rows) {
      const entry=node('article');
      entry.append(node('p',new Date(row.created).toLocaleString('ru-RU')+' · '+row.kind+' · '+row.author),
        node('p',row.comment||''),node('p',row.result?.record_id||''));
      if (row.prepared?.after) {
        for(const key of Object.keys(names)) {
          const previous=row.prepared.before?.fields[key],current=row.prepared.after.fields[key];
          if (JSON.stringify(previous)!==JSON.stringify(current))
            entry.append(node('p',names[key]+' — '+(previous??'')+' → '+(current??'')));
        }
      }
      if(row.prepared?.before && row.result?.record_id)entry.append(button('Восстановить предыдущую редакцию',()=>protectedCall(async()=>{
        const record=await api('admin/cards/'+encodeURIComponent(row.result.record_id));
        await operation({operation:'revert',history_id:row.id,record_id:record.id,expected:record.expected});
      })));
      panel.append(entry);
    }
  }
  void protectedCall(async()=>{
    const session=await api('admin/session');
    const items=[['Добавить материал',add],['Редактировать материалы',browse],['Предложенные материалы',()=>proposals()],['История изменений',()=>history()]];
    items.forEach(([label,render],index)=>{
      const control=button(label,()=>select(index,render));tabs.set(index,control);navigation.append(control);
    });
    const automatic=node('input');automatic.type='checkbox';automatic.checked=session.autopublish;
    const setting=node('label','Автопубликация подтверждённых публичных предложений ');
    setting.append(automatic);
    automatic.onchange=()=>protectedCall(async()=>{let desired=automatic.checked;
      try{await api('admin/settings',{autopublish:desired});}
      catch(e){automatic.checked=!desired;throw e;}});
    root.querySelector('.editor-settings').append(setting,node('p',
      'Предложения: '+(session.proposals.all_count||0)+' · Ожидают: '+(session.proposals.pending||0)));
    for (const item of session.counts) root.querySelector('.editor-settings').append(node('p',item.kind+' · '+(statuses[item.status]||item.status)+' · '+item.count));
    const requested=new URLSearchParams(location.search).get('lenr_id');
    if(requested)await open(requested);
    else select(0,add);
  });
})();
