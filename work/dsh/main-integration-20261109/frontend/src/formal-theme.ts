/**
 * Workbench theme preference hook for light, dark, and system appearance.
 * Synchronizes media changes, document attributes, and local preference storage.
 * A storage failure must still allow the selected theme for the current session.
 */
import {useEffect,useLayoutEffect,useState} from 'react';

export type ThemePreference='system'|'light'|'dark';
const storageKey='a1-leader-theme-preference';
const mediaQuery='(prefers-color-scheme: dark)';

/** Track preference and system appearance while applying the effective document theme. */
export function useFormalTheme() {
  const [preference,setPreference]=useState<ThemePreference>(/** Initialize recovered or derived state for useFormalTheme. */ () => {
    const initial=document.documentElement.dataset.themePreference;
    return initial==='light'||initial==='dark'?initial:'system';
  });
  const [systemDark,setSystemDark]=useState(/** Return the matches field of this entry. */ ()=>matchMedia(mediaQuery).matches);

  useEffect(/** Synchronize browser state for useFormalTheme with the current dependencies. */ ()=>{
    const media=matchMedia(mediaQuery);
    /** Update system appearance from the prefers-color-scheme query. */
    const sync=()=>setSystemDark(media.matches);
    sync();
    if(typeof media.addEventListener==='function'){
      media.addEventListener('change',sync);
      return /** Remove the installed event listener during cleanup. */ ()=>media.removeEventListener('change',sync);
    }
    media.addListener(sync);
    return /** Release the resources and transient state owned by this operation. */ ()=>media.removeListener(sync);
  },[]);

  const theme=preference==='system'?(systemDark?'dark':'light'):preference;
  useLayoutEffect(/** Synchronize browser state for useFormalTheme with the current dependencies. */ ()=>{
    document.documentElement.dataset.theme=theme;
    document.documentElement.dataset.themePreference=preference;
    document.querySelector('meta[name="theme-color"]')?.setAttribute('content',theme==='dark'?'#0c0c0c':'#f7f7f8');
  },[theme,preference]);

  /** Apply the selected theme and persist explicit preferences when storage is available. */
  function chooseTheme(value:ThemePreference) {
    setPreference(value);
    try {
      if(value==='system')localStorage.removeItem(storageKey);
      else localStorage.setItem(storageKey,value);
    } catch {/* A browser that blocks storage can still apply the selection for this page. */}
  }
  return {theme,preference,chooseTheme};
}
