import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {DatabaseSync} from 'node:sqlite';
import {test} from 'node:test';
import worker,{publicURL} from './worker.mjs';

const origin='https://387.su';
const secret='local-test-secret-only-0123456789012345';
const makeRequest=(path,{method='GET',value,headers={}}={})=>new Request(origin+'/api/lenr/'+path,{
  method,headers:{Origin:origin,'Content-Type':'application/json','CF-Connecting-IP':'192.0.2.4',...headers},
  body:value===undefined?undefined:JSON.stringify(value),
});
function database() {
  const sqlite=new DatabaseSync(':memory:');
  sqlite.exec(readFileSync(new URL('./schema.sql',import.meta.url),'utf8'));
  const wrap=(query,parameters=[])=>({
    bind:(...values)=>wrap(query,values),
    first:(key)=>{const row=sqlite.prepare(query).get(...parameters);return key?row?.[key]:row;},
    all:()=>({results:sqlite.prepare(query).all(...parameters)}),
    run:()=>sqlite.prepare(query).run(...parameters)
  });
  return {prepare:wrap,batch:async updates=>updates.map(update=>update.run()),sqlite};
}
const ctx={waitUntil(){}};

test('private URLs and embedded credentials are refused',()=>{
  for (const url of ['https://127.1/a','https://[::1]/','https://test.local/','https://user:pass@example.org/',
    'https://example.org/a?access_token=123','file:///etc/hosts']) assert.throws(()=>publicURL(url));
  assert.equal(publicURL('https://Example.org/a?utm_source=x&z=2#link'),'https://example.org/a?z=2');
});

test('public intake checks published URLs, deduplicates and throttles persistent suggestions',async()=>{
  const db=database();
  const original=globalThis.fetch;
  globalThis.fetch=async url=>{
    assert.equal(url,origin+'/lenr/data/manifest.json');
    return Response.json({entries:[{id:'already-public',url:'https://example.org/existing'}]});
  };
  try {
    const env={DB:db,BRIDGE_SECRET:secret};
    const suggest=(url)=>worker.fetch(makeRequest('suggest',{method:'POST',value:{url,comment:'<script>Inert text</script>'}}),env,ctx);
    assert.deepEqual(await (await suggest('https://example.org/existing#x')).json(),
      {status:'duplicate',url:'/lenr/?id=already-public'});
    assert.equal((await suggest('https://example.org/new')).status,202);
    assert.equal((await suggest('https://example.org/new')).status,202);
    assert.equal((await suggest('https://example.org/another')).status,202);
    assert.equal((await suggest('https://example.org/fifth')).status,429);
    assert.equal(db.sqlite.prepare('SELECT count(*) AS n FROM proposals').get().n,2);
    assert.equal(db.sqlite.prepare('SELECT count(*) AS n FROM operations').get().n,0);
  } finally {globalThis.fetch=original;}
});

test('rejects unauthorized admin writes and bridge calls',async()=>{
  const db=database();
  const env={DB:db,BRIDGE_SECRET:secret,ACCESS_ISSUER:'https://example.cloudflareaccess.com',
    ACCESS_AUDIENCE:'test-only',ADMIN_EMAILS:'editor@example.org'};
  const write=await worker.fetch(makeRequest('admin/operations',{method:'POST',value:{operation:'publish'}}),env,ctx);
  assert.equal(write.status,401);
  assert.equal((await worker.fetch(makeRequest('bridge/pull'),env,ctx)).status,403);
  const bridge=await worker.fetch(makeRequest('bridge/pull',{headers:{Authorization:'Bearer '+secret}}),env,ctx);
  assert.deepEqual(await bridge.json(),{commands:[]});
  assert.equal(db.sqlite.prepare('SELECT count(*) AS n FROM operations').get().n,0);
});

