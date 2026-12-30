const SITE = 'https://387.su';
const PREFIX = '/api/lenr/';
const REPO = 'zzz387/387-news';
const ACTION = `https://api.github.com/repos/${REPO}/actions/workflows/lenr-monitor.yml/dispatches`;
const STATE = `https://raw.githubusercontent.com/${REPO}/refs/heads/lenr-data/state.json`;
const fields = ['url','original_title','title_ru','original_description','teaser_ru','source','source_display',
  'published_at','authors','language','doi','reference_id','type','categories','tags','alternatives'];
const operations = new Set(['publish','update','hide','restore','revert','merge','metadata','translate','proposal_review']);
const encoder = new TextEncoder();
const json = (body,status=200) => Response.json(body,{status,headers:{
  'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'
}});
const fail = (status,code) => Object.assign(new Error(code),{status,code});
const string = (value,max) => {
  if (typeof value !== 'string' || value.length > max) throw fail(400,'INVALID_TEXT');
  return value.trim();
};

export function publicURL(value) {
  const raw=string(value,2000);
  let link;
  try { link = new URL(raw); } catch { throw fail(400,'INVALID_PUBLIC_URL'); }
  const host=link.hostname;
  if (!['http:','https:'].includes(link.protocol) || link.username || link.password || link.port ||
      /[\s\\]/u.test(raw) || !host.includes('.') || /^\d+(?:\.\d+){3}$/.test(host) ||
      /\.(internal|local|localhost|lan|home|test|invalid|onion|arpa)\.?$/i.test(host)) {
    throw fail(400,'INVALID_PUBLIC_URL');
  }
  for (const key of Array.from(link.searchParams.keys())) {
    if (/^(token|access_token|key|api_key|apikey|signature|password|auth|sig|x-amz-|x-goog-|secret_)/i.test(key))
      throw fail(400,'PRIVATE_URL');
    if (/^(utm_|fbclid$|gclid$)/i.test(key)) link.searchParams.delete(key);
  }
  link.hash='';
  link.searchParams.sort();
  return link.href;
}
const encodeHex = value => Array.from(new Uint8Array(value), x=>x.toString(16).padStart(2,'0')).join('');

async function body(request,max=19000) {
  if (!request.headers.get('Content-Type')?.toLowerCase().startsWith('application/json')) throw fail(415,'JSON_REQUIRED');
  const reader=request.body?.getReader();
  if (!reader) throw fail(400,'BODY_REQUIRED');
  const decoder=new TextDecoder('utf-8',{fatal:true});
  let bytes=0,text='';
  try {
    for (;;) {
      const {done,value}=await reader.read();
      if (done) break;
      bytes+=value.byteLength;
      if (bytes>max) { await reader.cancel(); throw fail(413,'BODY_TOO_LARGE'); }
      text+=decoder.decode(value,{stream:true});
    }
    const value=JSON.parse(text+decoder.decode());
    if (!value || Array.isArray(value) || typeof value!=='object') throw fail(400,'OBJECT_REQUIRED');
    return value;
  } catch (error) {
    throw error.status ? error : fail(400,'INVALID_JSON');
  }
}

