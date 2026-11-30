/**
 * Synchronizes demo workbench routes and scroll positions with browser history.
 * Used by main.tsx to restore pages and modals while respecting its pending-write guard.
 * History restoration must not create a second route entry.
 */
import {useLayoutEffect,useRef} from 'react';
export type Route={page:string,detail:string,modal:string,recordId:string,step:number,query:string,status:string,department:string,due:string,attention:string,org:string,more:boolean};
/** Parse an allowed demo page and route filters from the URL hash. */
export function readRoute():Partial<Route>{
 const p=new URLSearchParams(location.hash.slice(1)),page=p.get('page');
 const valid=['overview','tasks','attention','messages','people','drafts','history','records','more'];
 return {page:page&&valid.includes(page)?page:'overview',detail:p.get('task')||'',query:p.get('q')||'',status:p.get('status')||'all',department:p.get('department')||'全部部门',due:p.get('due')||'全部期限',attention:p.get('attention')||'all',org:p.get('org')||'设施中心',more:p.get('from')==='more'};
}
/** Serialize demo route fields while omitting their default values. */
function url(r:Route){const p=new URLSearchParams({page:r.page});if(r.detail)p.set('task',r.detail);if(r.query)p.set('q',r.query);if(r.status!=='all')p.set('status',r.status);if(r.department!=='全部部门')p.set('department',r.department);if(r.due!=='全部期限')p.set('due',r.due);if(r.attention!=='all')p.set('attention',r.attention);if(r.org!=='设施中心')p.set('org',r.org);if(r.more)p.set('from','more');return location.pathname+location.search+'#'+p;}
/** Synchronize demo routes and scroll positions with guarded browser history. */
export function useAppHistory(route:Route,restore:(r:Route)=>void,guard:()=>boolean){
 const current=useRef(route),apply=useRef(restore),protect=useRef(guard),skip=useRef(false),previous=useRef(''),index=useRef(0);
 current.current=route;apply.current=restore;protect.current=guard;
 useLayoutEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>{
  index.current=history.state?.a1Index||0;
  history.replaceState({a1Index:index.current,a1Route:current.current,scroll:history.state?.scroll||0,modalScroll:history.state?.modalScroll||0},'',url(current.current));previous.current=JSON.stringify(current.current);
  /** Restore route and scroll state unless the current write guard blocks navigation. */
  const pop=()=>{
   const state=history.state;
   if(!state?.a1Route){const next={...current.current,...readRoute(),modal:'',recordId:'',step:0};index.current++;history.replaceState({a1Index:index.current,a1Route:next,scroll:0},'',url(next));skip.current=true;apply.current(next);return;}
   if(protect.current()){const delta=index.current-state.a1Index;if(delta)history.go(delta);return;}
   index.current=state.a1Index;skip.current=true;apply.current(state.a1Route);
   requestAnimationFrame(/** Restore the retained scroll position when the scheduled callback runs. */ ()=>{document.querySelector('.main-scroll')?.scrollTo(0,state.scroll||0);document.querySelector('.modal-content')?.scrollTo(0,state.modalScroll||0);});
  };
  /** Record main-content and modal scroll positions in the current history entry. */
  const scroll=(e:Event)=>{const el=e.target;if(!(el instanceof HTMLElement))return;if(el.matches('.main-scroll'))history.replaceState({...history.state,scroll:el.scrollTop},'');if(el.matches('.modal-content'))history.replaceState({...history.state,modalScroll:el.scrollTop},'');};
  document.addEventListener('scroll',scroll,{passive:true,capture:true});window.addEventListener('popstate',pop);
  return/** Remove registered browser listeners during lifecycle cleanup. */ ()=>{document.removeEventListener('scroll',scroll,true);window.removeEventListener('popstate',pop);};
 },[]);
 useLayoutEffect(/** Keep component state and browser resources synchronized; restore the retained scroll position. */ ()=>{
  const next=JSON.stringify(route);if(next===previous.current)return;
  // Reflecting an existing history entry into React must not push another entry.
  if(skip.current){skip.current=false;previous.current=next;return;}
  const old=JSON.parse(previous.current||'{}');const push=['page','detail','modal'].some(/** Detect an item that meets the blocking or selection condition. */ k=>old[k]!==route[k as keyof Route]);
  if(push)index.current++;
  if(old.modal!==route.modal)document.querySelector('.modal-content')?.scrollTo(0,0);
  history[push?'pushState':'replaceState']({a1Index:index.current,a1Route:route,scroll:document.querySelector('.main-scroll')?.scrollTop||0,modalScroll:document.querySelector('.modal-content')?.scrollTop||0},'',url(route));previous.current=next;
 },[route]);
 return /** Run guarded back navigation during lifecycle cleanup. */ ()=>{if(index.current>0){history.back();return true;}return false;};
}
