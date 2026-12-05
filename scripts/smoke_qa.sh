#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"

cd "$BACKEND_DIR"

if [ -f ".venv/bin/activate" ]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate
fi

python3 manage.py shell <<'PY'
from django.urls import is_valid_path
from rest_framework.test import APIClient

client = APIClient()

for path in ('/api/qa/questions/', '/api/study/messages/'):
    assert not is_valid_path(path), f"{path} must stay unregistered"
    for response in (client.get(path, HTTP_HOST='localhost'),
                     client.post(path, {'content': 'smoke test'}, format='json', HTTP_HOST='localhost')):
        assert response.status_code == 404, f"{path} expected 404, got {response.status_code}"

print('[OK] Retired community endpoints return 404')
PY