function sameOrigin(request) {
  if (request.headers.get('Origin')!==SITE) throw fail(403,'ORIGIN_REQUIRED');
}
function bytes64(value) {
  return Uint8Array.from(atob(value.replace(/-/g,'+').replace(/_/g,'/')), c=>c.charCodeAt(0));
}
async function authenticate(request,env) {
  if (!env.ACCESS_ISSUER || !env.ACCESS_AUDIENCE || !env.ADMIN_EMAILS) throw fail(503,'EDITOR_NOT_CONFIGURED');
  try {
    const token=request.headers.get('CF-Access-Jwt-Assertion') || '';
    if (token.length>12000) throw fail(401,'ADMIN_REQUIRED');
    const parts=token.split('.');
    if (parts.length!==3) throw fail(401,'ADMIN_REQUIRED');
    const decode=value=>JSON.parse(new TextDecoder().decode(bytes64(value)));
    const header=decode(parts[0]), claims=decode(parts[1]);
    const now=Math.floor(Date.now()/1000);
    const audience=Array.isArray(claims.aud)?claims.aud:[claims.aud];
    if (header.alg!=='RS256' || typeof header.kid!=='string' || claims.iss!==env.ACCESS_ISSUER ||
        !audience.includes(env.ACCESS_AUDIENCE) || !Number.isInteger(claims.exp) || claims.exp<=now ||
        (claims.nbf && claims.nbf>now) || typeof claims.email!=='string' ||
        !env.ADMIN_EMAILS.split(',').map(mail=>mail.trim().toLowerCase()).includes(claims.email.toLowerCase()))
      throw fail(401,'ADMIN_REQUIRED');
    const issuer=new URL(env.ACCESS_ISSUER);
    if (issuer.protocol!=='https:' || !issuer.hostname.endsWith('.cloudflareaccess.com')) throw fail(503,'EDITOR_NOT_CONFIGURED');
    const response=await fetch(issuer.origin+'/cdn-cgi/access/certs',{redirect:'error'});
    const {keys}=await response.json();
    const jwk=keys.find(key=>key.kid===header.kid && key.kty==='RSA');
    if (!jwk) throw fail(401,'ADMIN_REQUIRED');
    const key=await crypto.subtle.importKey('jwk',jwk,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);
    if (!await crypto.subtle.verify('RSASSA-PKCS1-v1_5',key,bytes64(parts[2]),encoder.encode(parts.slice(0,2).join('.'))))
      throw fail(401,'ADMIN_REQUIRED');
    return claims.email.toLowerCase();
  } catch (error) { throw error.status?error:fail(401,'ADMIN_REQUIRED'); }
}
async function authorizedBridge(request,env) {
  const declared=env.BRIDGE_SECRET;
  const supplied=request.headers.get('Authorization') || '';
  if (!declared || declared.length<32 || supplied.length>512) throw fail(403,'BRIDGE_AUTH_REQUIRED');
  const key=await crypto.subtle.importKey('raw',encoder.encode(declared),{name:'HMAC',hash:'SHA-256'},false,['sign','verify']);
  const tag=await crypto.subtle.sign('HMAC',key,encoder.encode('Bearer '+declared));
  if (!await crypto.subtle.verify('HMAC',key,tag,encoder.encode(supplied))) throw fail(403,'BRIDGE_AUTH_REQUIRED');
}

