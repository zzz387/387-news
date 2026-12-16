'use strict';
(async () => {
  const form = document.querySelector('#filters');
  if (!form) return;
  const output = document.querySelector('#results');
  const count = document.querySelector('#result-count');
  const more = document.querySelector('#more');
  const grants = Boolean(document.querySelector('[data-grants]'));
  const load = async path => {
    const response = await fetch('/lenr/data/' + path);
    if (!response.ok) throw Error('DATA_UNAVAILABLE');
    return response.json();
  };
  const facets = {source:'Источник',country:'Страна',tags:'Темы',type:'Тип',entities:'Организации и исследователи',relevance:'Релевантность'};
  const values = (row,key) => Array.isArray(row[key]) ? row[key] : row[key] ? [row[key]] : [];
  const node = (tag,text) => {const e=document.createElement(tag);e.textContent=text;return e;};
  let params = new URLSearchParams(location.search);
  let rows = [], matches = [], limit = 30;
  const cache = new Map();
  try {
    const months = await load('index.json');
    for (const [k,v] of params) if (form.elements[k] && !facets[k]) form.elements[k].value=v;
    async function apply() {
      const current = new URLSearchParams(new FormData(form));
      if (params.get('view')) current.set('view',params.get('view'));
      history.replaceState(null,'',location.pathname+(current.size?'?'+current:''));
      const from = current.get('from'), to = current.get('to');
      const selected = months.filter(m => (!from || m>=from.slice(0,7)) && (!to || m<=to.slice(0,7)));
      const loaded = from || to || current.get('q') || grants ? selected : selected.slice(0,2);
      rows = [];
      for (const month of loaded) {
        if (!cache.has(month)) cache.set(month,await load(month+'.json'));
        rows.push(...cache.get(month));
      }
      for (const [key,label] of Object.entries(facets)) {
        const previous = current.getAll(key);
        const box = form.elements[key] || document.createElement('select');
        if (!box.name) {
          box.name=key;box.multiple=true;box.size=3;
          const holder=node('label',label);holder.append(box);document.querySelector('#facets').append(holder);
        }
        box.replaceChildren(...[...new Set([...previous,...rows.flatMap(r=>values(r,key))])].sort().map(v=>{
          const option=node('option',v);option.value=v;option.selected=previous.includes(v);return option;
        }));
      }
      const viewTags={research:['Научные публикации','Экспериментальные исследования','Теоретические исследования'],development:['Технологические разработки','Коммерциализация'],patent:['Патенты'],event:['Конференции и семинары']};
      const query=(current.get('q')||'').trim().toLocaleLowerCase();
      matches=rows.filter(r=>(!grants||r.grant) && (!from||r.date.slice(0,10)>=from) && (!to||r.date.slice(0,10)<=to)
        && (!query||[r.title,r.description,r.source,...values(r,'entities')].join(' ').toLocaleLowerCase().includes(query))
        && (!viewTags[current.get('view')] || values(r,'tags').some(t=>viewTags[current.get('view')].includes(t)))
        && Object.keys(facets).every(k=>!current.getAll(k).length||values(r,k).some(v=>current.getAll(k).includes(v))));
      const sort=current.get('sort')||'date';
      matches.sort((a,b)=>(grants?Number(b.country==='RU')-Number(a.country==='RU'):0)||String(b[sort]).localeCompare(String(a[sort])));
      count.textContent='Найдено: '+matches.length+(loaded.length<selected.length?' · два последних месяца. Для архива задайте даты или запрос.':'');
      limit=30;paint();
    }
    function paint(){
      output.replaceChildren();
      let region;
      for(const row of matches.slice(0,limit)){
        if(grants && region!==(row.country==='RU')){
          region=row.country==='RU';output.append(node('h2',region?'Россия':'Международные конкурсы'));
        }
        const card=node('article','');
        card.append(node('p',row.date.slice(0,10)+' · '+row.source+' · '+(row.country||'Страна не установлена')));
        const title=node('a',row.title);
        const original=new URL(row.url);
        if(original.protocol!=='https:')continue;
        title.href=original.href;title.rel='noopener noreferrer';
        const h=node('h2','');h.append(title);card.append(h);
        card.append(node('p',row.description||'Аннотация не установлена.'));
        card.append(node('p',[row.type,'Релевантность '+row.relevance,...values(row,'tags'),row.historical?'Архивная находка':'','По открытым метаданным'].filter(Boolean).join(' · ')));
        if(grants){
          const days=row.deadline?Math.ceil((Date.parse(row.deadline)-Date.now())/86400000):null;
          const stamp=node('p',row.deadline?'Срок по источнику: '+row.deadline+(days<0?' · архив':''):'Дедлайн и статус не установлены.');
          if(days!==null&&days>=0&&days<=30)stamp.className=days<=7?'deadline-soon':days<=14?'deadline-near':'deadline-watch';
          card.append(stamp,node('p','Право участия АНО, заявители, сумма и условия требуют проверки документации.'));
        }
        output.append(card);
      }
      more.hidden=limit>=matches.length;
    }
    more.onclick=()=>{limit+=30;paint();};
    function download(format){
      const quote=v=>'"'+String(v??'').replace(/^[=+@\-\s]/,"'$&").replaceAll('"','""')+'"';
      const fields=['date','detected','title','description','source','country','type','relevance','url','deadline'];
      const data=format==='json'?JSON.stringify(matches,null,2):[fields.join(','),...matches.map(r=>fields.map(k=>quote(r[k])).join(','))].join('\r\n');
      const link=node('a','');link.href=URL.createObjectURL(new Blob([data],{type:format==='json'?'application/json':'text/csv;charset=utf-8'}));
      link.download='lenr.'+format;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    }
    document.querySelector('#csv').onclick=()=>download('csv');
    document.querySelector('#json').onclick=()=>download('json');
    const run=()=>apply().catch(()=>{count.textContent='Не удалось загрузить данные.';});
    form.onsubmit=e=>{e.preventDefault();run();};
    form.onreset=()=>{params=new URLSearchParams();setTimeout(run,0);};
    for (const key of Object.keys(facets)) {
      if (!params.has(key)) continue;
      const box=node('select','');box.name=key;box.multiple=true;box.size=3;
      for(const value of params.getAll(key)){const o=node('option',value);o.selected=true;box.append(o);}
      const label=node('label',facets[key]);label.append(box);document.querySelector('#facets').append(label);
    }
    await apply();
  } catch {count.textContent='Данные мониторинга пока недоступны.';}
})();
