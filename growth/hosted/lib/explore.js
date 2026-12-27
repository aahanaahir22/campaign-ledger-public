const $ = id => document.getElementById(id);
const node = (tag, text = "", cls = "") => {
  const item = document.createElement(tag);
  item.textContent = text; if (cls) item.className = cls;
  return item;
};
const num = n => new Intl.NumberFormat("en-US", {maximumFractionDigits: 0}).format(n);
const pp = n => (n > 0 ? "+" : "") + (n * 100).toFixed(2) + " pp";
const pct = n => (n * 100).toFixed(2) + "%";
const usd = n => new Intl.NumberFormat("en-US", {style:"currency",currency:"USD",maximumFractionDigits:0}).format(n);
const cases = ["rollout", "inconclusive", "imbalance", "corrected"];
const cache = new Map();
function report(scenario) {
  if (!cases.includes(scenario)) return Promise.reject(new Error("Unknown case"));
  if (!cache.has(scenario)) cache.set(scenario, fetch("/report-" + scenario + ".json").then(r => {
    if (!r.ok) throw new Error("Report unavailable");
    return r.json();
  }).catch(err => { cache.delete(scenario); throw err; }));
  return cache.get(scenario);
}
function metrics(id, values) {
  $(id).replaceChildren(...values.map(([label,value]) => {
    const card = node("div","","metric"); card.append(node("span",label),node("strong",value)); return card;
  }));
}
function hero(r) {
  $("hero-decision").textContent = r.decision.decision;
  $("hero-lift").textContent = pp(r.decision.lift);
  $("hero-users").textContent = num(r.analytics.Control.assigned + r.analytics.Treatment.assigned);
  $("hero-windows").textContent = num(r.evidence.reconciled_windows);
  $("hero-replay").textContent = num(r.evidence.replay_accepted);
  const cols = r.cohort.columns, days = new Map();
  for (const row of r.cohort.rows) {
    const day = row[cols.indexOf("day")], arm = row[cols.indexOf("arm")], bookers = row[cols.indexOf("bookers")];
    if (!days.has(day)) days.set(day,{Control:0,Treatment:0});
    days.get(day)[arm] += bookers;
  }
  const sorted = [...days].sort((a,b)=>a[0].localeCompare(b[0]));
  const max = Math.max(1,...sorted.flatMap(([,a]) => Object.values(a)));
  $("hero-plot").replaceChildren(...sorted.map(([day,a]) => {
    const d = node("div","","spark-day");
    d.title = day + ": " + a.Control + " control, " + a.Treatment + " treatment confirmed bookers";
    d.setAttribute("aria-hidden","true");
    for (const arm of ["Control","Treatment"]) {const bar = node("i"); bar.style.height = (100*a[arm]/max)+"%"; d.append(bar);}
    return d;
  }));
  $("hero-plot").setAttribute("role","img");
  $("hero-plot").setAttribute("aria-label","Daily confirmed bookers by assigned cohort, "+sorted[0][0]+" to "+sorted.at(-1)[0]+". Control total "+num(r.analytics.Control.bookers)+", treatment total "+num(r.analytics.Treatment.bookers)+".");
}
const gates = [
  ["assignment_balance","Assignment balance"],
  ["follow_up_complete","Follow-up complete"],
  ["ledger_reconciled","Ledger reconciled"],
  ["planned_sample","Planned sample reached"],
  ["positive_interval","Positive confidence interval"],
  ["practical_lower_bound","Minimum practical lift"],
  ["cancellation_point_guardrail","Cancellation point guardrail"]
];
let active = null, selected = null, generation = 0, demoState = 0, correctedHistory = "";
function render(r, scenario) {
  const d = r.decision, e = r.evidence, a = r.analytics, p = r.protocol;
  const passed = gates.filter(([key]) => d.gates[key]).length;
  $("experiment-decision").textContent = d.decision;
  $("experiment-next").textContent = d.next_step;
  $("gate-summary").textContent = passed + "/" + gates.length + " gates passed";
  document.querySelector(".decision-panel").classList.toggle("hold",passed!==7);
  $("decision-dot").style.background = passed === 7 ? "#377451" : "#a25c38";
  const assigned = a.Control.assigned+a.Treatment.assigned, mature = a.Control.mature+a.Treatment.mature;
  const spend = r.media.rows.reduce((sum,row)=>sum+row[r.media.columns.indexOf("spend_cents")],0)/100;
  metrics("experiment-metrics", [["Confirmed-booker lift",pp(d.lift)],["Assigned / mature",num(assigned)+" / "+num(mature)],["Simulated media spend",usd(spend)],["Cancellation rate change",pp(d.cancellation_delta)]]);
  $("arm-bars").replaceChildren(...["Control","Treatment"].map(arm=>{
    const item=a[arm], rate=item.mature?item.bookers/item.mature:0, wrap=node("div","","arm-bar");
    const label=node("div","","arm-bar-label"), bar=node("div","","arm-bar-track"), fill=node("span");
    label.append(node("span",arm),node("strong",pct(rate)));
    fill.style.width=(100*rate/.1)+"%"; bar.append(fill);
    wrap.append(label,bar,node("p",num(item.bookers)+" / "+num(item.mature)+" mature users","note")); return wrap;
  }));
  const [low,high]=d.interval, min=Math.min(-.01,Math.floor(low*100)/100), max=Math.max(.03,Math.ceil(high*100)/100);
  const pos=x=>(100*(x-min)/(max-min))+"%";
  $("interval-text").textContent=pp(low)+" to "+pp(high);
  $("interval-chart").setAttribute("role","img");
  $("interval-chart").setAttribute("aria-label","95% confidence interval "+pp(low)+" to "+pp(high)+"; observed difference "+pp(d.lift)+". Dashed reference at zero.");
  $("zero-line").style.left=pos(0);
  $("interval-range").style.left=pos(low);
  $("interval-range").style.width=(100*(high-low)/(max-min))+"%";
  $("interval-point").style.left=pos(d.lift);
  const labels=Array.from({length:5},(_,i)=>min+(max-min)*i/4);
  $("interval-labels").replaceChildren(...labels.map(x=>node("span",pp(x))));
  $("experiment-gates").replaceChildren(...gates.map(([key,label])=>{
    const yes=d.gates[key], li=node("li"), result=node("span","","gate-result"+(yes?"":" fail"));
    result.append(node("span",yes?"✓":"!"),node("b",yes?"Pass":"Review"));li.append(node("span",label),result);return li;
  }));
  metrics("recovery-metrics",[["Accepted unique events",num(e.accepted)],["Duplicates on replay",num(e.replay_duplicates)],["Reconciled day × arm windows",num(e.reconciled_windows)],["New events on replay",num(e.replay_accepted)]]);
  const download=$("experiment-download"); download.href="/report-"+scenario+".json"; download.download="campaign-ledger-"+scenario+"-"+r.report_id.slice(0,12)+".json";
  const source = $("experiment-source");
  source.replaceChildren(node("p",p.hypothesis),node("p","Control: "+p.control),node("p","Treatment: "+p.treatment),node("p","Enrollment: "+p.start+" to "+p.end+" • report as of "+p.as_of),node("p","Minimum practical lift: "+pp(p.minimum_detectable_lift)+"; cancellation point guardrail: "+p.cancellation_guardrail_pp+" pp."),node("p",p.provenance),node("p","Report ID: "+r.report_id,"mono"),node("p","Protocol hash: "+r.protocol_hash,"mono"),node("p","Snapshot ID: "+r.snapshot_id,"mono"));
}
function renderDemo() {
  for(let i=1;i<=3;i++) {
    const el=$("demo-stage-"+i);
    el.classList.toggle("current",i===demoState+1);
    el.classList.toggle("done",i<demoState+1);
    if (i===demoState+1) el.setAttribute("aria-current","step"); else el.removeAttribute("aria-current");
  }
  $("demo-submit").disabled=demoState!==0;
  $("demo-approve").disabled=demoState!==1;
  $("demo-correct").disabled=selected!=="rollout"||demoState!==2;
  const short=active.report_id.slice(0,12);
  $("demo-status").textContent=(correctedHistory?correctedHistory+" ":"") + [
    "Draft "+short+" · Submit the exact report for review.",
    "Submitted "+short+" · Reviewer can approve this revision.",
    "Reviewed "+short+" · Approval applies to this report only, not to spending."
  ][demoState];
}
async function select(scenario, previous="") {
  const call=++generation;
  $("experiment-status").textContent="Loading "+scenario+" evidence…";
  $("experiment-content").hidden=true;
  document.querySelectorAll(".scenario").forEach(button=>{
    const on=button.dataset.scenario===scenario;button.classList.toggle("active",on);button.setAttribute("aria-pressed",String(on));
  });
  try {
    const r=await report(scenario);if(call!==generation)return;
    active=r; selected=scenario; demoState=0; correctedHistory=previous;
    render(r,scenario);renderDemo();
    $("experiment-status").textContent="Evidence loaded · "+scenario+" · deterministic simulation";
    $("experiment-content").hidden=false;
  } catch(err) {
    if(call!==generation)return;active=null;selected=null;
    $("experiment-status").textContent="Could not load this evidence. Select the case again to retry.";
  }
}
document.querySelectorAll(".scenario").forEach(b=>b.addEventListener("click",()=>select(b.dataset.scenario)));
$("demo-submit").addEventListener("click",()=>{if(active&&demoState===0){demoState=1;renderDemo();}});
$("demo-approve").addEventListener("click",()=>{if(active&&demoState===1){demoState=2;renderDemo();}});
$("demo-correct").addEventListener("click",()=>{if(active&&selected==="rollout"&&demoState===2)select("corrected","The previous approval ("+active.report_id.slice(0,12)+") is superseded by corrected evidence.");});
$("demo-reset").addEventListener("click",()=>{if(active){demoState=0;correctedHistory="";renderDemo();}});
report("rollout").then(hero).catch(()=>{$("hero-decision").textContent="Evidence temporarily unavailable";});
select("rollout");
if ("IntersectionObserver" in window) {
  const links=[...document.querySelectorAll(".topbar nav a")];
  const observer=new IntersectionObserver(entries=>{
    for(const e of entries) if(e.isIntersecting) links.forEach(a=>{
      const on=a.hash==="#"+e.target.id;a.classList.toggle("active",on);
      if(on)a.setAttribute("aria-current","location");else a.removeAttribute("aria-current");
    });
  },{rootMargin:"-15% 0px -60% 0px"});
  links.forEach(a=>observer.observe(document.querySelector(a.hash)));
}