const setting=(db,key)=>db.prepare('SELECT value FROM settings WHERE key=?').bind(key).first('value');
async function rate(db,id,period,limit) {
  const now=Date.now();
  const bucket=id+':'+Math.floor(now/period);
  const accepted=await db.prepare(`INSERT INTO rate VALUES(?,?,1)
    ON CONFLICT(id) DO UPDATE SET count=count+1 WHERE count<? RETURNING count`)
    .bind(bucket,now+period*2,limit).first();
  if (!accepted) throw fail(429,'RATE_LIMIT');
}
async function published() {
  const response=await fetch(SITE+'/lenr/data/manifest.json',{redirect:'error'});
  if (!response.ok) throw fail(503,'PUBLIC_MANIFEST_UNAVAILABLE');
  return response.json();
}
async function state() {
  const response=await fetch(STATE,{redirect:'error',cache:'no-store'});
  if (!response.ok) throw fail(503,'STATE_UNAVAILABLE');
  return response.json();
}
const pickFields = row => Object.fromEntries(fields.map(key=>{
  let value=row[key]??null;
  if (key==='original_title') value=row.original_title||row.title||null;
  if (key==='published_at' && row.date_kind!=='discovery') value=row.published_at??row.date??null;
  if (key==='teaser_ru' && !Object.hasOwn(row,key)) value=row.description??null;
  return [key,value];
}));
async function card(id,row) {
  const value=pickFields(row);
  const locks=[...(row.editor_locks||[])].sort();
  const token=JSON.stringify([Object.values(value),locks,Boolean(row.editor_hidden)]);
  return {id,fields:value,locks,auto:row.editor_auto||{},date:row.date,hidden:Boolean(row.editor_hidden),
    manual:Boolean(row.editor_revision),method:row.editorial_method||'unknown',
    expected:encodeHex(await crypto.subtle.digest('SHA-256',encoder.encode(token)))};
}
async function dispatch(env) {
  if (!env.GH_DISPATCH_TOKEN) return;
  const now=Date.now();
  const lease=await env.DB.prepare(`UPDATE settings SET value=? WHERE key='lease' AND CAST(value AS INTEGER)<?
    AND EXISTS (SELECT 1 FROM operations WHERE status='queued' AND next_attempt<=?)
    RETURNING key`).bind(String(now+8*60_000),now,now).first();
  if (!lease) return;
  try {
    const result=await fetch(ACTION,{method:'POST',redirect:'error',headers:{
      Authorization:'Bearer '+env.GH_DISPATCH_TOKEN,'Content-Type':'application/json',
      Accept:'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'387-lenr-editor'
    },body:JSON.stringify({ref:'main',inputs:{manual_editor:true,publish_only:true}})});
    if (!result.ok) throw Error('DISPATCH_FAILED');
  } catch {
    // The persistent queue is retried after the bounded lease even if dispatch fails.
  }
}
async function enqueue(db,author,data) {
  if (!operations.has(data.operation)) throw fail(400,'INVALID_OPERATION');
  const id=crypto.randomUUID();
  await db.prepare(`INSERT INTO operations(id,author,proposal,created,kind,payload,comment)
    VALUES(?,?,?,?,?,?,?)`).bind(id,author,data.proposal||null,Date.now(),data.operation,
      JSON.stringify({...data,id}),string(data.comment||'',1000)).run();
  return id;
}
async function suggest(request,env,ctx) {
  sameOrigin(request);
  const payload=await body(request,3800);
  if (payload.website) throw fail(400,'FORM_VALIDATION_FAILED');
  const link=publicURL(payload.url);
  const comment=string(payload.comment||'',800);
  const ip=request.headers.get('CF-Connecting-IP');
  if (!ip || !env.BRIDGE_SECRET) throw fail(503,'SUGGESTIONS_NOT_CONFIGURED');
  const key=await crypto.subtle.importKey('raw',encoder.encode(env.BRIDGE_SECRET),{name:'HMAC',hash:'SHA-256'},false,['sign']);
  const actor=encodeHex(await crypto.subtle.sign('HMAC',key,encoder.encode(ip)));
  await rate(env.DB,'ip:'+actor,600_000,4);
  await rate(env.DB,'public',3600_000,48);
  const manifest=await published();
  const existing=manifest.entries.find(row=>{
    try {
      return (row.url && publicURL(row.url)===link) || (row.doi && publicURL('https://doi.org/'+row.doi).toLowerCase()===link.toLowerCase());
    } catch { return false; }
  });
  if (existing) return json({status:'duplicate',url:'/lenr/?id='+encodeURIComponent(existing.id)});
  const id=crypto.randomUUID();
  const added=await env.DB.prepare(`INSERT OR IGNORE INTO proposals(id,url,comment,created)
    SELECT ?,?,?,? WHERE (SELECT COUNT(*) FROM proposals WHERE status='pending')<2000 RETURNING id`)
    .bind(id,link,comment,Date.now()).first();
  if (!added) {
    const old=await env.DB.prepare('SELECT id FROM proposals WHERE url=?').bind(link).first();
    if (!old) throw fail(503,'SUGGESTION_QUEUE_FULL');
  }
  if (added && await setting(env.DB,'autopublish')==='1') {
    await enqueue(env.DB,'public-review',{operation:'proposal_review',url:link,proposal:id});
    ctx.waitUntil(dispatch(env));
  }
  return json({status:'received'},202);
}

