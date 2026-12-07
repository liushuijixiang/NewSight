"""Thin, honest client for the Zhihu Open Platform.

Endpoints and field names below were verified by live calls on 2026-12-04
(see docs/API.md for the captured responses). Nothing here is invented.

Every result carries provenance: ``source`` is one of
  live     - fetched from developer.zhihu.com during this request
  cache    - replayed from the local SQLite cache (``age_seconds`` tells how old)
  fixture  - recorded sample used by the offline test mode
  unavailable - the call failed and no cache existed
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests

from .config import (
    EP_GLOBAL_SEARCH,
    EP_HOT_LIST,
    EP_ZHIDA,
    EP_ZHIHU_SEARCH,
    FIXTURE_DIR,
    ZHIHU_BASE,
    Settings,
)
from .db import Database, now

ERROR_CODES = {
    0: "成功",
    10001: "参数错误",
    20001: "鉴权失败或无权限访问",
    30001: "请求过于频繁（频率限制）",
    30002: "配额限制 / 额度不足",
    90001: "服务内部错误",
}
DEGRADABLE_CODES = {30001, 30002, 90001}


@dataclass
class ApiResult:
    data: dict | None
    source: str
    endpoint: str
    age_seconds: int = 0
    degraded: bool = False
    error: str | None = None
    api_code: int | None = None
    http_code: int | None = None
    meta: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.data is not None

    def items(self) -> list[dict]:
        if not self.data:
            return []
        node = self.data.get("Data") or {}
        return list(node.get("Items") or [])

    def provenance(self) -> dict:
        return {
            "source": self.source,
            "endpoint": self.endpoint,
            "age_seconds": self.age_seconds,
            "degraded": self.degraded,
            "error": self.error,
            "api_code": self.api_code,
        }


class ZhihuClient:
    def __init__(self, settings: Settings, db: Database, session: Any | None = None):
        self.s = settings
        self.db = db
        self.session = session or requests.Session()

    # ------------------------------------------------------------------ core
    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.s.access_secret}",
            "X-Request-Timestamp": str(int(time.time())),
            "Accept": "application/json",
        }

    @staticmethod
    def _key(endpoint: str, params: dict) -> str:
        return endpoint + "?" + json.dumps(params, sort_keys=True, ensure_ascii=False)

    def _fixture(self, endpoint: str, params: dict) -> ApiResult:
        name = endpoint.strip("/").replace("/", "_") + ".json"
        path = FIXTURE_DIR / name
        if not path.exists():
            return ApiResult(None, "unavailable", endpoint,
                             error=f"fixture {name} 不存在", degraded=True)
        blob = json.loads(path.read_text(encoding="utf-8"))
        self.db.log_call(endpoint, "cache", message="fixture mode")
        return ApiResult(blob, "fixture", endpoint, degraded=True,
                         meta={"fixture": str(path.name), "params": params})

    def _cached(self, endpoint: str, params: dict, ttl: int) -> ApiResult | None:
        hit = self.db.cache_get(self._key(endpoint, params), ttl)
        if not hit:
            return None
        payload, fetched_at = hit
        return ApiResult(json.loads(payload), "cache", endpoint,
                         age_seconds=now() - fetched_at)

    def _stale_cache(self, endpoint: str, params: dict, error: str,
                     api_code: int | None = None) -> ApiResult:
        hit = self.db.cache_get_any_age(self._key(endpoint, params))
        if hit:
            payload, fetched_at = hit
            return ApiResult(json.loads(payload), "cache", endpoint,
                             age_seconds=now() - fetched_at, degraded=True,
                             error=error, api_code=api_code)
        return ApiResult(None, "unavailable", endpoint, degraded=True,
                         error=error, api_code=api_code)

    def call(self, endpoint: str, params: dict | None = None, *, method: str = "GET",
             json_body: dict | None = None, ttl: int | None = None,
             force: bool = False) -> ApiResult:
        params = params or {}
        ttl = self.s.cache_ttl_seconds if ttl is None else ttl

        if self.s.data_mode == "fixture":
            return self._fixture(endpoint, params)

        cache_params = params if method == "GET" else dict(params, **(json_body or {}))
        if not force and ttl > 0:
            hit = self._cached(endpoint, cache_params, ttl)
            if hit:
                self.db.log_call(endpoint, "cache")
                return hit

        if not self.s.has_credentials:
            self.db.log_call(endpoint, "no_credentials", message="ZHIHU_ACCESS_SECRET 未配置")
            return self._stale_cache(endpoint, cache_params, "缺少 ZHIHU_ACCESS_SECRET，无法调用官方 API")

        if self.s.data_mode == "cache_only":
            return self._stale_cache(endpoint, cache_params, "data_mode=cache_only，已禁用实时调用")

        if self.db.calls_today() >= self.s.daily_call_budget:
            self.db.log_call(endpoint, "budget_exhausted",
                             message=f"本地额度上限 {self.s.daily_call_budget}/天")
            return self._stale_cache(endpoint, cache_params, "本地调用额度已用尽，已降级为缓存数据")

        url = ZHIHU_BASE + endpoint
        started = time.time()
        try:
            if method == "GET":
                resp = self.session.get(url, params=params, headers=self._headers(),
                                        timeout=self.s.request_timeout)
            else:
                resp = self.session.post(url, params=params, json=json_body,
                                         headers={**self._headers(),
                                                  "Content-Type": "application/json"},
                                         timeout=self.s.request_timeout)
        except Exception as exc:  # network error
            self.db.log_call(endpoint, "error", message=f"{type(exc).__name__}: {exc}")
            return self._stale_cache(endpoint, cache_params, f"网络错误：{type(exc).__name__}")

        latency = int((time.time() - started) * 1000)
        if resp.status_code != 200:
            self.db.log_call(endpoint, "error", http_code=resp.status_code,
                             message=resp.text[:300], latency_ms=latency)
            return self._stale_cache(endpoint, cache_params,
                                     f"HTTP {resp.status_code}")
        try:
            blob = resp.json()
        except ValueError:
            self.db.log_call(endpoint, "error", http_code=200, message="响应非 JSON")
            return self._stale_cache(endpoint, cache_params, "响应不是合法 JSON")

        code = blob.get("Code")
        if code not in (0, None):
            msg = ERROR_CODES.get(int(code), blob.get("Message", "未知错误"))
            self.db.log_call(endpoint, "error", http_code=200, api_code=int(code),
                             message=msg, latency_ms=latency)
            return self._stale_cache(endpoint, cache_params,
                                     f"API Code {code}: {msg}", api_code=int(code))

        self.db.cache_put(self._key(endpoint, cache_params), endpoint,
                          json.dumps(blob, ensure_ascii=False))
        self.db.log_call(endpoint, "live", http_code=200, api_code=0, latency_ms=latency)
        return ApiResult(blob, "live", endpoint, meta={"latency_ms": latency})

    # -------------------------------------------------------------- wrappers
    def hot_list(self, limit: int = 30, force: bool = False) -> ApiResult:
        return self.call(EP_HOT_LIST, {"Limit": max(1, min(30, limit))}, force=force)

    def zhihu_search(self, query: str, count: int = 10, force: bool = False) -> ApiResult:
        return self.call(EP_ZHIHU_SEARCH, {"Query": query, "Count": max(1, min(10, count))},
                         force=force)

    def global_search(self, query: str, count: int = 20, search_db: str = "all",
                      filter_expr: str | None = None, force: bool = False) -> ApiResult:
        params: dict[str, Any] = {"Query": query, "Count": max(1, min(20, count)),
                                  "SearchDB": search_db}
        if filter_expr:
            params["Filter"] = filter_expr
        return self.call(EP_GLOBAL_SEARCH, params, force=force)

    def zhida(self, prompt: str, model: str = "zhida-fast-1p5") -> ApiResult:
        return self.call(EP_ZHIDA, {}, method="POST", ttl=3600,
                         json_body={"model": model, "stream": False,
                                    "messages": [{"role": "user", "content": prompt}]})

    # ------------------------------------------------------------------ meta
    def status(self) -> dict:
        rows = self.db.query(
            "SELECT status, COUNT(*) c FROM api_calls WHERE at >= ? GROUP BY status",
            (now() - 86400,))
        last = self.db.query_one("SELECT * FROM api_calls ORDER BY id DESC LIMIT 1")
        return {
            "credentials_configured": self.s.has_credentials,
            "data_mode": self.s.data_mode,
            "calls_last_24h": {r["status"]: r["c"] for r in rows},
            "live_calls_today": self.db.calls_today(),
            "daily_budget": self.s.daily_call_budget,
            "last_call": last,
            "endpoints": [EP_HOT_LIST, EP_ZHIHU_SEARCH, EP_GLOBAL_SEARCH, EP_ZHIDA],
        }


def save_fixture(name: str, blob: dict) -> Path:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    path = FIXTURE_DIR / name
    path.write_text(json.dumps(blob, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
