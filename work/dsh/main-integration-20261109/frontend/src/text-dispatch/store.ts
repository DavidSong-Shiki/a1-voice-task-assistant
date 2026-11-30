/**
 * Stores actor-bound drafts and pending requests for text composition.
 * Natural and precise modes retain separate drafts under the same account binding.
 * Persist the original key and body before sending; unknown outcomes require receipt checks.
 */
// Account-bound drafts + in-flight write recovery for text dispatch.
//
// Invariants (from the design contract):
// - Drafts are bound to the current account (actor binding). Switching accounts must not leak drafts.
// - Natural-language and precise modes keep INDEPENDENT drafts.
// - The idempotency key + full request body is persisted BEFORE the network send, so an
//   interrupted write can be reconciled against the server receipt instead of blindly retried.
// - Unknown results are verified (query the original receipt); they are never re-submitted with
//   a fresh key.

import type { DirectoryRevisions } from './client';

export type Mode = 'natural' | 'precise';

export interface TextDrafts {
  natural: string;
  precise: string;
  preciseFields?: { assigneeId: string; dueAt: string; noDue: boolean };
}

export interface PendingWrite {
  mode: Mode;
  idempotencyKey: string;
  enteredAt: string;
  text: string;
  // precise-only
  assigneeId?: string;
  dueAt?: string | null;
  noDue?: boolean;
  revisions?: DirectoryRevisions;
  // natural: set once the server returns a record id
  commandId?: string;
  savedAt: string;
}

/** Build the account-bound slot for independent mode drafts. */
const draftKey = (binding: string) => 'a1-text-dispatch-draft:' + binding;
/** Build the account-bound slot for the original pending request. */
const pendingKey = (binding: string) => 'a1-text-dispatch-pending:' + binding;

/** Require persisted text drafts for both composition modes. */
function isDrafts(value: unknown): value is TextDrafts {
  return !!value && typeof value === 'object' &&
    typeof (value as TextDrafts).natural === 'string' &&
    typeof (value as TextDrafts).precise === 'string';
}

/** Check the minimum shape of a saved natural or precise request. */
function isPending(value: unknown): value is PendingWrite {
  if (!value || typeof value !== 'object') return false;
  const v = value as PendingWrite;
  return (v.mode === 'natural' || v.mode === 'precise') &&
    typeof v.idempotencyKey === 'string' && v.idempotencyKey.length >= 8 &&
    typeof v.enteredAt === 'string' && typeof v.text === 'string' &&
    typeof v.savedAt === 'string';
}

/** Keep drafts and pending request recovery scoped to one actor binding. */
export class DraftStore {
  private readonly binding: string;
  /** Bind this store to the supplied actor identity. */
  constructor(binding: string) {
    this.binding = binding;
  }

  /** Return stored mode drafts or empty drafts when absent, invalid, or unreadable. */
  loadDrafts(): TextDrafts {
    try {
      const raw = localStorage.getItem(draftKey(this.binding));
      if (!raw) return { natural: '', precise: '' };
      const value = JSON.parse(raw);
      return isDrafts(value) ? value : { natural: '', precise: '' };
    } catch {
      return { natural: '', precise: '' };
    }
  }

  /** Save mode drafts while containing browser quota and security failures. */
  saveDrafts(drafts: TextDrafts): void {
    try {
      localStorage.setItem(draftKey(this.binding), JSON.stringify(drafts));
    } catch {
      // Quota/security errors surface through the editor guard rather than crashing the flow.
    }
  }

  /** Clear one mode draft and return the result while retaining the other mode. */
  clearMode(mode: Mode): TextDrafts {
    const drafts = this.loadDrafts();
    const next = { ...drafts, [mode]: '' };
    this.saveDrafts(next);
    return next;
  }

  /** True when this store is bound to a real account (empty binding must fail closed). */
  hasBinding(): boolean {
    return this.binding.length > 0;
  }

  /** Reject unreadable or malformed pending state so callers can fail closed. */
  pendingReadable(): boolean {
    try { const raw = localStorage.getItem(pendingKey(this.binding)); return raw === null || isPending(JSON.parse(raw)); } catch { return false; }
  }

  /** Read a pending request or return null when absent or unreadable. */
  loadPending(): PendingWrite | null {
    try {
      const raw = localStorage.getItem(pendingKey(this.binding));
      if (!raw) return null;
      const value = JSON.parse(raw);
      return isPending(value) ? value : null;
    } catch {
      return null;
    }
  }

  /**
   * Persists (or clears) the in-flight write. Returns false when the local write
   * failed (quota/security error) — callers MUST fail closed and not send the network
   * request, because an unpersisted idempotency key cannot be reconciled on resume.
   */
  savePending(pending: PendingWrite | null): boolean {
    try {
      if (pending) localStorage.setItem(pendingKey(this.binding), JSON.stringify(pending));
      else localStorage.removeItem(pendingKey(this.binding));
      return true;
    } catch {
      return false;
    }
  }
}

/** Return independent empty natural and precise drafts. */
export function emptyDrafts(): TextDrafts {
  return { natural: '', precise: '' };
}
