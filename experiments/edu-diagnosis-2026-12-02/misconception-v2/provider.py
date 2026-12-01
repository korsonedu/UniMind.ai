"""HTTP clients for the isolated diagnosis benchmark."""

from __future__ import annotations

import math
import random
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests


CHAT_MODEL = "deepseek-v4-flash"
EMBED_MODEL = "Qwen/Qwen3-Embedding-8B"
RERANK_MODEL = "Qwen/Qwen3-Reranker-8B"
CHAT_URL = "https://api.deepseek.com/v1/chat/completions"
SILICONFLOW_URL = "https://api.siliconflow.cn/v1"
CONFIG_KEYS = {
    "LLM_API_KEY",
    "LLM_BASE_URL",
    "AI_EMBEDDING_API_KEY",
    "AI_EMBEDDING_BASE_URL",
}
TRANSIENT_STATUS = {408, 429, 500, 502, 503, 504}


class ProviderError(RuntimeError):
    """An endpoint or response failure with metadata safe for benchmark traces."""

    def __init__(self, message, metadata, *, transient=False, retry_after=None):
        super().__init__(message)
        self.metadata = metadata
        self.transient = transient
        self.retry_after = retry_after


def _settings(env_path):
    settings = {}
    for line in Path(env_path).read_text(encoding="utf-8").splitlines():
        name, separator, value = line.strip().removeprefix("export ").partition("=")
        name = name.strip()
        if separator and name in CONFIG_KEYS:
            value = value.strip()
            if value.startswith(("'", '"')):
                closing_quote = value.find(value[0], 1)
                if closing_quote == -1:
                    raise ValueError(f"Unclosed configuration value for {name}")
                value = value[1:closing_quote]
            else:
                value = value.split(" #", 1)[0].rstrip()
            settings[name] = value

    for name in ("LLM_API_KEY", "AI_EMBEDDING_API_KEY", "AI_EMBEDDING_BASE_URL"):
        if not settings.get(name):
            raise ValueError(f"Missing required configuration value {name}")
    return settings


def _verified_url(value, hostname):
    url = urlsplit(value)
    if (
        url.scheme != "https" or url.netloc != hostname or url.query or url.fragment
    ):
        raise ValueError(f"Expected a direct HTTPS endpoint on {hostname}")
    return value.rstrip("/")


def _seconds_to_retry(response):
    try:
        value = float(response.headers.get("Retry-After", ""))
    except ValueError:
        return None
    return min(value, 120.0) if 0 <= value < math.inf else None


def _usage_numbers(value):
    if not isinstance(value, dict):
        return {}
    usage = {}
    for key, count in value.items():
        if type(count) is int and count >= 0:
            usage[key] = count
        elif isinstance(count, dict):
            usage[key] = _usage_numbers(count)
    return usage


def _response_usage(body):
    usage = _usage_numbers(body.get("usage"))
    if not usage:
        meta = body.get("meta")
        if isinstance(meta, dict):
            usage = _usage_numbers(meta.get("tokens"))
    if "total_tokens" not in usage:
        if "input_tokens" in usage:
            usage["prompt_tokens"] = usage["input_tokens"]
        if "output_tokens" in usage:
            usage["completion_tokens"] = usage["output_tokens"]
        if "prompt_tokens" in usage:
            usage["total_tokens"] = usage["prompt_tokens"] + usage.get("completion_tokens", 0)
    return usage


class _Endpoint:
    def __init__(self, url, key, concurrency, timeout):
        self.url = url
        self._key = key
        self._slots = threading.BoundedSemaphore(concurrency)
        self._timeout = (10, timeout)
        self._thread = threading.local()

    def _session(self):
        if not hasattr(self._thread, "session"):
            self._thread.session = requests.Session()
        return self._thread.session

    def request(self, payload, *, retries=0):
        started = time.monotonic()
        failures = []
        for attempt in range(retries + 1):
            try:
                body, meta = self._post(payload)
                meta["seconds"] = time.monotonic() - started
                meta["transport_failures"] = failures
                return body, meta
            except ProviderError as error:
                if attempt == retries or not error.transient:
                    error.metadata["seconds"] = time.monotonic() - started
                    error.metadata["transport_failures"] = failures
                    raise
                failures.append(error.metadata.copy())
                delay = error.retry_after
                if delay is None:
                    delay = 2 ** attempt + random.random()
                time.sleep(delay)

    def _post(self, payload):
        started = time.monotonic()
        meta = {"model": None, "requested_model": payload["model"], "usage": {}}
        try:
            with self._slots:
                response = self._session().post(
                    self.url,
                    headers={"Authorization": f"Bearer {self._key}"},
                    json=payload,
                    timeout=self._timeout,
                    allow_redirects=False,
                )
        except (requests.ConnectionError, requests.Timeout) as error:
            meta.update(seconds=time.monotonic() - started, transport_error=type(error).__name__)
            raise ProviderError(
                f"{self.url} transport failure ({type(error).__name__})", meta,
                transient=True,
            ) from None
        except requests.RequestException as error:
            meta.update(seconds=time.monotonic() - started, transport_error=type(error).__name__)
            raise ProviderError(
                f"{self.url} request failure ({type(error).__name__})", meta,
            ) from None

        meta.update(seconds=time.monotonic() - started, status_code=response.status_code)
        try:
            body = response.json()
        except ValueError:
            body = None

        if not 200 <= response.status_code < 300:
            if isinstance(body, dict):
                error = body.get("error")
                code = error.get("code") if isinstance(error, dict) else body.get("code")
                if type(code) is int or (
                    isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,40}", code)
                ):
                    meta["error_code"] = code
            raise ProviderError(
                f"{self.url} HTTP {response.status_code}",
                meta,
                transient=response.status_code in TRANSIENT_STATUS,
                retry_after=_seconds_to_retry(response),
            )

        if not isinstance(body, dict):
            raise ProviderError(f"{self.url} returned a non-object response", meta)
        meta.update(
            model=body.get("model"),
            usage=_response_usage(body),
            response_fields=sorted(body),
        )
        response_id = body.get("id")
        if isinstance(response_id, str):
            meta["response_id"] = response_id
        return body, meta


