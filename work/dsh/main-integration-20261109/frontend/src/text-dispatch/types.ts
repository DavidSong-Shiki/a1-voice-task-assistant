/**
 * Defines command, assignment, directory, and capability contracts used by dispatch views.
 * The contract originated in the isolated text-dispatch backend and is consumed by the typed client.
 * Carry unknown workflow fields through and display unresolved codes without guessing.
 */
// Text dispatch contract types — mirror of work/dsh/text-dispatch-20261109/backend/src/app/text_dispatch.py.
// READ-ONLY backend contract snapshot, provisional until Main reconciles. Frontend must not invent
// fields; unknown fields are carried through untouched so the UI degrades without guessing.

export type TextCommandState =
  | 'draft' | 'processing' | 'succeeded' | 'needs_attention'
  | 'blocked' | 'unknown' | 'cancelled' | 'failed';

export type TextCommandStatus =
  | 'draft' | 'processing' | 'dispatched' | 'needs_review'
  | 'blocked' | 'unknown' | 'cancelled' | 'failed';

// backend STATUS_MAP (text_dispatch.py:23)
export const STATE_TO_STATUS: Record<TextCommandState, TextCommandStatus> = {
  draft: 'draft',
  processing: 'processing',
  succeeded: 'dispatched',
  needs_attention: 'needs_review',
  blocked: 'blocked',
  unknown: 'unknown',
  cancelled: 'cancelled',
  failed: 'failed',
};

export type WorkflowPhase = 'queued' | 'extracting' | 'applying' | 'complete' | null;

export interface TextCommandWorkflow {
  state: TextCommandState;
  phase?: WorkflowPhase;
  code?: string | null;
  evidence_kind?: string | null;
  deadline_at?: string | null;
  queued_at?: string | null;
  person_selection?: { id: string; state: string } | null;
  [key: string]: unknown;
}

export interface Resource {
  action_id?: string;
  resource_kind: 'task' | 'task_request';
  resource_id: string;
  category: string;
  status?: string;
  title?: string;
  assignee?: { id: string; name?: string } | null;
  due_at?: string | null;
  no_due?: boolean;
  task_saved: boolean;
  external_delivery: 'not_sent' | string;
}

export interface TextCommand {
  id: string;
  version: number;
  /** Public request identity, equal to body.idempotency_key (Main adds this to the view). */
  request_key: string;
  text: string;
  text_sha256?: string;
  entered_at?: string;
  source_type?: string;
  created_at?: string;
  deleted?: boolean;
  created_by?: { id: string; name?: string };
  state: TextCommandState;
  status?: TextCommandStatus;
  workflow: TextCommandWorkflow;
  task_saved: boolean;
  external_delivery: string;
  notifications_sent: boolean;
  resources: Resource[];
  code?: string | null;
  reason?: string | null;
  [key: string]: unknown;
}

export interface Assignment {
  id: string;
  version: number;
  /** Public request identity, equal to body.idempotency_key (Main adds this to the view). */
  request_key: string;
  title: string;
  assignee_id?: string;
  category: string;
  due_at?: string | null;
  no_due?: boolean;
  created_at?: string;
  deleted?: boolean;
  created_by?: { id: string; name?: string };
  state: string;
  resource_id?: string | null;
  task_saved: boolean;
  external_delivery: string;
  notifications_sent: boolean;
  resources: Resource[];
  [key: string]: unknown;
}

export interface TextCommandList {
  items: TextCommand[];
  scope: string;
}

export interface AssignmentList {
  items: Assignment[];
  scope: string;
}

export interface TextDispatchCapability {
  text_command_dispatch_enabled: boolean;
  structured_assignment_enabled: boolean;
  provider_evidence?: string;
  automatic_dispatch_blocked_code?: string | null;
  model_budget?: Record<string, unknown>;
  scope?: string;
  external_delivery?: string;
  single_item_only?: boolean;
  [key: string]: unknown;
}

export interface DirectoryDepartment {
  id: string;
  name: string;
  path: { id: string; name: string }[];
}

// Mirror of directory_provider.public_employee: the real /employees item has a
// `departments` array (id/name/path), NOT a flat `department` string. `assignable`
// is true for every present employee. Older mocks used `department`; it is kept
// optional only as a tolerated legacy alias and is not produced by the real API.
export interface DirectoryEmployee {
  id: string;
  name: string;
  departments: DirectoryDepartment[];
  availability?: string;
  assignable?: boolean;
  identity_source?: string;
  account_activated?: boolean;
  identity_evidence?: string;
  department?: string;
  [key: string]: unknown;
}

/** Best-effort display label from the real departments array (falls back to legacy alias). */
export function departmentLabel(person: DirectoryEmployee): string {
  const deps = Array.isArray(person.departments) ? person.departments : [];
  if (deps.length) return deps.map(/** Transform this item into the corresponding view or data value. */ d => d.name).join(' · ');
  return typeof person.department === 'string' ? person.department : '';
}

// backend REVIEW_REASONS (text_dispatch.py:29)
export const REVIEW_REASONS: Record<string, string> = {
  MODEL_ATTENTION_REQUIRED: '指令信息不完整或需人工核对',
  MODEL_CANDIDATE_INVALID: '模型候选结果无效，需人工核对',
  PERSON_RESOLUTION_REQUIRED: '负责人不明确或未匹配，需人工选择',
  PERSON_SELECTION_REQUIRED: '负责人不唯一，需人工选择',
  PERSON_EVIDENCE_NOT_UNIQUE: '负责人证据不唯一，需人工选择',
  PERSON_RECIPIENT_CONFLICT: '原文负责人与选择冲突，需人工核对',
  PERSON_DIRECTORY_CHANGED_REVIEW: '目录已变化，需重新核对负责人',
  DEADLINE_UNRESOLVED: '截止时间不明确，需人工补填',
  DEADLINE_IN_PAST: '截止时间已过期，需人工核对',
  DUE_CONFLICT: '截止时间存在冲突，需人工核对',
  DUE_CONFIRMATION_REQUIRED: '缺少截止时间或明确不设截止',
  MULTI_ACTION_REVIEW_REQUIRED: '多条指令需人工逐条确认',
  ACTION_KIND_UNSUPPORTED: '指令类型不支持自动下派，需人工处理',
  TASK_SELECTION_REQUIRED: '需要选择关联任务',
  TIMEZONE_REQUIRED: '录入时间缺少时区',
  INPUT_TIME_OR_INSTRUCTION_REQUIRES_REVIEW: '录入时间或指令需核对',
};

/** Return a known review explanation or preserve an unknown backend code. */
export function reasonLabel(code?: string | null): string {
  if (!code) return '需要人工核对处理结果';
  return REVIEW_REASONS[code] ?? code;
}

export const STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  processing: '处理中',
  dispatched: '已下派到工作台',
  needs_review: '待核对',
  blocked: '已阻断',
  unknown: '结果待核对',
  cancelled: '已取消',
  failed: '未下派',
};

export const PHASE_LABELS: Record<string, string> = {
  queued: '正在排队理解指令',
  extracting: '正在理解指令',
  applying: '正在校验并下派',
  complete: '处理完成',
};
