/** Expo's synchronous file operations, on an isolated test directory. */
const fs = require('node:fs');
const path = require('node:path');
const uri = (parts) => path.join(...parts.map((p) => typeof p === 'string' ? p : p.uri));
class File {
  constructor(...parts) { this.uri = uri(parts); }
  get name() { return path.basename(this.uri); }
  get exists() { return fs.existsSync(this.uri); }
  get modificationTime() { return fs.statSync(this.uri).mtimeMs; }
  create() { fs.writeFileSync(this.uri, '', { flag: 'wx' }); }
  write(text) { fs.writeFileSync(this.uri, text); }
  async text() { return fs.readFileSync(this.uri, 'utf8'); }
  delete() { fs.unlinkSync(this.uri); }
  copy(destination) { fs.copyFileSync(this.uri, destination.uri); }
  move(destination) {
    if (destination.exists) throw new Error('destination already exists');
    fs.renameSync(this.uri, destination.uri);
    this.uri = destination.uri;
  }
}
class Directory {
  constructor(...parts) { this.uri = uri(parts); }
  get exists() { return fs.existsSync(this.uri); }
  create(options = {}) { fs.mkdirSync(this.uri, { recursive: !!options.intermediates }); }
  list() { return fs.readdirSync(this.uri, { withFileTypes: true }).map((entry) =>
    entry.isDirectory() ? new Directory(this, entry.name) : new File(this, entry.name)); }
}
module.exports = (dir) => ({ File, Directory,
  Paths: { document: new Directory(dir), cache: new Directory(dir), bundle: new Directory(dir) } });
