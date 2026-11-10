// One serial revision check per visible authenticated page. A revision is
// acknowledged only after its dependent reads complete successfully.
export function createLiveRefresh({identity, read, refresh, onAuthError, onForbidden, interval=2000}) {
 let timer, flight, controller, owner, revision, requested=true, urgent=false, failures=0;
 const available=()=>!!identity()&&!document.hidden&&navigator.onLine!==false;
 function schedule(delay){
  clearTimeout(timer);
  if(available())timer=setTimeout(run,delay);
 }
 async function run(){
  if(flight||!available())return;
  const currentOwner=identity();
  if(owner!==currentOwner){owner=currentOwner;revision=undefined;requested=true;failures=0;}
  const signalController=new AbortController();
  controller=signalController;
  const signal=signalController.signal;
  const current=()=>identity()===currentOwner&&!document.hidden&&!signal.aborted;
  const force=requested;
  requested=false;
  urgent=false;
  const timeout=setTimeout(()=>signalController.abort(),10000);
  flight=Promise.resolve().then(async()=>{
   const next=await read(signal);
   if(!current()){requested||=force;return;}
   if(typeof next!=='string'||! /^[a-f0-9]{64}$/.test(next))throw Error('变更版本无法核实');
   if(force||next!==revision){
    if(await refresh(current)===false||!current()){requested=true;return;}
    revision=next;
   }
   failures=0;
  }).catch(error=>{
   requested||=force;
   if(identity()!==currentOwner||document.hidden)return;
   if(error.status===401){onAuthError(error);return;}
   if(error.status===403&&failures===0)onForbidden?.(error);
   failures++;
  }).finally(()=>{
   clearTimeout(timeout);
   controller=undefined;
   flight=undefined;
   schedule(urgent?0:Math.min(15000,interval*2**failures));
  });
 }
 function wake(force=false){
  requested||=force;
  urgent=true;
  schedule(0);
 }
 function pause(){
  clearTimeout(timer);
  controller?.abort();
  requested=true;
 }
 document.addEventListener('visibilitychange',()=>document.hidden?pause():wake(true));
 window.addEventListener('focus',()=>wake());
 window.addEventListener('online',()=>wake(true));
 window.addEventListener('offline',pause);
 window.addEventListener('pageshow',event=>{if(event.persisted)wake(true);});
 return {wake,pause};
}
