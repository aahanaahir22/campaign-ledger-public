// Commercial scenarios, not personalized financial advice or causal claims.
// Illustrative spend response: segment baseline conversion per dollar, diminishing return.
export function optimize({budget,unitMargin,segments,risk=0.15,steps=200}){
 if(!Number.isFinite(budget)||budget<=0||budget>1e7||!Number.isFinite(unitMargin)||unitMargin<0||unitMargin>1e6||!Number.isFinite(risk)||risk<0||risk>0.9||!Number.isInteger(steps)||steps<1||steps>10000) throw Error("Invalid forecast inputs");
 if(!Array.isArray(segments)||segments.length<2||segments.length>10||segments.some(s=>!Number.isFinite(s.spend)||s.spend<=0||!Number.isFinite(s.bookings)||s.bookings<0)) throw Error("Each channel needs positive reference spend and nonnegative bookings");
 const base=segments.map(s=>({...s,allocated:0}));const step=budget/steps;
 // At baseline spend this concave response equals the observed reference booking count.
 const pred=(s,x)=>s.bookings*Math.log1p(x/s.spend)/Math.log(2);
 for(let i=0;i<steps;i++){let best=0;for(let j=1;j<base.length;j++)if(pred(base[j],base[j].allocated+step)-pred(base[j],base[j].allocated)>pred(base[best],base[best].allocated+step)-pred(base[best],base[best].allocated))best=j;base[best].allocated+=step;}
 const cases=base.map(s=>{const bookings=pred(s,s.allocated);return {name:s.name,spend:s.allocated,bookings,low:bookings*(1-risk),high:bookings*(1+risk)}});
 const bookings=cases.reduce((a,b)=>a+b.bookings,0),equal=base.reduce((a,b)=>a+pred(b,budget/base.length),0);
 return {cases,bookings,equal,incremental:bookings-equal,profit:bookings*unitMargin-budget,downside:bookings*(1-risk)*unitMargin-budget,upside:bookings*(1+risk)*unitMargin-budget};
}
