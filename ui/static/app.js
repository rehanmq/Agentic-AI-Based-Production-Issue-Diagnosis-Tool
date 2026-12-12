"use strict";
const $ = id => document.getElementById(id);
const esc = x => String(x).replace(/[&<>"']/g, c => ({
  "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
}[c]));
const label = x => esc(x.replaceAll("_"," "));
const time = t => new Date(t).toISOString().slice(11,23);
const route = "/api/incidents";
let current, refreshCount=0, tab="timeline", active="", busy=false, timer, enabled=false;
async function api(url, data) {
  const r = await fetch(url, data ? {method:"POST", headers:{"Content-Type":"application/json","X-Signalroom":"1"},body:JSON.stringify(data)} : {});
  if (!r.ok) throw new Error((await r.json()).detail || r.statusText);
  return r.json();
}
function error(e){$("error").textContent=e.message}
async function historyList(){
  const h=await api(route);
  enabled=h.chaos;
  $("mode").textContent="●  "+h.model+"  /  "+(enabled?"Lab enabled":"Chaos disabled");
  $("history").innerHTML='<option value="">New investigation</option>'+h.items.map(i=>
    '<option value="'+esc(i.id)+'">'+esc(i.id.slice(0,8))+' · '+esc(i.status)+' · '+time(i.started_at).slice(0,8)+'</option>').join("");
  $("history").value=active;
  $("run").disabled=busy||!enabled;
}
function describe(r){
  const d=r.data;
  switch(r.source){
    case "metric": return label(d.name)+" · "+esc(Number(d.value.toPrecision(5)));
    case "postgres": return esc(d.active+" active · "+d.idle+" idle · "+d.waiting+" waiting");
    case "deploy": return esc(d.image+" · "+JSON.stringify(d.changes));
    case "log": return esc(d.message);
    case "runbook": return esc(d.section)+" · "+esc(d.body);
    case "unavailable": return esc(d.tool+" · "+d.reason);
    default: return esc(d.slowest?.length+" statement samples");
  }
}
function showFacts(){
  const s=current.snapshot, facts=s.evidence||[], map=new Map(facts.map(r=>[r.id,r]));
  const f=$("filter"), selected=f.value;
  f.hidden=tab==="timeline";
  f.innerHTML='<option value="">All sources</option>'+[...new Set(facts.map(r=>r.source))].map(k=>'<option>'+esc(k)+'</option>').join("");
  f.value=selected||"";
  const rows=tab==="timeline"?(s.timeline||[]).map(id=>map.get(id)).filter(Boolean):facts.filter(r=>!f.value||f.value===r.source);
  $("facts").innerHTML=rows.map(r=>'<article id="o'+esc(r.id)+'"><time>'+time(r.at)+'</time><span class="tag '+esc(r.source)+'">'+esc(r.source)+'</span><code>'+esc(r.id)+'</code><p>'+describe(r)+'</p><details><summary>Raw observation</summary><pre>'+esc(JSON.stringify(r,null,2))+'</pre></details></article>').join("")||'<div class="empty">No '+tab+' observations yet.</div>';
}
function switchTo(value){
  tab=value;
  for(const t of ["timeline","evidence"]) $(t).setAttribute("aria-pressed",String(t===tab));
  if(current) showFacts();
}
function render(row){
  current=row;
  const s=row.snapshot, box=$("result"), j=$("journal");
  $("key").textContent=row.id.slice(0,8)+" · "+row.symptom;
  $("status").textContent=row.status==="review"?"Awaiting review":row.status;
  $("status").dataset.state=row.status;
  $("stats").textContent=(s.calls||[]).length+" tool calls   /   "+(s.evidence||[]).length+" observations   /   "+(s.elapsed_s?s.elapsed_s+"s   /   ":"")+"UTC";
  j.innerHTML=row.events.map(e=>'<li><time>'+time(e.at).slice(0,8)+'</time><b>'+label(e.node)+'</b><p>'+esc(e.detail)+'</p></li>').join("");
  j.scrollTop=j.scrollHeight;
  const claim=s.ranking?.claims[0];
  let html=claim?'<h2>'+label(claim.cause)+' · '+esc(claim.confidence)+' confidence</h2><p>Supporting observations</p>'+claim.citations.map(id=>'<button class="cite" data-ref="'+esc(id)+'">'+esc(id)+'</button>').join(""):"";
  if(row.status==="review"){
    html+='<p>Release the written plan? No changes will be executed.</p><div class="actions"><button class="primary" data-action="approve">Approve plan</button><button data-action="reject">Reject</button></div>';
    if(s.can_guide) html+='<div class="actions"><input id="guidance" maxlength="400" placeholder="Add context for another diagnostic pass" aria-label="Engineer guidance"><button data-action="guide">Reinvestigate</button></div>';
  } else if(s.report){
    html+='<p>'+esc(s.report.summary)+'</p><b>Decision · '+esc(s.report.outcome)+'</b><ol>'+s.report.steps.map(step=>'<li>'+esc(step)+'</li>').join("")+'</ol><button id="download">Download incident JSON</button>';
  } else if(row.status==="failed"||(!busy&&row.status==="running")){
    html='<button data-action="recover">Recover checkpoint</button>';
  }
  box.hidden=!html;box.innerHTML=html;
  showFacts();
}
async function refresh(){
  clearTimeout(timer);
  const id=active;
  if(!id)return;
  const sequence=++refreshCount;
  const row=await api(route+"/"+id);
  if(id!==active||sequence!==refreshCount)return;
  render(row);
  if(row.status==="running"||(row.status==="new"&&busy))timer=setTimeout(()=>refresh().catch(error),550);
}
async function perform(action){
  if(busy)return;
  const guidance=$("guidance")?.value.trim()||"";
  if(action==="guide"&&!guidance)return error(new Error("Add guidance before reinvestigating."));
  busy=true;$("error").textContent="";$("run").disabled=true;$("history").disabled=true;
  try{
    if(action==="start"){
      active=(await api(route,{symptom:$("alert").value})).id;
      location.hash=active;switchTo("timeline");
    }
    const op=action==="start"||action==="recover"?action:"resume";
    const body=op==="start"?{scenario:$("scenario").value}:{action,guidance,expected_round:current.snapshot.round};
    timer=setTimeout(()=>refresh().catch(error),160);
    await api(route+"/"+active+"/"+op,body);
  }catch(e){error(e)}
  finally{busy=false;$("history").disabled=false;await refresh().catch(error);await historyList().catch(error)}
}
$("run").onclick=()=>perform("start");
$("filter").onchange=showFacts;
for(const t of ["timeline","evidence"]) $(t).onclick=()=>switchTo(t);
$("history").onchange=()=>{active=$("history").value;location.hash=active;if(active)refresh().catch(error);else location.reload()};
$("result").onclick=e=>{
  const {ref,action}=e.target.dataset;
  if(ref){$("filter").value="";switchTo("evidence");const a=$("o"+ref);a.querySelector("details").open=true;a.scrollIntoView({block:"center"})}
  if(action)perform(action);
  if(e.target.id==="download"){
    const a=document.createElement("a");a.download="incident-"+active+".json";
    a.href=URL.createObjectURL(new Blob([JSON.stringify(current,null,2)],{type:"application/json"}));
    a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000);
  }
};
active=/^[a-f0-9-]{36}$/.test(location.hash.slice(1))?location.hash.slice(1):"";
historyList().then(refresh).catch(error);
