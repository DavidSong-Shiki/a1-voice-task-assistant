/**
 * Accessible popup wrapper used by workbench sheets instead of the base popup.
 * Coordinates stacked focus traps, background inertness, and reduced motion.
 * Only the top active layer may handle keyboard navigation; restore prior focus on close.
 */
import {useEffect,useRef,useState,useId,type ComponentProps} from 'react';
import {Popup as BasePopup} from 'antd-mobile';
const layers:HTMLElement[]=[];let locks=0,originalInert=false;
const focusable='button:not(:disabled),a[href],input:not(:disabled),textarea:not(:disabled),select:not(:disabled),[tabindex]:not([tabindex="-1"])';
/** Render a popup with stacked focus containment and background interaction locks. */
export function Popup(props:ComponentProps<typeof BasePopup>){
 const[reduce,setReduce]=useState(/** Return the matches field of this entry. */ ()=>matchMedia('(prefers-reduced-motion: reduce)').matches);
 const body=useRef<HTMLDivElement>(null),latest=useRef(props);latest.current=props;
 const titleId=useId();
 useEffect(/** Synchronize browser state for Popup with the current dependencies. */ ()=>{const media=matchMedia('(prefers-reduced-motion: reduce)'),update=/** Synchronize the reduced-motion preference with the current media query. */ ()=>setReduce(media.matches);media.addEventListener('change',update);return/** Remove the installed event listener during cleanup. */ ()=>media.removeEventListener('change',update)},[]);
 useEffect(/** Synchronize browser state for Popup with the current dependencies. */ ()=>{
  if(!props.visible)return;
  const previous=document.activeElement as HTMLElement|null;let el:HTMLElement|null=null,observer:MutationObserver|null=null;
  // Nested popups share the inert lock; only the final close restores the original state.
  const root=document.getElementById('root');if(locks++===0)originalInert=root?.inert||false;
  if(root)root.inert=true;
  /** Focus the close control, or the popup itself when no close control exists. */
  const focusFirst=()=>{if(el){const close=el.querySelector<HTMLElement>('button[aria-label^="关闭"]');(close||el).focus({preventScroll:true});}};
  /** Register the mounted layer and associate its heading with the dialog. */
  const setup=()=>{if(el)return;el=body.current;if(!el)return;layers.push(el);const heading=el.querySelector('h2');if(heading){heading.id=titleId;el.setAttribute('aria-labelledby',titleId);}if(!el.contains(document.activeElement))focusFirst();};
  const frame=requestAnimationFrame(/** Run the scheduled update for Popup. */ ()=>{setup();if(!el){observer=new MutationObserver(/** Disconnect the mounted DOM observer. */ ()=>{if(body.current){observer?.disconnect();setup();}});observer.observe(document.body,{childList:true,subtree:true});}});
  /** Return whether this layer owns focus without a higher confirmation dialog. */
  const isTop=()=>el&&layers.at(-1)===el&&!document.querySelector('[data-formal-leave-confirm]')&&!Array.from(document.querySelectorAll('.adm-dialog')).some(/** Test the entry against the Popup selection condition. */ n=>n.getBoundingClientRect().width>0);
  /** Handle Escape and wrap Tab focus only for the active popup. */
  const key=(e:KeyboardEvent)=>{
   if(!el)setup();
   if(!el&&e.key==='Escape'){e.preventDefault();latest.current.onMaskClick?.(e as never);return;}
   if(!isTop()||!el)return;
   if(e.key==='Escape'){e.preventDefault();e.stopPropagation();const close=el.querySelector<HTMLButtonElement>('button[aria-label^="关闭"]');if(close)close.click();else latest.current.onMaskClick?.(e as never);return;}
   if(e.key!=='Tab')return;
   const nodes=Array.from(el.querySelectorAll<HTMLElement>(focusable)).filter(/** Test the entry against the Popup selection condition. */ n=>n.getClientRects().length&&!n.closest('[inert],[aria-hidden="true"]'));
   const index=nodes.indexOf(document.activeElement as HTMLElement);
   if(!nodes.length){e.preventDefault();el.focus();return;}
   if(e.shiftKey&&index<=0){e.preventDefault();nodes.at(-1)!.focus();}
   else if(!e.shiftKey&&(index<0||index===nodes.length-1)){e.preventDefault();nodes[0].focus();}
  };
  /** Return escaped focus to the active popup. */
  const focus=(e:FocusEvent)=>{if(isTop()&&el&&!el.contains(e.target as Node))focusFirst();};
  document.addEventListener('keydown',key,true);document.addEventListener('focusin',focus,true);
  return/** Remove event listeners and release state owned by this mounted view. */ ()=>{cancelAnimationFrame(frame);observer?.disconnect();document.removeEventListener('keydown',key,true);document.removeEventListener('focusin',focus,true);if(el){const index=layers.indexOf(el);if(index>=0)layers.splice(index,1);}locks=Math.max(0,locks-1);if(root)root.inert=locks>0||originalInert;
   requestAnimationFrame(/** Run the scheduled update for Popup. */ ()=>{if(layers.length)layers.at(-1)?.focus({preventScroll:true});else{if(previous?.isConnected&&!previous.closest('[inert]'))previous.focus({preventScroll:true});else document.getElementById('main-content')?.focus({preventScroll:true});}});
  };
 },[props.visible,titleId]);
 if(reduce&&!props.visible)return null;
 return <BasePopup {...props} className={[props.className,reduce?'instant-popup':''].filter(Boolean).join(' ')}><div ref={body} role="dialog" aria-modal="true" aria-label="工作台对话框" tabIndex={-1} style={{display:'contents'}}>{props.children}</div></BasePopup>;
}
