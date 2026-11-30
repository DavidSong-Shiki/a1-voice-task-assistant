/**
 * Touch gesture wrapper for draft rows in the formal draft list.
 * Exposes reveal, open, and delete callbacks while keeping vertical scrolling usable.
 * A horizontal drag must not also activate the row click.
 */
import {useRef,useState,type ReactNode} from 'react';
import {MoreHorizontal,Trash2} from 'lucide-react';

/** Horizontal intent must win before capture; vertical scrolling remains native. */
/** Render a swipeable draft row while separating horizontal drag from row activation. */
export function SwipeDraft({children,label,opened,onReveal,onOpen,onDelete,deletable}:{children:ReactNode;label:string;opened:boolean;onReveal:(open:boolean)=>void;onOpen:()=>void;onDelete:()=>void;deletable:boolean}) {
  const start=useRef<{x:number;y:number;base:number;axis:''|'x'|'y'}|null>(null);
  const moved=useRef(false);
  const [drag,setDrag]=useState<number|null>(null);
  // The action rail is 88 pixels wide; pointer handling waits for horizontal intent before capture.
  const offset=drag??(opened?-88:0);
  return <div className={'swipe-draft'+(opened?' is-open':'')} onKeyDown={/** Toggle the draft row action reveal. */ e=>{if(e.key==='Escape'&&opened){e.preventDefault();onReveal(false);}}}>
    {deletable&&<button type="button" className="swipe-draft-delete" style={{visibility:offset<0?'visible':'hidden'}} tabIndex={opened?0:-1} aria-hidden={!opened} aria-label={'删除草稿：'+label} onClick={onDelete}><Trash2 size={21} aria-hidden="true"/><span>删除</span></button>}
    <div className={'swipe-draft-face'+(drag!==null?' is-dragging':'')} style={{transform:`translateX(${offset}px)`}}
      onPointerDown={/** Remember the pointer origin and existing reveal offset before choosing a drag axis. */ e=>{if(!deletable||e.button!==0)return;start.current={x:e.clientX,y:e.clientY,base:opened?-88:0,axis:''};moved.current=false;}}
      onPointerMove={/** Update pointer capture from the current control state. */ e=>{const s=start.current;if(!s)return;const dx=e.clientX-s.x,dy=e.clientY-s.y;if(!s.axis&&Math.max(Math.abs(dx),Math.abs(dy))>8)s.axis=Math.abs(dx)>Math.abs(dy)*1.3?'x':'y';if(s.axis==='x'){moved.current=true;e.currentTarget.setPointerCapture(e.pointerId);setDrag(Math.max(-88,Math.min(0,s.base+dx)));}}}
      onPointerUp={/** Toggle the draft row action reveal. */ e=>{const s=start.current;if(s?.axis==='x'){onReveal(s.base+e.clientX-s.x<-36);e.currentTarget.releasePointerCapture(e.pointerId);}start.current=null;setDrag(null);}}
      onPointerCancel={/** Update drag from the current control state. */ ()=>{start.current=null;setDrag(null);}}
      onClickCapture={/** Consume the click generated after a horizontal drag so it cannot open the draft. */ e=>{if(moved.current){e.preventDefault();e.stopPropagation();moved.current=false;}}}>
      <button type="button" className="draft-open" onClick={/** Toggle the draft row action reveal. */ ()=>opened?onReveal(false):onOpen()} onKeyDown={/** Toggle the draft row action reveal. */ e=>{if(deletable&&e.key==='ArrowLeft'){e.preventDefault();onReveal(true);}if(e.key==='Escape')onReveal(false);}}>{children}</button>
      {deletable&&<button type="button" className="draft-options" aria-label={'草稿操作：'+label} aria-expanded={opened} onClick={/** Toggle the draft row action reveal. */ ()=>onReveal(!opened)}><MoreHorizontal size={20} aria-hidden="true"/></button>}
    </div>
  </div>;
}
