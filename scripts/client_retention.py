"""Retain the three most recent verified installers per platform."""
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path('/opt/unimind/backend/staticfiles')
SITE = 'https://unimind-ai.com'
RELEASES = 'repos/korsonedu/UniMind.ai/releases'
RECEIPT = 'client-retention.json'
CHANNELS = {'desktop': {'.dmg', '.zip', '.exe'}, 'android': {'.apk'}}
VERSION = r'[0-9]+\.[0-9]+\.[0-9]+'


def order(version):
    return tuple(map(int, version.split('.')))


def published(rows, channel):
    official = {r['tag_name'] for r in rows if not r['prerelease'] and not r['draft'] and r['published_at']}
    # Platform records are marked prerelease even for official product releases.
    clients = {r['tag_name'].removeprefix(channel + '-v'): r for r in rows
               if not r['draft'] and r['published_at'] and re.fullmatch(channel + '-v' + VERSION, r['tag_name'])}
    keep = sorted((v for v in clients if 'v' + v in official), key=order, reverse=True)[:3]
    if len(keep) != 3:
        raise RuntimeError(f'{channel}: missing official releases')
    return keep, clients


def local(path, *args):
    return subprocess.check_output(['curl', '-fsS', '--max-time', '20', '--resolve',
                                    'unimind-ai.com:443:127.0.0.1', *args, SITE + path])


def verify(channel, directory, release):
    version = directory.name
    manifest = directory / ('SHA256SUMS.txt' if channel == 'desktop' else 'SHA256SUMS')
    hashes = {name: digest for digest, name in (line.split() for line in manifest.read_text().splitlines())}
    found = set()
    for name, digest in hashes.items():
        file = directory / name
        if file.suffix not in CHANNELS[channel]:
            continue
        url = f'/static/{channel}/{version}/{name}'
        if (file.parent != directory or file.is_symlink() or not name.startswith(f'UniMind-{version}-')
                or SITE + url not in release['body'] or file.stat().st_size < 1_000_000):
            raise RuntimeError(f'Unexpected package: {name}')
        with file.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                raise RuntimeError(f'Checksum mismatch: {name}')
        result = local(url, '-r', '0-15', '-o', '/dev/null', '-w', '%{http_code} %{size_download}')
        if result != b'206 16':
            raise RuntimeError(f'Download failed: {name}')
        found.add(file.suffix)
    if found != CHANNELS[channel]:
        raise RuntimeError(f'Incomplete packages: {directory}')


def prune(apply):
    installed = {}
    for channel, suffixes in CHANNELS.items():
        base = ROOT / channel
        if base.resolve() != base:
            raise RuntimeError('Unexpected installer directory')
        installed[channel] = {d.name: d for d in base.iterdir()
                              if re.fullmatch(VERSION, d.name) and not d.is_symlink() and d.is_dir()
                              and any(p.suffix in suffixes for p in d.iterdir())}
    if all(len(dirs) <= 3 for dirs in installed.values()):
        print('No surplus installers')
        return
    rows = json.loads(subprocess.check_output(['curl', '-fsS', '--compressed', '--max-time', '30',
                                               f'https://api.github.com/{RELEASES}?per_page=100']))
    health = json.loads(local('/health/'))
    if not (health['status'] == 'ok' and health['database'] and health['cache']):
        raise RuntimeError('Unhealthy production')
    current = json.loads(local('/api/desktop-release/'))
    receipt, expired = {}, []
    for channel, dirs in installed.items():
        keep, clients = published(rows, channel)
        active = current if channel == 'desktop' else current['android']
        if active['version'] != keep[0] or sorted(dirs, key=order, reverse=True)[:3] != keep:
            raise RuntimeError(f'{channel}: release still pending')
        for version in keep:
            verify(channel, dirs[version], clients[version])
        receipt[channel] = keep
        for version, directory in dirs.items():
            if order(version) < order(keep[-1]):
                for file in directory.iterdir():
                    if (file.name.removeprefix('._').startswith(f'UniMind-{version}-')
                            and (file.suffix in CHANNELS[channel] or file.suffix == '.blockmap')
                            and file.is_file() and not file.is_symlink()):
                        expired.append(file)
    print(receipt, len(expired), 'files', sum(p.stat().st_size for p in expired), 'bytes')
    for file in expired:
        print(file)
    if apply and expired:
        for file in expired:
            file.unlink()
        tmp = ROOT / (RECEIPT + '.tmp')
        tmp.write_text(json.dumps(receipt) + '\n')
        tmp.replace(ROOT / RECEIPT)


if __name__ == '__main__':
    if sys.argv[1:] not in ([], ['--apply']):
        sys.exit('Usage: client_retention.py [--apply]')
    prune(bool(sys.argv[1:]))
