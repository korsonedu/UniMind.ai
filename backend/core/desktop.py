"""Public client downloads from published GitHub releases."""

import re

import requests
from django.core.cache import cache
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class DesktopReleaseView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        data = cache.get('desktop-release')
        if data is not None:
            return Response(data)

        try:
            response = requests.get(
                'https://api.github.com/repos/korsonedu/UniMind.ai/releases',
                params={'per_page': 100},
                headers={'Accept': 'application/vnd.github+json'},
                timeout=10,
            )
            response.raise_for_status()
            releases = []
            android_builds = []
            for release in response.json():
                if release.get('draft') or not release.get('published_at'):
                    continue
                match = re.fullmatch(r'(desktop|android)-v(\d+\.\d+\.\d+)', release.get('tag_name', ''))
                if not match:
                    continue
                platform, version = match.groups()
                order = tuple(map(int, version.split('.')))
                if platform == 'desktop':
                    releases.append((order, release))
                    continue
                filename = f'UniMind-{version}-android.apk'
                asset_url = next((asset['browser_download_url'] for asset in release.get('assets', [])
                                  if asset.get('state') == 'uploaded' and asset.get('name') == filename), None)
                site_url = f'https://unimind-ai.com/static/android/{version}/{filename}'
                url = site_url if site_url in (release.get('body') or '').split() else asset_url
                if url:
                    android_builds.append((order, {
                        'version': version,
                        'prerelease': release.get('prerelease', False),
                        'url': url,
                    }))
            if not releases:
                return Response({'detail': '暂无桌面版本'}, status=503)

            _, release = max(releases, key=lambda item: item[0])
            version = release['tag_name'].removeprefix('desktop-v')
            # Current packages are hosted on our site; also accept GitHub assets.
            urls = re.findall(r'https://unimind-ai\.com/static/desktop/[^\s)]+', release.get('body') or '')
            urls += [asset['browser_download_url'] for asset in release.get('assets', [])
                     if asset.get('state') == 'uploaded']
            packages = {}
            for platform, suffix in [('mac', r'arm64(?:-unsigned)?\.dmg'),
                                     ('windows', r'x64(?:-unsigned)?-setup\.exe')]:
                pattern = rf'/UniMind-{re.escape(version)}-{suffix}$'
                url = next((url for url in urls if re.search(pattern, url)), None)
                if url:
                    packages[platform] = url
            if not packages:
                return Response({'detail': '最新版本安装包尚未就绪'}, status=503)

            data = {
                'version': version,
                'prerelease': release.get('prerelease', False),
                'packages': packages,
            }
            if android_builds:
                data['android'] = max(android_builds, key=lambda item: item[0])[1]
            cache.set('desktop-release', data, 300)
            return Response(data)
        except (requests.RequestException, ValueError):
            return Response({'detail': '暂时无法获取最新桌面版本，请稍后重试'}, status=503)


class DesktopPreviewReleaseView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        data = cache.get('desktop-preview-release')
        if data is not None:
            return Response(data)

        try:
            releases = []
            page = 'https://api.github.com/repos/korsonedu/UniMind.ai/releases?per_page=100'
            while page:
                response = requests.get(page, headers={'Accept': 'application/vnd.github+json'}, timeout=10)
                response.raise_for_status()
                for release in response.json():
                    if release.get('draft') or not release.get('published_at'):
                        continue
                    match = re.fullmatch(r'preview-v(\d+\.\d+\.\d+)', release.get('tag_name', ''))
                    if match:
                        version = match.group(1)
                        releases.append((tuple(map(int, version.split('.'))), version, release))
                page = response.links.get('next', {}).get('url')
        except (requests.RequestException, ValueError):
            return Response({'detail': '暂时无法获取最新 Mac 测试版'}, status=503)

        if not releases:
            return Response({'detail': '暂无 Mac 测试版'}, status=404)

        _, version, release = max(releases, key=lambda item: item[0])
        filename = rf'UniMind-Preview-{re.escape(version)}-arm64(?:-unsigned)?\.dmg'
        site_dir = re.escape(f'https://unimind-ai.com/static/desktop-preview/{version}/')
        match = re.search(rf'{site_dir}{filename}(?=$|[\s)>\]`])', release.get('body') or '')
        url = match.group(0) if match else next((
            asset['browser_download_url'] for asset in release.get('assets', [])
            if asset.get('state') == 'uploaded' and re.fullmatch(filename, asset.get('name', ''))
        ), None)
        if not url:
            return Response({'detail': '最新 Mac 测试版安装包尚未就绪'}, status=503)

        data = {
            'version': version,
            'prerelease': release.get('prerelease', False),
            'packages': {'mac': url},
        }
        cache.set('desktop-preview-release', data, 300)
        return Response(data)
