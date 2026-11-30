const CSRF_COOKIE = '__Host-a1_personal_csrf';

export class ApiError extends Error {
  constructor(status, code, message, details) {
    super(message || code || '请求失败');
    this.status = status;
    this.code = code || 'REQUEST_FAILED';
    this.details = details;
  }
}

function csrf() {
  const entry = document.cookie.split('; ').find((item) => item.startsWith(CSRF_COOKIE + '='));
  if (!entry) return '';
  try {
    return decodeURIComponent(entry.slice(CSRF_COOKIE.length + 1));
  } catch {
    return '';
  }
}

export async function request(path, { method = 'GET', body, signal, headers = {} } = {}) {
  const response = await fetch(path, {
    method,
    credentials: 'same-origin',
    signal,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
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
    problem.retry_after_seconds = value?.retry_after_seconds;
    throw problem;
  }
  return value;
}

const admin = '/api/v1/admin';
const query = (params) => {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? '?' + text : '';
};

export const api = {
  feedbackSummary: (signal) => request(admin + '/feedback/summary', { signal }),
  feedbackList: (params, signal) => request(admin + '/feedback' + query(params), { signal }),
  feedbackDetail: (id, signal) => request(admin + '/feedback/' + encodeURIComponent(id), { signal }),
  feedbackStatus: (id, body) => request(admin + '/feedback/' + encodeURIComponent(id) + '/status', { method: 'POST', body }),
  logout: () => request(admin + '/auth/logout', { method: 'POST' }),
  aiUsage: (days) => request(admin + '/ai-usage?days=' + days),
  model: () => request(admin + '/model'),
  activateModel: (body) => request(admin + '/model/activate', { method: 'POST', body }),
  renameModelKey: (id, body) => request(admin + '/model/keys/' + encodeURIComponent(id), { method: 'PATCH', body }),
  deleteModelKey: (id, version) => request(admin + '/model/keys/' + encodeURIComponent(id) + query({ version }), { method: 'DELETE', headers: { 'Content-Type': 'application/json' } }),
  session: () => request(admin + '/session'),
  overview: (days) => request(admin + '/overview' + query({ days })),
  members: (params) => request(admin + '/members' + query(params)),
  member: (id) => request(admin + '/members/' + encodeURIComponent(id)),
  departurePreview: (id) => request(admin + '/members/' + encodeURIComponent(id) + '/departure-preview'),
  departMember: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/departure', { method: 'POST', body }),
  revokeDeparture: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/departure/revoke', { method: 'POST', body }),
  confirmReturn: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/return-confirm', { method: 'POST', body }),
  setCustodian: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/custodian', { method: 'POST', body }),
  updateMember: (id, body) => request(admin + '/members/' + encodeURIComponent(id), { method: 'PATCH', body }),
  revokeDelegate: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/delegate/revoke', { method: 'POST', body }),
  grantDelegate: (id, body) => request(admin + '/members/' + encodeURIComponent(id) + '/delegate/grant', { method: 'POST', body }),
  bulkMembers: (body) => request(admin + '/members/bulk', { method: 'POST', body }),
  tasks: (params) => request(admin + '/tasks' + query(params)),
  task: (id) => request(admin + '/tasks/' + encodeURIComponent(id)),
  archiveTask: (id, body, restore = false) => request(admin + '/tasks/' + encodeURIComponent(id) + (restore ? '/restore' : '/archive'), { method: 'POST', body }),
  quality: (params) => request(admin + '/dispatch-quality' + query(params)),
  qualityCase: (id) => request(admin + '/dispatch-quality/cases/' + encodeURIComponent(id)),
  storage: (params) => request(admin + '/storage' + query(params)),
  cleanup: (body) => request(admin + '/storage/cleanup', { method: 'POST', body }),
  settings: () => request(admin + '/settings'),
  saveSettings: (body) => request(admin + '/settings', { method: 'PUT', body }),
  archiveSettings: () => request(admin + '/archive-settings'),
  saveArchiveSettings: (body) => request(admin + '/archive-settings', { method: 'PUT', body }),
  audit: (params) => request(admin + '/audit' + query(params)),
};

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
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
