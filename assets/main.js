// Keep immutable historical issues connected to the permanent catalog.
(() => {
  document.querySelectorAll('nav.topics').forEach(nav => {
    for (const [href, label] of [['/studio/', 'Фотостудии'], ['/status/', 'Статус']]) {
      if (nav.querySelector('a[href="' + href + '"]')) continue;
      const a = document.createElement('a');
      a.href = href; a.textContent = label; nav.append(a);
    }
  });
})();
/* Native disclosure keeps Enter/Space semantics; close the article menu predictably. */
(() => {
  const menus = [...document.querySelectorAll('.issue-menu')];
  document.addEventListener('click', event => menus.forEach(menu => {
    if (!menu.contains(event.target) || event.target.closest('a')) menu.open = false;
  }));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') menus.forEach(menu => {
      if (menu.open) { menu.open = false; menu.querySelector('summary').focus(); }
    });
  });
})();

(() => { let store;try{store=window.localStorage;}catch(e){store={getItem:()=>null,setItem:()=>{}};} const saved = JSON.parse(store.getItem('news387-saved')||'[]'); document.querySelectorAll('[data-save]').forEach(b=>{let slug=b.dataset.save; const repaint=()=>{let on=saved.includes(slug);b.setAttribute('aria-pressed',on?'true':'false');b.textContent=on?'★ В закладках':'☆ Сохранить статью'};repaint();b.addEventListener('click',()=>{let i=saved.indexOf(slug); if(i>=0)saved.splice(i,1);else saved.push(slug);store.setItem('news387-saved',JSON.stringify(saved));repaint()})}); const progress=document.querySelector('.readingprogress');if(progress){const key='news387-scroll:'+location.pathname;const p=Number(store.getItem(key)||0);if(p>80&&p<document.documentElement.scrollHeight-innerHeight-70) requestAnimationFrame(()=>scrollTo({top:p}));let t=0;window.addEventListener('scroll',()=>{let max=Math.max(1,document.documentElement.scrollHeight-innerHeight);progress.style.width=(Math.min(100,scrollY/max*100))+'%';clearTimeout(t);t=setTimeout(()=>store.setItem(key,String(scrollY)),350)}, {passive:true})}})();
