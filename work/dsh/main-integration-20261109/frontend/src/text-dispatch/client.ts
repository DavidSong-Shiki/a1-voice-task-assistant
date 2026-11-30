/**
 * Provides injected transport operations for text composition and recording corrections.
 * Connects FormalApi or demo transports to command, assignment, and employee endpoints.
 * Keep roster and authorization revisions together when selecting a recipient.
 */
// Text dispatch client — typed against the provisional backend contract
// (work/dsh/text-dispatch-20261109/backend/src/app/text_dispatch.py).
// Transport is injected so the SAME component runs against the real FormalApi
// (production, Main-integrated) and against the isolated in-memory mock (tests/demo).

import type {
  Assignment, AssignmentList, TextCommand, TextCommandList, DirectoryEmployee,
} from './types';

export type TransportRequest = <T = unknown>(
  path: string,
  body?: unknown,
  options?: { signal?: AbortSignal },
) => Promise<T>;

export interface DirectoryPage {
  items: DirectoryEmployee[];
  total: number;
  page: number;
  rosterRevision: string;
  authorizationRevision: number;
  hasMore: boolean;
  synthetic?: boolean;
}

export interface DirectoryRevisions {
  rosterRevision: string;
  authorizationRevision: number;
}

/** Carry transport status and error codes across real and demo dispatch transports. */
export class TextDispatchError extends Error {
  /** Construct a typed dispatch error with its transport status and backend code. */
  constructor(public status: number | undefined, public code: string | undefined, message: string) {
    super(message);
    this.name = 'TextDispatchError';
  }
}

// Structural helpers: production transport throws ApiError (from formal-api), the mock
// transport throws TextDispatchError. Both carry a numeric `status` and a string `code`.
/** Read a numeric status from a structural transport error. */
export function errorStatus(error: unknown): number | undefined {
  if (error && typeof error === 'object' && 'status' in error) {
    const value = (error as { status?: unknown }).status;
    return typeof value === 'number' ? value : undefined;
  }
  return undefined;
}

/** Read a string code from a structural transport error. */
export function errorCode(error: unknown): string | undefined {
  if (error && typeof error === 'object' && 'code' in error) {
    const value = (error as { code?: unknown }).code;
    return typeof value === 'string' ? value : undefined;
  }
  return undefined;
}

/** Classify explicit client-error responses except request timeouts as rejected writes. */
export function isDefinitelyRejected(error: unknown): boolean {
  const status = errorStatus(error);
  return status !== undefined && status >= 400 && status < 500 && status !== 408;
}

const LEADER = '/api/v1/leader';

// Real /employees response shape (directory_routes.employees). Revisions are echoed
// even on the first request when no roster/authorization revision is supplied, which
// is how delegated actors (forbidden from /departments) still obtain them.
interface RawEmployeesResponse {
  items: DirectoryEmployee[];
  total: number;
  page: number;
  page_size: number;
  has_more?: boolean;
  roster_revision: string;
  authorization_revision: number;
  simulation?: boolean;
}

const PAGE_SIZE = 50;

/** Encode employee query and page parameters with optional directory revisions. */
function employeesQuery(revisions: DirectoryRevisions | null, query: string, page: number): string {
  const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
  const q = query.trim();
  if (q) params.set('q', q);
  if (revisions) {
    params.set('roster_revision', revisions.rosterRevision);
    params.set('authorization_revision', String(revisions.authorizationRevision));
  }
  return params.toString();
}

/** Validate directory pagination and reject incomplete or changed revision pairs. */
function parseEmployees(value: RawEmployeesResponse, expected: DirectoryRevisions | null): DirectoryPage {
  if (!Array.isArray(value.items) || !Number.isSafeInteger(value.total) || value.total < 0) {
    throw new TextDispatchError(undefined, 'DIRECTORY_INVALID', '成员列表响应不完整。');
  }
  if (typeof value.roster_revision !== 'string' || !value.roster_revision ||
      !Number.isSafeInteger(value.authorization_revision) || value.authorization_revision < 1) {
    throw new TextDispatchError(undefined, 'DIRECTORY_NOT_READY', '通讯录或下派授权版本尚未核实。');
  }
  if (!Number.isSafeInteger(value.page) || value.page < 1) {
    throw new TextDispatchError(undefined, 'DIRECTORY_INVALID', '成员列表分页信息不完整。');
  }
  // Do not combine a recipient roster with authorization from a different revision.
  if (expected && (value.roster_revision !== expected.rosterRevision ||
      value.authorization_revision !== expected.authorizationRevision)) {
    throw new TextDispatchError(undefined, 'DIRECTORY_VERSION_CHANGED', '通讯录版本已变化，请重新读取。');
  }
  return {
    items: value.items,
    total: value.total,
    page: value.page,
    rosterRevision: value.roster_revision,
    authorizationRevision: value.authorization_revision,
    hasMore: value.has_more === true,
    synthetic: value.simulation === true,
  };
}

