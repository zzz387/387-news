const el = (tag, text, cls) => {
  const node=document.createElement(tag);
  if(text!==undefined && text!==null) node.textContent=text;
  if(cls) node.className=cls;
  return node;
};
const by=id=>document.getElementById(id);
const number=new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1});
const longDate=new Intl.DateTimeFormat('ru-RU',{day:'numeric',month:'long',year:'numeric',timeZone:'UTC'});
const shortDate=day=>day?.split('-').reverse().join('.') || 'Нет данных';
const dayDate=day=>new Date(day+'T00:00:00Z');
const iso=date=>date.toISOString().slice(0,10);
const shift=(day,offset)=>iso(new Date(dayDate(day).valueOf()+86400000*offset));
const length=(from,to)=>Math.round((dayDate(to)-dayDate(from))/86400000)+1;
const inside=(day,from,to)=>Boolean(day && day>=from && day<=to);
const n=x=>x==null?'Нет данных':number.format(x);
const share=(x,total)=>total?number.format(x*100/total)+'%':'—';
const palette=['#648B78','#87A7BF','#C4A471','#8C83B6','#B78D85','#A2A7AF','#8c9c64','#606f8a'];
const observers=[];
function tally(values) {
  const counts=new Map();
  for(const value of values) counts.set(value,(counts.get(value)||0)+1);
  return [...counts].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0],'ru'));
}
function link(text,url) {
  if(!url || !/^(?:https?:\/\/[^\s]+|\/(?!\/))/.test(url)) return el('span',text);
  const a=el('a',text);
  a.href=url;
  if(url.startsWith('http')) a.rel='noopener noreferrer';
  return a;
}
function noData(target,text='Нет данных за выбранный период.') {
  target.replaceChildren(el('p',text,'status-empty'));
}
function graphic(canvas, paint) {
  const draw=()=>{
    if(!canvas.isConnected || !canvas.clientWidth) return;
    const w=canvas.clientWidth,h=canvas.clientHeight,scale=Math.min(window.devicePixelRatio || 1,2);
    canvas.width=Math.round(w*scale);
    canvas.height=Math.round(h*scale);
    const ctx=canvas.getContext('2d');
    ctx.scale(scale,scale);
    paint(ctx,w,h);
  };
  const observer=new ResizeObserver(draw);
  observers.push(observer);
  observer.observe(canvas);
  draw();
  return draw;
}
function legend(target,series,toggle) {
  const nav=el('div',null,'status-legend');
  series.forEach((s,i)=>{
    const node=el(toggle?'button':'span',null,'status-series');
    if(toggle) {
      node.type='button';
      node.setAttribute('aria-pressed','true');
      node.addEventListener('click',()=>node.setAttribute('aria-pressed',String(toggle(i))));
    }
    const dot=el('span',null,'status-dot');
    dot.style.background=s.color || palette[i%palette.length];
    node.append(dot,el('span',s.label));
    nav.append(node);
  });
  target.append(nav);
}
function seriesChart(target,buckets,series,mode='bar') {
  target.replaceChildren();
  if(!buckets.length || buckets.every(row=>row.values.every(value=>value==null))) {
    noData(target);
    return;
  }
  const visible=series.map(()=>true);
  const canvas=el('canvas',null,'status-chart');
  canvas.tabIndex=0;
  canvas.setAttribute('aria-label','График. Стрелки вправо и влево выбирают период.');
  const note=el('p',null,'status-chart-note');
  note.setAttribute('aria-live','polite');
  const limits=el('div',null,'status-chart-description');
  limits.append(el('span',shortDate(buckets[0].from)),el('span',shortDate(buckets.at(-1).through)));
  let selected=buckets.length-1,computedWidth=0;
  const inspect=()=>{
    const row=buckets[selected];
    const label=row.from===row.through?shortDate(row.from):shortDate(row.from)+' — '+shortDate(row.through);
    note.textContent=label+' · '+series.map((item,i)=>visible[i] ? item.label+' '+n(row.values[i]):null).filter(Boolean).join(' · ');
  };
  target.append(canvas,limits,note);
  const draw=graphic(canvas,(ctx,w,h)=>{
    computedWidth=w;
    const left=34,right=8,top=10,bottom=11,area=w-left-right,height=h-top-bottom,step=area/buckets.length;
    const peak=Math.max(1,...buckets.map(row=>mode==='bar'
      ? row.values.reduce((sum,value,i)=>sum+(visible[i]?value||0:0),0)
      : Math.max(0,...row.values.map((value,i)=>visible[i]?value||0:0))));
    const tick=Math.max(1,Math.ceil(peak/4));
    const max=tick*4;
    const y=value=>top+height-height*value/max;
    ctx.font='11px Arial';
    ctx.fillStyle='#53625b';
    ctx.strokeStyle='#e2e8e2';
    for(let i=0;i<=4;i++) {
      const rowY=y(i*tick);
      ctx.beginPath();
      ctx.moveTo(left,rowY);
      ctx.lineTo(w-right,rowY);
      ctx.stroke();
      ctx.fillText(n(i*tick),1,rowY+3);
    }
    ctx.fillStyle='#edf2ec';
    ctx.fillRect(left+selected*step,top,step,height);
    buckets.forEach((row,index)=>{
      if(row.values.every(value=>value==null)) {
        ctx.fillStyle='#a2a7af';
        ctx.fillRect(left+index*step+step*.38,y(0),Math.max(1,step*.24),2);
      }
    });
    if(mode==='group') {
      buckets.forEach((row,index)=>{
        row.values.forEach((value,i)=>{
          if(!visible[i] || !value) return;
          ctx.fillStyle=series[i].color || palette[i];
          ctx.fillRect(left+index*step+step*(.13+i*.38),y(value),Math.max(1,step*.32),height*value/max);
        });
      });
    } else if(mode==='bar') {
      buckets.forEach((row,index)=>{
        let offset=0;
        row.values.forEach((value,i)=>{
          if(!visible[i] || value==null) return;
          ctx.fillStyle=series[i].color || palette[i];
          if(value) ctx.fillRect(left+index*step+step*.16,y(offset+value),Math.max(1,step*.68),height*value/max);
          offset+=value;
        });
      });
    } else {
      series.forEach((s,i)=>{
        if(!visible[i]) return;
        ctx.strokeStyle=s.color || palette[i];
        ctx.fillStyle=ctx.strokeStyle;
        ctx.lineWidth=2;
        ctx.beginPath();
        let connected=false;
        buckets.forEach((row,index)=>{
          const value=row.values[i],x=left+(index+.5)*step;
          if(value==null) {connected=false;return;}
          if(connected) ctx.lineTo(x,y(value));
          else ctx.moveTo(x,y(value));
          connected=true;
        });
        ctx.stroke();
        buckets.forEach((row,index)=>{
          if(row.values[i]==null) return;
          ctx.beginPath();
          ctx.arc(left+(index+.5)*step,y(row.values[i]),2.8,0,Math.PI*2);
          ctx.fill();
        });
      });
    }
  });
  const point=event=>{
    const rect=canvas.getBoundingClientRect();
    selected=Math.max(0,Math.min(buckets.length-1,Math.floor((event.clientX-rect.left-34)*buckets.length/Math.max(1,computedWidth-42))));
    inspect();
    draw();
  };
  canvas.addEventListener('pointermove',event=>{if(event.pointerType==='mouse') point(event);});
  canvas.addEventListener('click',point);
  canvas.addEventListener('keydown',event=>{
    if(!['ArrowLeft','ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    selected=Math.max(0,Math.min(buckets.length-1,selected+(event.key==='ArrowRight'?1:-1)));
    inspect();
    draw();
  });
  legend(target,series,i=>{visible[i]=!visible[i];inspect();draw();return visible[i];});
  inspect();
}
function ring(target,groups,total) {
  target.replaceChildren();
  if(!total) {noData(target);return;}
  const grid=el('div',null,'status-ring');
  const canvas=el('canvas');
  canvas.tabIndex=0;
  canvas.setAttribute('aria-label','Распределение тем. В легенде доступны точные значения.');
  const list=el('div'),detail=el('div',null,'status-caption');
  grid.append(canvas,list);target.append(grid,detail);
  let picked=-1;
  const draw=graphic(canvas,(ctx,w,h)=>{
    let start=-Math.PI/2;
    const radius=Math.min(w,h)*.40;
    groups.forEach(([,value],i)=>{
      const end=start+2*Math.PI*value/total;
      ctx.beginPath();
      ctx.strokeStyle=palette[i%palette.length];
      ctx.lineWidth=i===picked?radius*.46:radius*.34;
      ctx.arc(w/2,h/2,radius*.92,start,end);
      ctx.stroke();
      start=end;
    });
    ctx.textAlign='center';ctx.textBaseline='middle';
    ctx.font='26px Georgia';ctx.fillStyle='#203b30';ctx.fillText(n(total),w/2,h/2);
  });
  const choose=index=>{
    picked=index;
    detail.textContent=groups[index][0]+' · '+n(groups[index][1])+' · '+share(groups[index][1],total);
    draw();
  };
  legend(list,groups.map(([label,value])=>({label:label+' · '+n(value)+' · '+share(value,total)})),i=>{choose(i);return true;});
  const pointer=ev=>{
    const box=canvas.getBoundingClientRect();
    const angle=(Math.atan2(ev.clientY-box.top-box.height/2,ev.clientX-box.left-box.width/2)+Math.PI/2+2*Math.PI)%(2*Math.PI);
    let cumulative=0;
    const index=groups.findIndex(([,value])=>(cumulative+=value)*2*Math.PI/total>angle);
    if(index>=0) choose(index);
  };
  canvas.addEventListener('pointermove',ev=>{if(ev.pointerType==='mouse') pointer(ev);});
  canvas.addEventListener('click',pointer);
}
function bucketize(from,to) {
  const days=length(from,to),buckets=[];
  let start=from;
  while(start<=to) {
    const next=days<=45?shift(start,1):days<=150?shift(start,8-(dayDate(start).getUTCDay()||7)):
      iso(new Date(Date.UTC(dayDate(start).getUTCFullYear(),dayDate(start).getUTCMonth()+1,1)));
    const through=shift(next,-1)<to?shift(next,-1):to;
    buckets.push({from:start,through});
    start=shift(through,1);
  }
  return buckets;
}
function difference(value,before) {
  if(value==null || before==null) return 'Нет сопоставимого предыдущего периода';
  const delta=value-before;
  return (delta>0?'+':'')+n(delta)+(before?' · '+(delta>0?'+':'')+n(delta*100/before)+'%':'');
}
function kpis(target,rows) {
  target.replaceChildren(...rows.map(([label,value,detail])=>{
    const card=el('div',null,'status-kpi');
    card.append(el('h3',label),el('strong',value),el('span',detail,'status-caption'));
    return card;
  }));
}
function figures(target,rows) {
  const figures=el('div',null,'status-figures');
  for(const [label,value] of rows) {
    const item=el('span',label,'status-caption');
    item.prepend(el('strong',n(value)));
    figures.append(item);
  }
  target.replaceChildren(figures);
}
function bars(target,groups,total) {
  target.replaceChildren();
  if(!total) {noData(target);return;}
  const list=el('ul',null,'status-list');
  for(const row of groups) {
    const item=el('li'),labels=el('div',null,'status-row');
    labels.append(link(row.label,row.url),el('strong',n(row.count)+' · '+share(row.count,total)));
    const bar=el('div',null,'status-bar'),fill=el('span');
    fill.style.width=(100*row.count/total)+'%';
    bar.append(fill);item.append(labels,bar);
    if(row.sources?.length) {
      const details=el('details'),sources=el('ul',null,'status-list');
      details.append(el('summary','Обращения к источникам','status-caption'));
      for(const source of row.sources) {
        const part=el('li');
        part.append(link(source[0],source[2]),el('span',' · '+n(source[1])));
        sources.append(part);
      }
      details.append(sources);item.append(details);
    }
    list.append(item);
  }
  target.append(list);
}
function summary(target,rows,kind,from,to,project) {
  if(!rows.length) {noData(target,'В выбранном периоде отсутствуют датированные материалы.');return;}
  const topics=tally(rows.map(row=>row.topic));
  const tagStats=tally(rows.flatMap(row=>row.tags || [row.topic]).filter(t=>t!=='Не классифицировано'));
  const activity=topics.slice(0,3).map(([label,count])=>label.toLocaleLowerCase('ru')+' — '+n(count)).join(', ');
  const editions=kind==='press'?new Set(rows.map(row=>row.issue)).size:null;
  const lead=kind==='lenr'
    ? 'За период датировано '+n(rows.length)+' публикаций LENR. Наиболее заметные темы — '+activity+'.'
    : 'В '+n(editions)+' вып. опубликовано '+n(rows.length)+' статей. По числу материалов лидировали темы: '+activity+'.';
  const frequent=kind==='lenr'?tally(rows.map(r=>project.sources[r.source]?.name || r.source))[0]:tally(rows.flatMap(r=>r.sources.map(host)))[0];
  const intro=el('p',lead+(frequent?' Чаще всего встречался источник «'+frequent[0]+'» ('+n(frequent[1])+').':''));
  const less=topics.length>3?topics.at(-1):null;
  if(less && kind==='press') intro.append(' Меньше материалов в рубрике «'+less[0]+'» ('+n(less[1])+').');
  target.replaceChildren(intro);
  const examples=[];
  for(const [name] of topics.slice(0,3)) {
    const row=rows.filter(r=>r.topic===name).sort((a,b)=>(b.summary?.length||0)-(a.summary?.length||0))[0];
    if(row && !examples.some(item=>item.title===row.title)) examples.push(row);
  }
  for(const row of examples.slice(0,rows.length>3?2:1)) {
    const paragraph=el('p');
    paragraph.append('Пример · ',link('«'+row.title+'»',row.url),'.');
    if(row.summary) paragraph.append(' '+row.summary);
    target.append(paragraph);
  }
  if(tagStats.length) {
    const tags=el('div',null,'status-tags');
    for(const [tag] of tagStats.slice(0,10)) {
      tags.append(kind==='lenr' ? link(tag,'/lenr/?'+new URLSearchParams({tags:tag,from,to})) : el('span',tag));
    }
    target.append(tags);
  }
}
function host(url) {
  return new URL(url).hostname.replace(/^www\./,'');
}
function health(project) {
  const list=by('project-health');
  list.replaceChildren();
  const day=project.through, current=project.current;
  const editions=project.press.filter(row=>row.issue_date===day);
  const collection=exactWindow(current.cycle,day);
  const facts=[
    ['Ежедневная газета',editions.length?'Выпуск за '+shortDate(day)+' в архиве':'Выпуск за '+shortDate(day)+' в архиве отсутствует',editions.length?'ok':'wait'],
    ['Мониторинг LENR',collection?'Проверены источники · '+n(current.checked_sources):'Свежая проверка не отражена в отчёте',collection?'ok':'unknown'],
    ['Редакционный конвейер',current.queue?'Обработка очереди · '+n(current.queue)+' материалов':'Очередь пуста',collection?'ok':'unknown'],
    ['Восстановление источников',current.recovery_date
      ? 'Проверено '+n(current.recovery_checked)+' · '+shortDate(current.recovery_date)
      : 'Нет сведений о завершённых проверках',exactWindow(current.recovery_date,day)?'ok':'unknown'],
    ['Историческое наполнение',n(current.archive_complete)+' подтверждённых завершений из '+n(current.archive_total),current.archive_total>current.archive_complete?'wait':'ok'],
  ];
  for(const [name,label,status] of facts) {
    const row=el('li'),dot=el('span',null,'status-dot');
    dot.style.background={ok:'#648B78',wait:'#C4A471',unknown:'#A2A7AF'}[status];
    row.append(dot,el('strong',name),el('span',label));list.append(row);
  }
}
function exactWindow(stamp,day) {
  return Boolean(stamp && new Date(stamp).valueOf()>=dayDate(shift(day,-1)).valueOf());
}
async function start() {
  const update=by('status-updated');
  let project;
  try {
    const response=await fetch('/status/report.json');
    if(!response.ok) throw new Error('status');
    project=await response.json();
    if(project.schema!==1) throw new Error('schema');
  } catch {
    update.textContent='Подтверждённый отчёт временно недоступен.';
    return;
  }
  const clock=new Date(project.updated_at);
  const moscow=new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',day:'numeric',month:'long',year:'numeric'});
  const time=new Intl.DateTimeFormat('ru-RU',{timeZone:'Europe/Moscow',hour:'2-digit',minute:'2-digit'});
  update.textContent=moscow.format(clock)+' · Обновлено в '+time.format(clock)+' МСК';
  by('status-content').hidden=false;
  const allDates=[...project.lenr.map(r=>r.date),...project.press.map(r=>r.date)].filter(Boolean).sort();
  const first=allDates[0]||project.through;
  const intervals=by('status-periods'),sections=by('status-sections'),form=by('status-custom');
  form.elements.from.min=first;
  const reportDay=shift(project.through,1);
  form.elements.from.max=reportDay;
  form.elements.through.min=first;
  form.elements.through.max=reportDay;
  form.elements.from.value=shift(project.through,-6);
  form.elements.through.value=project.through;
  let section='all',period='7',range=[shift(project.through,-6),project.through],map;
  function refresh() {
    observers.splice(0).forEach(o=>o.disconnect());
    const [from,to]=range, span=length(from,to), previousFrom=shift(from,-span),previousTo=shift(from,-1);
    by('status-range').textContent=shortDate(from)+' — '+shortDate(to)+' · '+n(span)+' дн.';
    by('status-lenr').hidden=section==='press';
    by('status-press').hidden=section==='lenr';
    by('status-project').hidden=section!=='all';
    if(section!=='press') {
      const current=project.current,active=project.history[to],previous=project.history[previousTo];
      const added=project.lenr.filter(r=>inside(r.added,from,to));
      const prevAdded=project.lenr.filter(r=>inside(r.added,previousFrom,previousTo));
      const lenr=project.lenr.filter(r=>inside(r.date,from,to)||(period==='all'&&!r.date));
      const recorded=from>project.coverage_start;
      const historical=added.filter(r=>r.historical).length;
      const originalPeriod=lenr.filter(r=>!r.historical).length;
      const periodAdded=recorded ? n(added.length) : added.length ? n(added.length)+'+' : 'Нет данных';
      const basis=current.as_of?'Состояние на '+new Intl.DateTimeFormat('ru-RU',{dateStyle:'short',timeStyle:'short',timeZone:'Europe/Moscow'}).format(new Date(current.as_of))+' МСК':'Состояние базы';
      kpis(by('lenr-kpis'),[
        ['Опубликовано всего',n(current.items),basis],
        ['Активные источники',n(current.active),active&&previous?basis+' · '+difference(active.active,previous.active):basis],
        ['Каналы в реестре',n(current.channels),basis],
        ['Добавлено за период',periodAdded,recorded&&previousFrom>project.coverage_start?difference(added.length,prevAdded.length):'Сохранившиеся даты добавления'],
      ]);
      const detail=el('p',n(lenr.length)+' публикаций за период · '+n(originalPeriod)+' вне исторического наполнения · '+n(historical)+' архивных добавлений с известной датой.','status-caption');
      by('lenr-kpis').after(detail);
      detail.id='status-lenr-period-note';
      const prior=detail.nextElementSibling;
      if(prior?.id===detail.id) prior.remove();
      const buckets=bucketize(from,to);
      seriesChart(by('lenr-growth'),buckets.map(b=>{
        const values=added.filter(r=>inside(r.added,b.from,b.through));
        const count=value=>values.filter(r=>r.historical===value).length;
        return {...b,values:b.through<=project.coverage_start?[null,null]:[count(false),count(true)]};
      }),[{label:'Текущая лента'},{label:'Исторический архив'}]);
      const points=Object.entries(project.history);
      const chart=(keys)=>buckets.map(b=>{
        const snapshot=points.filter(([d])=>inside(d,b.from,b.through)).at(-1)?.[1];
        return {...b,values:keys.map(key=>snapshot?.[key]??null)};
      });
      seriesChart(by('lenr-coverage'),chart(['active','verified_channels']),[{label:'Активные источники'},{label:'Рабочие каналы'}],'line');
      seriesChart(by('lenr-queue-history'),chart(['queue','ready','waiting']),[{label:'Вся очередь'},{label:'Готовы'},{label:'Ожидают подтверждения'}],'line');
      const queue=by('lenr-queue');
      figures(queue,[['В очереди',current.queue],['Готовы',current.ready],['Ожидают',current.waiting]]);
      if(current.radar?.listings) queue.append(el('p','Быстро размещено · '+n(current.radar.listings)+
        ' · из них ожидают обогащения '+n(current.radar.enriching),'status-caption'));
      const stack=el('div',null,'status-stack');
      [current.ready,current.waiting].forEach((value,i)=>{
        const part=el('span');
        part.style.width=current.queue?value/current.queue*100+'%':'0%';part.style.background=palette[i];stack.append(part);
      });
      queue.append(stack,el('p',basis,'status-caption'));
      const processed=project.lenr.filter(r=>inside(r.processed,from,to));
      if(processed.length) queue.append(el('p','Карточек с датированной редактурой · '+n(processed.length)+' · без ИИ '+n(processed.filter(p=>p.editorial==='non_ai').length),'status-caption'));
      figures(by('lenr-archive'),[['Задания',current.archive_total],['Подтверждено',current.archive_complete],['Осталось',current.archive_total-current.archive_complete]]);
      if(current.archive_from) by('lenr-archive').append(el('p',shortDate(current.archive_from)+' — '+shortDate(current.archive_to),'status-caption'));
      ring(by('lenr-topics'),tally(lenr.map(r=>r.topic)),lenr.length);
      const sources=tally(lenr.map(r=>r.source));
      const top=sources.slice(0,10).map(([id,count])=>({label:project.sources[id]?.name||id,url:project.sources[id]?.url,count}));
      if(sources.length>10) top.push({label:'Другие источники',count:sources.slice(10).reduce((sum,[,count])=>sum+count,0)});
      bars(by('lenr-sources'),top,lenr.length);
      summary(by('lenr-summary'),lenr,'lenr',from,to,project);
      map?.update(lenr);
      currentRows=lenr;
    }
    if(section!=='lenr') {
      const issues=project.press.filter(r=>inside(r.date,from,to)),previousIssues=project.press.filter(r=>inside(r.date,previousFrom,previousTo));
      const articles=issues.flatMap(r=>r.articles.map(a=>({...a,issue:r.url})));
      const previousArticles=previousIssues.flatMap(r=>r.articles);
      const illustrated=articles.filter(r=>r.illustrated).length;
      const audited=issues.filter(r=>r.schedule!=null);
      const ready=audited.filter(r=>r.schedule===true).length;
      const coverage=audited.length?'По расписанию '+share(ready,audited.length)+' · подтверждено '+n(audited.length)+' из '+n(issues.length):'Время выкладки не подтверждено';
      kpis(by('press-kpis'),[
        ['Выпущено номеров',n(issues.length),coverage+' · '+difference(issues.length,previousIssues.length)],
        ['Опубликовано статей',n(articles.length),difference(articles.length,previousArticles.length)],
        ['Статей на номер',n(issues.length?articles.length/issues.length:null),
          difference(issues.length?articles.length/issues.length:null,previousIssues.length?previousArticles.length/previousIssues.length:null)],
        ['С иллюстрациями',share(illustrated,articles.length),n(illustrated)+' из '+n(articles.length)+' статей'],
      ]);
      const buckets=bucketize(from,to);
      seriesChart(by('press-growth'),buckets.map(b=>{
        const rows=issues.filter(r=>inside(r.date,b.from,b.through));
        const known=b.through>=project.press[0]?.date;
        return {...b,values:known?[rows.flatMap(r=>r.articles).length,rows.length]:[null,null]};
      }),[{label:'Статьи'},{label:'Номера'}],'group');
      ring(by('press-topics'),tally(articles.map(a=>a.topic)),articles.length);
      const links=articles.flatMap(row=>row.sources);
      const names=project.source_types||{};
      const groups=tally(links.map(url=>names[host(url)]||'Другие источники')).map(([label,count])=>{
        const filtered=links.filter(url=>(names[host(url)]||'Другие источники')===label);
        const sources=tally(filtered.map(host)).slice(0,6).map(([domain,count])=>[domain,count,filtered.find(url=>host(url)===domain)]);
        return {label,count,sources};
      });
      bars(by('press-sources'),groups,links.length);
      summary(by('press-summary'),articles,'press',from,to,project);
    }
    health(project);
  }
  function select(target,button) {
    if(!button) return;
    for(const option of target.querySelectorAll('button')) option.setAttribute('aria-pressed',String(option===button));
  }
  sections.addEventListener('click',event=>{
    const button=event.target.closest('button');
    if(!button) return;
    select(sections,button);section=button.value;refresh();
  });
  intervals.addEventListener('click',event=>{
    const button=event.target.closest('button');
    if(!button) return;
    select(intervals,button);period=button.value;form.hidden=period!=='custom';
    if(period==='custom') {form.elements.from.focus();return;}
    range=[period==='all'?first:shift(project.through,1-Number(period)),period==='all'?reportDay:project.through];
    refresh();
  });
  form.addEventListener('submit',event=>{
    event.preventDefault();
    const from=form.elements.from.value,to=form.elements.through.value;
    if(from>to) {
      form.elements.through.setCustomValidity('Окончание должно быть не раньше начала.');
      form.elements.through.reportValidity();
      return;
    }
    range=[from,to];refresh();
  });
  form.addEventListener('input',()=>form.elements.through.setCustomValidity(''));
  let currentRows=[];
  refresh();
  const mapSection=by('status-geography');
  const observer=new IntersectionObserver(entries=>{
    if(!entries.some(entry=>entry.isIntersecting)) return;
    observer.disconnect();
    import('./status-map.js').then(async module=>{
      map=await module.mountMap(project,el,link,by);
      map.update(currentRows);
    }).catch(()=>{by('geo-total').textContent='Карта временно недоступна.';});
  },{rootMargin:'280px'});
  observer.observe(mapSection);
}
if(by('status-content')) start();
