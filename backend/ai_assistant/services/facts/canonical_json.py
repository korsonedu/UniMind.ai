"""Stable JSON digests shared by teaching evidence, methods and task memory."""
import hashlib
import json


def canonical_hash(value, *, default=None):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), allow_nan=False, default=default).encode()).hexdigest()
