/** Pictures of a handover in a phone chat: a sign-in card open over the live
 *  page, with a closed captcha above it as one line; and the same sign-in in
 *  Full screen, opened from that card on the same phone.
 *
 *     CHROME=/path/to/chrome node scripts/shot-handover.cjs <out-dir>
 *
 *  The page in the card is a real headless-Chrome picture of a small sign-in
 *  form; the chat is the fixture `test-chat-handover.cjs` checks, mounted live
 *  and photographed the way `shot-dashboard.cjs` photographs the Dashboard
 *  (layout and type, icons not drawn). Not a check, and in no npm script. */
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');
const { R } = require('./render-chat.cjs');
const fixture = require('./test-chat-handover.cjs');
const { photograph } = require('./shot-dashboard.cjs');

const root = path.join(__dirname, '..');
const dir = path.resolve(process.argv[2] || os.tmpdir());
const h = R.React.createElement;

/** The sign-in page an agent's browser stopped at, photographed. */
function signInPage() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'shot-signin-'));
  fs.writeFileSync(path.join(tmp, 'login.html'), `<!doctype html><html><body style="margin:0;font-family:-apple-system,Helvetica;background:#f6f7f9">
<div style="width:300px;margin:28px auto;padding:22px;background:#fff;border-radius:12px;box-shadow:0 1px 4px #0002">
<div style="font-size:20px;font-weight:600;margin-bottom:14px">Sign in to Shop</div>
<div style="font-size:12px;color:#555">Email</div>
<div style="border:1px solid #ccc;border-radius:6px;padding:8px;margin:4px 0 12px;font-size:14px">ada@example.org</div>
<div style="font-size:12px;color:#555">Password</div>
<div style="border:2px solid #3b82f6;border-radius:6px;padding:8px;margin:4px 0 16px;font-size:14px">&#8226;&#8226;&#8226;&#8226;&#8226;&#8226;&#8226;&#8226;|</div>
<div style="background:#111;color:#fff;text-align:center;border-radius:6px;padding:10px;font-size:14px">Sign in</div>
</div></body></html>`);
  const out = path.join(tmp, 'login.png');
  try {
    execFileSync(process.env.CHROME, ['--headless=new', '--use-mock-keychain', '--disable-gpu', '--hide-scrollbars', `--user-data-dir=${path.join(tmp, 'p')}`,
      '--window-size=480,360', `--screenshot=${out}`, `file://${path.join(tmp, 'login.html')}`], { stdio: 'ignore', timeout: 120000 });
  } catch { /* the browser can linger after writing the file */ }
  return out;
}

const esc = (v) => String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
function html(node) {
  if (node == null) return '';
  if (typeof node === 'string') return esc(node);
  if (Array.isArray(node)) return node.map(html).join('');
  const attrs = Object.entries(node.props).filter(([k, v]) => k.startsWith('data-') && v != null)
    .map(([k, v]) => ` ${k}="${esc(v)}"`).join('');
  return `<${node.type}${attrs}>${html(node.children ?? [])}</${node.type}>`;
}

(async () => {
  await fixture.ready;
  const png = signInPage();
  const TR = require('react-test-renderer');
  const { act } = R.React;
  const Conversation = require(path.join(root, 'app/chat/[id].tsx')).Conversation;
  R.words.real();
  // The focus mark where the password field is in this picture.
  fixture.FRAME.focus = { x: 0.21, y: 0.47, w: 0.62, h: 0.1, secret: true };
  fixture.stand();
  // The site the page is on now, as the computer names it with each picture.
  fixture.WS.host = 'login.shop.example';
  let tree;
  await act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(Conversation, { id: 'c1' }))); });
  const card = () => tree.root.findAll((n) => n.type === fixture.HandoverCard && n.props.id === 'hl')[0];
  await act(async () => {
    for (const n of card().findAll((x) => typeof x.props?.onLayout === 'function' && x.props.style?.minHeight === 120)) {
      n.props.onLayout({ nativeEvent: { layout: { x: 0, y: 0, width: 334, height: 250 } } });
    }
  });
  await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
  const withPage = (tr) => html(tr.toJSON())
    .replace(/<div data-rn="Image" data-style="([^"]*)" data-src="data:image\/jpeg;base64,AAAA"><\/div>/g, (m, style) => {
      const st = JSON.parse(style.replace(/&quot;/g, '"').replace(/&amp;/g, '&'));
      return `<img src="file://${png}" style="width:${st.width}px;height:${st.height}px;display:block">`;
    });
  const markup = withPage(tree);
  await act(async () => { tree.unmount(); });
  fs.mkdirSync(dir, { recursive: true });
  console.log(photograph(markup, 'dark', path.join(dir, 'chat-handover.png'), 1500));

  // Full screen, on a phone whose card was already sent this very picture.
  const CaptchaScreen = require(path.join(root, 'app/captcha.tsx')).default;
  R.params.reset();
  R.params.set({ id: 'hl', reason: 'login', rpc: 'handover' });
  let full;
  await act(async () => { full = TR.create(h(R.theme.ForceScheme, { scheme: 'dark' }, h(CaptchaScreen))); });
  await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
  const fullMarkup = withPage(full);
  await act(async () => { full.unmount(); });
  console.log(photograph(fullMarkup, 'dark', path.join(dir, 'handover-full-screen.png'), 844));
  process.exit(0);
})();
