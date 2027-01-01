// Divan in the iOS share sheet (#333).
//
// Adds a Share Extension target to the Xcode project prebuild writes, so a
// `npx expo prebuild --clean` brings it back every time. The extension shows
// up as "Divan" for a web URL (Instagram, X, YouTube, Safari) or for text, and
// does one thing: opens the app on `divan://share?url=…` / `?text=…`
// (plugins/share-extension/ShareViewController.swift). The app decides the
// rest (src/share.ts).
//
// The target is `DivanShare` — the app's own target is already `Divan`, and
// Xcode names two targets apart — with the display name "Divan", which is the
// name the share sheet shows. Its bundle id is the app's plus `.share`, read
// from the resolved config, so identity.local.json's real id carries over and
// the main app's own id is left as it is. No App Group and no pods: a deep link
// is all it hands over, so `-allowProvisioningUpdates` signs it like the app.
const path = require('path');
const { withXcodeProject } = require('expo/config-plugins');
const { addAppExtension } = require('./app-extension');

const NAME = 'DivanShare';
const SWIFT = 'ShareViewController.swift';

function extensionBundleId(appId) {
  return `${appId}.share`;
}

function infoPlist({ version, buildNumber }) {
  return {
    CFBundleDevelopmentRegion: '$(DEVELOPMENT_LANGUAGE)',
    CFBundleDisplayName: 'Divan',
    CFBundleExecutable: '$(EXECUTABLE_NAME)',
    CFBundleIdentifier: '$(PRODUCT_BUNDLE_IDENTIFIER)',
    CFBundleInfoDictionaryVersion: '6.0',
    CFBundleName: '$(PRODUCT_NAME)',
    CFBundlePackageType: '$(PRODUCT_BUNDLE_PACKAGE_TYPE)',
    CFBundleShortVersionString: version,
    CFBundleVersion: buildNumber,
    NSExtension: {
      NSExtensionAttributes: {
        // A web link, or words (with a link somewhere in them — the app looks).
        NSExtensionActivationRule: {
          NSExtensionActivationSupportsWebURLWithMaxCount: 1,
          NSExtensionActivationSupportsText: true,
        },
      },
      NSExtensionPointIdentifier: 'com.apple.share-services',
      NSExtensionPrincipalClass: '$(PRODUCT_MODULE_NAME).ShareViewController',
    },
  };
}

function withShareExtension(config) {
  return withXcodeProject(config, (cfg) => addAppExtension(cfg, {
    name: NAME, bundleId: extensionBundleId, sources: [path.join(__dirname, 'share-extension', SWIFT)], infoPlist,
  }));
}

module.exports = withShareExtension;
module.exports.infoPlist = infoPlist;
module.exports.extensionBundleId = extensionBundleId;
module.exports.NAME = NAME;
