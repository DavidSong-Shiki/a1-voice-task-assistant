/**
 * Collapses shared and directory search bars while their content container scrolls.
 * Used by both workbench entrypoints with their scroll container and route revision.
 * Focused searches stay visible and cleanup restores bar accessibility.
 */
import {useLayoutEffect,type RefObject} from 'react';

/** One scroll owner for the shared search and the directory's local search. */
export function useScrollSearch(ref:RefObject<HTMLDivElement>,revision:string){
 useLayoutEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>{
  const scroller=ref.current,workspace=scroller?.closest<HTMLElement>('.workspace');
  if(!scroller||!workspace)return;
  let last=scroller.scrollTop,travel=0,direction=0,hidden=false;
  /** Return search bars within the current workspace. */
  const bars=()=>Array.from(workspace.querySelectorAll<HTMLElement>('.scroll-search'));
  /** Apply search collapse and focusability state and reset accumulated scroll travel. */
  const show=(next:boolean)=>{
   if(hidden===next)return;
   hidden=next;workspace.classList.toggle('search-collapsed',next);
   bars().forEach(/** Apply the required local state or resource update to each item. */ el=>{el.inert=next;});
   travel=0;
  };
  workspace.classList.remove('search-collapsed');bars().forEach(/** Apply the required local state or resource update to each item. */ el=>{el.inert=false;});
  const headerSearch=workspace.querySelector<HTMLElement>('.topbar>.scroll-search');
  /** Measure header search height to reserve its layout space. */
  const measure=()=>{if(headerSearch)workspace.style.setProperty('--search-space',`${headerSearch.getBoundingClientRect().height}px`);};
  measure();
  const observer=new ResizeObserver(measure);if(headerSearch)observer.observe(headerSearch);
  /** Return whether focus is within a search bar. */
  const focused=()=>!!document.activeElement?.closest('.scroll-search');
  /** Accumulate directional scroll travel without hiding focused search controls. */
  const scroll=()=>{
   const y=Math.max(0,Math.min(scroller.scrollTop,scroller.scrollHeight-scroller.clientHeight));
   const delta=y-last;last=y;
   if(focused()||y<=8){show(false);return;}
   if(Math.abs(delta)<1)return;
   const nextDirection=Math.sign(delta);
   if(direction!==nextDirection){travel=0;direction=nextDirection;}
   travel+=Math.abs(delta);
   // Accumulated travel filters scroll jitter; search stays visible near the top.
   if(travel>=12){show(delta>0&&y>48);travel=0;}
  };
  /** Reveal search controls when a search field gains focus. */
  const focus=()=>{if(focused())show(false);};
  scroller.addEventListener('scroll',scroll,{passive:true});workspace.addEventListener('focusin',focus);
  return/** Remove registered browser listeners during lifecycle cleanup. */ ()=>{observer.disconnect();scroller.removeEventListener('scroll',scroll);workspace.removeEventListener('focusin',focus);workspace.classList.remove('search-collapsed');bars().forEach(/** Apply the required local state or resource update to each item. */ el=>{el.inert=false;});};
 },[ref,revision]);
}