async function listCards(env,params) {
  const snapshot=await state();
  const word=(params.get('q')||'').trim().toLowerCase().slice(0,200);
  const pager=Math.max(0,Math.min(500,Number.parseInt(params.get('page'),10)||0));
  const rows=Object.entries(snapshot.items).filter(([id,row])=>{
    const f=pickFields(row);
    if (word && ![id, ...Object.values(f)].flat().join(' ').toLowerCase().includes(word)) return false;
    const tests={
      source: row.source, theme:[...(row.tags||[]),...(row.categories||[])], language:row.language,
      type:row.type, method:row.editorial_method||'unknown', manual:row.editor_revision?'yes':'no',
      translation:row.title_ru?'yes':'no', abstract:(row.original_description||row.teaser_ru||row.description)?'yes':'no',
      status:row.editor_hidden?'hidden':'published'
    };
    for (const [field,actual] of Object.entries(tests)) {
      const expected=params.get(field);
      if (expected && !(Array.isArray(actual)?actual.includes(expected):actual===expected)) return false;
    }
    const when=row.date||'';
    return !(params.get('from') && when<params.get('from') || params.get('to') && when.slice(0,10)>params.get('to'));
  }).sort((a,b)=>(b[1].date||'').localeCompare(a[1].date||'') || a[0].localeCompare(b[0]));
  const size=20;
  return {total:rows.length,page:pager,rows:await Promise.all(rows.slice(pager*size,(pager+1)*size).map(([id,row])=>card(id,row)))};
}

