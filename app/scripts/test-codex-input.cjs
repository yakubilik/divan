const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { transform } = require('sucrase');
const cache = new Map();
function load(file) {
  const full = path.resolve(__dirname, '..', file.endsWith('.ts') ? file : `${file}.ts`);
  if (cache.has(full)) return cache.get(full);
  const module = { exports: {} };
  cache.set(full, module.exports);
  const req = (spec) => (spec.startsWith('.') ? load(path.relative(path.join(__dirname, '..'), path.resolve(path.dirname(full), spec))) : require(spec));
  new Function('module', 'exports', 'require', transform(fs.readFileSync(full, 'utf8'), { transforms: ['typescript', 'imports'] }).code)(module, module.exports, req);
  cache.set(full, module.exports);
  return module.exports;
}
const { permissionFor } = load('src/permissions.ts');
const { approvalFields, approvalResponse, approvalUrl, structuredInput } = load('src/approval-input.ts');
assert.equal(structuredInput({ kind: 'user_input', questions: [] }, true), true);
assert.equal(structuredInput({ kind: 'mcp_elicitation' }, true), true);
assert.equal(structuredInput({ command: 'ls', kind: 'user_input', questions: [] }, false), false);
assert.equal(structuredInput({ kind: 'mcp_elicitation' }), false);
const { setLangPref } = load('src/i18n.ts');
const { setPacks } = load('src/lang.ts');
// The computer's declared default wins over any remembered word: one `ask`
// picked once must not become every chat after it.
const cat = { perm_modes: ['suggest', 'auto-edit', 'bypass'], default_perm_mode: 'bypass' };
assert.equal(permissionFor('codex', cat, {provider:'claude',perm_mode:'auto-edit'}), 'bypass');
assert.equal(permissionFor('codex', cat, {provider:'codex',perm_mode:'suggest', byProvider:{codex:{perm_mode:'suggest'}}}), 'bypass');
// A daemon that declares none is the only one a remembered word decides for.
const old = { perm_modes: ['suggest', 'auto-edit', 'bypass'] };
assert.equal(permissionFor('codex', old, {provider:'codex',perm_mode:'suggest'}), 'suggest');
assert.equal(permissionFor('codex', old, {provider:'claude',perm_mode:'ask'}), 'bypass');
const input = {kind:'mcp_elicitation',mode:'form',requestedSchema:{type:'object',properties:{count:{type:'integer'},accepted:{type:'boolean'}},required:['count','accepted']}};
const fields = approvalFields(input);
assert.deepEqual(approvalResponse(input,fields,{count:'2',accepted:false}),{content:{count:2,accepted:false}});
assert.equal(approvalResponse(input,fields,{count:'2.5',accepted:true}),null);
const q = {kind:'user_input',questions:[{id:'q',question:'Which?',options:[{label:'One'}],isOther:false}]};
assert.equal(approvalFields(q)[0].allowOther,false);
assert.deepEqual(approvalResponse(q,approvalFields(q),{q:'One'}),{answers:{q:{answers:['One']}}});
assert.equal(approvalUrl('javascript:alert(1)'),null);
assert.equal(approvalUrl('https://user:secret@example.com'),null);
setPacks('tr', { 'app/i18n': { strings: { approvalYes: 'Affirm', approvalNo: 'Decline' } } });
setLangPref('tr');
assert.deepEqual(approvalFields(input)[1].choices, [{ value: true, label: 'Affirm' }, { value: false, label: 'Decline' }]);
setLangPref('en');
console.log('Codex mobile permission and form checks passed');
