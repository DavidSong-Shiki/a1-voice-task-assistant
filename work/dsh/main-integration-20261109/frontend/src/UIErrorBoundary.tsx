/**
 * Top-level React rendering recovery boundary for the workbench.
 * Replaces a failed subtree with a reload action and recovery guidance.
 * Reloading must preserve browser draft and attachment storage.
 */
import {Component,type ReactNode} from 'react';
/** Catch descendant render failures and preserve browser data during recovery. */
export class UIErrorBoundary extends Component<{children:ReactNode},{failed:boolean}>{
 state={failed:false};
 /** Switch the boundary to its recovery view after a render failure. */
 static getDerivedStateFromError(){return {failed:true};}
 /** Render children until a failure, then show a reload control. */
 render(){
  if(!this.state.failed)return this.props.children;
  return <main className="ui-recovery-page" role="alert"><h1>页面暂时无法显示</h1><p>请重新加载页面。此操作不会清空本机保存的草稿和附件。</p><button onClick={/** Reload the page while retaining existing browser storage. */ ()=>location.reload()}>重新加载</button><p>如果问题持续，请保留当前浏览器数据并反馈发生问题的页面。</p></main>;
 }
}
