import asyncio,json,os,sys,time,base64,glob
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def main():
    env=dict(os.environ)
    params=StdioServerParameters(command=sys.executable,args=["/repo/server.py"],env=env,cwd="/work")
    async with stdio_client(params,errlog=open("/io/server.log","a")) as (r,w):
        async with ClientSession(r,w) as s:
            init=await s.initialize()
            open("/io/init.json","w").write(init.model_dump_json(indent=1))
            open("/io/ready","w").write("1")
            while True:
                for f in sorted(glob.glob("/io/*.req")):
                    q=json.load(open(f)); os.remove(f); t=time.time(); out={"calls":[]}
                    for c in q:
                        t=time.time()
                        try:
                            if c["tool"]=="__list__":
                                l=await s.list_tools(); o={"tools":[x.model_dump() for x in l.tools]}
                            elif c["tool"]=="__prompts__":
                                l=await s.list_prompts(); o={"text":"\n".join(f"{x.name}: {x.description} {[a.name for a in x.arguments or []]}" for x in l.prompts)}
                            elif c["tool"]=="__prompt__":
                                l=await s.get_prompt(c["args"]["name"],c["args"].get("arguments",{})); o={"text":"\n".join(m.content.text for m in l.messages)}
                            else:
                                res=await asyncio.wait_for(s.call_tool(c["tool"],c.get("args",{})),c.get("timeout",900))
                                txt=[];
                                for i,b in enumerate(res.content):
                                    if b.type=="text": txt.append(b.text)
                                    elif b.type=="image":
                                        n=f"/io/{os.path.basename(f)[:-4]}_{i}.png"; open(n,"wb").write(base64.b64decode(b.data)); txt.append(f"[image {n}]")
                                    else: txt.append(b.type)
                                o={"isError":res.isError,"text":"\n".join(txt)}
                        except Exception as e: o={"exc":repr(e)}
                        o["s"]=round(time.time()-t,2); o["tool"]=c["tool"]; out["calls"].append(o)
                    open(f[:-4]+".tmp","w").write(json.dumps(out)); os.rename(f[:-4]+".tmp",f[:-4]+".res")
                await asyncio.sleep(.05)
asyncio.run(main())
