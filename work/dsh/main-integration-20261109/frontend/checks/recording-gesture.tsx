/**
 * Render the isolated HoldRecorder gesture harness served by Vite for recording-gesture.mjs.
 * Synthetic background rows expose scroll movement; data attributes count captured blobs.
 * The baseline query selects the historical recorder for comparison without backend calls.
 */
import {createRoot} from 'react-dom/client';
import '../src/style.css';
import '../src/theme.css';
import '../src/motion.css';

const baseline=new URLSearchParams(location.search).has('baseline');
const {HoldRecorder}=baseline
  ? await import('../../leader-v2-theme-20261108/src/Recorder')
  : await import('../src/Recorder');
if(baseline)await import('../../leader-v2-theme-20261108/src/formal.css');
else await import('../src/formal.css');

createRoot(document.getElementById('root')!).render(
  <div className="app formal" data-captures="0">
    <div className="workspace">
      <header className="topbar"><div className="topline">录音手势本机验收</div></header>
      <div className="main-scroll"><main>
        {Array.from({length:30},/** Render a synthetic background row so the gesture harness has scrollable content. */(_,i)=><p className="panel formal-panel" key={i}>模拟背景列表 {i+1}</p>)}
      </main></div>
      <HoldRecorder formal paused={false} onText={/** Ignore the text action because this harness tests audio gestures only. */()=>{}} onAudio={/** Count emitted audio blobs and expose their MIME type to the gesture assertions. */blob=>{
        const app=document.querySelector<HTMLElement>('.app')!;
        app.dataset.captures=String(Number(app.dataset.captures)+1);
        app.dataset.lastType=blob.type;
      }}/>
      <nav className="mobile-tabs" aria-label="主要导航"><a href="#today">今日</a><a href="#tasks">任务</a><a href="#more">更多</a></nav>
    </div>
  </div>,
);
