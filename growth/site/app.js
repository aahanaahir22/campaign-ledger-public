"use strict";
const $=id=>document.getElementById(id), fmt=n=>Number(n).toLocaleString("en-US"), pp=n=>n==null?"Unavailable":(n>=0?"+":"")+(n*100).toFixed(2)+" pp", pct=(n,d)=>d?(100*n/d).toFixed(2)+"%":"Unavailable", usd=n=>new Intl.NumberFormat("en-US",{style:"currency",currency:"USD"}).format(n/100);
const set=(id,v)=>{$(id).textContent=v;}, el=(tag,value,cls)=>{const node=document.createElement(tag);node.textContent=value;if(cls)node.className=cls;return node;};
const table=(id,rows)=>{$(id).replaceChildren(...rows.map(row=>{const tr=el("tr","");for(const v of row)tr.append(el("td",v));return tr;}));};
let data, current, reviews=new Map();
const labels={ledger_reconciled:"Source and ledger reconcile",assignment_balance:"Assignment ratio valid",follow_up_complete:"Full follow-up window",planned_sample:"Planned sample reached",positive_interval:"Interval excludes zero",practical_lower_bound:"Lower bound meets MDE",cancellation_point_guardrail:"Cancellation guardrail"};
function render(){
 const c=data.cases.find(x=>x.key===$("scenario").value); current=c;const r=c.report,d=r.decision,p=r.protocol,a=r.analytics.Control,b=r.analytics.Treatment,e=r.evidence;
 set("recommendation",d.decision);set("next",d.next_step);set("passcount",Object.values(d.gates).filter(Boolean).length+" / "+Object.keys(d.gates).length+" gates pass");
 set("lift",pp(d.lift));set("interval",d.interval?"Interval "+pp(d.interval[0])+" to "+pp(d.interval[1]):"No interval");
 set("assigned",fmt(a.assigned+b.assigned));set("mature",fmt(a.mature+b.mature)+" completed follow-up");set("cancel",pp(d.cancellation_delta));set("guardrail","Maximum increase: "+p.cancellation_guardrail_pp+" pp");
 const col=k=>r.media.columns.indexOf(k), media=arm=>r.media.rows.filter(v=>v[col("arm")]===arm).reduce((o,v)=>{for(const k of ["impressions","clicks","spend_cents","confirmed_bookings"])o[k]+=(v[col(k)]||0);return o;},{impressions:0,clicks:0,spend_cents:0,confirmed_bookings:0});
 const ma=media("Control"),mb=media("Treatment");set("spend",usd(ma.spend_cents+mb.spend_cents));
 const rows=[["Assigned",fmt(a.assigned),fmt(b.assigned)],["Mature",fmt(a.mature),fmt(b.mature)],["Confirmed bookers",fmt(a.bookers),fmt(b.bookers)],["Booker rate",pct(a.bookers,a.mature),pct(b.bookers,b.mature)],["CTR",pct(ma.clicks,ma.impressions),pct(mb.clicks,mb.impressions)],["Media spend",usd(ma.spend_cents),usd(mb.spend_cents)],["Cost / attributed booking",ma.confirmed_bookings?usd(ma.spend_cents/ma.confirmed_bookings):"Unavailable",mb.confirmed_bookings?usd(mb.spend_cents/mb.confirmed_bookings):"Unavailable"],["Cancellations",pct(a.cancellations,a.bookings),pct(b.cancellations,b.bookings)]];
 table("metrics",rows);
 const best=Math.max(a.mature?a.bookers/a.mature:0,b.mature?b.bookers/b.mature:0,.001), bars=$("bars"); bars.replaceChildren();
 for(const [name,x] of [["Control",a],["Treatment",b]]){const row=el("div","","barrow"),track=el("div","","track"),bar=el("div","","bar"+(name==="Treatment"?" treatment":""));bar.style.width=(x.mature?100*(x.bookers/x.mature)/best:0)+"%";track.append(bar);row.append(el("span",name),track,el("b",pct(x.bookers,x.mature)));bars.append(row);}
 $("gates").replaceChildren(...Object.entries(d.gates).map(([key,pass])=>{const li=el("li","");li.append(el("span",labels[key]),el("span",pass?"Pass":"Hold",pass?"good":"bad"));return li;}));
 $("protocol").replaceChildren(...[["Control",p.control],["Treatment",p.treatment],["Assignment unit",p.assignment_unit],["Dates",p.start+" to "+p.end],["Data as of (UTC)",p.as_of],["Planned Control / Treatment",fmt(d.planned.Control)+" / "+fmt(d.planned.Treatment)],["Baseline / MDE",pct(p.baseline_booking_rate,1)+" / "+pp(p.minimum_detectable_lift)],["Power / significance",pct(p.power,1)+" / "+pct(p.alpha,1)],["Assignment-balance p-value",d.srm_p==null?"Unavailable":d.srm_p.toPrecision(4)+" ("+d.srm_method+")"]].flatMap(([k,v])=>{let div=el("div","");div.append(el("dt",k),el("dd",v));return div;}));
 set("accepted",fmt(e.accepted));set("duplicates",fmt(e.replay_duplicates));set("replayed",fmt(e.replay_accepted)+" new events after replay");set("windows",fmt(e.reconciled_windows));set("kills",fmt(e.process_kills));set("snapshot",r.snapshot_id);
 $("timeline").replaceChildren(...[fmt(e.submitted)+" records sent over HTTP",fmt(e.accepted)+" unique events acknowledged",e.process_kills+" controlled SIGKILL after acknowledged batches","Restarted same store; replayed all input",fmt(e.replay_duplicates)+" duplicates; "+fmt(e.replay_accepted)+" new events",fmt(e.reconciled_windows)+" windows agree with DuckDB"].map(x=>el("li",x)));
 table("sources",Object.entries(r.sources).map(([k,v])=>[k,fmt(v.rows),v.sha256.slice(0,12)]));
 table("windowrows",e.windows.map(w=>[w.arm+" / "+w.day,fmt(w.ledger.impressions),fmt(w.ledger.clicks),fmt(w.ledger.conversions),Object.keys(w.ledger).every(k=>w.ledger[k]===w.reference[k])?"Yes":"No"]));
 set("reviewrevision","Report "+r.report_id);
 $("correction").hidden=!c.stale_review_blocked;if(c.stale_review_blocked)set("correction","Recorded local check: approval of superseded report "+c.supersedes.slice(0,12)+" was rejected. This corrected revision requires a new review.");
 reviewState();
}
function reviewState(){const status=reviews.get(current.report.report_id)||"Draft";set("reviewstatus",status==="Draft"?"Draft — submit the current report for review.":status+" · "+current.report.report_id.slice(0,12));$("submit").disabled=status!=="Draft";$("approve").disabled=status!=="Submitted";$("changes").disabled=status!=="Submitted";}
function action(status){reviews.set(current.report.report_id,status);reviewState();}
$("scenario").addEventListener("change",render);$("submit").addEventListener("click",()=>action("Submitted"));$("approve").addEventListener("click",()=>action("Approved in demo"));$("changes").addEventListener("click",()=>action("Changes requested"));
$("download").addEventListener("click",()=>{const a=el("a","");a.href="./report-"+current.key+".json";a.download="campaign-ledger-"+current.report.report_id.slice(0,12)+".json";a.click();});
fetch("./data.json").then(r=>{if(!r.ok)throw Error("Unable to load evidence");return r.json();}).then(d=>{data=d;render();$("loadstatus").hidden=true;$("dashboard").hidden=false;}).catch(e=>{set("loadstatus","Could not load evidence. Rebuild the demo or refresh this page.");console.error(e);});
