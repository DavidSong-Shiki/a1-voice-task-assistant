/**
 * Provide same-origin HTTP requests, admin endpoint handlers, and browser downloads.
 * Admin pages use this module to exchange JSON with the backend and receive structured errors.
 * Mutations include the CSRF cookie token; identifiers are encoded before entering URL paths.
 */
const CSRF_COOKIE = '__Host-a1_personal_csrf';

/** Represent an HTTP failure with its status, backend code, and structured details. */
export class ApiError extends Error {
  /** Initialize the error message, HTTP status, backend code, and details. */
  constructor(status, code, message, details) {
    super(message || code || '请求失败');
    this.status = status;
    this.code = code || 'REQUEST_FAILED';
    this.details = details;
  }
}

/** Decode the CSRF cookie, returning an empty token when absent or malformed. */
function csrf() {
  const entry = document.cookie.split('; ').find(/** Find the cookie entry containing the CSRF token. */ (item) => item.startsWith(CSRF_COOKIE + '='));
  if (!entry) return '';
  try {
    return decodeURIComponent(entry.slice(CSRF_COOKIE.length + 1));
  } catch {
    return '';
  }
}

/** Send a same-origin request and return its decoded body or throw a structured ApiError. */
export async function request(path, { method = 'GET', body, signal, headers = {} } = {}) {
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    signal,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      // Read-only methods do not need the cookie-to-header CSRF proof used by mutations.
      ...(method === 'GET' || method === 'HEAD' ? {} : { 'X-CSRF-Token': csrf() }),
      ...headers,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const type = response.headers.get('content-type') || '';
  const value = type.includes('application/json') ? await response.json() : await response.text();
  if (!response.ok) {
    const error = (value && value.error) || {};
    const problem = new ApiError(response.status, error.code, error.message, error.details);
    // Preserve server throttling guidance for the login gate instead of choosing a retry here.
    problem.retry_after_seconds = value?.retry_after_seconds;
    throw problem;
  }
  return value;
}

const admin = '/api/v1/admin';
/** Encode query parameters while omitting missing and empty values. */
const query = (params) => {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? '?' + text : '';
};

/** Expose admin endpoint handlers; mutation callers supply required versions and request keys. */
export const api = {
  /** Read feedback counts. */
  feedbackSummary: (signal) => request(admin + '/feedback/summary', { signal }),
  /** Read a filtered cursor page of feedback. */
  feedbackList: (params, signal) => request(admin + '/feedback' + query(params), { signal }),
  /** Read one feedback item. */
  feedbackDetail: (id, signal) => request(admin + '/feedback/' + encodeURIComponent(id), { signal }),
  /** Update feedback status and note using the supplied version. */
  feedbackStatus: (id, body) => request(admin + '/feedback/' + encodeURIComponent(id) + '/status', { method: 'POST', body }),
  /** End the admin session. */
  logout: () => request(admin + '/auth/logout', { method: 'POST' }),
  /** Read model usage for the requested day range. */
  aiUsage: (days) => request(admin + '/ai-usage?days=' + days),
  /** Read model configuration and saved key metadata. */
  model: () => request(admin + '/model'),
  /** Validate and activate the supplied model selection. */
  activateModel: (body) => request(admin + '/model/activate', { method: 'POST', body }),
  /** Rename the identified key using the supplied version. */
  renameModelKey: (id, body) => request(admin + '/model/keys/' + encodeURIComponent(id), { method: 'PATCH', body }),
  /** Delete the identified key using the expected settings version. */
  deleteModelKey: (id, version) => request(admin + '/model/keys/' + encodeURIComponent(id) + query({ version }), { method: 'DELETE', headers: { 'Content-Type': 'application/json' } }),
  /** Read the authenticated admin session. */
  session: () => request(admin + '/session'),
  /** Read overview metrics for the supplied day range. */
  overview: (days) => request(admin + '/overview' + query({ days })),
  /** Read a filtered member page. */
  members: (params) => request(admin + '/members' + query(params)),
  /** Read one member snapshot. */
  member: (id) => request(admin + '/members/' + encodeURIComponent(id)),
  /** Read the proposed departure effects and employment version. */
  departurePreview: (id) => request(admin + '/members/' + encodeURIComponent(id) + '/departure-preview'),
  /** Confirm departure using the supplied version and request key. */
  departMember: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/departure', { method: 'POST', body }),
  /** Revoke departure using the supplied version and request key. */
  revokeDeparture: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/departure/revoke', { method: 'POST', body }),
  /** Confirm return using the supplied version and request key. */
  confirmReturn: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/return-confirm', { method: 'POST', body }),
  /** Assign a custodian using the supplied employment version. */
  setCustodian: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/custodian', { method: 'POST', body }),
  /** Update member policy with the supplied version and handover options. */
  updateMember: (id, body) => request(admin + '/members/' + encodeURIComponent(id), { method: 'PATCH', body }),
  /** Revoke delegate access or retry visibility removal. */
  revokeDelegate: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/delegate/revoke', { method: 'POST', body }),
  /** Grant delegate access using the supplied slot version. */
  grantDelegate: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/delegate/grant', { method: 'POST', body }),
  /** Apply a batch member policy action. */
  bulkMembers: (body) => request(admin + '/members/bulk', { method: 'POST', body }),
  /** Read a filtered task page. */
  tasks: (params) => request(admin + '/tasks' + query(params)),
  /** Read one task snapshot. */
  task: (id) => request(admin + '/tasks/' + encodeURIComponent(id)),
  /** Archive or restore a task using the supplied version and request key. */
  archiveTask: (id, body, restore = false) => request(admin + '/tasks/' + encodeURIComponent(id) + (restore ? '/restore' : '/archive'), { method: 'POST', body }),
  /** Read dispatch diagnostics and the filtered case page. */
  quality: (params) => request(admin + '/dispatch-quality' + query(params)),
  /** Read one dispatch diagnostic case. */
  qualityCase: (id) => request(admin + '/dispatch-quality/cases/' + encodeURIComponent(id)),
  /** Read storage metrics and a filtered file page. */
  storage: (params) => request(admin + '/storage' + query(params)),
  /** Clean selected eligible files using the supplied storage revision. */
  cleanup: (body) => request(admin + '/storage/cleanup', { method: 'POST', body }),
  /** Read administrator policy settings. */
  settings: () => request(admin + '/settings'),
  /** Save versioned administrator policy settings. */
  saveSettings: (body) => request(admin + '/settings', { method: 'PUT', body }),
  /** Read automatic task archive settings. */
  archiveSettings: () => request(admin + '/archive-settings'),
  /** Save versioned automatic task archive settings. */
  saveArchiveSettings: (body) => request(admin + '/archive-settings', { method: 'PUT', body }),
  /** Read a filtered audit page. */
  audit: (params) => request(admin + '/audit' + query(params)),
};

/** Download an authenticated response through a temporary browser object URL. */
export async function download(path, filename) {
  const response = await fetch(path, { credentials: 'same-origin' });
  if (!response.ok) {
    let message = '导出失败，请重试。';
    try {
      const value = await response.json();
      message = value?.error?.message || message;
    } catch {}
    throw new Error(message);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  // Delay revocation so the browser can start the download before the object URL is released.
  setTimeout(/** Release the download object URL after the browser has started consuming it. */ () => URL.revokeObjectURL(url), 1000);
}
