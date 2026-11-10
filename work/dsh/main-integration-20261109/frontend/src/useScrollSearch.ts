import {useLayoutEffect,type RefObject} from 'react';

/** One scroll owner for the shared search and the directory's local search. */
export function useScrollSearch(ref:RefObject<HTMLDivElement>,revision:string){
 useLayoutEffect(()=>{
  const scroller=ref.current,workspace=scroller?.closest<HTMLElement>('.workspace');
  if(!scroller||!workspace)return;
  let last=scroller.scrollTop,travel=0,direction=0,hidden=false;
  const bars=()=>Array.from(workspace.querySelectorAll<HTMLElement>('.scroll-search'));
  const show=(next:boolean)=>{
   if(hidden===next)return;
   hidden=next;workspace.classList.toggle('search-collapsed',next);
   bars().forEach(el=>{el.inert=next;});
   travel=0;
  };
  workspace.classList.remove('search-collapsed');bars().forEach(el=>{el.inert=false;});
  const headerSearch=workspace.querySelector<HTMLElement>('.topbar>.scroll-search');
  const measure=()=>{if(headerSearch)workspace.style.setProperty('--search-space',`${headerSearch.getBoundingClientRect().height}px`);};
  measure();
  const observer=new ResizeObserver(measure);if(headerSearch)observer.observe(headerSearch);
  const focused=()=>!!document.activeElement?.closest('.scroll-search');
  const scroll=()=>{
   const y=Math.max(0,Math.min(scroller.scrollTop,scroller.scrollHeight-scroller.clientHeight));
   const delta=y-last;last=y;
   if(focused()||y<=8){show(false);return;}
   if(Math.abs(delta)<1)return;
   const nextDirection=Math.sign(delta);
   if(direction!==nextDirection){travel=0;direction=nextDirection;}
   travel+=Math.abs(delta);
   if(travel>=12){show(delta>0&&y>48);travel=0;}
  };
  const focus=()=>{if(focused())show(false);};
  scroller.addEventListener('scroll',scroll,{passive:true});workspace.addEventListener('focusin',focus);
  return()=>{observer.disconnect();scroller.removeEventListener('scroll',scroll);workspace.removeEventListener('focusin',focus);workspace.classList.remove('search-collapsed');bars().forEach(el=>{el.inert=false;});};
 },[ref,revision]);
}
