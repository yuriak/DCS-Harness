"use strict";
const $=id=>document.getElementById(id), headers={"X-Panel":document.querySelector('meta[name=panel]').content};
let cursor="",state={},delay=1600,timer,live=false;
const node=(parent,tag,text)=>{const n=document.createElement(tag);n.textContent=text;parent.append(n);return n};
const show=(parent,value)=>node(parent,"pre",JSON.stringify(value,null,2));
function button(parent,text,run){const b=node(parent,"button",text);b.onclick=run;b.disabled=!live}
function activity(){
  const list=$("activity");list.replaceChildren();
  for(const r of state.activity||[]){
    if(![r.source,r.owner].join(" ").toLowerCase().includes($("filter").value.toLowerCase()))continue;
    const row=node(list,"details","");node(row,"summary",[r.source,r.action||r.event_type||r.operation,r.effect,r.owner].filter(Boolean).join(" · "));show(row,r)
  }
}
function render(){
  const s=state.session,a=state.agent;
  $("mission").textContent=s.mission||"无任务 · No mission";
  $("summary").textContent=["自动化 Automation "+s.mode,s.reachable?"ONLINE":"UNKNOWN","EPOCH "+(s.session_epoch||"—"),"T+"+(s.mission_time??"—"),"模拟 Simulation "+(s.paused===true?"PAUSED":s.paused===false?"RUNNING":"?")].join(" / ");
  $("details").replaceChildren();show($("details"),s);
  $("resume").disabled=!live||!s.reachable||s.mode!=="paused"||!s.can_resume;
  $("mute").disabled=!live;$("mute").textContent=s.muted?"解除静音 Unmute":"静音 Mute";
  $("agent").replaceChildren();node($("agent"),"p",a.mode+" · "+a.pending+" pending / "+a.expired+" expired");
  for(const b of a.bindings){
    const row=node($("agent"),"article",[b.provider,b.session_hint,b.state,b.transport].join(" · "));
    button(row,"断开 Disconnect",()=>act("disconnect",{binding_id:b.binding_id,generation:b.generation}))
  }
  for(const d of a.deliveries.slice(0,8))node($("agent"),"article",[d.source,d.count,d.method,d.attempt,d.reason,d.state].filter(Boolean).join(" · "));
  $("delivery").replaceChildren();show($("delivery"),a);
  $("addons").replaceChildren();
  for(const p of state.addons){
    const row=node($("addons"),"article",p.title+" · "+p.version+" / "+p.state);node(row,"p",[p.id,...p.requires,...p.owners,...p.dependents].join(" · "));
    if(p.discovery?.exit)node(row,"p",p.discovery.exit);
    button(row,"预览 Plan",()=>act("plan",{id:p.id},row));
    button(row,"CLI",()=>copy('python tools/src/py/dcs_harness.py --args-json \x27'+JSON.stringify({id:p.id})+'\x27 addons plan'));
    if(p.trusted)button(row,p.enabled?"停用 Disable":"启用 Enable",()=>act(p.enabled?"disable":"enable",{id:p.id,digest:p.digest}))
  }
  if(state.collection?.items.length){
    const list=node($("addons"),"details","");
    node(list,"summary","可选扩展 · Available ("+state.collection.kind+")");
    for(const item of state.collection.items)node(list,"p",item.id+" · "+item.title);
    node(list,"p","使用 find 查找指南 · Inspect and import from CLI")
  }
  for(const [id,value] of [["diff",state.mission],["diagnostics",state.diagnostics]]){$(id).replaceChildren();show($(id),value)}
  activity();
}
async function act(action,extra={},row){
  if(action==="resume"&&!confirm("复核并继续本局有效的自动化？ Resume workspace "+state.session.session_epoch+"?"))return;
  if(!live || Date.now()>=deadline)return unavailable();
  const controller=new AbortController(),limit=setTimeout(()=>controller.abort(),4000);
  $("notice").textContent=action+" …";
  try{
    const response=await fetch("/ui/action",{method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify({action,...extra}),signal:controller.signal});
    if(!response.ok) throw Error();
    const r=await response.json();
    $("notice").textContent=r.ok?action+" · "+(r.data.state||r.data.mode||"OK"):r.error.code+" / "+r.error.message;
    if(row&&r.ok){show(row,r.data);return}
  }catch{ unavailable();$("notice").textContent=action+" 未确认 · Unconfirmed. Check CLI control status" }
  finally{clearTimeout(limit)}
  refresh();
}
let pending=false,lastUpdate=0,deadline=0;
function unavailable(){
  live=false;cursor="";
  document.querySelectorAll("nav button,#addons button,#agent button,#mute,#resume").forEach(b=>b.disabled=true);
  $("access").hidden=false;
  $("access").textContent="控制失联或授权已过期 · Controls offline. 重新打开 Run ui start. 接管 Take over: python tools/src/py/dcs_harness.py --backend server control takeover";
}
setInterval(()=>{
  if(live && (performance.now()-lastUpdate>5000 || Date.now()>=deadline))unavailable();
},250);
async function refresh(){
  clearTimeout(timer);if(pending)return;pending=true;
  try{
    const sent=Date.now();
    const res=await fetch("/ui/state?cursor="+cursor,{headers,signal:AbortSignal.timeout(4000)});
    const page=await res.json();if(!res.ok || page.api!==2)throw Error();
    deadline=sent+1000*(page.remaining_s??5);
    if(deadline<=Date.now())throw Error();
    const warn=page.remaining_s<=120;
    $("access").hidden=!warn;
    if(warn)$("access").textContent="授权将过期 · "+page.remaining_s+" s. Run ui start and reopen / 重新打开面板";
    document.querySelectorAll("nav button").forEach(b=>b.disabled=false);
    lastUpdate=performance.now();cursor=page.cursor;Object.assign(state,page.delta);live=true;delay=1600;
    $("clock").textContent="更新 "+new Date(page.updated*1000).toLocaleTimeString();render();
  }catch{
    unavailable();delay=Math.min(16000,delay*2);$("resume").disabled=true;
    $("clock").textContent="失联 Stale · "+($("clock").textContent.split(" · ").pop());cursor="";
  }finally{document.body.classList.toggle("lost",!live);pending=false;timer=setTimeout(refresh,delay)}
}
async function copy(text){try{await navigator.clipboard.writeText(text)}catch{prompt("Copy",text)}}
for(const id of ["pause","takeover","stop"])$(id).onclick=()=>act(id);
$("mute").onclick=()=>act("mute",{muted:!state.session?.muted});
$("resume").onclick=()=>act("resume",state.session?{workspace_id:state.session.workspace_id,session_epoch:state.session.session_epoch,generation:state.session.generation,resident_instance_id:state.session.resident_instance_id}:{});
$("filter").oninput=activity;$("reload").onclick=refresh;
$("copy").onclick=()=>copy(JSON.stringify({mode:state.session?.mode,reachable:state.session?.reachable,transport:state.agent?.mode,pending:state.agent?.pending,diagnostics:state.diagnostics?.collectors}));
refresh();
