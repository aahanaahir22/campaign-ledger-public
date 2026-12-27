export const SCENARIOS=["rollout","inconclusive","imbalance","corrected","bank"];
export function validateEvents(events){
 if(!Array.isArray(events)||events.length<1||events.length>500)throw Error("Expected 1–500 events");
 for(const e of events){
  if(!e||typeof e!=="object"||Array.isArray(e)||Object.keys(e).sort().join(",")!=="campaign_id,event_id,event_time_ms,event_type"||
   ![e.event_id,e.campaign_id].every(s=>typeof s==="string"&&s.trim().length&&Buffer.byteLength(s,"utf8")<=256&&!s.includes("\0"))||
   !["impression","click","conversion"].includes(e.event_type)||!Number.isSafeInteger(e.event_time_ms))throw Error("Invalid event contract");
 }
 return events;
}
export const validUuid=s=>typeof s==="string"&&/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s);
export const validId=s=>typeof s==="string"&&/^[0-9a-f]{64}$/.test(s);
