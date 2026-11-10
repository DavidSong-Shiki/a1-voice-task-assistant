import {useEffect,useRef,useState,useId,type ComponentProps} from 'react';
import {Popup as BasePopup} from 'antd-mobile';
const layers:HTMLElement[]=[];let locks=0,originalInert=false;
const focusable='button:not(:disabled),a[href],input:not(:disabled),textarea:not(:disabled),select:not(:disabled),[tabindex]:not([tabindex="-1"])';
export function Popup(props:ComponentProps<typeof BasePopup>){
 const[reduce,setReduce]=useState(()=>matchMedia('(prefers-reduced-motion: reduce)').matches);
 const body=useRef<HTMLDivElement>(null),latest=useRef(props);latest.current=props;
 const titleId=useId();
 useEffect(()=>{const media=matchMedia('(prefers-reduced-motion: reduce)'),update=()=>setReduce(media.matches);media.addEventListener('change',update);return()=>media.removeEventListener('change',update)},[]);
 useEffect(()=>{
  if(!props.visible)return;
  const previous=document.activeElement as HTMLElement|null;let el:HTMLElement|null=null,observer:MutationObserver|null=null;
  const root=document.getElementById('root');if(locks++===0)originalInert=root?.inert||false;
  if(root)root.inert=true;
  const focusFirst=()=>{if(el){const close=el.querySelector<HTMLElement>('button[aria-label^="关闭"]');(close||el).focus({preventScroll:true});}};
  const setup=()=>{if(el)return;el=body.current;if(!el)return;layers.push(el);const heading=el.querySelector('h2');if(heading){heading.id=titleId;el.setAttribute('aria-labelledby',titleId);}if(!el.contains(document.activeElement))focusFirst();};
  const frame=requestAnimationFrame(()=>{setup();if(!el){observer=new MutationObserver(()=>{if(body.current){observer?.disconnect();setup();}});observer.observe(document.body,{childList:true,subtree:true});}});
  const isTop=()=>el&&layers.at(-1)===el&&!document.querySelector('[data-formal-leave-confirm]')&&!Array.from(document.querySelectorAll('.adm-dialog')).some(n=>n.getBoundingClientRect().width>0);
  const key=(e:KeyboardEvent)=>{
   if(!el)setup();
   if(!el&&e.key==='Escape'){e.preventDefault();latest.current.onMaskClick?.(e as never);return;}
   if(!isTop()||!el)return;
   if(e.key==='Escape'){e.preventDefault();e.stopPropagation();const close=el.querySelector<HTMLButtonElement>('button[aria-label^="关闭"]');if(close)close.click();else latest.current.onMaskClick?.(e as never);return;}
   if(e.key!=='Tab')return;
   const nodes=Array.from(el.querySelectorAll<HTMLElement>(focusable)).filter(n=>n.getClientRects().length&&!n.closest('[inert],[aria-hidden="true"]'));
   const index=nodes.indexOf(document.activeElement as HTMLElement);
   if(!nodes.length){e.preventDefault();el.focus();return;}
   if(e.shiftKey&&index<=0){e.preventDefault();nodes.at(-1)!.focus();}
   else if(!e.shiftKey&&(index<0||index===nodes.length-1)){e.preventDefault();nodes[0].focus();}
  };
  const focus=(e:FocusEvent)=>{if(isTop()&&el&&!el.contains(e.target as Node))focusFirst();};
  document.addEventListener('keydown',key,true);document.addEventListener('focusin',focus,true);
  return()=>{cancelAnimationFrame(frame);observer?.disconnect();document.removeEventListener('keydown',key,true);document.removeEventListener('focusin',focus,true);if(el){const index=layers.indexOf(el);if(index>=0)layers.splice(index,1);}locks=Math.max(0,locks-1);if(root)root.inert=locks>0||originalInert;
   requestAnimationFrame(()=>{if(layers.length)layers.at(-1)?.focus({preventScroll:true});else{if(previous?.isConnected&&!previous.closest('[inert]'))previous.focus({preventScroll:true});else document.getElementById('main-content')?.focus({preventScroll:true});}});
  };
 },[props.visible,titleId]);
 if(reduce&&!props.visible)return null;
 return <BasePopup {...props} className={[props.className,reduce?'instant-popup':''].filter(Boolean).join(' ')}><div ref={body} role="dialog" aria-modal="true" aria-label="工作台对话框" tabIndex={-1} style={{display:'contents'}}>{props.children}</div></BasePopup>;
}
