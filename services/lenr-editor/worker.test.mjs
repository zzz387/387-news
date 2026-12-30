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
