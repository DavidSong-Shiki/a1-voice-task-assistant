import {useEffect,useRef,useState} from 'react';
export function useRecovery<T>(account:string,active:boolean,value:T,onRestore:(value:T)=>void){
 const key='a1-ui-recovery:'+account;
 const [available,setAvailable]=useState(false),[failed,setFailed]=useState(false);
 const latest=useRef(value);latest.current=value;
 useEffect(()=>{try{setAvailable(!!localStorage.getItem(key));}catch{setFailed(true)}},[key,active]);
 const discard=()=>{try{localStorage.removeItem(key);setAvailable(false);}catch{setFailed(true)}};
 useEffect(()=>{
  if(!active)return;
  const save=()=>{try{localStorage.setItem(key,JSON.stringify(latest.current));setFailed(false);}catch{setFailed(true)}};
  save();
  const leave=(e:BeforeUnloadEvent)=>{save();e.preventDefault();e.returnValue='';};
  window.addEventListener('beforeunload',leave);window.addEventListener('pagehide',save);
  return()=>{window.removeEventListener('beforeunload',leave);window.removeEventListener('pagehide',save);};
 },[active,key,value]);
 return {available,failed,discard,restore:()=>{try{const stored=localStorage.getItem(key);if(stored){onRestore(JSON.parse(stored));setAvailable(false)}}catch{setFailed(true)}}};
}
