// The initial private suggestion queue. No GitHub write permissions, no URL
// fetching and no direct publication endpoint. Fail closed unless configured.
const encoder = new TextEncoder();
const decoder = new TextDecoder();
const MAX_BODY = 8192;
const headers = {'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store',
  'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'};
class HttpError extends Error {
  constructor(status, code) { super(code); this.status=status; }
}
const json = (body,status=200,extra={}) => new Response(JSON.stringify(body),{status,headers:{...headers,...extra}});
function fail(status,code) { throw new HttpError(status,code); }

export function normalizeUrl(raw) {
  if(typeof raw!=='string'||raw.length>2048||/[\s\\\x00-\x1f]/.test(raw)) fail(400,'UNSAFE_URL');
  let u; try{u=new URL(raw)}catch{fail(400,'UNSAFE_URL')}
  if(u.protocol!=='https:'||u.username||u.password||u.port||!u.hostname.includes('.')||
      /^\d+(?:\.\d+){3}$/.test(u.hostname)||u.hostname.startsWith('[')||
      /(?:\.local|\.localhost|\.internal|\.lan|\.home\.arpa|\.onion)\.?$/i.test(u.hostname)) fail(400,'UNSAFE_URL');
  for(const key of [...u.searchParams.keys()]){
    const k=key.toLowerCase();
    if(/^(token|access_token|key|api_key|apikey|signature|password|auth|sig)$|^(x-amz-|x-goog-|secret_)/.test(k))fail(400,'UNSAFE_URL');
    if(k.startsWith('utm_')||k==='fbclid'||k==='gclid')u.searchParams.delete(key);
  }
  u.hash='';return u.href;
}
async function body(req){
  if(!(req.headers.get('content-type')||'').toLowerCase().startsWith('application/json'))fail(415,'JSON_REQUIRED');
  if(Number(req.headers.get('content-length')||0)>MAX_BODY)fail(413,'BODY_TOO_LARGE');
  const reader=req.body?.getReader();if(!reader)fail(400,'BODY_REQUIRED');
  let bytes=0, chunks=[];
  while(true){const {done,value}=await reader.read();if(done)break;
    bytes+=value.length;if(bytes>MAX_BODY){await reader.cancel();fail(413,'BODY_TOO_LARGE')}chunks.push(value);}
  let str='';try{const arr=new Uint8Array(bytes);let offset=0;for(const c of chunks){arr.set(c,offset);offset+=c.length}
    str=new TextDecoder('utf-8',{fatal:true}).decode(arr);const obj=JSON.parse(str);
    if(!obj||typeof obj!=='object'||Array.isArray(obj))fail(400,'INVALID_JSON');return obj;
  }catch{fail(400,'INVALID_JSON')}
}
function b64(v) {
  if(typeof v!=='string'||!/^[A-Za-z0-9_-]+$/.test(v))fail(403,'FORBIDDEN');
  return Uint8Array.from(atob(v.replaceAll('-','+').replaceAll('_','/')), x=>x.charCodeAt(0));
}
let cache={issuer:'',until:0,keys:[]};
async function accessKeys(issuer,kid){
  if(cache.issuer===issuer&&cache.until>Date.now()&&cache.keys.some(k=>k.kid===kid))return cache.keys;
  const r=await fetch(issuer+'/cdn-cgi/access/certs',{redirect:'error',signal:AbortSignal.timeout(4000)});
  if(!r.ok)fail(403,'FORBIDDEN');
  const data=await r.json();if(!Array.isArray(data.keys))fail(403,'FORBIDDEN');
  cache={issuer,until:Date.now()+300000,keys:data.keys};return cache.keys;
}
export async function administrator(req,env,keys=accessKeys){
  const token=req.headers.get('cf-access-jwt-assertion')||'';
  if(!/^https:\/\/[a-z0-9-]+\.cloudflareaccess\.com$/.test(env.ACCESS_ISSUER||'')||
    !env.ACCESS_AUD||env.ACCESS_AUD==='REPLACE'||!env.ADMIN_EMAILS||token.length>12000)fail(403,'FORBIDDEN');
  const chunks=token.split('.');if(chunks.length!==3)fail(403,'FORBIDDEN');
  try{
    const h=JSON.parse(decoder.decode(b64(chunks[0]))),p=JSON.parse(decoder.decode(b64(chunks[1])));
    const now=Math.floor(Date.now()/1000);
    if(h.alg!=='RS256'||typeof h.kid!=='string'||p.iss!==env.ACCESS_ISSUER||
      !Array.isArray(p.aud)||!p.aud.includes(env.ACCESS_AUD)||!Number.isFinite(p.exp)||p.exp<=now||
      (p.nbf!==undefined&&(!Number.isFinite(p.nbf)||p.nbf>now+5))||
      typeof p.email!=='string'||!env.ADMIN_EMAILS.split(',').map(e=>e.trim().toLowerCase()).includes(p.email.toLowerCase()))fail(403,'FORBIDDEN');
    const key=(await keys(env.ACCESS_ISSUER,h.kid)).find(k=>k.kid===h.kid&&k.kty==='RSA');
    if(!key)fail(403,'FORBIDDEN');
    const cryptoKey=await crypto.subtle.importKey('jwk',key,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);
    if(!await crypto.subtle.verify('RSASSA-PKCS1-v1_5',cryptoKey,b64(chunks[2]),encoder.encode(chunks[0]+'.'+chunks[1])))fail(403,'FORBIDDEN');
    return p.email.toLowerCase();
  }catch{fail(403,'FORBIDDEN')}
}
async function limit(env,key,max,expires){
  const result=await env.DB.prepare('INSERT INTO rate_buckets(key,count,expires) VALUES (?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1 WHERE count<? RETURNING count')
    .bind(key,expires,max).first();
  if(!result)fail(429,'RATE_LIMIT');
}
async function hashIP(secret,ip,bucket){
  const key=await crypto.subtle.importKey('raw',encoder.encode(secret),{name:'HMAC',hash:'SHA-256'},false,['sign']);
  return Array.from(new Uint8Array(await crypto.subtle.sign('HMAC',key,encoder.encode(bucket+'|'+ip))),x=>x.toString(16).padStart(2,'0')).join('');
}
async function suggest(req,env){
  if(env.PUBLIC_ENABLED!=='true'||!env.TURNSTILE_SECRET||!env.RATE_SECRET)fail(503,'NOT_CONFIGURED');
  if(req.headers.get('origin')!==env.PUBLIC_ORIGIN)fail(403,'FORBIDDEN');
  const input=await body(req);
  if(Object.keys(input).some(k=>!['url','comment','token'].includes(k)))fail(400,'INVALID_FIELD');
  const url=normalizeUrl(input.url);
  const comment=input.comment??'';
  if(typeof comment!=='string'||comment.length>1000||/[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(comment)||
    typeof input.token!=='string'||input.token.length>2048||!input.token)fail(400,'INVALID_FIELD');
  const ip=req.headers.get('cf-connecting-ip');if(!ip)fail(403,'FORBIDDEN');
  const now=Date.now(),bucket=Math.floor(now/3600000),expire=(bucket+2)*3600000;
  await limit(env,'ip:'+await hashIP(env.RATE_SECRET,ip,bucket),5,expire);
  await limit(env,'all:'+bucket,200,expire);
  const result=await fetch('https://challenges.cloudflare.com/turnstile/v0/siteverify',
    {method:'POST',body:new URLSearchParams({secret:env.TURNSTILE_SECRET,response:input.token,remoteip:ip}),
      redirect:'error',signal:AbortSignal.timeout(5000)});
  if(!result.ok)fail(503,'VERIFICATION_UNAVAILABLE');
  const check=await result.json();
  if(check.success!==true||check.hostname!==new URL(env.PUBLIC_ORIGIN).hostname||check.action!=='lenr_suggest')fail(400,'CHALLENGE_FAILED');
  const id=crypto.randomUUID();
  await env.DB.prepare("INSERT INTO suggestions(id,url,comment,created_at) VALUES (?,?,?,?) ON CONFLICT(url) DO NOTHING")
    .bind(id,url,comment.trim(),now).run();
  // Same public response for a repeated suggestion; never disclose stored comments.
  return {message:'Спасибо. Материал передан на обработку'};
}
const ADMIN_HTML = `<!doctype html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
<title>Предложенные материалы · LENR</title>
<style>body{font:16px/1.5 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#20242b}h1{font-size:1.75rem}button,select{font:inherit;padding:.45rem .7rem}button{cursor:pointer}article{border-top:1px solid #ddd;padding:1rem 0}article p{overflow-wrap:anywhere;white-space:pre-wrap}a{overflow-wrap:anywhere;color:#225c88}nav{display:flex;gap:.5rem;flex-wrap:wrap;align-items:center}time{font-size:.875rem;color:#555}</style></head>
<body><main><a href="https://387.su/adm/">← Диагностика 387 News</a>
<h1>Предложенные материалы LENR</h1>
<nav><label>Статус <select id="status"><option value="pending">Ожидают обработки</option><option value="rejected">Отклонены</option></select></label>
<button id="prev" disabled>←</button><button id="next" disabled>→</button></nav>
<p id="message" role="status"></p><section id="rows"></section></main>
<script type="module" src="/admin/suggestions.mjs"></script></body></html>`;
const ADMIN_JS = `let page=1;const rows=document.getElementById('rows'),message=document.getElementById('message'),status=document.getElementById('status'),prev=document.getElementById('prev'),next=document.getElementById('next');
const text=(tag,value)=>{const el=document.createElement(tag);el.textContent=value;return el};
async function load(){message.textContent='Загрузка…';rows.replaceChildren();prev.disabled=true;next.disabled=true;
 try{const response=await fetch('/api/admin/suggestions?status='+encodeURIComponent(status.value)+'&page='+page,{cache:'no-store'});
 if(!response.ok)throw Error('Не удалось получить предложения: '+response.status);const data=await response.json();
 message.textContent=data.items.length?'Страница '+page:'Предложений нет';prev.disabled=page===1;next.disabled=data.items.length<50;
 for(const item of data.items){const el=document.createElement('article'),a=text('a',item.url);a.href=item.url;a.target='_blank';a.rel='noopener noreferrer';
 el.append(a,text('p',item.comment||'Без комментария'),text('time',new Date(item.created_at).toLocaleString('ru-RU')));
 const button=text('button',item.status==='pending'?'Отклонить':'Вернуть в очередь');
 button.addEventListener('click',async()=>{button.disabled=true;try{const r=await fetch('/api/admin/suggestions/'+encodeURIComponent(item.id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({status:item.status==='pending'?'rejected':'pending'})});
 if(!r.ok)throw Error('Ошибка сохранения: '+r.status);await load()}catch(e){message.textContent=e.message;button.disabled=false}});
 el.append(document.createElement('br'),button);rows.append(el)}
 }catch(e){message.textContent=e.message}}
 status.onchange=()=>{page=1;load()};prev.onclick=()=>{if(page>1){page--;load()}};next.onclick=()=>{page++;load()};load();`;
const cors = env => ({'Access-Control-Allow-Origin':env.PUBLIC_ORIGIN,'Vary':'Origin',
  'Access-Control-Allow-Methods':'POST, OPTIONS','Access-Control-Allow-Headers':'Content-Type'});
export default {
  async fetch(req,env){
    const u=new URL(req.url);
    const isPublic=u.pathname==='/api/suggest';
    const extra=isPublic&&req.headers.get('origin')===env.PUBLIC_ORIGIN?cors(env):{};
    try{
      if(isPublic&&req.method==='OPTIONS'){
        if(!Object.keys(extra).length)fail(403,'FORBIDDEN');
        return new Response(null,{status:204,headers:{...extra,'Cache-Control':'no-store'}});
      }
      if(isPublic&&req.method==='POST')return json(await suggest(req,env),202,extra);
      if((u.pathname==='/admin/'||u.pathname==='/admin/suggestions.mjs')&&req.method==='GET'){
        await administrator(req,env);
        const html=u.pathname==='/admin/';
        return new Response(html?ADMIN_HTML:ADMIN_JS,{headers:{...headers,
          'Content-Type':html?'text/html; charset=utf-8':'text/javascript; charset=utf-8',
          'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"}});
      }
      if(u.pathname==='/api/admin/suggestions'&&req.method==='GET'){
        await administrator(req,env);
        const status=u.searchParams.get('status')||'pending';
        if(!['pending','rejected'].includes(status))fail(400,'INVALID_STATUS');
        const page=Number(u.searchParams.get('page')||1);
        if(!Number.isInteger(page)||page<1||page>10000)fail(400,'INVALID_PAGE');
        const rows=await env.DB.prepare('SELECT id,url,comment,created_at,status,reviewed_at FROM suggestions WHERE status=? ORDER BY created_at DESC,id LIMIT 50 OFFSET ?')
          .bind(status,(page-1)*50).all();
        return json({items:rows.results,page});
      }
      if(/^\/api\/admin\/suggestions\/[a-f0-9-]{36}$/.test(u.pathname)&&req.method==='POST'){
        const actor=await administrator(req,env);
        // Same-origin only; no admin CORS and no browser write via cross-site form.
        if(req.headers.get('origin')!==u.origin)fail(403,'FORBIDDEN');
        const input=await body(req);
        if(Object.keys(input).length!==1||!['pending','rejected'].includes(input.status))fail(400,'INVALID_STATUS');
        const result=await env.DB.prepare('UPDATE suggestions SET status=?,reviewed_at=?,reviewed_by=? WHERE id=?')
          .bind(input.status,Date.now(),actor,u.pathname.split('/').pop()).run();
        if(result.meta.changes!==1)fail(404,'NOT_FOUND');
        return json({status:input.status});
      }
      return json({error:'NOT_FOUND'},404,extra);
    }catch(error){return json({error:error instanceof HttpError?error.message:'SERVICE_UNAVAILABLE'},error instanceof HttpError?error.status:503,extra)}
  },
  async scheduled(_event,env){await env.DB.prepare('DELETE FROM rate_buckets WHERE expires<?').bind(Date.now()).run()}
};
