import {useLayoutEffect,useRef,useState,type RefObject} from 'react';
import type {Target} from './formal-data';

type Route<T> = {tab:T;target:Target|null;fromMore:boolean;search:string;filterState?:unknown};
type Entry<T> = {owner:string;index:number;route:Route<T>;scroll:number;binding?:string;modalScroll?:number};

export function useFormalHistory<T extends string>(initial:Route<T>, scroller:RefObject<HTMLDivElement>,binding:string) {
  const [entry,setEntry]=useState<Entry<T>>(()=>{
    const saved=history.state as Entry<T>|null;
    const route=binding&&saved?.binding===binding&&saved.route?.tab===initial.tab
      ? {...initial,fromMore:!initial.target&&saved.route.fromMore,search:typeof saved.route.search==='string'?saved.route.search.slice(0,200):'',filterState:saved.route.filterState}
      : initial;
    return {owner:crypto.randomUUID(),index:0,route,binding,scroll:0};
  });
  const current=useRef(entry);
  const positions=useRef(new Map<number,number>());
  const modalPositions=useRef(new Map<number,number>());
  const visibleModal=()=>Array.from(document.querySelectorAll<HTMLElement>('.sheet-popup .modal-content')).find(node=>node.getClientRects().length>0);
  function saveScroll() {
    const position=scroller.current?.scrollTop??0;
    positions.current.set(current.current.index,position);
    const modalScroll=visibleModal()?.scrollTop;
    if(modalScroll!==undefined)modalPositions.current.set(current.current.index,modalScroll);
    history.replaceState({...current.current,scroll:position,modalScroll},'');
  }
  useLayoutEffect(()=>{
    history.replaceState(current.current,'');
    function restore(event:PopStateEvent) {
      const next=event.state as Entry<T>|null;
      if(next?.owner!==current.current.owner)return;
      if(!positions.current.has(current.current.index))positions.current.set(current.current.index,scroller.current?.scrollTop??0);
      current.current={...next,scroll:positions.current.get(next.index)??next.scroll,modalScroll:modalPositions.current.get(next.index)??next.modalScroll};
      setEntry(current.current);
    }
    function scroll() {positions.current.set(current.current.index,scroller.current?.scrollTop??0);}
    function modalScroll(event:Event) {
      if(event.target===visibleModal())modalPositions.current.set(current.current.index,(event.target as HTMLElement).scrollTop);
    }
    const node=scroller.current;
    document.addEventListener('scroll',modalScroll,{capture:true,passive:true});
    node?.addEventListener('scroll',scroll,{passive:true});
    window.addEventListener('popstate',restore);
    return ()=>{node?.removeEventListener('scroll',scroll);window.removeEventListener('popstate',restore);document.removeEventListener('scroll',modalScroll,true);};
  },[scroller]);
  useLayoutEffect(()=>{
    const node=scroller.current;
    if(!node)return;
    const wanted=entry.scroll;
    const apply=()=>{node.scrollTop=wanted;return Math.abs(node.scrollTop-wanted)<2;};
    if(apply()||!node.firstElementChild)return;
    const observer=new ResizeObserver(()=>{if(apply())stop();});
    function stop(){
      observer.disconnect();
      node?.removeEventListener('wheel',stop);
      node?.removeEventListener('touchstart',stop);
      node?.removeEventListener('keydown',stop);
      node?.removeEventListener('pointerdown',stop);
    }
    observer.observe(node.firstElementChild);
    node.addEventListener('wheel',stop,{once:true,passive:true});
    node.addEventListener('touchstart',stop,{once:true,passive:true});
    node.addEventListener('keydown',stop,{once:true});
    node.addEventListener('pointerdown',stop,{once:true});
    return stop;
  },[entry,scroller]);

  useLayoutEffect(()=>{
    const wanted=entry.modalScroll??0;
    if(!wanted)return;
    let frame=0;
    const started=performance.now();
    function apply(){
      const modal=visibleModal();
      if(modal){modal.scrollTop=wanted;if(Math.abs(modal.scrollTop-wanted)<2)return;}
      if(performance.now()-started<1800)frame=requestAnimationFrame(apply);
    }
    frame=requestAnimationFrame(apply);
    const cancel=()=>cancelAnimationFrame(frame);
    document.addEventListener('pointerdown',cancel,{once:true,capture:true});
    return ()=>{cancel();document.removeEventListener('pointerdown',cancel,true);};
  },[entry]);

  function navigate(next:Route<T>,replace=false,restoreScroll=0) {
    const previous=current.current;
    if(JSON.stringify(next)===JSON.stringify(previous.route))return;
    saveScroll();
    const index=replace?previous.index:previous.index+1;
    for(const key of positions.current.keys())if(key>=index)positions.current.delete(key);
    for(const key of modalPositions.current.keys())if(key>=index)modalPositions.current.delete(key);
    const entry={owner:previous.owner,index,route:next,binding,scroll:restoreScroll};
    const url=new URL(location.href);
    url.searchParams.delete('task_id');
    if(next.target?.kind==='task'||next.target?.kind==='review'||next.target?.kind==='supplement')url.searchParams.set('task_id',next.target.id);
    url.hash='page='+encodeURIComponent(next.tab);
    if(replace)history.replaceState(entry,'',url.pathname+url.search+url.hash);
    else history.pushState(entry,'',url.pathname+url.search+url.hash);
    current.current=entry;
    setEntry(entry);
  }
  function back() {
    if(current.current.index<=0)return false;
    saveScroll();history.back();return true;
  }
  return {route:entry.route,navigate,back};
}
