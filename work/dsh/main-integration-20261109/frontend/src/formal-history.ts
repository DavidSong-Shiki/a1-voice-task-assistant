/**
 * Account-bound browser history hook used by formal workbench navigation.
 * Stores routes and restores both main-page and popup scroll positions.
 * Ignore unrelated history entries and stop automatic restoration after user input.
 */
import {useLayoutEffect,useRef,useState,type RefObject} from 'react';
import type {Target} from './formal-data';

type Route<T> = {tab:T;target:Target|null;fromMore:boolean;search:string;filterState?:unknown};
type Entry<T> = {owner:string;index:number;route:Route<T>;scroll:number;binding?:string;modalScroll?:number};

/** Manage account-bound routes and restore page and modal scroll positions. */
export function useFormalHistory<T extends string>(initial:Route<T>, scroller:RefObject<HTMLDivElement>,binding:string) {
  const [entry,setEntry]=useState<Entry<T>>(/** Initialize recovered or derived state for useFormalHistory. */ ()=>{
    const saved=history.state as Entry<T>|null;
    const route=binding&&saved?.binding===binding&&saved.route?.tab===initial.tab
      ? {...initial,fromMore:!initial.target&&saved.route.fromMore,search:typeof saved.route.search==='string'?saved.route.search.slice(0,200):'',filterState:saved.route.filterState}
      : initial;
    return {owner:crypto.randomUUID(),index:0,route,binding,scroll:0};
  });
  const current=useRef(entry);
  const positions=useRef(new Map<number,number>());
  const modalPositions=useRef(new Map<number,number>());
  /** Find the currently visible popup scroll container. */
  const visibleModal=()=>Array.from(document.querySelectorAll<HTMLElement>('.sheet-popup .modal-content')).find(/** Test the entry against the useFormalHistory selection condition. */ node=>node.getClientRects().length>0);
  /** Capture main-page and modal positions for the current history entry. */
  function saveScroll() {
    const position=scroller.current?.scrollTop??0;
    positions.current.set(current.current.index,position);
    const modalScroll=visibleModal()?.scrollTop;
    if(modalScroll!==undefined)modalPositions.current.set(current.current.index,modalScroll);
    history.replaceState({...current.current,scroll:position,modalScroll},'');
  }
  useLayoutEffect(/** Synchronize browser state for useFormalHistory with the current dependencies. */ ()=>{
    history.replaceState(current.current,'');
    /** Accept owned popstate entries and restore their bound route and scroll target. */
    function restore(event:PopStateEvent) {
      const next=event.state as Entry<T>|null;
      if(next?.owner!==current.current.owner)return;
      if(!positions.current.has(current.current.index))positions.current.set(current.current.index,scroller.current?.scrollTop??0);
      current.current={...next,scroll:positions.current.get(next.index)??next.scroll,modalScroll:modalPositions.current.get(next.index)??next.modalScroll};
      setEntry(current.current);
    }
    /** Save the current main scroll position for the active entry. */
    function scroll() {positions.current.set(current.current.index,scroller.current?.scrollTop??0);}
    /** Save scroll only for the visible popup container. */
    function modalScroll(event:Event) {
      if(event.target===visibleModal())modalPositions.current.set(current.current.index,(event.target as HTMLElement).scrollTop);
    }
    const node=scroller.current;
    document.addEventListener('scroll',modalScroll,{capture:true,passive:true});
    node?.addEventListener('scroll',scroll,{passive:true});
    window.addEventListener('popstate',restore);
    return /** Remove event listeners and release state owned by this mounted view. */ ()=>{node?.removeEventListener('scroll',scroll);window.removeEventListener('popstate',restore);document.removeEventListener('scroll',modalScroll,true);};
  },[scroller]);
  useLayoutEffect(/** Synchronize browser state for useFormalHistory with the current dependencies. */ ()=>{
    const node=scroller.current;
    if(!node)return;
    const wanted=entry.scroll;
    /** Restore the saved scroll offset while layout or modal mounting is still settling. */
    const apply=()=>{node.scrollTop=wanted;return Math.abs(node.scrollTop-wanted)<2;};
    if(apply()||!node.firstElementChild)return;
    const observer=new ResizeObserver(/** Apply the saved selection or scroll state. */ ()=>{if(apply())stop();});
    /** Disconnect automatic scroll restoration after user interaction. */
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

  useLayoutEffect(/** Synchronize browser state for useFormalHistory with the current dependencies. */ ()=>{
    const wanted=entry.modalScroll??0;
    if(!wanted)return;
    let frame=0;
    const started=performance.now();
    /** Restore the saved scroll offset while layout or modal mounting is still settling. */
    function apply(){
      const modal=visibleModal();
      if(modal){modal.scrollTop=wanted;if(Math.abs(modal.scrollTop-wanted)<2)return;}
      // Limit modal restoration to 1.8 seconds so late mounting cannot cause indefinite animation work.
      if(performance.now()-started<1800)frame=requestAnimationFrame(apply);
    }
    frame=requestAnimationFrame(apply);
    /** Cancel the pending modal scroll restoration frame. */
    const cancel=()=>cancelAnimationFrame(frame);
    document.addEventListener('pointerdown',cancel,{once:true,capture:true});
    return /** Remove event listeners and release state owned by this mounted view. */ ()=>{cancel();document.removeEventListener('pointerdown',cancel,true);};
  },[entry]);

  /** Save the current entry and push or replace a different route. */
  function navigate(next:Route<T>,replace=false,restoreScroll=0) {
    const previous=current.current;
    // Avoid duplicate route entries so back navigation keeps the expected owned history depth.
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
  /** Navigate back only when this owned history has an earlier entry. */
  function back() {
    if(current.current.index<=0)return false;
    saveScroll();history.back();return true;
  }
  return {route:entry.route,navigate,back};
}
