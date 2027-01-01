// An app extension target in the Xcode project prebuild writes: its folder in
// ios/, its sources and Info.plist, embedded in the app and built before it.
// Its version, team and device family follow the app's. Used by the share
// extension and the Live Activity (with-share-extension.js, with-voice-note.js).
const fs = require('fs');
const path = require('path');
const plist = require('@expo/plist').default;

/** The main app target's own value for a build setting, for the extension to match. */
function appSetting(project, key) {
  const main = project.getFirstTarget().firstTarget;
  const list = project.pbxXCConfigurationList()[main.buildConfigurationList];
  const configs = project.pbxXCBuildConfigurationSection();
  for (const c of list?.buildConfigurations ?? []) {
    const v = configs[c.value]?.buildSettings?.[key];
    if (v != null) return v;
  }
  return null;
}

/** `bundleId` from the app's id, `sources` as full paths, `infoPlist` from
 *  `{version, buildNumber}`. */
function addAppExtension(cfg, { name, bundleId, sources, infoPlist, settings = {} }) {
  const project = cfg.modResults;
  if (project.pbxTargetByName(name)) return cfg;

  const appId = cfg.ios?.bundleIdentifier;
  if (!appId) throw new Error(`${name}: ios.bundleIdentifier is not set`);
  const version = cfg.version ?? '1.0.0';
  const buildNumber = String(cfg.ios?.buildNumber ?? '1');
  const info = `${name}-Info.plist`;
  const files = sources.map((s) => path.basename(s));

  // The files, beside the app's own folder in ios/.
  const dir = path.join(cfg.modRequest.platformProjectRoot, name);
  fs.mkdirSync(dir, { recursive: true });
  for (const s of sources) fs.copyFileSync(s, path.join(dir, path.basename(s)));
  fs.writeFileSync(path.join(dir, info), plist.build(infoPlist({ version, buildNumber })));

  // The target, embedded in the app (`addTarget` adds the PlugIns copy phase
  // to the first target, which is the app) and built before it.
  const target = project.addTarget(name, 'app_extension', name, bundleId(appId));
  const group = project.addPbxGroup([...files, info], name, name);
  project.addToPbxGroup(group.uuid, project.getFirstProject().firstProject.mainGroup);
  project.addBuildPhase(files, 'PBXSourcesBuildPhase', 'Sources', target.uuid);
  project.addBuildPhase([], 'PBXResourcesBuildPhase', 'Resources', target.uuid);
  project.addBuildPhase([], 'PBXFrameworksBuildPhase', 'Frameworks', target.uuid);
  // `addTargetDependency` only writes into sections that are already there,
  // and the app's template has neither.
  for (const k of ['PBXTargetDependency', 'PBXContainerItemProxy']) project.hash.project.objects[k] ??= {};
  project.addTargetDependency(project.getFirstTarget().uuid, [target.uuid]);
  // `addTarget` calls the app's copy phase "Copy Files"; Xcode's own name says what it is for.
  const phases = project.hash.project.objects.PBXCopyFilesBuildPhase ?? {};
  for (const [k, p] of Object.entries(phases)) {
    if (typeof p !== 'object' || p.dstSubfolderSpec !== 13) continue;
    p.name = '"Embed Foundation Extensions"';
    phases[`${k}_comment`] = 'Embed Foundation Extensions';
    for (const ph of project.getFirstTarget().firstTarget.buildPhases) if (ph.value === k) ph.comment = 'Embed Foundation Extensions';
  }

  const all = {
    CLANG_ENABLE_MODULES: 'YES',
    CODE_SIGN_STYLE: 'Automatic',
    CURRENT_PROJECT_VERSION: buildNumber,
    GENERATE_INFOPLIST_FILE: 'NO',
    INFOPLIST_FILE: `"${name}/${info}"`,
    IPHONEOS_DEPLOYMENT_TARGET: appSetting(project, 'IPHONEOS_DEPLOYMENT_TARGET') ?? '15.1',
    MARKETING_VERSION: version,
    PRODUCT_BUNDLE_IDENTIFIER: `"${bundleId(appId)}"`,
    PRODUCT_NAME: `"${name}"`,
    SWIFT_VERSION: '5.0',
    TARGETED_DEVICE_FAMILY: '"1"',
    ...(cfg.ios?.appleTeamId ? { DEVELOPMENT_TEAM: cfg.ios.appleTeamId } : {}),
    ...settings,
  };
  const list = project.pbxXCConfigurationList()[target.pbxNativeTarget.buildConfigurationList];
  const configs = project.pbxXCBuildConfigurationSection();
  for (const c of list.buildConfigurations) Object.assign(configs[c.value].buildSettings, all);
  return cfg;
}

module.exports = { addAppExtension };
