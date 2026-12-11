const { execFileSync } = require('node:child_process');
const { mkdirSync } = require('node:fs');
const path = require('node:path');

const desktop = path.resolve(__dirname, '..');

function build(arch, output) {
  const cache = path.join(desktop, 'dist', '.swift-module-cache');
  mkdirSync(cache, { recursive: true });
  execFileSync('swiftc', [
    '-O', '-target', `${arch}-apple-macosx12.0`, '-module-cache-path', cache,
    path.join(desktop, 'selection-helper.swift'), '-o', output,
  ], { stdio: 'inherit' });
}

if (require.main === module && process.platform === 'darwin') {
  build(process.arch === 'x64' ? 'x86_64' : 'arm64', path.join(desktop, 'dist', 'selection-helper'));
}

module.exports = async context => {
  if (context.electronPlatformName !== 'darwin') return;
  const { Arch } = require('builder-util');
  if (context.arch === Arch.universal) return; // Both helper architectures have already been merged.
  const bundle = `${context.packager.appInfo.productFilename}.app`;
  build(context.arch === Arch.x64 ? 'x86_64' : 'arm64',
    path.join(context.appOutDir, bundle, 'Contents', 'MacOS', 'selection-helper'));
};
