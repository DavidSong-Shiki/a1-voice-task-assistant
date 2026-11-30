/**
 * Legacy notification cards, selection state, and bulk action controls.
 * Used by inbox rendering for pointer gestures, selection, and row actions.
 * Consume gesture-generated clicks so a swipe or long press cannot also open a task.
 */
/** Create notification selection state with pruning for disappearing rows. */
export function createNoticeSelection(){
 const ids=new Set();
 let active=false;
 return {
  /** Return whether notification multi-selection is active. */
  get active(){return active;},
  ids,
  /** Enter multi-selection and optionally select the supplied identifier. */
  enter(id){active=true;if(id)ids.add(id);},
  /** Exit multi-selection and remove all selected identifiers. */
  exit(){active=false;ids.clear();},
  /** Clear selection and leave multi-selection mode. */
  reset(){active=false;ids.clear();},
  /** Toggle the supplied identifier in the current selection. */
  toggle(id){if(ids.has(id))ids.delete(id);else ids.add(id);},
  /** Prune selected identifiers absent from the currently visible items. */
  visible(items){
   const valid=new Set(items.map(/** Return the id field of this entry. */ item=>item.id));
   for(const id of ids)if(!valid.has(id))ids.delete(id);
   return items;
  }
 };
}

// A modal confirmation may outlive the pointer sequence by any amount of
// time. Consume the generated click until the next genuine pointerdown.
let suppressGestureClick=false;
document.addEventListener('pointerdown',/** Handle the registered browser event for module initialization. */ ()=>{suppressGestureClick=false;},true);
document.addEventListener('click',/** Handle the registered browser event for module initialization. */ event=>{
 if(!suppressGestureClick||event.detail===0)return;
 suppressGestureClick=false;
 event.preventDefault();
 event.stopImmediatePropagation();
},true);

