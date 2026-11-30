/**
 * Submit administrator password credentials through the shared request helper.
 * The admin session gate calls this module before reloading the server session.
 * Keep credentials in the POST body and let the backend establish the session.
 */
import { request } from './api';

/** Submit admin credentials and return the authentication response. */
export function loginWithPassword(username, password) {
  return request('/api/v1/admin/auth/login', { method: 'POST', body: { username, password } });
}
