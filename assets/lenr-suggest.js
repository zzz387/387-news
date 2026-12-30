/* Included by generated LENR page only after Worker/Turnstile verification. */
(() => {
  const box=document.querySelector('[data-lenr-suggest]');
  if(!box)return;
  const dialog=box.querySelector('dialog'),form=box.querySelector('form'),status=box.querySelector('[role=status]'),
    open=box.querySelector('[data-open]'),close=box.querySelector('[data-close]'),submit=form.querySelector('button[type=submit]');
  let widget=null, token=null, loading=false;
  async function load(){
    if(window.turnstile)return;
    if(loading)throw Error('Проверка ещё загружается');
    loading=true;
    try{await new Promise((resolve,reject)=>{
      const s=document.createElement('script');s.src='https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
      s.async=true;s.onload=resolve;s.onerror=()=>{s.remove();reject(Error('Проверка недоступна'))};document.head.append(s);
    });if(!window.turnstile)throw Error('Проверка недоступна')}finally{loading=false}
  }
  open.addEventListener('click',async()=>{
    dialog.showModal();status.textContent='';submit.disabled=true;
    try{
      await load();
      if(widget===null){widget=window.turnstile.render(box.querySelector('[data-challenge]'),{
        sitekey:box.dataset.sitekey,action:'lenr_suggest',
        callback:value=>{token=value;submit.disabled=false},
        'expired-callback':()=>{token=null;submit.disabled=true},
        'error-callback':()=>{token=null;submit.disabled=true;status.textContent='Не удалось выполнить проверку. Попробуйте позже.'}
      })}else{window.turnstile.reset(widget)}
    }catch{status.textContent='Не удалось загрузить проверку. Попробуйте позже.'}
  });
  const reset=()=>{token=null;submit.disabled=true;if(widget!==null&&window.turnstile)window.turnstile.reset(widget)};
  close.addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',reset);
  form.addEventListener('submit',async e=>{
    e.preventDefault();if(!token)return;submit.disabled=true;status.textContent='Отправка…';
    try{
      const data=new FormData(form),response=await fetch(box.dataset.endpoint,{method:'POST',
        headers:{'Content-Type':'application/json'},body:JSON.stringify({url:data.get('url'),comment:data.get('comment'),token}),
        credentials:'omit',cache:'no-store',signal:AbortSignal.timeout(15000)});
      if(response.status===429)throw Error('Слишком много запросов. Попробуйте позже.');
      if(response.status===400)throw Error('Проверьте ссылку и повторите проверку.');
      if(!response.ok)throw Error('Не удалось отправить материал. Попробуйте позже.');
      form.reset();status.textContent='Спасибо. Материал передан на обработку';
    }catch(error){status.textContent=error.message==='Failed to fetch'||error.name==='TimeoutError'?'Сервис временно недоступен.':error.message}
    finally{reset()}
  });
})();
