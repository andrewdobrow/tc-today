// The engine gets only this random, dedicated read key, never the service-role key.
const KEY = /^[0-9a-f]{64}$/;
const MAX = 32 * 1024 * 1024;
function equal(a,b) {
  if (!KEY.test(a ?? "") || !KEY.test(b ?? "")) return false;
  let d=0;
  for(let i=0;i<64;i++) d |= a.charCodeAt(i)^b.charCodeAt(i);
  return d===0;
}
function reply(status,body) {
  return new Response(JSON.stringify(body), {status,headers:{"content-type":"application/json","cache-control":"no-store","x-content-type-options":"nosniff"}});
}
export function createHandler({getEnv,fetcher}) {
  return async function(req) {
    if(req.method!=="POST") return reply(405,{error:"method_not_allowed"});
    const secret=getEnv("TCT_NEWSROOM_READ_KEY"), url=getEnv("SUPABASE_URL"), service=getEnv("SUPABASE_SERVICE_ROLE_KEY");
    if(!KEY.test(secret??"") || !url || !service) return reply(503,{error:"unavailable"});
    if(!equal(req.headers.get("x-tct-newsroom-key"),secret)) return reply(401,{error:"unauthorized"});
    // No input, no arbitrary endpoint, no redirects, no writes.
    if(req.body!==null) return reply(400,{error:"unexpected_body"});
    try {
      const base=new URL(url);
      if(base.protocol!=="https:" || base.username || base.password ||
          base.pathname!=="/" || base.search || base.hash || !/^[a-z0-9]{20}\.supabase\.co$/.test(base.hostname) || base.port)
        return reply(503,{error:"unavailable"});
      const result=await fetcher(new URL("/rest/v1/rpc/tct_newsroom_engine_snapshot",base),{
        method:"POST",headers:{apikey:service,authorization:"Bearer "+service,"content-type":"application/json"},
        body:"{}",redirect:"error",signal:AbortSignal.timeout(20000)
      });
      if(!result.ok || !result.body) return reply(502,{error:"unavailable"});
      const reader=result.body.getReader(), chunks=[];let size=0;
      for(;;) {
        const {done,value}=await reader.read();if(done)break;
        size+=value.byteLength;
        if(size>MAX){await reader.cancel();return reply(502,{error:"unavailable"});}
        chunks.push(value);
      }
      const bytes=new Uint8Array(size);let offset=0;
      for(const chunk of chunks){bytes.set(chunk,offset);offset+=chunk.byteLength;}
      const body=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
      if(body?.version!==1 || !KEY.test(body.head??"") || !Array.isArray(body.events) ||
         !Number.isSafeInteger(body.sequence) || body.sequence!==body.events.length)
        return reply(502,{error:"unavailable"});
      // Return only the scoped RPC response; never echo upstream errors or headers.
      return reply(200,{version:body.version,head:body.head,sequence:body.sequence,events:body.events});
    } catch { return reply(502,{error:"unavailable"}); }
  };
}
