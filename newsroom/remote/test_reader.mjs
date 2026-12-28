import assert from "node:assert/strict";
import test from "node:test";
import {createHandler} from "./supabase/functions/newsroom-authority-reader/handler.mjs";
const key="a".repeat(64), service="service-never-returned", url="https://abcdefghijklmnopqrst.supabase.co";
const env={TCT_NEWSROOM_READ_KEY:key,SUPABASE_URL:url,SUPABASE_SERVICE_ROLE_KEY:service};
const empty={version:1,head:"0".repeat(64),sequence:0,events:[]};
const request=(k=key,method="POST",body)=>new Request(url+"/functions/v1/newsroom-authority-reader",{method,headers:{"x-tct-newsroom-key":k},body});
test("authentication, method and body guards never reach SQL",async()=>{
  let calls=0;
  const handler=createHandler({getEnv:n=>env[n],fetcher:()=>{calls++;throw Error()}});
  assert.equal((await handler(request("b".repeat(64)))).status,401);
  assert.equal((await handler(request(key,"GET"))).status,405);
  assert.equal((await handler(request(key,"POST","evil"))).status,400);
  assert.equal(calls,0);
  const missing=createHandler({getEnv:()=>undefined,fetcher:()=>{calls++;}});
  assert.equal((await missing(request())).status,503);assert.equal(calls,0);
});
test("the sole outbound RPC is scoped, no cache or redirects",async()=>{
  const handler=createHandler({getEnv:n=>env[n],fetcher:async(u,opts)=>{
    assert.equal(String(u),url+"/rest/v1/rpc/tct_newsroom_engine_snapshot");
    assert.equal(opts.method,"POST");assert.equal(opts.headers.apikey,service);
    assert.equal(opts.redirect,"error");assert.equal(opts.body,"{}");
    return Response.json({...empty,extra:service});
  }});
  const result=await handler(request());
  assert.equal(result.status,200);assert.equal(result.headers.get("cache-control"),"no-store");
  assert.deepEqual(await result.json(),empty);
});
test("upstream errors and malformed data are generic",async()=>{
  for (const fetcher of [async()=>new Response(service,{status:500}),async()=>Response.json({head:service}),async()=>{throw Error(service)}]){
    const handler=createHandler({getEnv:n=>env[n],fetcher});
    const response=await handler(request());assert.equal(response.status,502);
    assert.equal((await response.text()).includes(service),false);
  }
});