/**
 * First directory read: fetch /employees WITHOUT revisions (supported even for
 * delegated actors, unlike /departments which is 403 for them). The response carries
 * the current roster/authorization revisions for all subsequent guarded requests.
 */
export function loadDirectoryFirstPage(request: TransportRequest, signal?: AbortSignal): Promise<DirectoryPage> {
  return request<RawEmployeesResponse>(
    LEADER + '/employees?' + employeesQuery(null, '', 1), undefined, { signal },
  ).then(/** Validate the returned directory page after the asynchronous result arrives. */ value => parseEmployees(value, null));
}

/**
 * Revision-guarded employee search/pagination. Passes the SAME revisions the first
 * read returned; any echo mismatch surfaces as DIRECTORY_VERSION_CHANGED so the UI
 * can re-read instead of silently dispatching against a stale roster.
 */
export function loadAssignablePeople(
  request: TransportRequest,
  revisions: DirectoryRevisions,
  query: string,
  page: number,
  signal?: AbortSignal,
): Promise<DirectoryPage> {
  return request<RawEmployeesResponse>(
    LEADER + '/employees?' + employeesQuery(revisions, query, page), undefined, { signal },
  ).then(/** Validate the returned directory page after the asynchronous result arrives. */ value => parseEmployees(value, revisions));
}

/** Expose typed command, assignment, and directory operations over an injected transport. */
export class TextDispatchClient {
  /** Bind the injected transport and leader prefix without issuing requests. */
  constructor(
    private readonly request: TransportRequest,
    private readonly leaderPath: string = LEADER,
  ) {}

  /** Submit text with the caller-owned idempotency key and original entry time. */
  createTextCommand(input: { idempotency_key: string; text: string; entered_at: string }): Promise<TextCommand> {
    return this.request<TextCommand>(this.leaderPath + '/text-commands', {
      idempotency_key: input.idempotency_key,
      text: input.text,
      entered_at: input.entered_at,
    });
  }

  /** Read one command by encoded ID with optional cancellation. */
  getTextCommand(id: string, signal?: AbortSignal): Promise<TextCommand> {
    return this.request<TextCommand>(this.leaderPath + '/text-commands/' + encodeURIComponent(id), undefined, { signal });
  }

  /** Read visible command receipts for interrupted-write reconciliation. */
  listTextCommands(signal?: AbortSignal): Promise<TextCommandList> {
    return this.request<TextCommandList>(this.leaderPath + '/text-commands', undefined, { signal });
  }

  /** Cancel a command using its version and a cancellation key. */
  cancelTextCommand(id: string, input: { idempotency_key: string; version: number }): Promise<TextCommand & { operation?: string }> {
    return this.request<TextCommand & { operation?: string }>(
      this.leaderPath + '/text-commands/' + encodeURIComponent(id) + '/cancel', {
        idempotency_key: input.idempotency_key,
        version: input.version,
      },
    );
  }

  /** Create an execution assignment with a deadline choice and directory revisions. */
  createAssignment(input: {
    idempotency_key: string; title: string; assignee_id: string; due_at: string | null;
    no_due: boolean; roster_revision: string; authorization_revision: number;
  }): Promise<Assignment> {
    return this.request<Assignment>(this.leaderPath + '/assignments', {
      idempotency_key: input.idempotency_key,
      title: input.title,
      assignee_id: input.assignee_id,
      ...(input.due_at ? { due_at: input.due_at } : {}),
      no_due: input.no_due,
      category: 'execution',
      roster_revision: input.roster_revision,
      authorization_revision: input.authorization_revision,
    });
  }

  /** Read one assignment by encoded ID with optional cancellation. */
  getAssignment(id: string, signal?: AbortSignal): Promise<Assignment> {
    return this.request<Assignment>(this.leaderPath + '/assignments/' + encodeURIComponent(id), undefined, { signal });
  }

  /** Read visible assignment receipts for original-key reconciliation. */
  listAssignments(signal?: AbortSignal): Promise<AssignmentList> {
    return this.request<AssignmentList>(this.leaderPath + '/assignments', undefined, { signal });
  }

  /** Read the initial employee page and its revisions through the bound transport. */
  loadDirectoryFirstPage(signal?: AbortSignal): Promise<DirectoryPage> {
    return loadDirectoryFirstPage(this.request, signal);
  }

  /** Search or paginate employees using the supplied revision pair. */
  loadAssignablePeople(revisions: DirectoryRevisions, query: string, page: number, signal?: AbortSignal): Promise<DirectoryPage> {
    return loadAssignablePeople(this.request, revisions, query, page, signal);
  }
}

/** Beijing timezone wall-clock anchor used for the bounded `entered_at` field. */
export function enteredAtNow(): string {
  return new Date().toISOString();
}

/** Format the current instant as a Shanghai wall-clock label. */
export function beijingNowLabel(): string {
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false,
  }).format(new Date());
}
