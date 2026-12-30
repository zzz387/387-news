import test from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import worker,{normalizeUrl,administrator} from './worker.mjs';

function db(){
  const raw=new DatabaseSync(':memory:');
  raw.exec(readFileSync(new URL('./schema.sql',import.meta.url),'utf8'));
  return {raw,prepare(sql){const stmt=raw.prepare(sql);return {bind(...params){return {
    first:async()=>stmt.get(...params),run:async()=>({meta:{changes:stmt.run(...params).changes}}),
    all:async()=>({results:stmt.all(...params)})}}}}};
}
const origin='https://387.su';
const config={PUBLIC_ORIGIN:origin,PUBLIC_ENABLED:'true',TURNSTILE_SECRET:'mock',RATE_SECRET:'test',
  ACCESS_ISSUER:'https://test.cloudflareaccess.com',ACCESS_AUD:'audience',ADMIN_EMAILS:'admin@example.org'};
function req(body,ip='192.0.2.1',src=origin){return new Request('https://worker.example.org/api/suggest',{
  method:'POST',headers:{origin:src,'content-type':'application/json','cf-connecting-ip':ip},body:JSON.stringify(body)})}
test('URL safety and canonicalization',()=>{
  assert.equal(normalizeUrl('https://example.org/a?utm_source=x#fragment'),'https://example.org/a');
  for(const u of ['http://example.org','https://127.1/a','https://example.internal/a','https://a.local./',
    'https://a:b@example.org','https://example.org/?token=x','file:///etc/passwd'])assert.throws(()=>normalizeUrl(u),/UNSAFE_URL/);
});
test('public queue, duplicate, origin, rate limit, private comment',async()=>{
  const database=db();const env={...config,DB:database};
  const real=globalThis.fetch;
  globalThis.fetch=async (url)=>{assert.equal(url,'https://challenges.cloudflare.com/turnstile/v0/siteverify');
    return Response.json({success:true,hostname:'387.su',action:'lenr_suggest'})};
  try{
    const first=await worker.fetch(req({url:'https://example.org/a',comment:'private',token:'abc'}),env);
    assert.equal(first.status,202);assert.equal((await first.json()).message,'Спасибо. Материал передан на обработку');
    assert.equal((await worker.fetch(req({url:'https://example.org/a#fragment',comment:'other',token:'abc'}),env)).status,202);
    assert.equal(database.raw.prepare('select count(*) n from suggestions').get().n,1);
    assert.equal(database.raw.prepare('select comment from suggestions').get().comment,'private');
    assert.equal((await worker.fetch(req({url:'https://example.org/a',token:'x'},'192.0.2.1','https://evil.example'),env)).status,403);
    for(let i=0;i<3;i++)assert.equal((await worker.fetch(req({url:'https://example.org/'+i,token:'abc'}),env)).status,202);
    assert.equal((await worker.fetch(req({url:'https://example.org/overflow',token:'abc'}),env)).status,429);
    assert.equal((await worker.fetch(new Request('https://worker.example.org/api/admin/suggestions'),env)).status,403);
    assert.equal((await worker.fetch(req({url:'https://example.org/a',token:'x'}),{...env,PUBLIC_ENABLED:'false'})).status,503);
  }finally{globalThis.fetch=real}
});
test('Access requires valid signature, audience, issuer and user',async()=>{
  const pair=await crypto.subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,
    publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);
  const jwk=await crypto.subtle.exportKey('jwk',pair.publicKey);jwk.kid='test';
  const jwks=async()=>[jwk];
  const b64=x=>Buffer.from(JSON.stringify(x)).toString('base64url');
  async function token(overrides){
    const head=b64({alg:'RS256',kid:'test'});
    const body=b64({iss:config.ACCESS_ISSUER,aud:[config.ACCESS_AUD],email:'admin@example.org',exp:Math.floor(Date.now()/1000)+60,...overrides});
    const sig=Buffer.from(await crypto.subtle.sign('RSASSA-PKCS1-v1_5',pair.privateKey,new TextEncoder().encode(head+'.'+body))).toString('base64url');
    return head+'.'+body+'.'+sig;
  }
  const request=t=>new Request('https://worker.example.org/api/admin/suggestions',{headers:{'cf-access-jwt-assertion':t}});
  assert.equal(await administrator(request(await token({})),config,jwks),'admin@example.org');
  for(const overrides of [{aud:['wrong']},{iss:'https://other.cloudflareaccess.com'},{email:'attacker@example.org'},{exp:1}]){
    await assert.rejects(administrator(request(await token(overrides)),config,jwks),/FORBIDDEN/);
  }
  const parts=(await token({})).split('.');parts[2]='AAAA';
  await assert.rejects(administrator(request(parts.join('.')),config,jwks),/FORBIDDEN/);
});
