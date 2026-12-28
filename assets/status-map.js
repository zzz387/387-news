const names=new Intl.DisplayNames(['ru'],{type:'region'});
const label=(code,fallback)=>/^[A-Z]{2}$/.test(code) ? (names.of(code)||fallback||code) : (fallback||code);
const format=new Intl.NumberFormat('ru-RU',{maximumFractionDigits:1});

export async function mountMap(project,el,link,by) {
  const request=await fetch('/status/world.json');
  if(!request.ok) throw new Error('MAP_UNAVAILABLE');
  const geography=await request.json();
  const canvas=by('status-map'),choices=by('geo-choice'),details=by('geo-details'),ranking=by('geo-ranking');
  const ctx=canvas.getContext('2d');
  const latToY=lat=>Math.log(Math.tan(Math.PI/4+Math.max(-75,Math.min(83,lat))*Math.PI/360));
  const transform=(lon,lat)=>[lon,latToY(lat)*-57.29578];
  const shapes=geography.map(([code,name,type,geometry])=>{
    const path=new Path2D();
    for(const polygon of type==='Polygon'?[geometry]:geometry) {
      for(const ring of polygon) {
        ring.forEach(([lon,lat],i)=>{const [x,y]=transform(lon,lat);if(i===0)path.moveTo(x,y);else path.lineTo(x,y);});
        path.closePath();
      }
    }
    return {code,name,path};
  });
  const countryNames=new Map(shapes.map(row=>[row.code,row.name]));
  let zoom=1,tx=0,ty=0,w=0,h=0,base=1,pixel=1;
  let countries=new Map(),orgs=new Map(),count=0,known=0,picked='',hovered='',drag,touchDistance;
  const pointers=new Map();
  const pcts=(value,total)=>total?format.format(value/total*100)+'%':'—';
  const world=(x,y)=>[(x-w/2-tx)/(base*zoom),(y-h/2-ty)/(base*zoom)-22];
  const pixelAt=(x,y)=>[x*base*zoom+w/2+tx,(y+22)*base*zoom+h/2+ty];
  const color=value=>value?['#c4d6ca','#a7c0b1','#86aa96','#648b78','#436e5c'][Math.min(4,Math.floor(value/Math.max(1,...[...countries.values()].map(v=>v.size))*4))]:'#dce4df';
  const dotLocations=()=>[...orgs].map(([key,rows])=>{
    const location=project.organizations[key];
    return {key,...location,pixel:pixelAt(...transform(location.lon,location.lat)),size:Math.min(10,4+Math.sqrt(rows.size)*2)};
  });
  const dotName=key=>project.organizations[key]?.name;
  function draw() {
    if(!canvas.clientWidth) return;
    w=canvas.clientWidth;h=canvas.clientHeight;
    pixel=Math.min(window.devicePixelRatio || 1,2);
    canvas.width=Math.round(w*pixel);canvas.height=Math.round(h*pixel);
    ctx.scale(pixel,pixel);
    base=Math.min(w/375,h/215);
    ctx.fillStyle='#edf3f2';ctx.fillRect(0,0,w,h);
    ctx.save();
    ctx.translate(w/2+tx,h/2+ty);
    ctx.scale(base*zoom,base*zoom);
    ctx.translate(0,22);
    ctx.lineWidth=.55/(base*zoom);
    ctx.strokeStyle='#f8fbf8';
    for(const row of shapes) {
      ctx.fillStyle=color(countries.get(row.code)?.size||0);
      if('c:'+row.code===picked || 'c:'+row.code===hovered) ctx.fillStyle='#b8a47f';
      ctx.fill(row.path,'evenodd');ctx.stroke(row.path);
    }
    ctx.restore();
    for(const dot of dotLocations()) {
      ctx.beginPath();
      ctx.arc(...dot.pixel,dot.size,0,Math.PI*2);
      ctx.fillStyle='o:'+dot.key===picked||'o:'+dot.key===hovered?'#98694a':'#39596b';
      ctx.fill();
      ctx.strokeStyle='#fff';ctx.lineWidth=1.5;ctx.stroke();
    }
  }
  function hit(x,y) {
    for(const marker of dotLocations().reverse()) {
      if(Math.hypot(x-marker.pixel[0],y-marker.pixel[1])<=marker.size+4) return 'o:'+marker.key;
    }
    const [lon,lat]=world(x,y);
    ctx.save();ctx.setTransform(1,0,0,1,0,0);
    const found=shapes.find(row=>ctx.isPointInPath(row.path,lon,lat,'evenodd'));
    ctx.restore();
    return found?'c:'+found.code:'';
  }
  function info() {
    details.replaceChildren();
    if(!picked) {
      details.append(el('p',known?'Выберите страну или исследовательскую площадку.':'Географических подтверждений для периода пока нет.','status-caption'));
      return;
    }
    const [type,key]=picked.split(':');
    const org=type==='o'?project.organizations[key]:null;
    const rows=[...(org?orgs.get(key)||[]:countries.get(key)||[])];
    if(org) {
      details.append(el('strong',org.name),el('p',org.city+', '+label(org.country),'status-caption'),link('Официальный сайт',org.url));
    } else {
      details.append(el('strong',label(key,countryNames.get(key))));
      if(rows.length) {
        const labels=[...new Set(rows.flatMap(r=>r.organizations).filter(k=>project.organizations[k].country===key))];
        if(labels.length) details.append(el('p',labels.map(dotName).join(' · '),'status-caption'));
      }
    }
    details.append(el('p',format.format(rows.length)+' материалов · '+pcts(rows.length,known)+' от географически идентифицированных','status-caption'));
    if(!rows.length) return;
    const topics=new Map();
    for(const row of rows) topics.set(row.topic,(topics.get(row.topic)||0)+1);
    const ordered=[...topics].sort((a,b)=>b[1]-a[1]).slice(0,3);
    details.append(el('p',ordered.map(([topic,value])=>topic+' '+value).join(' · '),'status-caption'));
    const articles=el('ul',null,'status-list');
    for(const row of rows) {
      const item=el('li');item.append(link(row.title,row.url));articles.append(item);
    }
    const links=el('details');
    links.append(el('summary','Публикации · '+rows.length),articles);
    details.append(links);
  }
  function select(key) {
    picked=key;
    if(![...choices.options].some(o=>o.value===key)) {
      const [type,code]=key.split(':');
      if(type==='c') {
        const option=el('option',label(code,countryNames.get(code)));
        option.value=key;
        choices.append(option);
      }
    }
    choices.value=key;
    info();draw();
  }
  function changeZoom(next,x=w/2,y=h/2) {
    next=Math.max(1,Math.min(8,next));
    const ratio=next/zoom;
    tx=(tx-(x-w/2))*ratio+(x-w/2);
    ty=(ty-(y-h/2))*ratio+(y-h/2);
    zoom=next;
    draw();
  }
  canvas.closest('.status-map-frame').querySelector('.status-map-controls').addEventListener('click',ev=>{
    const button=ev.target.closest('button');
    if(!button) return;
    if(button.value==='reset') {zoom=1;tx=0;ty=0;draw();}
    else changeZoom(zoom*(button.value==='in'?1.5:1/1.5));
  });
  choices.addEventListener('change',()=>select(choices.value));
  canvas.addEventListener('wheel',ev=>{
    if(!ev.ctrlKey && !ev.metaKey) return;
    ev.preventDefault();
    changeZoom(zoom*(ev.deltaY<0?1.2:1/1.2),ev.offsetX,ev.offsetY);
  },{passive:false});
  canvas.addEventListener('pointerdown',ev=>{
    canvas.setPointerCapture(ev.pointerId);
    pointers.set(ev.pointerId,[ev.clientX,ev.clientY]);
    drag=[ev.clientX,ev.clientY,tx,ty,false];
  });
  canvas.addEventListener('pointermove',ev=>{
    if(pointers.has(ev.pointerId)) {
      pointers.set(ev.pointerId,[ev.clientX,ev.clientY]);
      if(pointers.size>=2) {
        const [one,two]=[...pointers.values()];
        const distance=Math.hypot(one[0]-two[0],one[1]-two[1]);
        if(touchDistance) changeZoom(zoom*distance/touchDistance);
        touchDistance=distance;
        if(drag) drag[4]=true;
      } else if(drag) {
        const dx=ev.clientX-drag[0],dy=ev.clientY-drag[1];
        if(drag[4] || Math.hypot(dx,dy)>5) {
          drag[4]=true;tx=drag[2]+dx;ty=drag[3]+dy;draw();
        }
      }
      return;
    }
    if(ev.pointerType!=='mouse') return;
    const target=hit(ev.offsetX,ev.offsetY);
    if(target===hovered) return;
    hovered=target;
    const [type,key]=target.split(':');
    canvas.title=type==='o'?dotName(key)+' · '+orgs.get(key).size:type==='c'?label(key,countryNames.get(key))+' · '+(countries.get(key)?.size||0):'';
    draw();
  });
  function release(ev) {
    pointers.delete(ev.pointerId);
    touchDistance=0;
    if(!pointers.size && drag && !drag[4] && ev.type==='pointerup') {
      const box=canvas.getBoundingClientRect();
      select(hit(ev.clientX-box.left,ev.clientY-box.top));
    }
    drag=null;
  }
  canvas.addEventListener('pointerup',release);
  canvas.addEventListener('pointercancel',release);
  new ResizeObserver(draw).observe(canvas);
  return {
    update(rows) {
      countries=new Map();orgs=new Map();count=rows.length;known=0;
      for(const row of rows) {
        if(row.organizations.length) known++;
        for(const key of row.organizations) {
          const country=project.organizations[key].country;
          if(!countries.has(country)) countries.set(country,new Set());
          if(!orgs.has(key)) orgs.set(key,new Set());
          countries.get(country).add(row);
          orgs.get(key).add(row);
        }
      }
      const top=[...countries].sort((a,b)=>b[1].size-a[1].size||a[0].localeCompare(b[0]));
      const initial=el('option','Выберите страну или организацию');initial.value='';
      choices.replaceChildren(initial);
      for(const [code] of top) {
        const option=el('option',label(code,countryNames.get(code)));option.value='c:'+code;choices.append(option);
      }
      for(const key of orgs.keys()) {
        const option=el('option',dotName(key));option.value='o:'+key;choices.append(option);
      }
      if(![...choices.options].some(option=>option.value===picked)) picked='';
      choices.value=picked;
      by('geo-total').textContent='Подтверждена география '+format.format(known)+' из '+format.format(count)+' · География не установлена '+format.format(count-known)+' ('+pcts(count-known,count)+').';
      const table=el('table'),head=table.createTHead().insertRow(),body=table.createTBody();
      for(const heading of ['Страна','Материалы','Доля','Орг.']) {
        const cell=el('th',heading);cell.scope='col';head.append(cell);
      }
      for(const [code,articles] of top) {
        const row=body.insertRow(),button=el('button',label(code,countryNames.get(code)));
        button.type='button';button.addEventListener('click',()=>select('c:'+code));
        row.insertCell().append(button);
        row.insertCell().textContent=format.format(articles.size);
        row.insertCell().textContent=pcts(articles.size,known);
        row.insertCell().textContent=[...orgs.keys()].filter(k=>project.organizations[k].country===code).length;
      }
      const unknown=body.insertRow();
      for(const value of ['География не установлена',format.format(count-known),pcts(count-known,count),'—']) unknown.insertCell().textContent=value;
      ranking.replaceChildren(table);
      info();draw();
    },
  };
}
