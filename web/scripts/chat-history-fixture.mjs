/** Dummy durable events, paged like Server.h_chat_get (docs/PROTOCOL.md).
 * Cold opens read the tail; reconnects read forward; older pages read back.
 * Sequence numbers are global, so a chat's adjacent events need not be consecutive.
 */
export function historyPage(events, { since_seq = 0, before_seq = 0, limit = 500 } = {}) {
  limit = Math.max(1, Math.min(2000, limit));
  let page, more = false, truncated = false;
  if (before_seq > 0) {
    const older = events.filter((e) => e.seq < before_seq);
    page = older.slice(-limit);
    truncated = older.length > page.length;
  } else if (since_seq <= 0) {
    page = events.slice(-limit);
    truncated = events.length > page.length;
  } else {
    const newer = events.filter((e) => e.seq > since_seq);
    page = newer.slice(0, limit);
    more = newer.length > page.length;
  }
  return { events: page, more, truncated, busy: false, pending_approvals: [] };
}
