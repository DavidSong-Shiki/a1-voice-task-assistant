/**
 * Persists account-scoped editor recovery state for the demo workbench.
 * Exposes explicit restore and discard actions and saves active drafts on page exit.
 * Storage failures stay visible to callers instead of silently claiming a saved draft.
 */
import {useEffect,useRef,useState} from 'react';
/** Save account editor state and expose explicit restore and discard actions. */
export function useRecovery<T>(account:string,active:boolean,value:T,onRestore:(value:T)=>void){
 // Switching accounts selects a different recovery slot.
 const key='a1-ui-recovery:'+account;
 const [available,setAvailable]=useState(false),[failed,setFailed]=useState(false);
 const latest=useRef(value);latest.current=value;
 useEffect(/** Keep component state and browser resources synchronized; update available state. */ ()=>{try{setAvailable(!!localStorage.getItem(key));}catch{setFailed(true)}},[key,active]);
 /** Remove the account recovery draft and report storage failures. */
 const discard=()=>{try{localStorage.removeItem(key);setAvailable(false);}catch{setFailed(true)}};
 useEffect(/** Keep component state and browser resources synchronized; save the current recovery state. */ ()=>{
  if(!active)return;
  /** Persist the latest editor value and expose storage failures. */
  const save=()=>{try{localStorage.setItem(key,JSON.stringify(latest.current));setFailed(false);}catch{setFailed(true)}};
  save();
  /** Save the latest editor state and request a browser leave warning. */
  const leave=(e:BeforeUnloadEvent)=>{save();e.preventDefault();e.returnValue='';};
  window.addEventListener('beforeunload',leave);window.addEventListener('pagehide',save);
  return/** Remove registered browser listeners during lifecycle cleanup. */ ()=>{window.removeEventListener('beforeunload',leave);window.removeEventListener('pagehide',save);};
 },[active,key,value]);
 return {available,failed,discard,restore:/** Read saved recovery state and pass it to the explicit restore callback. */ ()=>{try{const stored=localStorage.getItem(key);if(stored){onRestore(JSON.parse(stored));setAvailable(false)}}catch{setFailed(true)}}};
}
