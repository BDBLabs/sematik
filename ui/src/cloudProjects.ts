import {parseProject,type Project} from "./project";

export type CloudMeta={project_id:string;name:string;revision:number;updated_at:string;digest:string};
export type CloudRecord=CloudMeta&{snapshot:Project};
const base="/api/v1/projects";
function metadata(value:unknown):CloudMeta{
  const x=value as CloudMeta;
  if(!x||typeof x.project_id!=="string"||!/^[a-f0-9]{32}$/.test(x.project_id)||typeof x.name!=="string"||!Number.isSafeInteger(x.revision)||x.revision<1||typeof x.updated_at!=="string"||typeof x.digest!=="string"||!/^[a-f0-9]{64}$/.test(x.digest))throw new Error("Invalid server response");
  return x;
}
async function call(key:string,path:string,method="GET",snapshot?:Project){
  if(!/^[A-Za-z0-9_-]{43}$/.test(key))throw new Error("Enter a valid preview access key.");
  const body=snapshot?JSON.stringify(snapshot):undefined;
  if(body&&new TextEncoder().encode(body).length>3*1024*1024)throw new Error("Cloud project exceeds 3 MiB. Save a local project file instead.");
  const response=await fetch(base+path,{method,headers:{Authorization:"Bearer "+key,...(body?{"Content-Type":"application/json"}:{})},body,cache:"no-store",redirect:"error",credentials:"same-origin"});
  if(!response.ok){
    const message:Record<number,string>={401:"Access key invalid or expired.",403:"Access denied.",409:"Project changed or was removed. Refresh the list before retrying.",413:"Project too large for cloud storage.",422:"Server rejected the project format.",503:"Hosted project storage or identity is unavailable."};
    throw new Error(message[response.status]||"Cloud request failed ("+response.status+").");
  }
  return response.json();
}
export async function listCloud(key:string,offset=0):Promise<CloudMeta[]>{
  const r=await call(key,"?offset="+offset);
  if(!Array.isArray(r.projects))throw new Error("Invalid server response");
  return r.projects.map(metadata);
}
export async function createCloud(key:string,snapshot:Project){return metadata(await call(key,"","POST",snapshot));}
export async function openCloud(key:string,item:CloudMeta):Promise<CloudRecord>{
  const r=await call(key,"/"+item.project_id);
  const m=metadata(r);
  if(m.project_id!==item.project_id)throw new Error("Unexpected project identity");
  return {...m,snapshot:parseProject(JSON.stringify(r.snapshot))};
}
export async function updateCloud(key:string,item:CloudMeta,snapshot:Project){
  const r=metadata(await call(key,"/"+item.project_id+"?revision="+item.revision,"PUT",snapshot));
  if(r.project_id!==item.project_id)throw new Error("Unexpected project identity");
  return r;
}
export async function deleteCloud(key:string,item:CloudMeta){
  const r=await call(key,"/"+item.project_id+"?revision="+item.revision,"DELETE");
  if(r.deleted!==true)throw new Error("Deletion not confirmed");
}
