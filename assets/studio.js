(() => {
  'use strict';
  const data = JSON.parse(document.getElementById('studio-data').textContent);
  const form = document.getElementById('studio-filters');
  const catalog = document.getElementById('catalog');
  const tbody = document.querySelector('#comparison tbody');
  const cards = new Map([...catalog.children].map(c => [Number(c.dataset.id), c]));
  const rows = new Map([...tbody.children].map(c => [Number(c.dataset.id), c]));
  let visible = data.studios, map, layer, fullBounds;
  const status = document.getElementById('map-status');
  const section = document.querySelector('.studio-map-section');
  const approved = s => [...s.images,...s.halls.flatMap(h=>h.images || [])].filter(i => i.permissionStatus === 'approved' && i.usageBasis && i.rightsHolder && i.sourceUrl);
  function update() {
    const f = Object.fromEntries(new FormData(form));
    const max = (value, limit) => !limit || (value !== null && value <= Number(limit));
    const today = new Date().toISOString().slice(0,10);
    visible = data.studios.filter(s => s.name.toLocaleLowerCase('ru').includes(f.name.trim().toLocaleLowerCase('ru')) &&
      max(s.priceFrom,f.price) && max(s.travelTimeMinutes,f.time) && max(s.transfers,f.transfers) &&
      (!f.style || s.interiorStyles.includes(f.style)) && (!f.light || s.naturalLight === true) &&
      (!f.decor || (s.seasonalDecor === true && (!s.seasonalDecorValidUntil || s.seasonalDecorValidUntil >= today))) &&
      (!f.family || s.familySuitability === f.family));
    const key = {price:'priceFrom',time:'travelTimeMinutes',transfers:'transfers'}[f.sort];
    visible.sort((a,b) => f.sort === 'name' ? a.name.localeCompare(b.name,'ru') :
      key ? (a[key] ?? Infinity) - (b[key] ?? Infinity) || a.id-b.id : a.id-b.id);
    const ids = new Set(visible.map(s=>s.id));
    cards.forEach((card,id) => {card.hidden = !ids.has(id); rows.get(id).hidden = !ids.has(id);});
    visible.forEach(s => {catalog.append(cards.get(s.id));tbody.append(rows.get(s.id));});
    document.getElementById('studio-count').textContent = `Найдено студий: ${visible.length} из ${data.studios.length}`;
    document.getElementById('studio-empty').hidden = visible.length !== 0;
    if(map) renderMarkers();
  }
  form.addEventListener('submit', e=>e.preventDefault());
  form.addEventListener('input',update);
  form.addEventListener('change',update);
  form.addEventListener('reset',()=>setTimeout(update,0));
  const makeLink = (href,label) => {const a=document.createElement('a');a.href=href;a.textContent=label;if(href.startsWith('https:')){a.target='_blank';a.rel='noopener noreferrer';}return a;};
  function popup(s) {
    const box=document.createElement('div'),title=document.createElement('h3');title.textContent=s.name;box.append(title);
    const image=approved(s)[0];if(image){const img=document.createElement('img');img.src=image.url;img.alt=image.alt;img.loading='lazy';box.append(img);}
    const details=document.createElement('p');details.textContent=`${s.address} · ${s.metro.join(' / ')} · ${s.travelTimeRange} · ${s.priceFrom === null ? 'Уточнить стоимость' : 'от '+s.priceFrom+' ₽/ч (из подборки)'}`;box.append(details);
    const cardLink=makeLink('#'+s.slug,'Карточка студии');
    cardLink.addEventListener('click',()=>{if(section.classList.contains('expanded')) toggleFullscreen();});box.append(cardLink);
    if(s.officialUrl)box.append(makeLink(s.officialUrl,'Официальный сайт'));
    box.append(makeLink(s.routeUrl,'Построить маршрут'));return box;
  }
  function renderMarkers() {
    layer.clearLayers();
    const groups = new Map();
    visible.forEach(s=>{if(s.latitude === null || s.longitude === null || !s.coordinateVerification)return;const key=`${s.latitude},${s.longitude}`;if(!groups.has(key))groups.set(key,[]);groups.get(key).push(s);});
    groups.forEach(group=>group.forEach((s,n)=>{
      // Offset icon anchors for co-located studios; geographic positions stay exact.
      const shift=(n-(group.length-1)/2)*36;
      const icon=L.divIcon({className:'',html:`<span class="studio-pin">${s.id}</span>`,iconSize:[32,32],iconAnchor:[16-shift,32]});
      L.marker([s.latitude,s.longitude],{icon,title:`${s.id}. ${s.name}`,alt:s.name,keyboard:true}).addTo(layer).bindPopup(popup(s));
    }));
  }
  async function loadMap() {
    try {
      const css=document.createElement('link');css.rel='stylesheet';css.href='/assets/vendor/leaflet/leaflet.css';document.head.append(css);
      await new Promise((resolve,reject)=>{const script=document.createElement('script');script.src='/assets/vendor/leaflet/leaflet.js';script.onload=resolve;script.onerror=reject;document.head.append(script);});
      map=L.map('studio-map',{scrollWheelZoom:false}).setView([55.77,37.61],11);
      const tiles=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors'}).addTo(map);
      tiles.on('tileerror',()=>{status.textContent='Подложка карты недоступна. Маркеры, адреса и ссылки на маршруты сохранены.';});
      layer=L.layerGroup().addTo(map);
      const origin=data.origin;
      if(origin.coordinateVerification)L.marker([origin.latitude,origin.longitude],{icon:L.divIcon({className:'',html:'<span class="studio-origin">М</span>',iconSize:[38,32]}),title:'Метро Владыкино'}).addTo(map).bindPopup('Метро Владыкино — начало маршрутов');
      const coords=data.studios.filter(s=>s.coordinateVerification && s.latitude !== null).map(s=>[s.latitude,s.longitude]);
      if(origin.coordinateVerification)coords.push([origin.latitude,origin.longitude]);
      fullBounds=coords.length ? L.latLngBounds(coords) : null;
      if(fullBounds)map.fitBounds(fullBounds,{padding:[45,45],maxZoom:14});
      renderMarkers();document.getElementById('map-reset').disabled=false;
      const count=data.studios.filter(s=>s.coordinateVerification && s.latitude !== null).length;
      status.textContent=count===data.studios.length ? '15 студий · М — метро Владыкино. Выберите номер, чтобы открыть карточку.' : `На карте ${count} из ${data.studios.length} студий. Неподтверждённые координаты не показаны; адреса и маршруты есть в каталоге.`;
    } catch(e) {status.textContent='Не удалось загрузить карту. Все студии и маршруты доступны ниже.';}
  }
  document.getElementById('map-reset').addEventListener('click',()=>{if(map && fullBounds)map.fitBounds(fullBounds,{padding:[45,45]});});
  function toggleFullscreen() {const expanded=section.classList.toggle('expanded');document.getElementById('map-fullscreen').textContent=expanded?'Свернуть карту':'Развернуть карту';document.getElementById('map-fullscreen').setAttribute('aria-expanded',String(expanded));if(map)setTimeout(()=>map.invalidateSize(),0);}
  document.getElementById('map-fullscreen').addEventListener('click',toggleFullscreen);
  document.addEventListener('keydown',e=>{if(e.key==='Escape' && section.classList.contains('expanded'))toggleFullscreen();});
  if('IntersectionObserver' in window){const obs=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting)){obs.disconnect();loadMap();}},{rootMargin:'200px'});obs.observe(document.getElementById('studio-map'));}else loadMap();
  const dialog=document.getElementById('studio-lightbox');let photos=[],current=0;
  function showPhoto(delta=0){current=(current+delta+photos.length)%photos.length;const im=photos[current];dialog.querySelector('img').src=im.url;dialog.querySelector('img').alt=im.alt;const cap=dialog.querySelector('figcaption');cap.replaceChildren(document.createTextNode(`${im.hallName} · ${current+1} / ${photos.length} · `),makeLink(im.sourceUrl,'Источник'));}
  document.querySelectorAll('.photo-open').forEach(button=>button.addEventListener('click',()=>{photos=approved(data.studios.find(s=>s.slug===button.dataset.studio));current=Number(button.dataset.image);showPhoto();dialog.showModal();}));
  dialog.querySelector('[data-close]').addEventListener('click',()=>dialog.close());
  dialog.querySelector('[data-prev]').addEventListener('click',()=>showPhoto(-1));dialog.querySelector('[data-next]').addEventListener('click',()=>showPhoto(1));
  dialog.addEventListener('keydown',e=>{if(e.key==='ArrowLeft')showPhoto(-1);if(e.key==='ArrowRight')showPhoto(1);});
  let touchStart=0;dialog.addEventListener('touchstart',e=>{touchStart=e.changedTouches[0].clientX;},{passive:true});dialog.addEventListener('touchend',e=>{const delta=e.changedTouches[0].clientX-touchStart;if(Math.abs(delta)>50)showPhoto(delta>0?-1:1);},{passive:true});
})();
