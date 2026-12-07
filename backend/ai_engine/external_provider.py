from contextlib import contextmanager

import requests

from .config import DEFAULT_BASE_URL
from .transport import CancellableHTTPAdapter


@contextmanager
def post_external_completion(config, *, headers, json, timeout: tuple[float, float], stream=False):
    # A request-local session keeps user's credentials out of proxy, netrc and shared cookie state.
    if config['base_url'] != DEFAULT_BASE_URL:
        raise ValueError('Invalid DeepSeek endpoint')
    with requests.Session() as session:
        session.trust_env = False
        session.mount('https://', CancellableHTTPAdapter())
        with session.post(
            DEFAULT_BASE_URL, headers=headers, json=json, timeout=timeout, stream=stream,
            allow_redirects=False,
        ) as response:
            if 300 <= response.status_code < 400:
                raise requests.RequestException('DeepSeek returned a redirect')
            yield response