async function editorStatus(db,id) {
  const row=await db.prepare('SELECT id,kind,status,result,created,next_attempt FROM operations WHERE id=?').bind(id).first();
  if (!row) throw fail(404,'UNKNOWN_OPERATION');
  row.result=row.result?JSON.parse(row.result):null;
  if (row.status==='saved') {
    try {
      const manifest=await published();
      const entry=manifest.entries.find(item=>item.id===row.result.record_id);
      const receipt=manifest.editor_receipts?.[id];
      if (receipt && (row.result.hidden?!entry:entry?.editor_revision===id)) row.status='published';
      else if (receipt && entry?.editor_revision && entry.editor_revision!==id) row.status='superseded';
      else if (Date.now()-row.created>20*60_000) row.status='delivery_error';
      else row.status='delivering';
    } catch { row.status='delivery_check_unavailable'; }
  }
  return row;
}
async function admin(request,env,ctx,path,params) {
  const editor=await authenticate(request,env);
  const db=env.DB;
  if (request.method==='GET') {
    if (path==='login') return Response.redirect(SITE+'/adm/#lenr-editor',303);
    if (path==='session') {
      const [{results},queue]=await Promise.all([
        db.prepare('SELECT kind,status,COUNT(*) AS count FROM operations GROUP BY kind,status').all(),
        db.prepare("SELECT COUNT(*) AS all_count,SUM(status='pending') AS pending FROM proposals").first()
      ]);
      return json({authenticated:true,autopublish:await setting(db,'autopublish')==='1',counts:results,proposals:queue});
    }
    if (path==='cards') return json(await listCards(env,params));
    if (path.startsWith('cards/')) {
      const id=path.slice(6), snapshot=await state();
      const row=Object.hasOwn(snapshot.items,id)?snapshot.items[id]:null;
      if (!row) throw fail(404,'UNKNOWN_RECORD');
      return json(await card(id,row));
    }
    if (path==='proposals') {
      const page=Math.max(0,Math.min(500,Number(params.get('page'))||0));
      const {results}=await db.prepare('SELECT * FROM proposals ORDER BY created DESC LIMIT 25 OFFSET ?').bind(page*25).all();
      return json(results.map(row=>({...row,result:row.result?JSON.parse(row.result):null})));
    }
    if (path==='history') {
      const linked=params.get('id')||'';
      const {results}=await db.prepare(`SELECT id,author,created,kind,status,result,prepared,comment FROM operations
        WHERE (?='' OR json_extract(result,'$.record_id')=?) AND status IN ('saved','duplicate','possible_duplicate','error')
        ORDER BY created DESC LIMIT 60`).bind(linked,linked).all();
      return json(results.map(row=>({...row,result:JSON.parse(row.result||'null'),prepared:JSON.parse(row.prepared||'null')})));
    }
    if (path==='drafts') {
      const {results}=await db.prepare('SELECT id,content,modified FROM drafts WHERE author=? ORDER BY modified DESC LIMIT 50').bind(editor).all();
      return json(results.map(row=>({...row,content:JSON.parse(row.content)})));
    }
    if (path.startsWith('operations/')) return json(await editorStatus(db,path.slice(11)));
  }
  if (request.method==='POST') {
    sameOrigin(request);
    const input=await body(request);
    if (path==='settings') {
      if (typeof input.autopublish!=='boolean') throw fail(400,'INVALID_SETTING');
      await db.prepare("UPDATE settings SET value=? WHERE key='autopublish'").bind(input.autopublish?'1':'0').run();
      return json({autopublish:input.autopublish});
    }
    if (path==='drafts') {
      const id=input.draft_id||crypto.randomUUID();
      if (!/^[\w-]{1,80}$/.test(id)) throw fail(400,'INVALID_ID');
      await db.prepare(`INSERT INTO drafts VALUES(?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET content=excluded.content,modified=excluded.modified WHERE author=excluded.author`)
        .bind(id,JSON.stringify(input),Date.now(),editor).run();
      return json({id,status:'saved'});
    }
    if (path==='proposals/reject') {
      await db.prepare("UPDATE proposals SET status='rejected' WHERE id=?").bind(string(input.id,80)).run();
      return json({status:'rejected'});
    }
    if (path==='operations') {
      if (input.url) input.url=publicURL(input.url);
      if (input.proposal) {
        const proposal=await db.prepare('SELECT url FROM proposals WHERE id=?').bind(string(input.proposal,80)).first();
        if (!proposal) throw fail(404,'UNKNOWN_PROPOSAL');
        if (input.operation==='metadata'||input.operation==='merge'||input.operation==='proposal_review') input.url=proposal.url;
      }
      if (input.operation==='revert') {
        const event=await db.prepare("SELECT prepared,result FROM operations WHERE id=? AND status='saved'")
          .bind(string(input.history_id,80)).first();
        if (!event) throw fail(404,'UNKNOWN_HISTORY');
        const prior=JSON.parse(event.prepared||'{}').before;
        const saved=JSON.parse(event.result||'{}');
        if (!prior || saved.record_id!==input.record_id) throw fail(409,'NO_PREVIOUS_REVISION');
        input.fields=prior.fields;
        input.hidden=prior.hidden;
        input.locks=Object.fromEntries(fields.map(key=>[key,prior.locks.includes(key)]));
      }
      if (input.operation==='translate') {
        if (!['title','abstract','both'].includes(input.selection)) throw fail(400,'INVALID_TRANSLATION_REQUEST');
        input.original_title=string(input.original_title||'',500);
        input.original_description=string(input.original_description||'',1600);
        if (input.selection!=='abstract' && !input.original_title || input.selection!=='title' && !input.original_description)
          throw fail(400,'INVALID_TRANSLATION_REQUEST');
      }
      delete input.verified_translation_fields;
      if (input.translation_from && input.fields) {
        const accepted=[];
        for (const field of ['title_ru','teaser_ru']) {
          const previewId=input.translation_from[field];
          if (typeof previewId!=='string') continue;
          const saved=await db.prepare("SELECT result FROM operations WHERE id=? AND kind='translate' AND status='preview'")
            .bind(previewId).first('result');
          const preview=JSON.parse(saved||'null');
          if (preview?.provider==='gemini' && preview.translation?.[field]===input.fields[field])
            accepted.push(field);
        }
        input.verified_translation_fields=accepted;
      }
      const id=await enqueue(db,editor,input);
      ctx.waitUntil(dispatch(env));
      return json({id,status:'queued'},202);
    }
  }
  throw fail(404,'UNKNOWN_ROUTE');
}

