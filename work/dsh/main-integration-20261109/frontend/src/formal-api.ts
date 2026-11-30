/**
 * Authenticated HTTP client and session contracts for the formal workbench.
 * Shared by task, directory, recording, and notification pages.
 * Confine requests to this origin, reject redirects, and abort work when the session closes.
 */
import {recordingGuidance} from './recording-feedback';
export const leader = '/api/v1/leader';
const auth = '/api/v1/auth';
const demoMvp = '/api/v1/demo-mvp';
export const idPath = encodeURIComponent;

export interface Session {
  mode: string;
  user: {id: string; name: string; department?: string; role: string; can_switch_to_employee?: boolean; access_scope?: unknown};
  features: Record<string, boolean>;
  capabilities?: {can_open_admin?: boolean};
  actor_binding_sha256?: string;
}
/** Return a valid server account binding or undefined when it cannot be verified. */
export function scope(session:Session) {
  return /^[a-f0-9]{64}$/.test(session.actor_binding_sha256??'') ? session.actor_binding_sha256 : undefined;
}
/** Choose the account binding or user-specific recipient-attempt scope. */
export function personAttemptScope(session:Session) {
  return scope(session)??'user:'+session.user.id;
}
const personAttemptRegistry=new Map<string,Map<string,{busy?:boolean;body:{recording_version:unknown;selection_version:unknown;action_id:unknown}}>>();
/** Return the in-memory recipient-attempt registry for one identity scope. */
export function personAttempts(binding:string) {
  let attempts=personAttemptRegistry.get(binding);
  if(!attempts){attempts=new Map();personAttemptRegistry.set(binding,attempts);}
  return attempts;
}
/** Clear recipient-attempt registries after identity lifecycle changes. */
export function clearPersonAttempts() {
  personAttemptRegistry.clear();
}
export interface Config {
  contract_version: string;
  runtime_mode: string;
  user: Session['user'];
  features: Record<string, boolean>;
  workflow: Record<string, unknown>;
  recording?: {max_bytes: number; allowed_mime_types: string[]};
  scope?: {visibility: string; assignment?: string};
  text_dispatch?: {
    text_command_dispatch_enabled: boolean;
    structured_assignment_enabled: boolean;
    automatic_dispatch_blocked_code?: string | null;
    provider_evidence?: string;
    scope?: string;
    external_delivery?: string;
    single_item_only?: boolean;
    [key: string]: unknown;
  };
}
// Both legacy and current restricted assignment contracts use the scoped
// employee endpoint. Never infer full-company browsing from the owner's role.
/** Return whether directory browsing must use a restricted assignment scope. */
export function scopedDirectory(config: Config, session: Session) {
  // Ordinary members browse the company directory; only delegate sessions are
  // pinned to the two-person grant.
  return session.user.access_scope !== 'member' && (session.user.access_scope === 'delegated_owner_recipient' || Boolean(config.scope?.assignment));
}
/** Return whether the session has ordinary member access scope. */
export function isMember(session: Session) {
  return session.user.access_scope === 'member';
}
/** Carry HTTP status and server error code alongside a readable message. */
export class ApiError extends Error {
  /** Initialize the typed API error with its original message, status, and code. */
  constructor(public status: number, public code: string, message: string) {super(message);}
}
const labels: Record<string,string> = {
  WORKBENCH_SNAPSHOT_CHANGED:'读取期间任务有更新，请重新读取。',
  AUTH_REQUIRED: '请在钉钉重新登录',
  NOT_FOUND: '该记录不存在或当前账号无权访问',
  VERSION_CONFLICT: '记录已更新，请刷新后重新核对',
  TASK_NOT_ARCHIVABLE: '只有已完成或已取消的任务可以归档。',
  TASK_ARCHIVED: '任务已归档，不能继续处理；可先恢复任务。',
  EXPORT_RANGE_REQUIRED: '请选择导出起止日期。',
  INVALID_DATE_FILTER: '日期范围无效，请检查起止日期。',
  EXPORT_RANGE_TOO_LARGE: '导出范围最长 365 天，请缩短日期范围。',
  INVALID_TASK_FILTER: '任务筛选条件无效，请刷新后重试。',
  DIRECTORY_STALE: '通讯录已过期，后台会自动更新。请稍后重新读取；持续未恢复请联系管理员。草稿已保留。',
  DIRECTORY_SYNC_RUNNING: '通讯录正在同步，请稍后重新读取。草稿已保留。',
  DIRECTORY_SYNC_FAILED: '通讯录同步未完成，后台会重试。请稍后重新读取；持续失败请联系管理员。',
  DIRECTORY_PERMISSION_UNAVAILABLE: '无法读取钉钉通讯录，请联系管理员检查通讯录权限。草稿已保留。',
  DIRECTORY_CHANGE_REVIEW_REQUIRED: '通讯录人员变化较大，需要管理员核对后恢复下派。草稿已保留。',
  DIRECTORY_NOT_READY: '通讯录尚未准备好，请稍后重新读取或联系管理员。',
  DIRECTORY_DISPATCH_DISABLED: '通讯录下派授权已停用，请联系管理员。',
  DIRECTORY_VERSION_CHANGED: '组织目录已更新，请按新目录重审',
  DIRECTORY_REVIEW_REQUIRED: '通讯录需要重新核对，请按最新目录重审。',
  CSRF_REQUIRED: '会话校验失败，请重新登录',
  FEATURE_DISABLED: '当前会话未开放该功能',
  ORIGIN_REJECTED: '当前入口未获授权',
};
/** Read and decode the host-only CSRF cookie, returning empty text on invalid encoding. */
export function csrf() {
  const value = document.cookie.match(/(?:^|;\s*)__Host-a1_personal_csrf=([^;]*)/)?.[1] ?? '';
  try {return decodeURIComponent(value);} catch {return '';}
}
/** Own authenticated workbench requests and cancel them when the session closes. */
export class FormalApi {
  employeeId='';
  leaderId='';
  actorBinding='';
  #controller = new AbortController();
  #closed = false;
  /** Initialize the API client with an optional unauthorized-session callback. */
  constructor(private readonly onUnauthorized?: () => void) {}
  /** Return whether this client still accepts requests. */
  get current() {return !this.#closed;}
  /** Close this client and abort all requests bound to its session. */
  close() {
    this.#closed = true;
    this.#controller.abort();
  }
  /** Fetch a same-origin URL with linked cancellation and a 20-second timeout. */
  request = async (path: string, init: RequestInit = {}) => {
    // Validate the destination before attaching session credentials; redirects are rejected by fetch below.
    const url = new URL(path, location.origin);
    if (!path.startsWith('/') || url.origin !== location.origin || !this.current) throw Error('请求已停止');
    const controller = new AbortController();
    const signal = this.#controller.signal;
    /** Propagate caller or session cancellation to the request controller. */
    const abort = () => controller.abort();
    if (init.signal?.aborted) abort();
    signal.addEventListener('abort', abort, {once:true});
    init.signal?.addEventListener('abort', abort, {once:true});
    // Bound each request independently while linking it to both caller and session cancellation.
    const timeout = window.setTimeout(abort, 20000);
    try {
      const response = await fetch(url, {...init, credentials:'same-origin', cache:'no-store', redirect:'error', signal:controller.signal});
      if (!this.current) throw Error('会话已变化');
      if (response.status === 401) this.onUnauthorized?.();
      return response;
    } finally {
      clearTimeout(timeout);
      signal.removeEventListener('abort', abort);
      init.signal?.removeEventListener('abort', abort);
    }
  };
  /** Read a JSON response and translate HTTP failures into typed workbench errors. */
  async json<T>(path: string, init?: RequestInit): Promise<T> {
    const response = await this.request(path, init);
    const data = await response.json().catch(/** Return null when the response body cannot be decoded as JSON. */ () => null);
    if (response.ok && !this.current) throw Error('会话已变化');
    if (!response.ok) {
      const code = data?.error?.code ?? data?.detail?.code ?? data?.detail;
      const name = typeof code === 'string' ? code : 'REQUEST_FAILED';
      throw new ApiError(response.status, name, labels[name] ?? (recordingGuidance[name] ? recordingGuidance[name].title+'。'+recordingGuidance[name].text : undefined) ?? (response.status===408?'请求超时，结果尚未确认，请核对原提交或稍后重新读取。':response.status>=500?'服务暂时不可用，请稍后重新读取。已填写的内容会保留。':response.status===403?'当前账号没有此操作权限，请联系管理员。':response.status===404?'暂时找不到此记录，请刷新列表核对。':response.status===409?'记录已更新，请读取最新状态后再操作。':'操作未完成，请检查填写内容后重试。'));
    }
    if (!data || typeof data !== 'object') throw Error('服务端返回无法核对');
    return data as T;
  }
  // Older workflow routes share /demo-mvp with the pilot. The current cookie
  // still authenticates them server-side. This client never uses demo login.
  /** Call a workflow route with JSON and CSRF headers for writes. */
  api = <T,>(path: string, body?: unknown, options?: {signal?: AbortSignal}) =>
    this.json<T>(path.startsWith('/api/') ? path : demoMvp + path, {
      method: body === undefined ? 'GET' : 'POST',
      signal: options?.signal,
      headers: body === undefined ? {} : {'Content-Type':'application/json','X-CSRF-Token':csrf()},
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  /** Validate authenticated leader and self-employee contracts before exposing the workbench. */
  async enter(onSessionChecked?:()=>void) {
    const session = await this.api<Session>(auth + '/session');
    if (session.mode !== 'personal_pilot' || !['leader','member'].includes(session.user?.role) || !session.user.id) throw Error('请使用已加入企业通讯录的钉钉账号');
    onSessionChecked?.();
    const [config,employee]=await Promise.all([this.api<Config>(leader+'/config'),this.api<{contract_version:string;scope:string;user:{id:string;role:string}}>('/api/v1/employee/session')]);
    if(employee.contract_version!=='employee.v1'||employee.scope!=='self'||employee.user?.role!=='employee'||!employee.user.id)throw Error('本人处理范围无法核对');
    this.leaderId=session.user.id;this.employeeId=employee.user.id;this.actorBinding=session.actor_binding_sha256??'';
    const visibility = isMember(session) ? 'created_by_current_member' : 'created_by_current_leader';
    if (config.contract_version !== 'leader.v2' || config.runtime_mode !== 'personal_pilot' || config.user?.id !== session.user.id || config.scope?.visibility !== visibility) throw Error('工作台访问范围无法核对');
    return {session, config};
  }
}
