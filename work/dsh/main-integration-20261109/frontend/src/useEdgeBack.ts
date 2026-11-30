/**
 * Adds mobile left-edge back gestures to workbench surfaces and modal shells.
 * Calls the supplied navigation callback after a committed swipe and restores temporary styles.
 * Avoid inputs and recording gestures and respect reduced-motion preferences.
 */
import {useEffect,useRef} from 'react';

// Touch movement owns the transform; only release/cancellation is animated.
/** Register mobile edge-swipe navigation and restore temporary styles during cleanup. */
export function useEdgeBack(onBack:()=>void,enabled:boolean){
 const action=useRef(onBack),allowed=useRef(enabled);action.current=onBack;allowed.current=enabled;
 useEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>{
  type Drag={id:number,x:number,y:number,horizontal:boolean,offset:number,el:HTMLElement|null,transform:string,transition:string,willChange:string};
  let start:Drag|null=null,animation:Animation|null=null,active:Drag|null=null,frame=0,settling=false;
  /** Return whether the user requests reduced motion. */
  const reduced=()=>matchMedia('(prefers-reduced-motion: reduce)').matches;
  /** Cancel gesture motion and restore original surface styles and markers. */
  const restore=()=>{
   cancelAnimationFrame(frame);animation?.cancel();animation=null;
   if(active?.el){const {el,transform,transition,willChange}=active;el.style.transform=transform;el.style.transition=transition;el.style.willChange=willChange;}
   active=null;settling=false;delete document.documentElement.dataset.edgeBack;
  };
  /** Animate a committed or cancelled swipe before guarded back navigation. */
  const settle=(commit:boolean)=>{
   const s=start;start=null;if(!s)return;
   if(!s.el||reduced()){restore();if(commit)action.current();return;}
   settling=true;
   // Forms may open a discard confirmation or step back: keep their surface available.
   const guarded=!!s.el.closest('.adm-popup');
   const destination=commit&&!guarded?innerWidth:0;
   animation=s.el.animate([{transform:`translate3d(${s.offset}px,0,0)`},{transform:`translate3d(${destination}px,0,0)`}],{duration:200,easing:getComputedStyle(document.documentElement).getPropertyValue('--ease-out').trim()||'cubic-bezier(.23,1,.32,1)',fill:'forwards'});
   animation.onfinish=/** Complete guarded back navigation and restore the gesture surface on the next frame. */ ()=>{
    if(commit&&allowed.current)action.current();
    // Keep the navigation render from also running its ordinary vertical entrance.
    frame=requestAnimationFrame(/** Restore temporary state when the scheduled callback runs. */ ()=>{restore();});
   };
  };
  /** Settle the current swipe to its starting position without navigating. */
  const cancel=()=>settle(false);
  /** Start a one-finger mobile edge gesture outside forms and recording controls. */
  const begin=(e:TouchEvent)=>{
   if(settling)return;
   if(start)cancel();
   if(!allowed.current||innerWidth>760||e.touches.length!==1||document.documentElement.classList.contains('recording-gesture'))return;
   const t=e.touches[0],target=e.target as HTMLElement;
   // A 24-pixel edge strip avoids ordinary interactions and editable controls.
   if(t.clientX>24||target.closest('input,textarea,select,.hold-dock,.hold-overlay,.adm-dialog'))return;
   start={id:t.identifier,x:t.clientX,y:t.clientY,horizontal:false,offset:0,el:null,transform:'',transition:'',willChange:''};
  };
  /** Recognize horizontal intent and translate the active surface without stealing vertical scrolling. */
  const move=(e:TouchEvent)=>{
   if(!start)return;if(!allowed.current||e.touches.length!==1){cancel();return;}
   const t=Array.from(e.touches).find(/** Match the requested item using its identity or selection fields. */ t=>t.identifier===start!.id);if(!t){cancel();return;}
   const dx=t.clientX-start.x,dy=t.clientY-start.y;
   if(!start.horizontal&&Math.abs(dy)>12&&Math.abs(dy)>Math.abs(dx)){cancel();return;}
   if(!start.horizontal&&dx>12&&dx>Math.abs(dy)*1.5){
    start.horizontal=true;
    const surfaces=Array.from(document.querySelectorAll<HTMLElement>('.modal-shell'));
    start.el=surfaces.reverse().find(/** Match the requested item using its identity or selection fields. */ el=>el.getBoundingClientRect().width>0)||document.querySelector<HTMLElement>('#main-content');
    if(start.el){const el=start.el;el.getAnimations().forEach(/** Apply the required local state or resource update to each item. */ a=>a.cancel());start.transform=el.style.transform;start.transition=el.style.transition;start.willChange=el.style.willChange;el.style.transition='none';el.style.willChange='transform';active=start;document.documentElement.dataset.edgeBack='dragging';}
   }
   if(start.horizontal){
    if(e.cancelable)e.preventDefault();e.stopPropagation();
    start.offset=Math.max(0,Math.min(dx,innerWidth));
    if(start.el&&!reduced())start.el.style.transform=`translate3d(${start.offset}px,0,0)`;
   }
  };
  /** Commit only a sufficiently long and mostly horizontal swipe that is still allowed. */
  const finish=(e:TouchEvent)=>{
   if(!start)return;const s=start,t=Array.from(e.changedTouches).find(/** Match the requested item using its identity or selection fields. */ t=>t.identifier===s.id);
   // Require 72 pixels and mostly horizontal travel to avoid accidental back navigation.
   const commit=!!(t&&s.horizontal&&allowed.current&&t.clientX-s.x>=72&&Math.abs(t.clientY-s.y)<60&&(t.clientX-s.x)>Math.abs(t.clientY-s.y)*1.5);
   if(s.horizontal){if(e.cancelable)e.preventDefault();e.stopPropagation();}
   settle(commit);
  };
  document.addEventListener('touchstart',begin,{passive:true,capture:true});document.addEventListener('touchmove',move,{passive:false,capture:true});document.addEventListener('touchend',finish,{passive:false,capture:true});document.addEventListener('touchcancel',cancel,true);window.addEventListener('blur',cancel);
  return/** Restore temporary state during lifecycle cleanup. */ ()=>{start=null;restore();document.removeEventListener('touchstart',begin,true);document.removeEventListener('touchmove',move,true);document.removeEventListener('touchend',finish,true);document.removeEventListener('touchcancel',cancel,true);window.removeEventListener('blur',cancel);};
 },[]);
}
