/** Short keys keep transcript text and credential-bearing addresses out of
 *  long-lived maps. Two independent 32-bit hashes plus length identify a key. */
export function cacheKey(source: string): string {
  let a = 2166136261, b = 5381;
  for (let i = 0; i < source.length; i++) {
    const n = source.charCodeAt(i);
    a = Math.imul(a ^ n, 16777619);
    b = Math.imul(b, 33) ^ n;
  }
  return `${source.length}:${a >>> 0}:${b >>> 0}`;
}

export const RENDER_CACHE_LIMIT = 128;
export const NEGATIVE_CACHE_MS = 60_000;

export class RenderCache<T> {
  private entries = new Map<string, { value: T; until: number }>();
  generation = 0;
  constructor(private dispose?: (value: T) => void) {}
  get size() { return this.entries.size; }
  get(source: string): T | undefined {
    const key = cacheKey(source), entry = this.entries.get(key);
    if (!entry) return undefined;
    this.entries.delete(key);
    if (entry.until <= Date.now()) { this.dispose?.(entry.value); return undefined; }
    this.entries.set(key, entry);
    return entry.value;
  }
  has(source: string) { return this.get(source) !== undefined; }
  delete(source: string) {
    const key = cacheKey(source), old = this.entries.get(key);
    if (!old) return;
    this.entries.delete(key);
    this.dispose?.(old.value);
  }
  set(source: string, value: T, ttl = Infinity) {
    const key = cacheKey(source), old = this.entries.get(key);
    this.entries.delete(key);
    if (old && old.value !== value) this.dispose?.(old.value);
    this.entries.set(key, { value, until: Date.now() + ttl });
    if (this.entries.size > RENDER_CACHE_LIMIT) {
      const oldest = this.entries.keys().next().value!;
      this.dispose?.(this.entries.get(oldest)!.value);
      this.entries.delete(oldest);
    }
  }
  clear() {
    this.generation++;
    for (const entry of this.entries.values()) this.dispose?.(entry.value);
    this.entries.clear();
  }
}

export const diagramSizes = new RenderCache<{ w: number; h: number }>();
export const diagramFailures = new RenderCache<true>();
export const mediaSizes = new RenderCache<{ w: number; h: number }>();
// The component supplies deletion for files it generated, without requiring
// the native filesystem when the store or these cache rules are tested.
export const mediaPosters = new RenderCache<{ uri: string | null; dispose?: () => void }>((p) => p.dispose?.());
const clearListeners = new Set<() => void>();
export function onClearRenderCaches(fn: () => void): () => void {
  clearListeners.add(fn);
  return () => { clearListeners.delete(fn); };
}
export function clearRenderCaches() {
  for (const cache of [diagramSizes, diagramFailures, mediaSizes, mediaPosters]) cache.clear();
  for (const fn of clearListeners) fn();
}
