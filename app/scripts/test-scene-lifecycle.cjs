// The app adopts the UIScene life cycle (plugins/with-scene-lifecycle.js).
//
// Built with the iOS 27 SDK, an app without a scene manifest is trapped by UIKit
// at launch (29 Nov 2026: build 8 crashed on every open). This checks that the
// plugin is registered, that its edit of the template AppDelegate removes the
// launch window and nothing else, and that the scene delegate starts React Native.
//
// A built app is checked too when passed in:
//   node scripts/test-scene-lifecycle.cjs --app path/to/Divan.app
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const APP = path.resolve(__dirname, '..');
const plugin = require(path.join(APP, 'plugins', 'with-scene-lifecycle.js'));

// 1. Registered in app.json.
const appJson = JSON.parse(fs.readFileSync(path.join(APP, 'app.json'), 'utf8'));
assert.ok(
  appJson.expo.plugins.includes('./plugins/with-scene-lifecycle.js'),
  'app.json does not register plugins/with-scene-lifecycle.js',
);

// 2. The Expo 54 template's didFinishLaunching loses its window block, keeps the factory.
const TEMPLATE = `    reactNativeFactory = factory
    bindReactNativeFactory(factory)

#if os(iOS) || os(tvOS)
    window = UIWindow(frame: UIScreen.main.bounds)
    factory.startReactNative(
      withModuleName: "main",
      in: window,
      launchOptions: launchOptions)
#endif

    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
`;
assert.ok(plugin.WINDOW_BLOCK.test(TEMPLATE), 'the window block pattern no longer matches the template');
const edited = TEMPLATE.replace(plugin.WINDOW_BLOCK, '');
assert.ok(!edited.includes('UIWindow('), 'the app delegate still makes a window');
assert.ok(!edited.includes('startReactNative'), 'the app delegate still starts React Native');
assert.ok(edited.includes('bindReactNativeFactory(factory)'), 'the factory binding was removed');
assert.ok(edited.includes('return super.application('), 'the super call was removed');

// 3. The scene delegate makes the window, starts React Native and forwards links.
const sd = plugin.SCENE_DELEGATE;
for (const needle of [
  'UIWindowSceneDelegate',
  'UIWindow(windowScene:',
  'factory.startReactNative(withModuleName: "main", in: window',
  'app.window = window',
  'openURLContexts',
  'continue userActivity',
]) {
  assert.ok(sd.includes(needle), `SceneDelegate is missing: ${needle}`);
}

// …and a link that started the app reaches expo-linking, which the router reads, before
// React Native asks. Without it every cold start from a link opened on the first screen.
const opened = sd.indexOf('app.application(UIApplication.shared, open: url');
assert.ok(opened > 0 && opened < sd.indexOf('factory.startReactNative('),
  'a cold-start link is not handed to the app delegate before React Native starts');

// 4. Optionally, the built app's Info.plist carries the manifest.
const at = process.argv.indexOf('--app');
if (at > 0) {
  const plistPath = path.join(process.argv[at + 1], 'Info.plist');
  const json = execFileSync('plutil', ['-extract', 'UIApplicationSceneManifest', 'json', '-o', '-', plistPath]);
  const manifest = JSON.parse(json);
  const conf = manifest.UISceneConfigurations.UIWindowSceneSessionRoleApplication[0];
  assert.strictEqual(conf.UISceneDelegateClassName, 'Divan.SceneDelegate');
}

console.log('scene lifecycle: ok');
