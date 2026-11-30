/**
 * Local edit persistence and navigation protection for workbench editors.
 * Registers dirty and busy state with EditorGuard and asks before abandoning edits.
 * Storage failures remain visible; leave confirmation must contain and restore focus.
 */
import {createContext,useContext,useEffect,useRef,useState} from 'react';
import {Dialog} from 'antd-mobile';

type Edit = {dirty:boolean;busy:boolean;error:boolean};
export const EditorGuard=createContext<(state:()=>Edit)=>()=>void>(/** Return a no-op unregister callback when no editor guard provider is installed. */ ()=>/** Provide a no-op callback when the caller supplies no handler. */ ()=>{});
/** Register the latest editor state for navigation protection. */
export function useEditorState(state:Edit) {
  const register=useContext(EditorGuard);
  const latest=useRef(state);latest.current=state;
  useEffect(/** Synchronize browser state for useEditorState with the current dependencies. */ ()=>register(/** Return the current field of this entry. */ ()=>latest.current),[register]);
}
/** Recover and persist validated local edits while exposing storage failures. */
export function useLocalEdit<T>(key:string,fallback:T,isValid:(value:unknown)=>boolean=/** Accept this value without additional validation. */ ()=>true) {
  const [initial]=useState(/** Initialize recovered or derived state for useLocalEdit. */ ()=>{
    if(!key)return {value:fallback,recovered:false,error:false};
    try {
      const stored=localStorage.getItem(key);
      const value=stored===null?fallback:JSON.parse(stored) as T;
      if(stored!==null&&!isValid(value))throw Error('无效的本机草稿');
      return {value,recovered:stored!==null,error:false};
    } catch {return {value:fallback,recovered:false,error:true};}
  });
  const [value,setValue]=useState(initial.value);
  const [error,setError]=useState(initial.error);
  const [dirty,setDirty]=useState(initial.recovered);
  /** Update the local edit and persist it, exposing failures without losing current text. */
  function write(next:T) {
    setValue(next);setDirty(true);
    try {if(!key)throw Error();localStorage.setItem(key,JSON.stringify(next));setError(false);}
    catch {setError(true);}
  }
  /** Remove the saved edit and restore its fallback only after storage cleanup succeeds. */
  function clear() {
    try {if(key)localStorage.removeItem(key);setDirty(false);setError(false);setValue(fallback);}
    catch {setError(true);}
  }
  return {value,write,clear,error,dirty,recovered:initial.recovered};
}
/** Ask whether to abandon edits while containing and restoring confirmation focus. */
export function askToLeave() {
  const title='离开当前编辑？';
  const previous=document.activeElement instanceof HTMLElement?document.activeElement:null;
  return new Promise<boolean>(/** Start the asynchronous operation and settle its promise from completion callbacks. */ resolve=>{
    let proceed=false;
    /** Start with a no-op cleanup until confirmation listeners are installed. */
    let cleanup=()=>{};
    let dialog:ReturnType<typeof Dialog.show>;
    /** Attach keyboard and focus containment once the confirmation dialog is mounted. */
    const install=()=>{
      const layer=document.querySelector<HTMLElement>('[role="dialog"][aria-label="'+title+'"]');
      if(!layer)return;
      const buttons=Array.from(layer.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'));
      if(!buttons.length)return;
      observer.disconnect();
      layer.setAttribute('aria-modal','true');
      layer.dataset.formalLeaveConfirm='';
      buttons[0]?.focus({preventScroll:true});
      /** Handle Escape and cyclic Tab focus within the leave confirmation. */
      const keys=(event:KeyboardEvent)=>{
        if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();dialog.close();}
        if(event.key!=='Tab'||!buttons.length)return;
        const index=buttons.indexOf(document.activeElement as HTMLButtonElement);
        if(index<0||event.shiftKey&&index===0||!event.shiftKey&&index===buttons.length-1){
          event.preventDefault();buttons[event.shiftKey?buttons.length-1:0].focus({preventScroll:true});
        }
      };
      /** Keep focus within the active leave confirmation. */
      const focus=(event:FocusEvent)=>{
        if(event.target instanceof Node&&!layer.contains(event.target))buttons[0]?.focus({preventScroll:true});
      };
      document.addEventListener('keydown',keys,true);
      document.addEventListener('focusin',focus,true);
      cleanup=/** Start with a no-op cleanup until confirmation listeners are installed. */ ()=>{delete layer.dataset.formalLeaveConfirm;document.removeEventListener('keydown',keys,true);document.removeEventListener('focusin',focus,true);};
    };
    const observer=new MutationObserver(install);
    observer.observe(document.body,{childList:true,subtree:true});
    dialog=Dialog.show({
      title,
      'aria-label':title,
      content:'未提交的文字已保留为本机草稿，可回到此处继续编辑。附件需要重新选择。',
      closeOnAction:true,
      actions:[[
        {key:'continue',text:'继续编辑'},
        {key:'leave',text:'保留草稿并离开',bold:true,/** Record the explicit choice to abandon local edits. */ onClick:()=>{proceed=true;}},
      ]],
      /** Disconnect the mounted DOM observer. */
      afterClose:()=>{
        observer.disconnect();
        cleanup();
        if(!proceed&&previous?.isConnected)previous.focus({preventScroll:true});
        resolve(proceed);
      },
    });
    install();
  });
}
