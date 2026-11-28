// onnxruntime-c from Microsoft's NuGet package instead of its pod archive.
//
// The trunk podspec for onnxruntime-c downloads
// https://download.onnxruntime.ai/pod-archive-onnxruntime-c-<v>.zip. Since
// 28 Nov 2026 that host serves an *.azureedge.net certificate and a 404, so
// `pod install` fails and no iOS build can be made. The same release ships its
// iOS xcframework inside the Microsoft.ML.OnnxRuntime NuGet package, which
// nuget.org serves with a published hash; onnxruntime-c/onnxruntime-c.podspec.json
// points at that package (sha256 pinned) and unzips the xcframework from it.
// Keep its version equal to the one onnxruntime-react-native resolves.
const { withPodfile } = require('expo/config-plugins');

const LINE = "  pod 'onnxruntime-c', :podspec => '../plugins/onnxruntime-c/onnxruntime-c.podspec.json'";

module.exports = function withOnnxruntimePod(config) {
  return withPodfile(config, (cfg) => {
    const podfile = cfg.modResults.contents;
    if (podfile.includes("pod 'onnxruntime-c'")) return cfg;
    const at = podfile.search(/^\s*use_expo_modules!.*$/m);
    if (at < 0) throw new Error('with-onnxruntime-pod: no use_expo_modules! line in the Podfile');
    const end = podfile.indexOf('\n', at);
    cfg.modResults.contents = podfile.slice(0, end + 1) + LINE + '\n' + podfile.slice(end + 1);
    return cfg;
  });
};
