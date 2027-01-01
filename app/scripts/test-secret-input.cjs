/** Masked secret box on the phone (`src/secret-input.ts`, `src/components/secret-sheet.tsx`).
 *
 *  Run: node scripts/test-secret-input.cjs
 */
const path = require('path');
const { R } = require('./render-chat.cjs');
const React = R.React;
const { act } = React;
const h = React.createElement;
const TR = require('react-test-renderer');
globalThis.IS_REACT_ACT_ENVIRONMENT = true;

const { client } = require('../src/ws.ts');
const mod = require('../src/secret-input.ts');
const { SecretSheet } = require('../src/components/secret-sheet.tsx');

const checks = [];
const ok = (name, cond, detail = '') => checks.push([name, !!cond, detail]);

async function main() {
  const cmds = mod.secretCommands('/secret,/password');
  ok('slash command matching works with prefixes and labels',
    mod.matchSecretPrefix('/', cmds)
    && mod.matchSecretPrefix('/sec', cmds)
    && mod.matchSecretPrefix('/secret GitHub', cmds)
    && !mod.matchSecretPrefix('/other', cmds)
    && mod.parseSecretCommand('/secret GitHub', cmds)?.label === 'GitHub'
    && mod.parseSecretCommand('/sec', cmds) === null);

  const ph = '[secret password rac-secret-password-12345678 — read with: security find-generic-password -s rac-secret-password-12345678 -w]';
  ok('formatSecretMessage joins optional draft and label cleanly',
    mod.formatSecretMessage(ph, 'GitHub', 'Sign in') === `Sign in\nGitHub: ${ph}`);

  // Render SecretSheet and drive secret.put
  const calls = [];
  const origCall = client.call.bind(client);
  client.call = async (type, data) => {
    calls.push({ type, data });
    return { service: 'rac-secret-password-12345678', placeholder: ph };
  };

  let sent = null;
  let closed = 0;
  let tree;
  try {
    await act(async () => {
      tree = TR.create(h(SecretSheet, {
        initialLabel: 'GitHub',
        onClose: () => { closed++; },
        onSend: async (placeholder, label) => { sent = { placeholder, label }; },
      }));
    });
    const inputs = tree.root.findAll((n) => typeof n.props?.onChangeText === 'function');
    const valueInput = inputs.find((n) => n.props.secureTextEntry === true);
    ok('secret input starts masked (secureTextEntry: true)', !!valueInput);

    const toggle = tree.root.findAll((n) => n.props?.accessibilityRole === 'button' && n.props?.accessibilityLabel === 'secretShow')[0];
    await act(async () => { toggle.props.onPress(); });
    const revealed = tree.root.findAll((n) => typeof n.props?.onChangeText === 'function' && n.props.secureTextEntry === false)[0];
    ok('show/hide button toggles masking', !!revealed);

    await act(async () => { revealed.props.onChangeText('my raw. secret, value.'); });
    const sendBtn = tree.root.findAll((n) => n.props?.accessibilityRole === 'button' && n.props?.accessibilityLabel === 'send')[0];
    await act(async () => { await sendBtn.props.onPress(); });

    ok('submit calls secret.put and hands only placeholder + label to onSend',
      calls.length === 1 && calls[0].type === 'secret.put'
      && calls[0].data.value === 'my raw. secret, value.'
      && sent?.placeholder === ph && sent?.label === 'GitHub' && closed === 1,
      JSON.stringify({ calls, sent, closed }));
  } finally {
    client.call = origCall;
    if (tree) await act(async () => { tree.unmount(); });
  }

  let failed = 0;
  for (const [name, pass, detail] of checks) {
    console.log(`${pass ? '  ok  ' : '  FAIL'}  ${name}${!pass && detail ? `  (${detail})` : ''}`);
    if (!pass) failed++;
  }
  console.log(failed ? `${failed} failed` : `all ${checks.length} checks passed`);
  process.exit(failed ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(1); });