class _RerankClient:
    def __init__(self, endpoint):
        self._endpoint = endpoint

    def rerank(self, query, documents, top_n):
        body, meta = self._endpoint.request({
            "model": RERANK_MODEL,
            "query": query,
            "documents": documents,
            "top_n": top_n,
            "return_documents": False,
        })
        try:
            results = [(row["index"], row["relevance_score"]) for row in body["results"]]
            indices = [index for index, _score in results]
            if (
                len(results) != top_n
                or any(type(index) is not int or not 0 <= index < len(documents) for index in indices)
                or len(set(indices)) != top_n
                or any(type(score) not in (int, float) or not math.isfinite(score) for _, score in results)
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            raise ProviderError("SiliconFlow rerank returned invalid results", meta) from None
        results.sort(key=lambda row: -row[1])
        return results, meta


class Provider:
    def __init__(
        self,
        env_path,
        *,
        chat_concurrency=24,
        embed_concurrency=8,
        rerank_concurrency=8,
        max_tokens=65536,
    ):
        if min(chat_concurrency, embed_concurrency, rerank_concurrency) < 1:
            raise ValueError("Endpoint concurrency must be positive")
        if max_tokens < 4096:
            raise ValueError("DeepSeek max_tokens must be at least 4096")
        cfg = _settings(env_path)
        chat_url = _verified_url(cfg.get("LLM_BASE_URL", CHAT_URL), "api.deepseek.com")
        if chat_url.endswith(("/v1", "api.deepseek.com")):
            chat_url += "/chat/completions"
        if chat_url not in {CHAT_URL, "https://api.deepseek.com/chat/completions"}:
            raise ValueError("Expected a DeepSeek chat completions URL")
        siliconflow_url = _verified_url(cfg["AI_EMBEDDING_BASE_URL"], "api.siliconflow.cn")
        if siliconflow_url != SILICONFLOW_URL:
            raise ValueError("Expected SiliconFlow's v1 API base URL")
        self.max_tokens = max_tokens
        self._chat = _Endpoint(chat_url, cfg["LLM_API_KEY"], chat_concurrency, 600)
        self._embedding = _Endpoint(
            siliconflow_url + "/embeddings", cfg["AI_EMBEDDING_API_KEY"], embed_concurrency, 120,
        )
        self._ranker = _RerankClient(_Endpoint(
            siliconflow_url + "/rerank", cfg["AI_EMBEDDING_API_KEY"], rerank_concurrency, 120,
        ))

    def chat(self, messages):
        generation = {
            "thinking": {"type": "enabled"},
            "reasoning_effort": "medium",
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }
        try:
            body, meta = self._chat.request({
                "model": CHAT_MODEL,
                "messages": messages,
                **generation,
            }, retries=1)
        except ProviderError as error:
            error.metadata["request_options"] = generation
            raise
        meta["request_options"] = generation
        try:
            choice = body["choices"][0]
            message = choice["message"]
            content = message.get("content")
            if content is not None and not isinstance(content, str):
                raise ValueError
            meta.update(
                finish_reason=choice.get("finish_reason"),
                message_fields=sorted(message),
                reasoning_content_present=bool(message.get("reasoning_content")),
            )
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            raise ProviderError("DeepSeek returned an invalid chat choice", meta) from None
        return content or "", meta

    def embed(self, texts):
        body, meta = self._embedding.request({
            "model": EMBED_MODEL,
            "input": list(texts),
            "encoding_format": "float",
        }, retries=1)
        try:
            rows = sorted(body["data"], key=lambda row: row["index"])
            if [row["index"] for row in rows] != list(range(len(texts))):
                raise ValueError
            vectors = [row["embedding"] for row in rows]
        except (KeyError, TypeError, ValueError):
            raise ProviderError("SiliconFlow embeddings returned invalid results", meta) from None
        return vectors, meta

    def rerank(self, query, documents, top_n):
        return self._ranker.rerank(query, documents, top_n)
