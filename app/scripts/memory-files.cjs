/** An isolated filesystem for component/store tests; no device files are read. */
const files = new Map(), directories = new Set();
const uriOf = (parts) => parts.map((p) => typeof p === 'string' ? p : p.uri).join('/').replace(/\/{2,}/g, '/');
class File {
  constructor(...parts) { this.uri = uriOf(parts); }
  get name() { return this.uri.split('/').at(-1); }
  get exists() { return files.has(this.uri); }
  get modificationTime() { return files.get(this.uri)?.at ?? 0; }
  create() { if (!this.exists) this.write(''); }
  write(text) { files.set(this.uri, { text, at: Date.now() }); }
  async text() { if (!this.exists) throw Error('missing fixture'); return files.get(this.uri).text; }
  delete() { files.delete(this.uri); }
  copy(destination) { files.set(destination.uri, { ...files.get(this.uri) }); }
  move(destination) {
    if (destination.exists) throw Error('fixture already exists');
    if (!this.exists) throw Error('missing fixture');
    files.set(destination.uri, files.get(this.uri)); files.delete(this.uri); this.uri = destination.uri;
  }
}
class Directory {
  constructor(...parts) { this.uri = uriOf(parts); }
  get exists() { return directories.has(this.uri); }
  create() { directories.add(this.uri); }
  list() { return [...files.keys()].filter((p) => p.startsWith(this.uri + '/') && !p.slice(this.uri.length + 1).includes('/')).map((p) => new File(p)); }
}
module.exports = { File, Directory,
  Paths: { document: new Directory('/dummy/documents'), cache: new Directory('/dummy/cache') },
  reset() { files.clear(); directories.clear(); } };
