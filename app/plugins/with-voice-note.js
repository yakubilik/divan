// A voice note from the iPhone's Action button, without opening the app.
//
// The recording itself is a module (modules/voice-note). What cannot live in a
// pod is written here: the intent, which iOS reads out of the app's own target;
// the two sounds, which the app's JavaScript is not running to hand over; and
// the widget extension that draws the recording on the Lock Screen and in the
// Dynamic Island, without which iOS ends a recording begun in the background.
const fs = require('fs');
const path = require('path');
const { IOSConfig, withXcodeProject } = require('expo/config-plugins');
const { addAppExtension } = require('./app-extension');

const ROOT = path.join(__dirname, '..');
const INTENT = path.join(__dirname, 'voice-note/VoiceNoteIntent.swift');
const SOUNDS = ['enter_voice_mode.mp3', 'exit_voice_mode.mp3'].map((f) => path.join(ROOT, 'assets/sounds', f));

const infoPlist = ({ version, buildNumber }) => ({
  CFBundleDevelopmentRegion: '$(DEVELOPMENT_LANGUAGE)',
  CFBundleDisplayName: 'Divan',
  CFBundleExecutable: '$(EXECUTABLE_NAME)',
  CFBundleIdentifier: '$(PRODUCT_BUNDLE_IDENTIFIER)',
  CFBundleInfoDictionaryVersion: '6.0',
  CFBundleName: '$(PRODUCT_NAME)',
  CFBundlePackageType: '$(PRODUCT_BUNDLE_PACKAGE_TYPE)',
  CFBundleShortVersionString: version,
  CFBundleVersion: buildNumber,
  NSExtension: { NSExtensionPointIdentifier: 'com.apple.widgetkit-extension' },
});

module.exports = function withVoiceNote(config) {
  return withXcodeProject(config, (cfg) => {
    const project = cfg.modResults;
    const app = IOSConfig.XcodeUtils.getProjectName(cfg.modRequest.projectRoot);
    for (const file of [INTENT, ...SOUNDS]) {
      const filepath = `${app}/${path.basename(file)}`;
      fs.copyFileSync(file, path.join(cfg.modRequest.platformProjectRoot, filepath));
      if (project.hasFile(filepath)) continue;
      if (file === INTENT) IOSConfig.XcodeUtils.addBuildSourceFileToGroup({ filepath, groupName: app, project });
      else IOSConfig.XcodeUtils.addResourceFileToGroup({ filepath, groupName: app, project, isBuildFile: true });
    }
    return addAppExtension(cfg, {
      name: 'DivanLive',
      bundleId: (id) => `${id}.live`,
      sources: [path.join(__dirname, 'voice-note/VoiceNoteWidget.swift'),
                path.join(ROOT, 'modules/voice-note/ios/VoiceNoteAttributes.swift')],
      infoPlist,
      settings: { IPHONEOS_DEPLOYMENT_TARGET: '18.0' },
    });
  });
};