/** Build a notification row with selection, swipe, and long-press actions. */
export function noticeCard({id,title,meta,time,read,pinned,selecting,selected,disabled,onOpen,onSelect,onPin,onDelete}){
 const card=document.createElement('article');
 card.className='notice-card message-container';
 card.dataset.noticeCard='';
 const row=document.createElement('button');
 row.type='button';row.className='notification-item message-row message-main'+(read?'':' unread')+(pinned?' pinned':'');
 row.disabled=!!disabled;
 const label=document.createElement('strong');
 label.textContent=(pinned?'置顶 · ':'')+title;
 const description=document.createElement('p');
 description.className='notification-meta';description.textContent=meta;
 const date=document.createElement('small');
 date.className='notification-time';date.textContent=time;
 const copy=document.createElement('div');
 const heading=document.createElement('div');
 heading.className='message-title';heading.append(label);
 if(!read)heading.append(document.createElement('i'));
 copy.append(heading,description,date);
 const badge=document.createElement('span');
 badge.className='message-icon blue';
 badge.setAttribute('aria-hidden','true');
 badge.innerHTML='<svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>';
 if(!selecting)row.append(badge);
 row.append(copy);
 if(selecting){
  row.setAttribute('aria-pressed',String(selected));
  row.prepend(Object.assign(document.createElement('span'),{className:'select-circle '+(selected?'checked':''),textContent:selected?'✓':'□'}));
 }
 const actions=document.createElement('div');
 actions.className='notice-swipe-action';actions.setAttribute('aria-hidden','true');
 const icon=document.createElement('span'),verb=document.createElement('span');
 actions.append(icon,verb);
 card.append(actions,row);
 const keys=[onDelete?'Delete':'',onPin?'P':'','Shift+Space'].filter(Boolean);
 row.setAttribute('aria-keyshortcuts',keys.join(' '));
 row.onkeydown=/** Invoke supported delete, pin, or selection shortcuts without treating modified keys as row actions. */ event=>{
  const action=event.key==='Delete'?onDelete:event.key.toLowerCase()==='p'?onPin:event.shiftKey&&event.code==='Space'?onSelect:null;
  if(!action||event.altKey||event.ctrlKey||event.metaKey)return;
  event.preventDefault();
  if(!event.repeat)action(id);
 };
 /** Return the width-relative swipe threshold capped for wider rows. */
 const threshold=()=>Math.min(112,Math.round(row.offsetWidth*.32));
 /** Expose the available swipe action for the current drag direction. */
 function reveal(dx){
  const direction=dx<0?'delete':'pin';
  if(!(dx<0?onDelete:onPin)||!dx){delete card.dataset.swipe;row.style.removeProperty('--notice-drag');return;}
  if(card.dataset.swipe!==direction){
   card.dataset.swipe=direction;
   icon.innerHTML=direction==='delete'
    ?'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M3 6h18M8 6V3h8v3M6 6l1 15h10l1-15M10 10v7m4-7v7"/></svg>'
    :'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="m16 3 5 5-3 1-4 4v4l-2 2-4-4-4 5m4-5-4-4 2-2h4l4-4 2-2Z"/></svg>';
   verb.textContent=direction==='delete'?'删除':pinned?'取消置顶':'置顶';
  }
  card.classList.toggle('notice-swipe-armed',Math.abs(dx)>=threshold());
  card.classList.toggle('notice-swipe-label',Math.abs(dx)>=(direction==='pin'&&pinned?86:60));
  row.style.setProperty('--notice-drag',Math.sign(dx)*Math.min(Math.abs(dx),row.offsetWidth)+'px');
 }
 let pointer=null,timer;
 /** End the pointer gesture and clear its transient drag state. */
 function finish(){
  clearTimeout(timer);pointer=null;delete card.dataset.noticePointer;card.classList.remove('notice-swipe-dragging','notice-swipe-armed');
  row.style.removeProperty('--notice-drag');
 }
 row.onclick=/** Select or open the notification according to the current selection mode. */ ()=>{
  (selecting?onSelect:onOpen)?.(id);
 };
 row.oncontextmenu=/** Suppress the browser default for this handled event. */ event=>event.preventDefault();
 row.onpointerdown=/** Update timeout from the current control state. */ event=>{
  if(!event.isPrimary||event.button!==0)return;
  pointer={id:event.pointerId,x:event.clientX,y:event.clientY,axis:null};
  card.dataset.noticePointer='';
  timer=setTimeout(/** Run the scheduled update for noticeCard. */ ()=>{
   if(!pointer||pointer.axis||!card.isConnected)return;
   suppressGestureClick=true;
   finish();onSelect(id);
  },460);
 };
 row.onpointermove=/** Queue the selected files after picker validation. */ event=>{
  if(pointer?.id!==event.pointerId)return;
  const dx=event.clientX-pointer.x,dy=event.clientY-pointer.y;
  if(!pointer.axis&&Math.max(Math.abs(dx),Math.abs(dy))>=10){
   clearTimeout(timer);
   pointer.axis=Math.abs(dx)>Math.abs(dy)*1.25?'x':'y';
   if(pointer.axis==='x'){
    card.classList.add('notice-swipe-dragging');
    row.setPointerCapture?.(event.pointerId);
   }
  }
  if(pointer.axis==='x'&&!selecting)reveal(dx);
 };
 row.onpointerup=/** Finish or cancel the current recording gesture. */ event=>{
  if(pointer?.id!==event.pointerId)return;
  const dx=event.clientX-pointer.x,dy=event.clientY-pointer.y;
  const horizontal=pointer.axis==='x';
  finish();
  if(horizontal||Math.abs(dy)>=10)suppressGestureClick=true;
  if(!horizontal||selecting||!card.isConnected)return;
  if(dx<=-threshold())onDelete?.(id);
  if(dx>=threshold())onPin?.(id);
 };
 row.onpointercancel=finish;
 row.onlostpointercapture=/** Finish or cancel the current recording gesture. */ event=>{if(event.target===row)finish();};
 row.onpointerleave=/** Finish or cancel the current recording gesture. */ ()=>{if(pointer?.axis!=='x')finish();};
 return card;
}

/** Build selection and bulk controls using the current visible items. */
export function noticeSelectionBar({state,items,onChange,onRead,onDelete,disabled=false}){
 const root=document.createElement('div');
 root.className='notice-selection-bar '+(state.active?'bulk-tools':'list-tools');
 /** Append a non-submitting selection action button. */
 function add(text,action,locked=false){
  const button=document.createElement('button');
  button.type='button';button.className='secondary';button.textContent=text;
  button.disabled=disabled||locked;button.onclick=action;root.append(button);
 }
 if(!state.active){
  add('多选',/** Notify the caller of the changed control state. */ ()=>{state.enter();onChange();},!items.length);
  const hint=document.createElement('small');
  hint.textContent='键盘聚焦消息后：Shift+空格选择，可用时按 P 置顶、Delete 删除';
  root.append(hint);
  return root;
 }
 const count=document.createElement('span');
 count.textContent='已选 '+state.ids.size+'/'+items.length;
 root.append(count);
 add(state.ids.size===items.length&&items.length?'取消全选':'全选当前结果',/** Queue the selected files after picker validation. */ ()=>{
  const all=state.ids.size===items.length;
  state.ids.clear();
  if(!all)for(const item of items)state.ids.add(item.id);
  onChange();
 },!items.length);
 if(onRead)add('标已读',onRead,!state.ids.size||state.ids.size>200);
 if(onDelete)add('删除',onDelete,!state.ids.size||state.ids.size>200);
 add('退出多选',/** Notify the caller of the changed control state. */ ()=>{state.exit();onChange();});
 return root;
}
