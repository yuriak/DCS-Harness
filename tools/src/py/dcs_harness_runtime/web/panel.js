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
  show($("agent"),a);
  $("addons").replaceChildren();
  for(const p of state.addons){
    const row=node($("addons"),"article",p.title+" · "+p.version+" / "+p.state);node(row,"p",[p.id,...p.requires,...p.owners,...p.dependents].join(" · "));
    button(row,"预览 Plan",()=>act("plan",{id:p.id},row));
    button(row,"CLI",()=>copy('python tools/src/py/dcs_harness.py --args-json \x27'+JSON.stringify({id:p.id})+'\x27 addons plan'));
    if(p.trusted)button(row,p.enabled?"停用 Disable":"启用 Enable",()=>act(p.enabled?"disable":"enable",{id:p.id,digest:p.digest}))
  }
  if(!state.addons.length)node($("addons"),"p","尚未导入 · Use addons inspect in CLI");
  for(const [id,value] of [["diff",state.mission],["diagnostics",state.diagnostics]]){$(id).replaceChildren();show($(id),value)}
  activity();
}
async function act(action,extra={},row){
  if(action==="resume"&&!confirm("复核并继续本局有效的自动化？ Resume workspace "+state.session.session_epoch+"?"))return;
  if(!live&&!["pause","takeover","stop"].includes(action))return;
  const controller=new AbortController(),limit=setTimeout(()=>controller.abort(),4000);
  $("notice").textContent=action+" …";
  try{
    const response=await fetch("/ui/action",{method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify({action,...extra}),signal:controller.signal});
    const r=await response.json();
    $("notice").textContent=r.ok?action+" · "+(r.data.state||r.data.mode||"OK"):r.error.code+" / "+r.error.message;
    if(row&&r.ok){show(row,r.data);return}
  }catch{ $("notice").textContent="未收到确认 · Unconfirmed. CLI control status / takeover" }
  finally{clearTimeout(limit)}
  refresh();
}
let pending=false,lastUpdate=0;
setInterval(()=>{if(performance.now()-lastUpdate>5000)$("resume").disabled=true},500);
async function refresh(){
  clearTimeout(timer);if(pending)return;pending=true;
  try{
    const res=await fetch("/ui/state?cursor="+cursor,{headers,signal:AbortSignal.timeout(4000)});
    const page=await res.json();if(page.api!==2)throw Error();
    lastUpdate=performance.now();cursor=page.cursor;Object.assign(state,page.delta);live=true;delay=1600;
    $("clock").textContent="更新 "+new Date(page.updated*1000).toLocaleTimeString();render();
  }catch{
    live=false;document.querySelectorAll("#addons button,#agent button,#mute").forEach(b=>b.disabled=true);delay=Math.min(16000,delay*2);$("resume").disabled=true;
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
