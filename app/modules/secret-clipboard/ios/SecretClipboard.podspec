Pod::Spec.new do |s|
  s.name = 'SecretClipboard'
  s.version = '1.0.0'
  s.summary = 'Local, expiring secret copies.'
  s.description = s.summary
  s.license = 'MIT'
  s.author = 'divan'
  s.homepage = 'https://github.com/yakubilik/divan'
  s.platforms = { :ios => '15.1' }
  s.swift_version = '5.9'
  s.source = { git: 'https://github.com/yakubilik/divan.git' }
  s.static_framework = true
  s.dependency 'ExpoModulesCore'
  s.source_files = '**/*.{h,m,swift}'
end
