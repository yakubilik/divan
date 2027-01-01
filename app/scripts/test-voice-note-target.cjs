/** What the phone's native side is told about the Action button's recordings
 *  (src/voice-note.ts), and the two sides of it that no compiler compares: the
 *  Swift that reads it and the Live Activity's phases.
 *
 *  Run: node scripts/test-voice-note-target.cjs
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
require('./render-chat.cjs');
const { voiceNoteTarget } = require('../src/voice-note');

const root = path.join(__dirname, '..');
const defaults = { provider: 'claude', model: 'opus', effort: 'high', perm_mode: 'bypass', cwd: null,
  byProvider: { claude: { model: 'sonnet', effort: 'low', perm_mode: 'bypass', account_id: 'gone' } } };
const accounts = [{ id: 'a2', provider: 'claude', logged_in: true }];
const link = { fp: 'ab', addrs: ['192.0.2.1:8787'], relay: null, tunnel: 'desk.example.dev' };
const told = (host) => voiceNoteTarget({ host, defaults, accounts, catalog: null });

assert.strictEqual(told(null), null, 'no computer: the native side forgets the last one');
const got = JSON.parse(told({ host: 'desk', port: 8787, token: 'dummy', name: 'Desk', link }));
assert.deepStrictEqual(got.link, link);
assert.strictEqual(got.chat.model, 'sonnet');
assert.ok(Object.values(got.chat).every((v) => typeof v === 'string'), 'Swift reads the choices as strings');
const phases = fs.readFileSync(path.join(root, 'modules/voice-note/ios/VoiceNoteAttributes.swift'), 'utf8')
  .match(/enum Phase[^{]*\{ case ([^}]+)\}/)[1].split(',').map((s) => s.trim());
assert.deepStrictEqual(Object.keys(got.labels).sort(), phases.sort());
console.log('voice note target: ok');
