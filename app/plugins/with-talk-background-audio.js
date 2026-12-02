// `audio` in UIBackgroundModes, guaranteed.
//
// A call (docs/TALK.md) must go on when the phone is locked or the app is
// behind another, and that is the `audio` background mode. app.json asks for
// it, and `expo config` shows it, but a plugin that manages background modes
// writes the key rather than appending to it, and whichever runs last wins: a
// build has shipped without `audio` that way, and its calls went silent the
// moment the screen locked.
//
// Registered FIRST on purpose: expo composes mods so the last one registered
// runs first and delegates inward, which means the first registered runs last
// and gets the final word. This adds what is missing and removes nothing.
const { withInfoPlist } = require('expo/config-plugins');

const REQUIRED = ['audio', 'remote-notification'];

module.exports = function withTalkBackgroundAudio(config) {
  return withInfoPlist(config, (cfg) => {
    const have = cfg.modResults.UIBackgroundModes ?? [];
    cfg.modResults.UIBackgroundModes = [...new Set([...have, ...REQUIRED])];
    return cfg;
  });
};
