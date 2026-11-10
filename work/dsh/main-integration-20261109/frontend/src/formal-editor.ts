import {createContext,useContext,useEffect,useRef,useState} from 'react';
import {Dialog} from 'antd-mobile';

type Edit = {dirty:boolean;busy:boolean;error:boolean};
export const EditorGuard=createContext<(state:()=>Edit)=>()=>void>(()=>()=>{});
export function useEditorState(state:Edit) {
  const register=useContext(EditorGuard);
  const latest=useRef(state);latest.current=state;
  useEffect(()=>register(()=>latest.current),[register]);
}
export function useLocalEdit<T>(key:string,fallback:T,isValid:(value:unknown)=>boolean=()=>true) {
  const [initial]=useState(()=>{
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
  function write(next:T) {
    setValue(next);setDirty(true);
    try {if(!key)throw Error();localStorage.setItem(key,JSON.stringify(next));setError(false);}
    catch {setError(true);}
  }
  function clear() {
    try {if(key)localStorage.removeItem(key);setDirty(false);setError(false);setValue(fallback);}
    catch {setError(true);}
  }
  return {value,write,clear,error,dirty,recovered:initial.recovered};
}
export function askToLeave() {
  const title='离开当前编辑？';
  const previous=document.activeElement instanceof HTMLElement?document.activeElement:null;
  return new Promise<boolean>(resolve=>{
    let proceed=false;
    let cleanup=()=>{};
    let dialog:ReturnType<typeof Dialog.show>;
    const install=()=>{
      const layer=document.querySelector<HTMLElement>('[role="dialog"][aria-label="'+title+'"]');
      if(!layer)return;
      const buttons=Array.from(layer.querySelectorAll<HTMLButtonElement>('button:not(:disabled)'));
      if(!buttons.length)return;
      observer.disconnect();
      layer.setAttribute('aria-modal','true');
      layer.dataset.formalLeaveConfirm='';
      buttons[0]?.focus({preventScroll:true});
      const keys=(event:KeyboardEvent)=>{
        if(event.key==='Escape'){event.preventDefault();event.stopImmediatePropagation();dialog.close();}
        if(event.key!=='Tab'||!buttons.length)return;
        const index=buttons.indexOf(document.activeElement as HTMLButtonElement);
        if(index<0||event.shiftKey&&index===0||!event.shiftKey&&index===buttons.length-1){
          event.preventDefault();buttons[event.shiftKey?buttons.length-1:0].focus({preventScroll:true});
        }
      };
      const focus=(event:FocusEvent)=>{
        if(event.target instanceof Node&&!layer.contains(event.target))buttons[0]?.focus({preventScroll:true});
      };
      document.addEventListener('keydown',keys,true);
      document.addEventListener('focusin',focus,true);
      cleanup=()=>{delete layer.dataset.formalLeaveConfirm;document.removeEventListener('keydown',keys,true);document.removeEventListener('focusin',focus,true);};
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
        {key:'leave',text:'保留草稿并离开',bold:true,onClick:()=>{proceed=true;}},
      ]],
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