async function bridge(request,env,path) {
  await authorizedBridge(request,env);
  const db=env.DB;
  if (path==='pull' && request.method==='GET') {
    const {results}=await db.prepare(`SELECT payload,author FROM operations WHERE status='queued'
      AND next_attempt<=? ORDER BY CASE kind WHEN 'translate' THEN 1 ELSE 0 END, created LIMIT 8`).bind(Date.now()).all();
    const enabled=await setting(db,'autopublish')==='1';
    return json({commands:results.map(({payload,author})=>({...JSON.parse(payload),may_publish:author==='public-review'?enabled:true}))});
  }
  if (path==='translations' && request.method==='GET') {
    const {results}=await db.prepare(`SELECT payload FROM operations WHERE kind='translate' AND status='translation_wait'
      AND next_attempt<=? ORDER BY created LIMIT 3`).bind(Date.now()).all();
    return json({commands:results.map(({payload})=>{
      const {id,selection,original_title,original_description}=JSON.parse(payload);
      return {id,selection,original_title,original_description};
    })});
  }
  if (request.method==='POST' && ['prepare','ack'].includes(path)) {
    const data=await body(request,340000);
    if (!Array.isArray(data.results) || data.results.length>8) throw fail(400,'INVALID_RESULTS');
    const updates=[];
    for (const result of data.results) {
      if (typeof result.id!=='string') continue;
      if (path==='prepare') {
        if (result.before || result.after)
          updates.push(db.prepare('UPDATE operations SET prepared=COALESCE(prepared,?) WHERE id=? AND status=\'queued\'')
            .bind(JSON.stringify({before:result.before,after:result.after}),result.id));
      } else {
        const {before,after,...stored}=result;
        const payload=await db.prepare('SELECT proposal,kind FROM operations WHERE id=?').bind(result.id).first();
        if (!payload) continue;
        updates.push(db.prepare("UPDATE operations SET status=?,result=?,next_attempt=? WHERE id=? AND status IN ('queued','translation_wait')")
          .bind(result.status,JSON.stringify(stored),result.status==='translation_wait' && result.provider_attempt?Date.now()+86400_000:0,result.id));
        if (payload.proposal && payload.kind!=='translate') {
          const status=result.status==='saved'?(payload.kind==='merge'?'merged':'accepted'):
            result.status==='preview'?'review':result.status==='duplicate'?'duplicate':'needs_review';
          updates.push(db.prepare("UPDATE proposals SET status=?,result=? WHERE id=? AND status NOT IN ('rejected','merged','accepted')")
            .bind(status,JSON.stringify(stored),payload.proposal));
        }
      }
    }
    if (updates.length) await db.batch(updates);
    return json({ok:true});
  }
  throw fail(404,'UNKNOWN_ROUTE');
}

export default {
  async fetch(request,env,ctx) {
    try {
      const url=new URL(request.url);
      if (!url.pathname.startsWith(PREFIX)) throw fail(404,'UNKNOWN_ROUTE');
      if (!env.DB) throw fail(503,'EDITOR_NOT_CONFIGURED');
      const path=url.pathname.slice(PREFIX.length);
      if (path==='health' && request.method==='GET') return json({suggestions:Boolean(env.BRIDGE_SECRET && env.GH_DISPATCH_TOKEN)});
      if (path==='suggest' && request.method==='POST') return await suggest(request,env,ctx);
      if (path.startsWith('admin/')) return await admin(request,env,ctx,path.slice(6),url.searchParams);
      if (path.startsWith('bridge/')) return await bridge(request,env,path.slice(7));
      throw fail(404,'UNKNOWN_ROUTE');
    } catch (error) {
      return json({error:error.code||'EDITOR_UNAVAILABLE'},error.status||503);
    }
  },
  async scheduled(event,env,ctx) {
    ctx.waitUntil(Promise.all([dispatch(env),env.DB.prepare('DELETE FROM rate WHERE expires<?').bind(Date.now()).run()]));
  }
};
