/** The development media route uses the same directory objects as Expo. */
const assert = require('node:assert/strict');
const { R } = require('./render-chat.cjs');
const { Directory, File, Paths } = require('expo-file-system');
const chat = require('../src/components/chat.tsx');
const MediaFixtures = require('../app/media-fixtures.tsx').default;
const h = R.React.createElement;

for (const name of ['document', 'cache']) {
  assert(Paths[name] instanceof Directory, `Paths.${name} must be a Directory`);
  assert.equal(new File(Paths[name], 'dummy.txt').uri, `${Paths[name].uri}/dummy.txt`);
}

const UserBubble = chat.UserBubble;
const dev = global.__DEV__;
let attachments = [];
chat.UserBubble = (props) => {
  attachments.push(...props.attachments);
  return h(UserBubble, props);
};
const names = ['portrait.mp4', 'landscape.mp4', 'portrait.jpg', 'landscape.jpg'];
try {
  for (const scheme of ['dark', 'light']) {
    R.params.reset();
    attachments = [];
    assert(R.render(scheme, h(MediaFixtures)).includes('media fixtures'));
    assert.deepEqual(attachments.map((a) => [a.name, a.localUri]),
      names.map((name) => [name, `/dummy/documents/fixtures/${name}`]));

    R.params.set({ only: 'portrait.mp4' });
    attachments = [];
    R.render(scheme, h(MediaFixtures));
    assert.deepEqual(attachments.map((a) => a.name), ['portrait.mp4']);
  }
  global.__DEV__ = false;
  R.nav.reset();
  attachments = [];
  assert.equal(R.render('dark', h(MediaFixtures)), '');
  assert.deepEqual(R.nav.replaced(), ['/']);
  assert.equal(attachments.length, 0);
  console.log('Media fixtures: Expo directory objects, local media paths, filtering, both themes and release redirect passed');
} finally {
  chat.UserBubble = UserBubble;
  global.__DEV__ = dev;
  R.params.reset();
}