// A short, optional, no-login challenge built from the same immutable reports.
const challengeCases = [
  {
    scenario:"imbalance", category:"Data quality", title:"A promising result. One catch.",
    question:r=>"The treatment appears to lift confirmed bookings, but the allocation of "+num(r.analytics.Control.assigned+r.analytics.Treatment.assigned)+" users deviates from the planned 50:50 split. What would you recommend?",
    metrics:r=>[["Booker lift",pp(r.decision.lift)],["Actual control : treatment",Math.round(100*r.analytics.Control.assigned/(r.analytics.Control.assigned+r.analytics.Treatment.assigned))+":"+Math.round(100*r.analytics.Treatment.assigned/(r.analytics.Control.assigned+r.analytics.Treatment.assigned))]],
    options:["Scale the winning headline","Investigate assignment first","Declare the test inconclusive"], correct:1,
    explanation:r=>"The assignment-balance gate failed. Even a positive confidence interval cannot rescue a compromised comparison. The recorded recommendation is "+r.decision.decision.toLowerCase()+".",
    lesson:"Validate the experiment before trusting lift."
  },
  {
    scenario:"rollout", category:"Commercial judgment", title:"Now the evidence holds up.",
    question:r=>"A balanced experiment has clear positive lift and complete follow-up. Every predeclared gate is satisfied. What's the next move?",
    metrics:r=>[["Confirmed-booker lift",pp(r.decision.lift)],["Decision gates passed",Object.values(r.decision.gates).filter(Boolean).length+"/"+Object.keys(r.decision.gates).length]],
    options:["Immediately roll out everywhere","Stage rollout and monitor CPA","Ignore the result and restart"], correct:1,
    explanation:r=>"The report supports a staged rollout, not an unconditional spend increase. The 95% interval runs from "+pp(r.decision.interval[0])+" to "+pp(r.decision.interval[1])+". Monitor CPA and cancellations as exposure expands.",
    lesson:"Connect credible lift to a staged business action."
  },
  {
    scenario:"corrected", category:"Stakeholder accountability", title:"Plot twist: the data changed.",
    question:r=>"A correction arrives after an earlier report was approved. The revised booking lift is smaller and uncertainty now crosses zero. What happens to the earlier approval?",
    metrics:r=>[["Revised booker lift",pp(r.decision.lift)],["95% interval",pp(r.decision.interval[0])+" to "+pp(r.decision.interval[1])]],
    options:["Keep the previous approval","Publish silently without a review","Supersede and review the revision"], correct:2,
    explanation:r=>"The corrected report is "+r.decision.decision.toLowerCase()+". Approval belongs to the exact reviewed report ID. A new revision starts as a draft, preserving prior history without carrying over stale approval.",
    lesson:"Bind approvals to the evidence actually reviewed."
  }
];
let cq=0, challengeGeneration=0, challengeReport=null, answers=[], challengeAnswered=false;
function progress(done=false) {
  for(let i=0;i<3;i++){
    const p=$("challenge-progress-"+(i+1));
    p.classList.toggle("current",!done&&i===cq);
    p.classList.toggle("done",done||i<cq);
  }
  $("challenge-counter").textContent=done?"3 / 3 COMPLETE":"CASE 0"+(cq+1)+" / 03";
  document.querySelector(".challenge-progress").setAttribute("aria-label",done?"Challenge complete":"Case "+(cq+1)+" of 3");
}
async function loadChallenge(shouldFocus=false) {
  const generation=++challengeGeneration, c=challengeCases[cq];
  challengeAnswered=false;challengeReport=null;
  $("challenge-game").hidden=false;$("challenge-complete").hidden=true;
  $("challenge-feedback").hidden=true;$("challenge-choices").hidden=false;$("challenge-choices").replaceChildren();$("challenge-metrics").replaceChildren();
  $("challenge-title").textContent=c.title;$("challenge-category").textContent=c.category;
  $("challenge-question").textContent="Loading the recorded experiment…";progress();
  try {
    const r=await report(c.scenario);if(generation!==challengeGeneration)return;
    challengeReport=r;$("challenge-question").textContent=c.question(r);
    $("challenge-metrics").replaceChildren(...c.metrics(r).map(([label,value])=>{
      const metric=node("div","","challenge-metric"), name=node("small",label), val=node("strong",value);
      if(value.length>13)val.classList.add("long-value");metric.append(name,val);return metric;
    }));
    $("challenge-choices").replaceChildren(...c.options.map((label,index)=>{
      const b=node("button","","challenge-choice");b.type="button";b.dataset.choice=String(index);
      const letter=node("span",String.fromCharCode(65+index),"choice-letter"), arrow=node("span","","css-arrow");
      letter.setAttribute("aria-hidden","true");arrow.setAttribute("aria-hidden","true");b.append(letter,node("span",label),arrow);
      b.addEventListener("click",()=>answerChallenge(index));return b;
    }));
    if(shouldFocus)$("challenge-title").focus({preventScroll:true});
  } catch {
    if(generation!==challengeGeneration)return;
    $("challenge-question").textContent="Evidence temporarily unavailable. Retry, or skip directly to the dashboard.";
    const b=node("button","Retry this case","challenge-choice");b.type="button";b.addEventListener("click",()=>loadChallenge(true));$("challenge-choices").append(b);
  }
}
function answerChallenge(index) {
  if(!challengeReport||challengeAnswered)return;
  challengeAnswered=true;const c=challengeCases[cq], correct=index===c.correct;answers[cq]=correct;
  $("challenge-choices").hidden=true;
  $("challenge-feedback").hidden=false;
  $("challenge-feedback").classList.toggle("correct",correct);
  $("challenge-answer").textContent=correct?"That’s the policy’s call.":"The evidence suggests another move.";
  $("challenge-explanation").textContent=c.explanation(challengeReport);
  $("challenge-next").firstChild.textContent=cq===2?"Finish challenge ":"Next decision ";
  $("challenge-inspect").dataset.scenario=c.scenario;$("challenge-next").focus({preventScroll:true});
}
function finishChallenge() {
  $("challenge-game").hidden=true;$("challenge-complete").hidden=false;progress(true);
  const score=answers.filter(Boolean).length;
  $("challenge-result").textContent="Your calls matched "+score+" of 3 recorded recommendations. These are the three principles the system enforces:";
  $("challenge-recap").replaceChildren(...challengeCases.map((c,i)=>{
    const d=node("div");d.append(node("span",String(i+1).padStart(2,"0")),node("b",c.lesson));return d;
  }));
  $("challenge-completion-title").focus({preventScroll:true});
}
$("challenge-next").addEventListener("click",()=>{if(!challengeAnswered)return;if(cq===2){finishChallenge();}else{cq++;loadChallenge(true);}});
function resetChallenge(){cq=0;answers=[];loadChallenge(true);}
$("challenge-reset").addEventListener("click",resetChallenge);
$("challenge-restart").addEventListener("click",resetChallenge);
$("challenge-inspect").addEventListener("click",()=>{const scenario=$("challenge-inspect").dataset.scenario;if(scenario)select(scenario);});
loadChallenge();
