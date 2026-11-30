// The app adopts the UIScene life cycle.
//
// Built with the iOS 27 SDK (Xcode 27), UIKit traps at launch in any app that still
// runs the old app-delegate-only life cycle: the 29 Nov 2026 build crashed in
// `_UIApplicationEvaluateRuntimeIssueForNoSceneLifecycleAdoption` before a frame was
// drawn. Expo 54's template has no scene delegate, so this plugin adds one:
//
// - Info.plist gets a single-scene UIApplicationSceneManifest pointing at SceneDelegate;
// - AppDelegate keeps building the React Native factory but no longer makes a window;
// - SceneDelegate makes the window when the scene connects, starts React Native in it,
//   and hands the URLs and user activities a scene receives to the app delegate's
//   existing Linking handlers (the share extension opens the app with divan://share).
//
// The window is also stored on the app delegate, since a few libraries still look for
// `UIApplication.shared.delegate.window`.
const fs = require('fs');
const path = require('path');
const {
  IOSConfig,
  withAppDelegate,
  withDangerousMod,
  withInfoPlist,
  withXcodeProject,
} = require('expo/config-plugins');

const FILE = 'SceneDelegate.swift';

const SCENE_DELEGATE = `import UIKit
import React

// Written by plugins/with-scene-lifecycle.js; see there for why.
class SceneDelegate: UIResponder, UIWindowSceneDelegate {
  var window: UIWindow?

  private var appDelegate: AppDelegate? {
    UIApplication.shared.delegate as? AppDelegate
  }

  func scene(
    _ scene: UIScene,
    willConnectTo session: UISceneSession,
    options connectionOptions: UIScene.ConnectionOptions
  ) {
    guard let windowScene = scene as? UIWindowScene,
          let app = appDelegate,
          let factory = app.reactNativeFactory else { return }
    let window = UIWindow(windowScene: windowScene)
    self.window = window
    app.window = window

    // A cold start from a link. React Native reads Linking.getInitialURL from the
    // launch options; expo-linking, which is what the router asks, keeps the URL the
    // app delegate was last opened with, and under scenes nobody opens it but us.
    // Before React Native starts, so that the router's first question has its answer.
    var launchOptions: [AnyHashable: Any] = [:]
    if let url = connectionOptions.urlContexts.first?.url {
      launchOptions[UIApplication.LaunchOptionsKey.url] = url
      _ = app.application(UIApplication.shared, open: url, options: [:])
    }
    if let activity = connectionOptions.userActivities.first {
      launchOptions[UIApplication.LaunchOptionsKey.userActivityDictionary] = [
        UIApplication.LaunchOptionsKey.userActivityType: activity.activityType,
        "UIApplicationLaunchOptionsUserActivityKey": activity,
      ]
    }
    factory.startReactNative(withModuleName: "main", in: window, launchOptions: launchOptions)
  }

  func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
    guard let app = appDelegate else { return }
    for context in URLContexts {
      _ = app.application(UIApplication.shared, open: context.url, options: [:])
    }
  }

  func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
    _ = appDelegate?.application(UIApplication.shared, continue: userActivity, restorationHandler: { _ in })
  }
}
`;

// The template's window block in didFinishLaunching, replaced by nothing: the scene makes it.
const WINDOW_BLOCK =
  /#if os\(iOS\) \|\| os\(tvOS\)\s*\n\s*window = UIWindow\(frame: UIScreen\.main\.bounds\)\s*\n\s*factory\.startReactNative\([\s\S]*?launchOptions: launchOptions\)\s*\n#endif\s*\n/;

function withSceneManifest(config) {
  return withInfoPlist(config, (cfg) => {
    cfg.modResults.UIApplicationSceneManifest = {
      UIApplicationSupportsMultipleScenes: false,
      UISceneConfigurations: {
        UIWindowSceneSessionRoleApplication: [
          {
            UISceneConfigurationName: 'Default Configuration',
            UISceneDelegateClassName: '$(PRODUCT_MODULE_NAME).SceneDelegate',
          },
        ],
      },
    };
    return cfg;
  });
}

function withNoLaunchWindow(config) {
  return withAppDelegate(config, (cfg) => {
    if (cfg.modResults.language !== 'swift') {
      throw new Error('with-scene-lifecycle: expected a Swift AppDelegate');
    }
    const src = cfg.modResults.contents;
    if (!src.includes('window = UIWindow(frame:')) return cfg; // already done
    if (!WINDOW_BLOCK.test(src)) {
      throw new Error('with-scene-lifecycle: the AppDelegate window block has changed; update the plugin');
    }
    cfg.modResults.contents = src.replace(
      WINDOW_BLOCK,
      '    // The window is made by SceneDelegate (plugins/with-scene-lifecycle.js).\n',
    );
    return cfg;
  });
}

function withSceneDelegateFile(config) {
  config = withDangerousMod(config, [
    'ios',
    (cfg) => {
      const name = IOSConfig.XcodeUtils.getProjectName(cfg.modRequest.projectRoot);
      const dir = path.join(cfg.modRequest.platformProjectRoot, name);
      fs.writeFileSync(path.join(dir, FILE), SCENE_DELEGATE);
      return cfg;
    },
  ]);
  return withXcodeProject(config, (cfg) => {
    const project = cfg.modResults;
    const name = IOSConfig.XcodeUtils.getProjectName(cfg.modRequest.projectRoot);
    const filepath = `${name}/${FILE}`;
    if (!project.hasFile(filepath)) {
      IOSConfig.XcodeUtils.addBuildSourceFileToGroup({ filepath, groupName: name, project });
    }
    return cfg;
  });
}

module.exports = function withSceneLifecycle(config) {
  return withSceneDelegateFile(withNoLaunchWindow(withSceneManifest(config)));
};
module.exports.SCENE_DELEGATE = SCENE_DELEGATE;
module.exports.WINDOW_BLOCK = WINDOW_BLOCK;
