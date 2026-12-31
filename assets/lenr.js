'use strict';
(async () => {
  const form = document.querySelector('#filters');
  const health = document.querySelector('#publication');
  if (!form && !health) return;
  const node = (tag, text = '') => {
    const element = document.createElement(tag);
    element.textContent = text;
    return element;
  };
  const count = health || document.querySelector('#result-count');
  const grants = Boolean(document.querySelector('[data-grants]'));
  const output = document.querySelector('#results');
  const more = document.querySelector('#more');
  const cache = new Map();
  const failed = new Set();
  const response = await fetch('/lenr/data/manifest.json', {cache:'no-cache'}).catch(() => null);
  const manifest = response?.ok && await response.json().catch(() => null);
  if (!Array.isArray(manifest?.entries)) {
    count.textContent = 'Индекс архива временно недоступен.';
    return;
  }
  const directory = /^[a-f0-9]{64}$/.test(manifest.snapshot || '')
    ? '/lenr/data/snapshots/' + manifest.snapshot + '/' : '/lenr/data/';
  if (output) output.dataset.version=manifest.version;
  async function load(period) {
    if (!cache.has(period)) {
      cache.set(period, (async () => {
        const res = await fetch(directory + period + '.json');
        if (!res.ok) throw Error();
        const raw = await res.arrayBuffer();
        const meta = manifest.files[period];
        if (crypto.subtle) {
          const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', raw));
          if (Array.from(hash, n => n.toString(16).padStart(2, '0')).join('') !== meta.sha256) throw Error();
        }
        const data = JSON.parse(new TextDecoder('utf-8', {fatal:true}).decode(raw));
        if (data.length !== meta.count) throw Error();
        failed.delete(period);
        return new Map(data.map(row => [row.id, row]));
      })().catch(() => {
        failed.add(period);
        cache.delete(period);
        return new Map();
      }));
    }
    return cache.get(period);
  }
  async function expand(rows) {
    const periods = [...new Set(rows.map(r => r.date.slice(0,7)))];
    const loaded = new Map();
    for (let i=0; i<periods.length; i+=4) {
      await Promise.all(periods.slice(i,i+4).map(async p => loaded.set(p, await load(p))));
    }
    return rows.map(r => loaded.get(r.date.slice(0,7)).get(r.id)).filter(Boolean);
  }
  if (health) {
    const material = await expand(manifest.entries);
    const diff = Number(health.dataset.total) - material.length;
    const verified = !failed.size && !diff && manifest.version === health.dataset.version;
    health.textContent = 'Данные опубликованы · ' + material.length + ' · Разница с базой в сборке ' + diff +
      ' · ' + (verified ? 'Публикация проверена' : 'Есть расхождения') +
      ' · Файлы сайта обновлены ' + (response.headers.get('last-modified') || '—');
    return;
  }
  const facets = {year:'Год',month:'Месяц',source:'Источники',country:'Страны',tags:'Темы',type:'Типы материалов',
                  entities:'Организации',researchers:'Исследователи',relevance:'Релевантность',editorial_category:'Категория LENR'};
  const withoutAI = row => row.editorial_method==='non_ai' && row.ai_used===false;
  const values = (row, key) => {
    if (key==='year') return [row.date.slice(0,4)];
    if (key==='month') return row.date.length>=7 ? [row.date.slice(5,7)] : [];
    if (key==='tags' && withoutAI(row)) return [...(row.tags || []),'Без ИИ'];
    return Array.isArray(row[key]) ? row[key] : row[key] ? [row[key]] : [];
  };
  let params = new URLSearchParams(location.search);
  const base = manifest.entries.filter(r => !grants || r.grant || r.funding_kind);
  for (const [key,label] of Object.entries(facets)) {
    const group = node('div');
    const box = node('select');
    box.name=key;
    box.multiple=true;
    box.size=4;
    box.setAttribute('aria-label',label);
    group.append(node('span',label));
    const options = [...new Set(base.flatMap(r => values(r,key)))].sort();
    for (const value of options) {
      const option = node('option',value);
      option.selected=params.getAll(key).includes(value);
      box.append(option);
    }
    if (options.length>8) {
      const search = node('input');
      search.type='search';
      search.placeholder='Найти в списке';
      search.setAttribute('aria-label','Поиск · '+label);
      search.oninput=() => {
        for (const o of box.options) o.hidden=!o.text.toLocaleLowerCase().includes(search.value.toLocaleLowerCase());
      };
      group.append(search);
    }
    group.append(box);
    document.querySelector('#facets').append(group);
  }
  for (const key of ['q','from','to','added_from','added_to','sort']) form.elements[key].value=params.get(key)||'';
  const toggle=document.querySelector('#toggle');
  const panel=document.querySelector('#advanced');
  function open(show) {
    panel.hidden=!show;
    toggle.setAttribute('aria-expanded',String(show));
    toggle.textContent=show?'Фильтры ▴':'Фильтры ▾';
  }
  toggle.onclick=()=>open(panel.hidden);
  document.querySelector('#close').onclick=()=>open(false);
  const viewTags={research:['Научные публикации','Экспериментальные исследования','Теоретические исследования'],
    development:['Технологические разработки','Коммерциализация'],patent:['Патенты'],event:['Конференции и семинары']};
  const groups=['Россия · ближайшие дедлайны','Россия · действующие конкурсы','Россия · участие АНО',
    'Россия · новые объявления и результаты','Международные возможности и события','Архив завершённых конкурсов'];
  function days(row) {
    if (!/^\d{4}-\d{2}-\d{2}/.test(row.deadline || '')) return null;
    const cutoff = row.deadline.length===10 ? row.deadline+'T23:59:59' : row.deadline;
    return Math.floor((Date.parse(cutoff)-Date.now())/86400000);
  }
  function section(row) {
    const remaining=days(row);
    if (row.status==='завершён' || (remaining!==null && remaining<0)) return 5;
    if (row.country!=='RU') return 4;
    if (row.status==='открыт') return remaining!==null && remaining<=30 ? 0 : 1;
    return ['допускается','возможно'].includes(row.ano) ? 2 : 3;
  }
  function card(row) {
    const item=node('article');
    item.dataset.id=row.id;
    const date=node('time',(row.date_kind==='discovery'?'Обнаружено ':'')+row.date.slice(0,10));
    date.dateTime=row.date;
    const metadata=node('p',[row.source,row.country,row.type,row.scientific_status,row.topic_status,...(row.tags || [])].filter(Boolean).join(' · '));
    metadata.className='lenr-card-meta';
    item.append(date,metadata);
    item.append(node('h2',row.title_ru || row.title));
    if (grants) {
      const remaining=days(row);
      const status=remaining!==null && remaining<0 ? 'завершён' : row.status;
      const deadline = row.deadline?.replace('T',' ').replace(':00+03:00',' МСК');
      const label=node('p',[row.funding_kind,row.funding_scope==='LENR' ? 'Прямая связь с LENR' : row.funding_scope==='RELATED' ? 'Смежная программа' : '',status,deadline && 'До '+deadline].filter(Boolean).join(' · '));
      if (remaining!==null && remaining>=0 && remaining<=30) label.className=remaining<=7?'deadline-soon':remaining<=14?'deadline-near':'deadline-watch';
      item.append(label);
      if (row.amount) item.append(node('p',[row.amount,row.currency==='RUB' && String(row.amount).includes('руб') ? '' : row.currency].filter(Boolean).join(' ')));
      if (row.grant) item.append(node('p',[row.applicants,row.cofunding,'Участие АНО — '+(row.ano || 'не установлено')].filter(Boolean).join(' · ')));
    }
    if (row.teaser_ru || row.description) {
      const teaser=node('p',row.teaser_ru || row.description);
      teaser.className='lenr-card-teaser';
      item.append(teaser);
    }
    const link=node('a','Первоисточник →');
    link.className='lenr-card-source';
    const original=new URL(row.url);
    if (!['https:','http:'].includes(original.protocol)) throw Error('URL');
    link.href=original.href;
    link.rel='noopener noreferrer';
    if (row.version_urls?.length) {
      const versions=node('details');
      versions.append(node('summary','Связанные версии'));
      for (const url of row.version_urls) {
        const version = new URL(url,original);
        if (!['https:','http:'].includes(version.protocol)) continue;
        const entry=node('a',version.hostname + version.pathname);
        entry.href=version.href;
        entry.rel='noopener noreferrer';
        const paragraph=node('p');
        paragraph.append(entry);
        versions.append(paragraph);
      }
      item.append(versions);
    }
    if (withoutAI(row)) {
      const details=node('details');
      details.append(node('summary','О материале'));
      if (row.original_title && row.original_title!==row.title) details.append(node('p',row.original_title));
      details.append(node('p',[...(row.tags || []),'Без ИИ'].join(' · ')));
      item.append(details);
    }
    item.append(link);
    return item;
  }
  let matches=[],cursor=0,generation=0,region=-1;
  function showFailures() {
    document.querySelector('#missing').textContent=failed.size ? 'Недоступные периоды · '+[...failed].join(', ') : '';
  }
  async function paint() {
    more.hidden=true;
    const token=generation;
    const ready=await expand(matches.slice(cursor,cursor+24));
    if (token!==generation) return;
    cursor+=24;
    for (const row of ready) {
      if (grants && region!==section(row)) {
        region=section(row);
        output.append(node('h2',groups[region]));
      }
      output.append(card(row));
    }
    more.hidden=cursor>=matches.length;
    showFailures();
  }
  async function apply() {
    const token=++generation;
    const current=new URLSearchParams();
    for (const [k,v] of new FormData(form)) if (v) current.append(k,v);
    if (params.get('source_id')) current.set('source_id',params.get('source_id'));
    if (params.get('id')) current.set('id',params.get('id'));
    if (params.get('view')) current.set('view',params.get('view'));
    history.replaceState(null,'',location.pathname+(current.size?'?'+current:''));
    const from=current.get('from'), to=current.get('to');
    const addedFrom=current.get('added_from'), addedTo=current.get('added_to');
    const added=row=>(row.listed_at||row.listing_ready_at||'');
    const published=row=>row.date_kind!=='discovery';
    const query=(current.get('q')||'').trim().toLocaleLowerCase();
    const view=viewTags[current.get('view')];
    let rows=base.filter(r=>(!params.has('id')||r.id===params.get('id')) && (!from||published(r)&&r.date.slice(0,10)>=from.slice(0,r.date.length)) && (!to||published(r)&&r.date.slice(0,10)<=to)
      && (!addedFrom||added(r).slice(0,10)>=addedFrom) && (!addedTo||added(r)&&added(r).slice(0,10)<=addedTo)
      && (current.get('sort')!=='added'||added(r))
      && (!current.has('source_id') || r.source_id===current.get('source_id'))
      && (!view||values(r,'tags').some(t=>view.includes(t)))
      && Object.keys(facets).every(k=>!current.has(k)||(k==='tags' ?
        (values(r,k).includes('Без ИИ') || !current.getAll(k).includes('Без ИИ')) &&
          (current.getAll(k).every(v=>v==='Без ИИ') || (r.tags || []).some(v=>current.getAll(k).includes(v))) :
        values(r,k).some(v=>current.getAll(k).includes(v)))));
    if (query) {
      count.textContent='Поиск по архиву…';
      rows=(await expand(rows)).filter(r=>[r.title,r.description,r.source,r.country,r.type,...values(r,'entities'),
        ...values(r,'researchers'),...values(r,'tags')].join(' ').toLocaleLowerCase().includes(query));
    }
    if (token!==generation) return;
    matches=rows.sort((a,b)=>(grants?section(a)-section(b):0)||
      (current.get('sort')==='added'?added(b).localeCompare(added(a)):Number(published(b))-Number(published(a)))||
      b.timestamp-a.timestamp||a.id.localeCompare(b.id));
    count.textContent='Найдено публикаций · '+matches.length;

    cursor=0;
    region=-1;
    output.replaceChildren();
    await paint();
  }
  more.onclick=paint;
  form.onsubmit=e=>{e.preventDefault();open(false);apply();};
  form.elements.q.onsearch=apply;
  form.elements.q.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();apply();}};
  form.onreset=()=>{
    params=new URLSearchParams();
    for (const o of form.querySelectorAll('option')) o.hidden=false;
    setTimeout(apply,0);
  };
  async function download(format) {
    const records=await expand(matches);
    showFailures();
    if (records.length!==matches.length) return;
    const quote=v=>'"'+String(v??'').replace(/^[=+@\-\s]/,"'$&").replaceAll('"','""')+'"';
    const fields=['date','title','description','source','country','type','relevance','url','deadline'];
    const data=format==='json'?JSON.stringify(records,null,2):[fields.join(','),...records.map(r=>fields.map(k=>quote(r[k])).join(','))].join('\r\n');
    const link=node('a');
    link.href=URL.createObjectURL(new Blob([data],{type:format==='json'?'application/json':'text/csv;charset=utf-8'}));
    link.download='lenr.'+format;
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),1000);
  }
  document.querySelector('#csv').onclick=()=>download('csv');
  document.querySelector('#json').onclick=()=>download('json');
  await apply();
})();
