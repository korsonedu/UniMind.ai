"""Synchronize platform download records with the verified production receipt."""
import json
import re
import subprocess
import sys
from urllib.request import urlopen

from client_retention import CHANNELS, RECEIPT, RELEASES, SITE, order, published

NOTICE = '此版本安装包已下架，请前往 [UniMind.ai 官网](https://unimind-ai.com/product#download) 下载当前版本。'


def retire(rows, receipt, apply):
    for channel in CHANNELS:
        keep, clients = published(rows, channel)
        if keep != receipt[channel]:
            print(channel, 'waiting for verified production packages')
            continue
        for version, release in clients.items():
            if order(version) >= order(keep[-1]):
                continue
            prefix = f'{SITE}/static/{channel}/{version}/'
            assets = [a for a in release['assets'] if a['name'].startswith(f'UniMind-{version}-')
                      and a['name'].endswith(tuple(CHANNELS[channel]) + ('.blockmap',))]
            body = release['body'] or ''
            if prefix not in body and not assets:
                continue
            lines = [line for line in body.splitlines() if prefix not in line
                     and not any(a['browser_download_url'] in line for a in assets)
                     and not re.fullmatch(r'(?:#{2,3} )?(?:下载(?:安装| Android 安装包)?|官网(?:国内直连)?下载|安装包由正式站点提供)：?', line)]
            notes = '\n'.join(lines).strip()
            if NOTICE not in notes:
                notes = NOTICE + '\n\n' + notes
            print(release['tag_name'], 'remove', [a['name'] for a in assets], flush=True)
            if apply:
                subprocess.run(['gh', 'api', '--silent', '--method', 'PATCH', f"{RELEASES}/{release['id']}",
                                '-f', 'body=' + notes], check=True)
                for asset in assets:
                    subprocess.run(['gh', 'api', '--method', 'DELETE', f"{RELEASES}/assets/{asset['id']}"], check=True)


if __name__ == '__main__':
    with urlopen(f'{SITE}/static/{RECEIPT}', timeout=20) as response:
        receipt = json.load(response)
    pages = subprocess.check_output(['gh', 'api', '--paginate', '--slurp', RELEASES + '?per_page=100'])
    retire([r for page in json.loads(pages) for r in page], receipt, sys.argv[1:] == ['--apply'])