test('authorized update goes through SQLite and the real LENR writer, then waits for the receipt',async()=>{
  const {spawnSync}=await import('node:child_process');
  const {mkdtempSync,writeFileSync,rmSync}=await import('node:fs');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const db=database();
  const issuer='https://edition.cloudflareaccess.com';
  const env={DB:db,BRIDGE_SECRET:secret,ACCESS_ISSUER:issuer,ACCESS_AUDIENCE:'editor-test',ADMIN_EMAILS:'editor@example.org'};
  const key=await crypto.subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,
    publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);
  const jwk=await crypto.subtle.exportKey('jwk',key.publicKey);
  const encode=data=>Buffer.from(JSON.stringify(data)).toString('base64url');
  const tokenData=encode({alg:'RS256',kid:'test'})+'.'+encode({iss:issuer,aud:['editor-test'],
    email:'editor@example.org',exp:Math.floor(Date.now()/1000)+120});
  const signature=await crypto.subtle.sign('RSASSA-PKCS1-v1_5',key.privateKey,new TextEncoder().encode(tokenData));
  const adminHeader={'CF-Access-Jwt-Assertion':tokenData+'.'+Buffer.from(signature).toString('base64url')};
  const actionHeader={Authorization:'Bearer '+secret};
  let current={items:{card:{id:'card',title:'Cold fusion experiment title',original_title:'Cold fusion experiment title',
    source:'TEST',date:'2025-03-01',url:'https://example.org/study',description:''}}};
  let manifest={entries:[{id:'card'}]};
  const original=globalThis.fetch;
  globalThis.fetch=async url=>{
    if (url===issuer+'/cdn-cgi/access/certs') return Response.json({keys:[{...jwk,kid:'test'}]});
    if (url.startsWith('https://raw.githubusercontent.com/')) return Response.json(current);
    if (url===origin+'/lenr/data/manifest.json') return Response.json(manifest);
    throw Error('Unexpected request');
  };
  const dbroot=mkdtempSync(join(tmpdir(),'lenr-editor-test-'));
  try {
    const view=await worker.fetch(makeRequest('admin/cards/card',{headers:adminHeader}),env,ctx);
    assert.equal(view.status,200);
    const card=await view.json();
    const update=await worker.fetch(makeRequest('admin/operations',{method:'POST',headers:adminHeader,
      value:{operation:'update',record_id:'card',expected:card.expected,fields:{title_ru:'Редакция заголовка'},
        comment:'Private editor note'}}),env,ctx);
    assert.equal(update.status,202);
    const {id}=await update.json();
    const intake=await worker.fetch(makeRequest('bridge/pull',{headers:actionHeader}),env,ctx);
    const {commands}=await intake.json();
    const paths=['state.json','results.json','commands.json'].map(name=>join(dbroot,name));
    writeFileSync(paths[0],JSON.stringify(current));
    writeFileSync(paths[2],JSON.stringify(commands));
    const local=spawnSync('python',['-m','scripts.lenr.manual_editor',paths[0],paths[1],'--commands',paths[2]],{encoding:'utf8'});
    assert.equal(local.status,0,local.stderr);
    const results=JSON.parse(readFileSync(paths[1],'utf8'));
    assert.equal(results[0].status,'saved');
    current=JSON.parse(readFileSync(paths[0],'utf8'));
    assert.equal(current.items.card.title,'Редакция заголовка');
    assert.equal(current.items.card.date,'2025-03-01');
    assert.ok(current.items.card.editor_locks.includes('title_ru'));
    assert.ok(!JSON.stringify(current).includes('Private editor note'));
    for (const step of ['prepare','ack']) {
      const confirmed=await worker.fetch(makeRequest('bridge/'+step,{headers:actionHeader,
        method:'POST',value:{results}}),env,ctx);
      assert.equal(confirmed.status,200);
    }
    const getStatus=async()=>await (await worker.fetch(makeRequest('admin/operations/'+id,{headers:adminHeader}),env,ctx)).json();
    assert.equal((await getStatus()).status,'delivering');
    manifest={entries:[{id:'card',editor_revision:id}],editor_receipts:current.editor_receipts};
    assert.equal((await getStatus()).status,'published');
    const history=await worker.fetch(makeRequest('admin/history?id=card',{headers:adminHeader}),env,ctx);
    const [event]=await history.json();
    assert.equal(event.comment,'Private editor note');
    assert.equal(event.prepared.before.fields.original_title,'Cold fusion experiment title');
  } finally {globalThis.fetch=original;rmSync(dbroot,{recursive:true,force:true});}
});
