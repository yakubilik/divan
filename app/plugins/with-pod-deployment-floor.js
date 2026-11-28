// Every pod target builds for at least iOS 15.1.
//
// Xcode 27 refuses a deployment target under 15.0 as an error, not a warning;
// some pods still declare an older one for their own targets (react-native-svg's
// RNSVGFilters resource bundle says 12.4), so the Divan app delivery stopped on
// 28 Nov 2026 right after the switch to Xcode 27.2. The app itself targets 15.1.
const { withPodfile } = require('expo/config-plugins');

const FLOOR = '15.1';
const MARK = '# with-pod-deployment-floor';
const BLOCK = `    ${MARK}
    installer.pods_project.targets.each do |t|
      t.build_configurations.each do |c|
        v = c.build_settings['IPHONEOS_DEPLOYMENT_TARGET']
        c.build_settings['IPHONEOS_DEPLOYMENT_TARGET'] = '${FLOOR}' if v.nil? || Gem::Version.new(v) < Gem::Version.new('${FLOOR}')
      end
    end
`;

module.exports = function withPodDeploymentFloor(config) {
  return withPodfile(config, (cfg) => {
    const podfile = cfg.modResults.contents;
    if (podfile.includes(MARK)) return cfg;
    const at = podfile.indexOf('post_install do |installer|');
    if (at < 0) throw new Error('with-pod-deployment-floor: no post_install block in the Podfile');
    const end = podfile.indexOf('\n', at);
    cfg.modResults.contents = podfile.slice(0, end + 1) + BLOCK + podfile.slice(end + 1);
    return cfg;
  });
};
