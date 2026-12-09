from unittest.mock import Mock, patch

import pytest
import requests
from django.core.cache import cache


PREVIEW_API = '/api/desktop-preview-release/'
DESKTOP_API = '/api/desktop-release/'


@pytest.fixture
def github():
    keys = ['desktop-preview-release', 'desktop-release']
    cache.delete_many(keys)
    with patch('core.desktop.requests.get') as get:
        yield get
    cache.delete_many(keys)


def github_page(releases, next_url=None):
    response = Mock()
    response.json.return_value = releases
    response.links = {'next': {'url': next_url}} if next_url else {}
    return response


def test_latest_published_preview_has_its_own_download_and_cache(api_client, github):
    preview = 'https://unimind-ai.com/static/desktop-preview/1.10.0/UniMind-Preview-1.10.0-arm64-unsigned.dmg'
    desktop = 'https://unimind-ai.com/static/desktop/4.0.0/UniMind-4.0.0-arm64.dmg'
    github.return_value = github_page([
        {'tag_name': 'desktop-v4.0.0', 'published_at': '2026-12-08', 'body': desktop},
        {'tag_name': 'preview-v1.9.0', 'published_at': '2026-12-08'},
        {'tag_name': 'preview-v2.0.0', 'published_at': '2026-12-08', 'draft': True},
        {'tag_name': 'preview-v3.0.0'},
        {'tag_name': 'preview-v5.0.0-rc.1', 'published_at': '2026-12-08'},
        {'tag_name': 'preview-v1.10.0', 'published_at': '2026-12-08', 'prerelease': True,
         'body': f'[Mac]({preview})'},
    ])

    formal_response = api_client.get(DESKTOP_API)
    with patch('core.desktop.cache.set', wraps=cache.set) as cache_set:
        preview_response = api_client.get(PREVIEW_API)
        cache_set.assert_any_call('desktop-preview-release', preview_response.json(), 300)

    assert formal_response.status_code == preview_response.status_code == 200
    assert formal_response.json() == {'version': '4.0.0', 'prerelease': False, 'packages': {'mac': desktop}}
    assert preview_response.json() == {'version': '1.10.0', 'prerelease': True, 'packages': {'mac': preview}}
    assert api_client.get(PREVIEW_API).json() == preview_response.json()
    assert api_client.get(DESKTOP_API).json() == formal_response.json()
    assert github.call_count == 2


def test_latest_preview_can_be_on_later_page_and_use_github_asset(api_client, github):
    next_page = 'https://api.github.com/repos/korsonedu/UniMind.ai/releases?per_page=100&page=2'
    filename = 'UniMind-Preview-2.0.0-arm64.dmg'
    download = f'https://github.com/korsonedu/UniMind.ai/releases/download/preview-v2.0.0/{filename}'
    github.side_effect = [
        github_page([{'tag_name': 'preview-v1.0.0', 'published_at': '2026-12-08'}], next_page),
        github_page([{
            'tag_name': 'preview-v2.0.0', 'published_at': '2026-12-08',
            'body': f'https://unimind-ai.com/static/desktop-preview/1.0.0/{filename}',
            'assets': [
                {'name': filename, 'state': 'new', 'browser_download_url': f'{download}-pending'},
                {'name': filename, 'state': 'uploaded', 'browser_download_url': download},
            ],
        }]),
    ]

    response = api_client.get(PREVIEW_API)

    assert response.status_code == 200
    assert response.json() == {'version': '2.0.0', 'prerelease': False, 'packages': {'mac': download}}
    assert github.call_args.args == (next_page,)


def test_no_published_previews_returns_404(api_client, github):
    github.return_value = github_page([
        {'tag_name': 'desktop-v4.0.0', 'published_at': '2026-12-08'},
        {'tag_name': 'android-v4.0.0', 'published_at': '2026-12-08'},
        {'tag_name': 'preview-v1.0.0', 'draft': True},
    ])

    assert api_client.get(PREVIEW_API).status_code == 404
    assert cache.get('desktop-preview-release') is None


def test_latest_preview_without_matching_package_returns_503(api_client, github):
    github.return_value = github_page([
        {'tag_name': 'preview-v1.0.0', 'published_at': '2026-12-08',
         'body': 'https://unimind-ai.com/static/desktop-preview/1.0.0/UniMind-Preview-1.0.0-arm64.dmg'},
        {'tag_name': 'preview-v2.0.0', 'published_at': '2026-12-08',
         'body': 'https://unimind-ai.com/static/desktop/2.0.0/UniMind-Preview-2.0.0-arm64.dmg'},
    ])

    assert api_client.get(PREVIEW_API).status_code == 503
    assert cache.get('desktop-preview-release') is None


def test_github_unavailable_returns_503(api_client, github):
    github.side_effect = requests.Timeout

    assert api_client.get(PREVIEW_API).status_code == 503
    assert cache.get('desktop-preview-release') is None
