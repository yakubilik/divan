/** Pictures of the phone's resident agents over the fixture `test-agents.cjs`
 *  checks: the chat list with the agent strip, an agent's home chat, and an
 *  agent's page, each drawn with the daemon's bundled art.
 *
 *     node scripts/shot-agents.cjs <out-dir> [dark|light]
 *
 *  Photographed the way `shot-dashboard.cjs` photographs the Dashboard (layout
 *  and type, icons not drawn). Not a check, and in no npm script. */
const os = require('os');
const path = require('path');
const { R } = require('./render-chat.cjs');
const agents = require('./test-agents.cjs');
const { photograph } = require('./shot-dashboard.cjs');

const root = path.join(__dirname, '..');
const ART = path.join(root, '..', 'daemon', 'divan', 'agent_art');
const dir = path.resolve(process.argv[2] || os.tmpdir());
const scheme = process.argv[3] === 'light' ? 'light' : 'dark';
const h = R.React.createElement;

/** The markup with every agent picture drawn from the daemon's own files. */
function withArt(markup) {
  return markup.replace(/<div data-rn="Image" data-style="([^"]*)" data-src="([^"]*\/agent-art[^"]*)"><\/div>/g, (m, style, src) => {
    const st = JSON.parse(style.replace(/&quot;/g, '"').replace(/&amp;/g, '&'));
    const name = /name=([^&]+)/.exec(src.replace(/&amp;/g, '&'))?.[1];
    // A pack's look has no file here: the first default stands in.
    const file = name && require('fs').existsSync(path.join(ART, name)) ? name : 'avatar-1.png';
    return `<img src="file://${path.join(ART, file)}" style="width:${st.width}px;height:${st.height}px;object-fit:contain;image-rendering:pixelated">`;
  });
}

const esc = (v) => String(v).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
/** A live tree as the markup a static render of it would have been. */
function html(node) {
  if (node == null) return '';
  if (typeof node === 'string') return esc(node);
  if (Array.isArray(node)) return node.map(html).join('');
  const attrs = Object.entries(node.props).filter(([k, v]) => k.startsWith('data-') && v != null)
    .map(([k, v]) => ` ${k}="${esc(v)}"`).join('');
  return `<${node.type}${attrs}>${html(node.children ?? [])}</${node.type}>`;
}

/** A screen rendered live, its effects run, written out as markup. */
async function live(el) {
  const TR = require('react-test-renderer');
  let tree;
  await R.React.act(async () => { tree = TR.create(h(R.theme.ForceScheme, { scheme }, el)); });
  await R.React.act(async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setTimeout(r, 0)); });
  const out = html(tree.toJSON());
  await R.React.act(async () => { tree.unmount(); });
  return out;
}

(async () => {
  await agents.ready;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const Conversation = require(path.join(root, 'app/chat/[id].tsx')).Conversation;
  const ChatPlace = require(path.join(root, 'app/chat/index.tsx')).default;
  const AgentPage = require(path.join(root, 'app/agent.tsx')).default;
  R.words.real();

  // The harness's scroll view is a plain box; the strip's is a row.
  const RN = require('react-native');
  const Box = RN.ScrollView;
  RN.ScrollView = function ScrollView(props) {
    return h(Box, { ...props, style: [props.style, props.horizontal && { flexDirection: 'row', overflow: 'hidden' },
      props.contentContainerStyle] }, R.React.Children.map(props.children, (c) => h(RN.View, { style: { flexShrink: 0 } }, c)));
  };
  agents.stand();
  console.log(photograph(withArt(R.render(scheme, h(ChatPlace))), scheme, path.join(dir, 'agent-strip.png'), 900));
  RN.ScrollView = Box;

  // …and its modal is drawn whether or not it is open; a shut one is not.
  const Modal = RN.Modal;
  RN.Modal = (props) => (props.visible === false ? null : h(Modal, props));
  // The transcript is an inverted list, oldest at the top of the screen.
  const Flat = RN.FlatList;
  RN.FlatList = R.React.forwardRef((props, ref) => h(Flat, { ...props, ref,
    data: props.inverted ? [...(props.data ?? [])].reverse() : props.data }));
  agents.stand();
  console.log(photograph(withArt(await live(h(Conversation, { id: 'ops-home' }))), scheme, path.join(dir, 'agent-home-chat.png'), 1000));

  // The page draws its routines once the computer has answered, which is an
  // effect: rendered live, and its tree written out as the same markup.
  agents.stand();
  R.params.set({ id: 'ops' });
  console.log(photograph(withArt(await live(h(AgentPage))), scheme, path.join(dir, 'agent-page.png'), 1250));
  process.exit(0);
})();
