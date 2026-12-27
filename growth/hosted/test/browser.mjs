import {chromium} from "playwright";
import fs from "node:fs";
import assert from "node:assert/strict";
import {createRequire} from "node:module";
const require=createRequire(import.meta.url);
const browser=await chromium.launch({executablePath:process.env.CHROMIUM_EXECUTABLE||undefined,args:["--no-sandbox","--disable-dev-shm-usage"],headless:true});
try{
 const page=await browser.newPage({viewport:{width:1440,height:1000},acceptDownloads:true});
 const base=process.env.HOSTED_TEST_URL||"http://127.0.0.1:8767";
 await page.goto(base);await page.locator("#bank-stats").getByText("45,211",{exact:true}).waitFor();
 await page.locator("#experiment-content").waitFor({state:"visible"});
 await page.locator('#challenge-choices button').first().waitFor({state:"visible"});
 await page.locator('#challenge-choices [data-choice="0"]').click();
 assert.match(await page.locator("#challenge-answer").textContent(),/another move/);
 await page.addScriptTag({path:require.resolve("axe-core/axe.min.js")});
 const challengeAxe=async()=>await page.evaluate(async()=>await axe.run({runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa"]}}));
 assert.equal((await challengeAxe()).violations.length,0,"Challenge feedback accessibility");
 await page.locator("#challenge-next").click();
 await page.locator('#challenge-choices [data-choice="1"]').click();
 assert.match(await page.locator("#challenge-answer").textContent(),/policy/);
 await page.locator("#challenge-next").click();
 await page.locator('#challenge-choices [data-choice="2"]').click();
 await page.locator("#challenge-next").click();
 assert.match(await page.locator("#challenge-result").textContent(),/2 of 3/);
 assert.equal((await challengeAxe()).violations.length,0,"Challenge completion accessibility");
 await page.locator("#challenge-restart").click();
 await page.locator('#challenge-choices [data-choice="1"]').waitFor({state:"visible"});
 await page.locator('#challenge-choices [data-choice="1"]').click();
 await page.locator("#challenge-inspect").click();
 await page.waitForFunction(()=>document.querySelector("#experiment-status").textContent.includes("Evidence loaded · imbalance"));
 await page.locator("#challenge-reset").click();
 const expected={rollout:"Stage rollout",inconclusive:"Inconclusive",imbalance:"Investigate data quality",corrected:"Inconclusive"};
 for(const scenario of Object.keys(expected)){
   await page.locator('.scenario[data-scenario="'+scenario+'"]').click();
   await page.waitForFunction(s=>document.querySelector("#experiment-status").textContent.includes("Evidence loaded · "+s),scenario);
   assert.equal(await page.locator("#experiment-decision").textContent(),expected[scenario]);
   const downloading=page.waitForEvent("download");await page.locator("#experiment-download").click();const evidence=await downloading;
   const data=JSON.parse(fs.readFileSync(await evidence.path(),"utf8"));
   assert.equal(data.decision.decision,expected[scenario]);assert.ok(evidence.suggestedFilename().includes(data.report_id.slice(0,12)));
 }
 await page.locator('.scenario[data-scenario="rollout"]').click();
 await page.waitForFunction(()=>document.querySelector("#experiment-status").textContent.includes("Evidence loaded · rollout"));
 await page.locator("#demo-submit").click();await page.locator("#demo-approve").click();await page.locator("#demo-correct").click();
 await page.waitForFunction(()=>document.querySelector("#demo-status").textContent.includes("superseded"));
 assert.equal(await page.locator("#demo-approve").isDisabled(),true);
 assert.equal(await page.locator("#experiment-decision").textContent(),"Inconclusive");
 await page.locator('.scenario[data-scenario="rollout"]').click();
 await page.waitForFunction(()=>document.querySelector("#experiment-status").textContent.includes("Evidence loaded · rollout"));
 await page.locator("#auth-toggle").click();assert.equal(await page.locator("#name-field").isVisible(),true);
 await page.locator("#auth-toggle").click();assert.equal(await page.locator("#name-field").isVisible(),false);
 await page.locator('.preset[data-budget="25000"]').click();assert.equal(await page.locator("#budget").inputValue(),"25000");
 await page.locator("#forecast-reset").click();assert.equal(await page.locator("#budget").inputValue(),"10000");
 let violations=[];
 for(const width of [1440,768,390,320]){
  await page.setViewportSize({width,height:900});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,"horizontal overflow at "+width);
  await page.addScriptTag({path:require.resolve("axe-core/axe.min.js")});
  const r=await page.evaluate(async()=>await axe.run({runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa"]}}));
  violations.push([width,r.violations.map(x=>[x.id,x.impact,x.nodes.map(n=>n.target)])]);
 }
 await page.locator("#budget").fill("12000");await page.getByRole("button",{name:"Recalculate allocation"}).click();
 let task=page.waitForEvent("download");await page.getByRole("button",{name:"Export forecast JSON"}).click();let dl=await task;
 const forecast=JSON.parse(fs.readFileSync(await dl.path(),"utf8"));assert.equal(forecast.inputs.budget,12000);assert.ok(Math.abs(forecast.result.cases.reduce((t,x)=>t+x.spend,0)-12000)<.01);
 task=page.waitForEvent("download");await page.getByRole("link",{name:"Download public aggregate report"}).click();dl=await task;assert.equal(JSON.parse(fs.readFileSync(await dl.path(),"utf8")).total.records,45211);
 if(process.env.EVIDENCE_TEST_URL){
   await page.goto(process.env.EVIDENCE_TEST_URL);await page.locator("#dashboard").waitFor({state:"visible"});
   for(const scenario of ["rollout","inconclusive","imbalance","corrected"]){
    await page.locator("#scenario").selectOption(scenario);const id=await page.locator("#reviewrevision").textContent();
    task=page.waitForEvent("download");await page.getByRole("link",{name:/Download evidence JSON/}).click();dl=await task;
    const report=JSON.parse(fs.readFileSync(await dl.path(),"utf8"));assert.ok(id.includes(report.report_id));assert.ok(dl.suggestedFilename().includes(report.report_id.slice(0,12)));
   }
 }
 console.log(JSON.stringify({widths:[1440,768,390,320],violations,downloadedForecast:true,downloadedPublicReport:true,downloadedEvidenceCases:4,challenge:true,reviewCorrection:true,forecastPresets:true,authToggle:true},null,2));
 assert.ok(violations.every(v=>v[1].length===0),"Automated accessibility check failed");
}finally{await browser.close();}
