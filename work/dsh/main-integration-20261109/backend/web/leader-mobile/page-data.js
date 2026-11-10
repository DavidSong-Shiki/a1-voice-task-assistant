// In-memory only, bounded to the current authenticated epoch; no cross-login cache.
export const pageKeys=tab=>({tasks:['inputs'],all:[],attention:['inputs'],search:['members'],drafts:['inputs'],history:['history','links','requests','inputs'],record:['recordings'],input:['members','links','recordings']}[tab]||[]);
export const taskPage=tab=>['tasks','all','attention','search'].includes(tab);
export function createPageData({api,identity,commit}){
 let generation=0;const ready=new Set(),pending=new Map();
 function invalidate(){generation++;ready.clear();pending.clear();}
 async function fetchKey(key,current){
  if(key==='history'){const items=[];let page=1;while(true){if(!current())return [];const data=await api('/api/v1/leader/history?page_size=100&page='+page);if(!current())return [];items.push(...data.items);if(items.length>=data.total||!data.items.length)break;page++;}return items;}
  const path={inputs:'/inputs',members:'/members',links:'/tasks',requests:'/requests',recordings:'/api/v1/leader/recordings'}[key];
  return (await api(path)).items||[];
 }
 function ensureKey(key,active){
  if(ready.has(key))return Promise.resolve();if(pending.has(key))return pending.get(key);
  const owner=identity(),version=generation;if(!owner)return Promise.resolve();
  const job=fetchKey(key,()=>version===generation&&owner===identity()&&active()).then(items=>{if(version!==generation||owner!==identity()||!active())return;commit(key,items);ready.add(key);}).finally(()=>{if(pending.get(key)===job)pending.delete(key);});
  pending.set(key,job);return job;
 }
 return {invalidate,ensure:(keys,active=()=>true)=>Promise.all(keys.map(key=>ensureKey(key,active)))};
}
