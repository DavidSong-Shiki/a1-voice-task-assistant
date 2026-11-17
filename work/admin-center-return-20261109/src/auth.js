import { request } from './api';

export function loginWithPassword(username, password) {
  return request('/api/v1/admin/auth/login', { method: 'POST', body: { username, password } });
}
