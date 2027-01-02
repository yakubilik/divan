/** Shared source-file lists for checks that read the store, chat screen or
 *  chat transcript components as text.
 *
 *  A single feature's source may span `src/store.ts` and its `src/store-*.ts`
 *  slices, `app/chat/[id].tsx` and its composer/voice modules, or
 *  `src/components/chat.tsx` and the components extracted from it. Keeping the
 *  file sets in one place lets structural checks see every module that carries
 *  part of the job.
 */
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const has = (rel) => fs.existsSync(path.join(root, rel));
const read = (rel) => fs.readFileSync(path.join(root, rel), 'utf8');

function storeFiles() {
  const slices = fs.readdirSync(path.join(root, 'src'))
    .filter((name) => /^store-.*\.ts$/.test(name))
    .sort()
    .map((name) => `src/${name}`);
  return ['src/store.ts', ...slices];
}

function storeSource() {
  return storeFiles().map(read).join('\n');
}

const CHAT_UI = ['app/chat/[id].tsx', 'src/components/chat-composer.tsx'];
const CHAT_SCREEN = [...CHAT_UI, 'src/use-voice-note.ts'];
const CHAT_COMPONENTS = [
  'src/components/chat.tsx',
  'src/components/markdown.tsx',
  'src/components/tool-card.tsx',
  'src/components/approval-card.tsx',
];

function chatUiFiles() {
  return CHAT_UI.filter(has);
}

function chatScreenFiles() {
  return CHAT_SCREEN.filter(has);
}

function chatScreenSource() {
  return chatScreenFiles().map(read).join('\n');
}

function chatComponentFiles() {
  return CHAT_COMPONENTS.filter(has);
}

function chatComponentSource() {
  return chatComponentFiles().map(read).join('\n');
}

module.exports = {
  storeFiles,
  storeSource,
  chatUiFiles,
  chatScreenFiles,
  chatScreenSource,
  chatComponentFiles,
  chatComponentSource,
};
