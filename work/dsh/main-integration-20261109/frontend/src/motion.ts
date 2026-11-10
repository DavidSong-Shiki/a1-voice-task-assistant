import {useLayoutEffect,useRef} from 'react';
import {Globals} from '@react-spring/web';
const curve='cubic-bezier(.23,1,.32,1)';
// Animate the existing node without remounting inputs or losing scroll/focus.
export function useSurfaceMotion(selector:string,revision:string){
 const previous=useRef(revision),running=useRef<Animation|null>(null);
 useLayoutEffect(()=>{
  if(previous.current===revision)return;previous.current=revision;
  const el=document.querySelector<HTMLElement>(selector);
  if(!el)return;
  if(document.documentElement.dataset.edgeBack||document.documentElement.dataset.input==='keyboard'||matchMedia('(prefers-reduced-motion: reduce)').matches){running.current?.cancel();return}
  const current=running.current?.playState==='running'?getComputedStyle(el):null;
  const from=current?{opacity:current.opacity,transform:current.transform}:{opacity:'.72',transform:'translateY(5px)'};
  running.current?.cancel();
  running.current=el.animate([from,{opacity:1,transform:'translateY(0)'}],{duration:180,easing:curve});
 },[selector,revision]);
 useLayoutEffect(()=>()=>running.current?.cancel(),[]);
}
export function useInputMode(){useLayoutEffect(()=>{
 const media=matchMedia('(prefers-reduced-motion: reduce)');
 const sync=()=>Globals.assign({skipAnimation:media.matches||document.documentElement.dataset.input==='keyboard'});
 sync();media.addEventListener('change',sync);
 const pointer=()=>{document.documentElement.dataset.input='pointer';sync()};
 const key=()=>{document.documentElement.dataset.input='keyboard';sync();document.getAnimations().forEach(a=>{try{a.finish()}catch{a.cancel()}})};
 document.addEventListener('pointerdown',pointer,true);document.addEventListener('keydown',key,true);
 return()=>{media.removeEventListener('change',sync);document.removeEventListener('pointerdown',pointer,true);document.removeEventListener('keydown',key,true)};
},[])}
