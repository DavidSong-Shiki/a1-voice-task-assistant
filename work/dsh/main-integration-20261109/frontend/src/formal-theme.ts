import {useEffect,useLayoutEffect,useState} from 'react';

export type ThemePreference='system'|'light'|'dark';
const storageKey='a1-leader-theme-preference';
const mediaQuery='(prefers-color-scheme: dark)';

export function useFormalTheme() {
  const [preference,setPreference]=useState<ThemePreference>(() => {
    const initial=document.documentElement.dataset.themePreference;
    return initial==='light'||initial==='dark'?initial:'system';
  });
  const [systemDark,setSystemDark]=useState(()=>matchMedia(mediaQuery).matches);

  useEffect(()=>{
    const media=matchMedia(mediaQuery);
    const sync=()=>setSystemDark(media.matches);
    sync();
    if(typeof media.addEventListener==='function'){
      media.addEventListener('change',sync);
      return ()=>media.removeEventListener('change',sync);
    }
    media.addListener(sync);
    return ()=>media.removeListener(sync);
  },[]);

  const theme=preference==='system'?(systemDark?'dark':'light'):preference;
  useLayoutEffect(()=>{
    document.documentElement.dataset.theme=theme;
    document.documentElement.dataset.themePreference=preference;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content',theme==='dark'?'#0c0c0c':'#f7f7f8');
  },[theme,preference]);

  function chooseTheme(value:ThemePreference) {
    setPreference(value);
    try {
      if(value==='system')localStorage.removeItem(storageKey);
      else localStorage.setItem(storageKey,value);
    } catch {/* A browser that blocks storage can still apply the selection for this page. */}
  }
  return {theme,preference,chooseTheme};
}
