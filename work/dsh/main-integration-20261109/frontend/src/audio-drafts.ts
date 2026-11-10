import type {AudioDraft} from './formal-features';

function database():Promise<IDBDatabase> {
  return new Promise((resolve,reject)=>{
    const request=indexedDB.open('a1-v2-formal-audio',1);
    request.onupgradeneeded=()=>request.result.createObjectStore('drafts');
    request.onsuccess=()=>resolve(request.result);
    request.onerror=()=>reject(Error('本机录音草稿存储不可用'));
    request.onblocked=()=>reject(Error('本机录音草稿存储正在使用'));
  });
}
export async function audioDraft(owner:string,operation:'read'|'write'|'delete',value?:AudioDraft):Promise<AudioDraft|null> {
  if(!/^[a-f0-9]{64}$/.test(owner))throw Error('录音草稿账号范围无法核对');
  const db=await database();
  try {
    return await new Promise((resolve,reject)=>{
      const tx=db.transaction('drafts',operation==='read'?'readonly':'readwrite');
      const store=tx.objectStore('drafts');
      const request=operation==='read'?store.get(owner):operation==='write'?store.put(value,owner):store.delete(owner);
      tx.oncomplete=()=>resolve(operation==='read'?(request.result??null):null);
      tx.onabort=()=>reject(Error('本机录音草稿保存或读取未完成'));
    });
  } finally {db.close();}
}

export async function listAudioArchives(owner:string):Promise<{key:string;draft:AudioDraft}[]> {
  if(!/^[a-f0-9]{64}$/.test(owner))throw Error('录音草稿账号范围无法核对');
  const db=await database();
  try{return await new Promise((resolve,reject)=>{
    const tx=db.transaction('drafts','readonly'),store=tx.objectStore('drafts'),rows:{key:string;draft:AudioDraft}[]=[];
    const cursor=store.openCursor();cursor.onsuccess=()=>{const c=cursor.result;if(!c)return;if(typeof c.key==='string'&&c.key.startsWith(owner+':retained:'))rows.push({key:c.key,draft:c.value});c.continue();};
    tx.oncomplete=()=>resolve(rows);tx.onabort=()=>reject(Error('暂时无法读取保留的录音草稿'));
  });}finally{db.close();}
}
// Move only after a fresh Blob copy is materialized; both writes commit atomically.
// The original request keys are retained. No upload/dispatch occurs here.
export async function moveAudioDraft(owner:string,draft:AudioDraft,archiveKey?:string):Promise<void> {
  if(!/^[a-f0-9]{64}$/.test(owner)||!draft.createKey||archiveKey&&!archiveKey.startsWith(owner+':retained:'))throw Error('录音草稿范围无法核对');
  const value={...draft,blob:new Blob([await draft.blob.arrayBuffer()],{type:draft.blob.type})};
  if(value.blob.size!==draft.blob.size)throw Error('音频读取不完整，原草稿已保留');
  const db=await database();
  try{await new Promise<void>((resolve,reject)=>{
    const tx=db.transaction('drafts','readwrite'),store=tx.objectStore('drafts');
    const active=store.get(owner);
    active.onsuccess=()=>{
      if(archiveKey){
        if(active.result){tx.abort();return;}
        const archived=store.get(archiveKey);archived.onsuccess=()=>{
          if(archived.result?.createKey!==draft.createKey){tx.abort();return;}
          store.put(value,owner);store.delete(archiveKey);
        };
      }else{
        if(active.result?.createKey!==draft.createKey){tx.abort();return;}
        store.put(value,owner+':retained:'+draft.createKey);store.delete(owner);
      }
    };
    tx.oncomplete=()=>resolve();tx.onabort=()=>reject(Error('草稿状态已变化或保存失败，原草稿未删除，请重新打开核对'));
  });}finally{db.close();}
}

// Explicit user-confirmed removal of this device's audio only. Keep the original
// receipt metadata so uncertain external results never become a fresh submission.
export async function deleteAudioDraft(owner:string,draft:AudioDraft,archiveKey?:string):Promise<void> {
  const expectedArchive=owner+':retained:'+draft.createKey;
  if(!/^[a-f0-9]{64}$/.test(owner)||!draft.createKey||archiveKey&&archiveKey!==expectedArchive)throw Error('录音草稿范围无法核对');
  const db=await database();
  try{await new Promise<void>((resolve,reject)=>{
    const tx=db.transaction('drafts','readwrite'),store=tx.objectStore('drafts'),key=archiveKey??owner;
    const read=store.get(key);
    read.onsuccess=()=>{
      const value=read.result as AudioDraft|undefined;
      if(!value||value.createKey!==draft.createKey||value.uploadKey!==draft.uploadKey||value.id!==draft.id||value.version!==draft.version){tx.abort();return;}
      const {blob,...receipt}=value;
      store.put({...receipt,deletedAt:new Date().toISOString(),localAudioDeleted:true},owner+':discarded:'+draft.createKey);
      store.delete(key);
    };
    tx.oncomplete=()=>resolve();tx.onabort=()=>reject(Error('删除未完成，原草稿仍保留。请重新打开核对后再试。'));
  });}finally{db.close();}
}
