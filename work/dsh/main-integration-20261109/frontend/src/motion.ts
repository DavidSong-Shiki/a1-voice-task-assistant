/**
 * Shares surface transitions and input-mode tracking between workbench entrypoints.
 * Coordinates browser animations with react-spring and accessibility preferences.
 * Preserve existing input nodes and suppress motion during keyboard use.
 */
import {useLayoutEffect,useRef} from 'react';
import {Globals} from '@react-spring/web';
const curve='cubic-bezier(.23,1,.32,1)';
// Animate the existing node without remounting inputs or losing scroll/focus.
/** Animate an existing surface on revision changes unless input or motion preferences forbid it. */
export function useSurfaceMotion(selector:string,revision:string){
 const previous=useRef(revision),running=useRef<Animation|null>(null);
 useLayoutEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>{
  if(previous.current===revision)return;previous.current=revision;
  const el=document.querySelector<HTMLElement>(selector);
  if(!el)return;
  if(document.documentElement.dataset.edgeBack||document.documentElement.dataset.input==='keyboard'||matchMedia('(prefers-reduced-motion: reduce)').matches){running.current?.cancel();return}
  // Continue from the visible animation state so rapid view changes do not jump backward.
  const current=running.current?.playState==='running'?getComputedStyle(el):null;
  const from=current?{opacity:current.opacity,transform:current.transform}:{opacity:'.72',transform:'translateY(5px)'};
  running.current?.cancel();
  running.current=el.animate([from,{opacity:1,transform:'translateY(0)'}],{duration:180,easing:curve});
 },[selector,revision]);
 useLayoutEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>/** Clean up resources retained by the enclosing effect. */ ()=>running.current?.cancel(),[]);
}
/** Track pointer and keyboard input and synchronize motion suppression. */
export function useInputMode(){useLayoutEffect(/** Keep component state and browser resources synchronized; synchronize browser state. */ ()=>{
 const media=matchMedia('(prefers-reduced-motion: reduce)');
 /** Synchronize react-spring suppression with reduced motion and keyboard input. */
 const sync=()=>Globals.assign({skipAnimation:media.matches||document.documentElement.dataset.input==='keyboard'});
 sync();media.addEventListener('change',sync);
 /** Switch to pointer mode and refresh motion preferences. */
 const pointer=()=>{document.documentElement.dataset.input='pointer';sync()};
 /** Switch to keyboard mode and finish or cancel active animations. */
 const key=()=>{document.documentElement.dataset.input='keyboard';sync();document.getAnimations().forEach(/** Settle the current operation for each item. */ a=>{try{a.finish()}catch{a.cancel()}})};
 document.addEventListener('pointerdown',pointer,true);document.addEventListener('keydown',key,true);
 return/** Remove registered browser listeners during lifecycle cleanup. */ ()=>{media.removeEventListener('change',sync);document.removeEventListener('pointerdown',pointer,true);document.removeEventListener('keydown',key,true)};
},[])}
