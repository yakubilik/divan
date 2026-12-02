/** The real phone child with socket construction disabled for disk-only tests. */
globalThis.WebSocket = class OfflineSocket {
  static OPEN = 1;
  constructor() { throw new Error('dummy offline transport'); }
  send() { throw new Error('dummy offline transport'); }
};
require('./outbox-live-child.cjs');
