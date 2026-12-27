import { neon } from "@neondatabase/serverless";
import { createRemoteJWKSet,jwtVerify } from "jose";
import { randomBytes,createHash } from "node:crypto";
import { validateEvents,validUuid,validId,SCENARIOS } from "../lib/validation.js";

const TOKEN=/^[A-Za-z0-9_-]{43}$/;
const sha=x=>createHash("sha256").update(x).digest("hex");
const scopes=new Set(["list","create","accept_invite","state","publish","invite","key","export","submit","approve","changes_requested"]);
let jwks,sql;
const error=(res,status,message)=>res.status(status).json({error:message});
function db(){return sql ||= neon(process.env.DATABASE_URL)}
async function identify(req){
 const header=req.headers.authorization||"";
 if(!header.startsWith("Bearer "))throw Error("Unauthorized");
 jwks ||= createRemoteJWKSet(new URL(process.env.NEON_AUTH_JWKS_URL));
 const {payload}=await jwtVerify(header.slice(7),jwks,{issuer:new URL(process.env.NEON_AUTH_BASE_URL).origin,algorithms:["EdDSA"],requiredClaims:["sub","exp","iat"]});
 if(typeof payload.sub!=="string"||!payload.sub||payload.sub.length>200)throw Error("Unauthorized");
 // Managed auth's short-lived JWT is the identity; role is looked up in our DB.
 return payload.sub;
}
export default async function handler(req,res){
 res.setHeader("Cache-Control","no-store");
 res.setHeader("X-Content-Type-Options","nosniff");
 if(req.method!=="POST")return error(res,405,"POST required");
 if(!process.env.DATABASE_URL)return error(res,503,"Database unavailable");
 // A same-origin browser sends an Origin header; non-browser API clients may omit it.
 const origin=req.headers.origin;
 if(origin&&origin!==process.env.APP_ORIGIN)return error(res,403,"Origin denied");
 let body;
 try{body=typeof req.body==="string"?JSON.parse(req.body):req.body;if(!body||Array.isArray(body)||typeof body!=="object"||Buffer.byteLength(JSON.stringify(body))>350000)throw Error("invalid");}catch{return error(res,400,"Invalid request");}
 const {op}=body;
 if(op==="ingest"){
   const key=(req.headers.authorization||"").replace(/^Bearer /,"");
   if(!TOKEN.test(key))return error(res,401,"Invalid ingestion key");
   let events;try{events=validateEvents(body.events);}catch{return error(res,400,"Invalid event batch");}
   try{
     const rows=await db()`SELECT cl.ingest(${sha(key)},${JSON.stringify(events)}::jsonb) AS result`;
     return res.status(200).json(rows[0].result);
   }catch(e){if(String(e.message).includes("invalid ingestion key"))return error(res,401,"Invalid ingestion key");if(String(e.message).includes("quota"))return error(res,429,"Workspace quota reached");return error(res,503,"Ingestion unavailable; retry identical events");}
 }
 let actor;try{actor=await identify(req);}catch{return error(res,401,"Sign-in required");}
 if(!scopes.has(op))return error(res,400,"Invalid operation");
 const p={};
 if(!["list","create","accept_invite"].includes(op)){if(!validUuid(body.workspace))return error(res,400,"Invalid workspace");p.workspace=body.workspace;}
 if(op==="create"){if(typeof body.name!=="string"||!body.name.trim()||body.name.trim().length>80)return error(res,400,"Invalid name");p.name=body.name.trim();}
 if(op==="publish"){if(!SCENARIOS.includes(body.scenario))return error(res,400,"Unknown report");p.scenario=body.scenario;}
 if(["submit","approve","changes_requested"].includes(op)){if(!Number.isSafeInteger(body.revision)||body.revision<1||!validId(body.report_id))return error(res,400,"Invalid revision");p.revision=body.revision;p.report_id=body.report_id;}
 if(op==="accept_invite"){if(!TOKEN.test(body.token||""))return error(res,400,"Invalid invitation");p.hash=sha(body.token);}
 if(op==="export"){if(body.after!==undefined&&(typeof body.after!=="string"||Buffer.byteLength(body.after)>256))return error(res,400,"Invalid cursor");p.after=body.after||"";}
 let secret;
 if(["invite","key"].includes(op)){secret=randomBytes(32).toString("base64url");p.hash=sha(secret);}
 try {
   const rows=await db()`SELECT cl.command(${actor},${op},${JSON.stringify(p)}::jsonb) AS result`;
   const result=rows[0].result;
   if(secret)return res.status(200).json({...result,token:secret});
   return res.status(200).json(result);
 }catch(e){
   const m=String(e.message);
   if(m.includes("stale revision"))return error(res,409,"Revision changed; reload before review");
   if(m.includes("required")||m.includes("unavailable")||m.includes("invalid invitation")||m.includes("invalid submission")||m.includes("already member"))return error(res,403,"Operation not permitted");
   if(m.includes("limit")||e.code==="23505")return error(res,409,"Workspace or operation limit reached");
   return error(res,503,"Operation failed; reload and try again");
 }
}
