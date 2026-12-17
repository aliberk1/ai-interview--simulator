"""
Aşama 10 — Güvenli Canlı Kod Çalıştırma Sandbox'ı & Hazır Teknik Görevler Servisi.

Özellikler:
- 4 hazır teknik mülakat görevi (Sliding Window Rate Limiter, O(1) LRU Cache,
  Top-K Cosine Similarity Retriever, Event Deduplication Queue) — Python & JavaScript
  başlangıç şablonları ve yapılandırılmış birim test senaryolarıyla birlikte.
- Statik AST (Python) & desen tabanlı güvenlik denetimi: `os`, `subprocess`, `socket`,
  `shutil`, `pathlib`, `open()`, `eval()`, `exec()`, `child_process`, `fs`, `net` vb.
  tehlikeli çağrıları süreç başlatmadan engeller.
- İzole geçici dizin (`tempfile.TemporaryDirectory`), temizlenmiş ortam değişkenleri
  (`.env` gizli API anahtarları çocuk sürece asla aktarılmaz) ve sert zaman aşımı
  (`timeout_seconds`, varsayılan 3.0s) ile güvenli alt süreç çalıştırma.
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from config import settings
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_CODE_CHARS = 16_000
MAX_OUTPUT_CHARS = 8_000
DEFAULT_TIMEOUT_SECONDS = 3.0

_BLOCKED_PYTHON_MODULES = {
    "os",
    "subprocess",
    "socket",
    "http",
    "urllib",
    "requests",
    "httpx",
    "aiohttp",
    "shutil",
    "pathlib",
    "ctypes",
    "importlib",
    "multiprocessing",
    "signal",
    "pty",
    "fcntl",
    "resource",
    "webbrowser",
    "ftplib",
    "smtplib",
    "telnetlib",
    "ssl",
    "sys",
    "builtins",
    "pickle",
    "marshal",
    "code",
    "inspect",
}

_BLOCKED_PYTHON_CALLS = {
    "open",
    "eval",
    "exec",
    "compile",
    "__import__",
    "breakpoint",
    "input",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
}

_BLOCKED_JS_PATTERNS = [
    (re.compile(r"\brequire\s*\(\s*['\"](?:fs|child_process|net|http|https|os|dgram|tls|cluster|worker_threads|vm|path)['\"]\s*\)", re.I), "Yasaklı Node.js modülü (require)"),
    (re.compile(r"\bimport\s+.*from\s+['\"](?:fs|node:fs|child_process|node:child_process|net|http|https|os)['\"]", re.I), "Yasaklı ES modülü (import)"),
    (re.compile(r"\bprocess\.(?:env|exit|kill|binding|mainModule)\b"), "Yasaklı process API erişimi"),
    (re.compile(r"\b(?:eval|Function)\s*\("), "Yasaklı dinamik kod yürütme (eval/Function)"),
    (re.compile(r"\bfetch\s*\("), "Sandbox içinde ağ çağrısı (fetch) engellendi"),
]

# ---------------------------------------------------------------------------
# HAZIR TEKNİK MÜLAKAT GÖREVLERİ (CURATED CODING CHALLENGES)
# ---------------------------------------------------------------------------
CODING_CHALLENGES: Dict[str, Dict[str, Any]] = {
    "sliding_window_rate_limiter": {
        "id": "sliding_window_rate_limiter",
        "title": "Sliding Window Rate Limiter",
        "difficulty": "senior",
        "preset_ids": ["backend_senior", "system_design"],
        "description": (
            "Her kullanıcı (user_id) için verilen `window_sec` saniyelik kayan pencerede en fazla "
            "`limit` isteğe izin veren `RateLimiter` sınıfını yazın. `allow(user_id, timestamp)` "
            "metodu izin veriliyorsa True, sınır aşıldıysa False döndürmelidir."
        ),
        "starter_code": {
            "python": (
                "from collections import defaultdict, deque\n\n"
                "class RateLimiter:\n"
                "    def __init__(self, limit: int, window_sec: float):\n"
                "        self.limit = limit\n"
                "        self.window_sec = window_sec\n"
                "        self.requests = defaultdict(deque)\n\n"
                "    def allow(self, user_id: str, timestamp: float) -> bool:\n"
                "        # Kayan pencere dışındaki eski kayıtları temizleyin ve limiti kontrol edin\n"
                "        q = self.requests[user_id]\n"
                "        while q and timestamp - q[0] >= self.window_sec:\n"
                "            q.popleft()\n"
                "        if len(q) < self.limit:\n"
                "            q.append(timestamp)\n"
                "            return True\n"
                "        return False\n"
            ),
            "javascript": (
                "class RateLimiter {\n"
                "  constructor(limit, windowSec) {\n"
                "    this.limit = limit;\n"
                "    this.windowSec = windowSec;\n"
                "    this.requests = new Map();\n"
                "  }\n\n"
                "  allow(userId, timestamp) {\n"
                "    if (!this.requests.has(userId)) this.requests.set(userId, []);\n"
                "    const q = this.requests.get(userId);\n"
                "    while (q.length > 0 && timestamp - q[0] >= this.windowSec) {\n"
                "      q.shift();\n"
                "    }\n"
                "    if (q.length < this.limit) {\n"
                "      q.push(timestamp);\n"
                "      return true;\n"
                "    }\n"
                "    return false;\n"
                "  }\n"
                "}\n"
            ),
        },
        "python_test_harness": r'''
def _run_tests():
    results = []
    def _case(name, fn):
        try:
            ok, expected, actual = fn()
            results.append({"name": name, "passed": bool(ok), "expected": expected, "actual": actual, "error": None})
        except Exception as exc:
            results.append({"name": name, "passed": False, "expected": None, "actual": None, "error": f"{type(exc).__name__}: {exc}"})

    def t_basic_limit():
        rl = RateLimiter(2, 10.0)
        got = [rl.allow("u1", 1.0), rl.allow("u1", 2.0), rl.allow("u1", 3.0)]
        exp = [True, True, False]
        return got == exp, exp, got

    def t_window_expiry():
        rl = RateLimiter(2, 10.0)
        rl.allow("u1", 1.0)
        rl.allow("u1", 2.0)
        got = rl.allow("u1", 11.0)
        return got is True, True, got

    def t_multi_user_isolation():
        rl = RateLimiter(1, 5.0)
        got = [rl.allow("alice", 1.0), rl.allow("bob", 1.5), rl.allow("alice", 2.0)]
        exp = [True, True, False]
        return got == exp, exp, got

    def t_exact_boundary():
        rl = RateLimiter(1, 5.0)
        rl.allow("u1", 10.0)
        got = [rl.allow("u1", 14.99), rl.allow("u1", 15.0)]
        exp = [False, True]
        return got == exp, exp, got

    _case("basic_burst_limit", t_basic_limit)
    _case("sliding_window_expiry", t_window_expiry)
    _case("multi_user_isolation", t_multi_user_isolation)
    _case("exact_window_boundary", t_exact_boundary)
    return results
''',
        "js_test_harness": r'''
function _runTests() {
  const results = [];
  function _case(name, fn) {
    try {
      const [ok, expected, actual] = fn();
      results.push({ name, passed: Boolean(ok), expected, actual, error: null });
    } catch (err) {
      results.push({ name, passed: false, expected: null, actual: null, error: String(err) });
    }
  }
  _case("basic_burst_limit", () => {
    const rl = new RateLimiter(2, 10);
    const got = [rl.allow("u1", 1), rl.allow("u1", 2), rl.allow("u1", 3)];
    const exp = [true, true, false];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("sliding_window_expiry", () => {
    const rl = new RateLimiter(2, 10);
    rl.allow("u1", 1); rl.allow("u1", 2);
    const got = rl.allow("u1", 11);
    return [got === true, true, got];
  });
  _case("multi_user_isolation", () => {
    const rl = new RateLimiter(1, 5);
    const got = [rl.allow("alice", 1), rl.allow("bob", 1.5), rl.allow("alice", 2)];
    const exp = [true, true, false];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("exact_window_boundary", () => {
    const rl = new RateLimiter(1, 5);
    rl.allow("u1", 10);
    const got = [rl.allow("u1", 14.99), rl.allow("u1", 15)];
    const exp = [false, true];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  return results;
}
''',
    },
    "lru_cache_o1": {
        "id": "lru_cache_o1",
        "title": "O(1) LRU Cache",
        "difficulty": "mid",
        "preset_ids": ["backend_senior", "frontend_fullstack"],
        "description": (
            "Sabit kapasiteli `LRUCache(capacity)` sınıfını O(1) `get(key)` (yoksa -1) ve "
            "`put(key, value)` işlemleriyle gerçekleyin. Kapasite dolduğunda en uzun süredir "
            "kullanılmayan anahtar çıkarılmalıdır."
        ),
        "starter_code": {
            "python": (
                "from collections import OrderedDict\n\n"
                "class LRUCache:\n"
                "    def __init__(self, capacity: int):\n"
                "        self.capacity = capacity\n"
                "        self.cache = OrderedDict()\n\n"
                "    def get(self, key: int) -> int:\n"
                "        if key not in self.cache:\n"
                "            return -1\n"
                "        self.cache.move_to_end(key)\n"
                "        return self.cache[key]\n\n"
                "    def put(self, key: int, value: int) -> None:\n"
                "        if key in self.cache:\n"
                "            self.cache.move_to_end(key)\n"
                "        self.cache[key] = value\n"
                "        if len(self.cache) > self.capacity:\n"
                "            self.cache.popitem(last=False)\n"
            ),
            "javascript": (
                "class LRUCache {\n"
                "  constructor(capacity) {\n"
                "    this.capacity = capacity;\n"
                "    this.cache = new Map();\n"
                "  }\n\n"
                "  get(key) {\n"
                "    if (!this.cache.has(key)) return -1;\n"
                "    const val = this.cache.get(key);\n"
                "    this.cache.delete(key);\n"
                "    this.cache.set(key, val);\n"
                "    return val;\n"
                "  }\n\n"
                "  put(key, value) {\n"
                "    if (this.cache.has(key)) this.cache.delete(key);\n"
                "    this.cache.set(key, value);\n"
                "    if (this.cache.size > this.capacity) {\n"
                "      const oldest = this.cache.keys().next().value;\n"
                "      this.cache.delete(oldest);\n"
                "    }\n"
                "  }\n"
                "}\n"
            ),
        },
        "python_test_harness": r'''
def _run_tests():
    results = []
    def _case(name, fn):
        try:
            ok, expected, actual = fn()
            results.append({"name": name, "passed": bool(ok), "expected": expected, "actual": actual, "error": None})
        except Exception as exc:
            results.append({"name": name, "passed": False, "expected": None, "actual": None, "error": f"{type(exc).__name__}: {exc}"})

    def t_basic_eviction():
        c = LRUCache(2)
        c.put(1, 10)
        c.put(2, 20)
        c.put(3, 30)
        got = [c.get(1), c.get(2), c.get(3)]
        exp = [-1, 20, 30]
        return got == exp, exp, got

    def t_get_refreshes_recency():
        c = LRUCache(2)
        c.put(1, 10)
        c.put(2, 20)
        _ = c.get(1)
        c.put(3, 30)
        got = [c.get(1), c.get(2), c.get(3)]
        exp = [10, -1, 30]
        return got == exp, exp, got

    def t_update_existing_key():
        c = LRUCache(2)
        c.put(1, 10)
        c.put(2, 20)
        c.put(1, 99)
        c.put(3, 30)
        got = [c.get(1), c.get(2), c.get(3)]
        exp = [99, -1, 30]
        return got == exp, exp, got

    def t_capacity_one():
        c = LRUCache(1)
        c.put(5, 50)
        c.put(6, 60)
        got = [c.get(5), c.get(6)]
        exp = [-1, 60]
        return got == exp, exp, got

    _case("basic_lru_eviction", t_basic_eviction)
    _case("get_refreshes_recency", t_get_refreshes_recency)
    _case("update_existing_key", t_update_existing_key)
    _case("capacity_one_edge_case", t_capacity_one)
    return results
''',
        "js_test_harness": r'''
function _runTests() {
  const results = [];
  function _case(name, fn) {
    try {
      const [ok, expected, actual] = fn();
      results.push({ name, passed: Boolean(ok), expected, actual, error: null });
    } catch (err) {
      results.push({ name, passed: false, expected: null, actual: null, error: String(err) });
    }
  }
  _case("basic_lru_eviction", () => {
    const c = new LRUCache(2);
    c.put(1, 10); c.put(2, 20); c.put(3, 30);
    const got = [c.get(1), c.get(2), c.get(3)];
    const exp = [-1, 20, 30];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("get_refreshes_recency", () => {
    const c = new LRUCache(2);
    c.put(1, 10); c.put(2, 20); c.get(1); c.put(3, 30);
    const got = [c.get(1), c.get(2), c.get(3)];
    const exp = [10, -1, 30];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("update_existing_key", () => {
    const c = new LRUCache(2);
    c.put(1, 10); c.put(2, 20); c.put(1, 99); c.put(3, 30);
    const got = [c.get(1), c.get(2), c.get(3)];
    const exp = [99, -1, 30];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("capacity_one_edge_case", () => {
    const c = new LRUCache(1);
    c.put(5, 50); c.put(6, 60);
    const got = [c.get(5), c.get(6)];
    const exp = [-1, 60];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  return results;
}
''',
    },
    "rag_top_k_cosine": {
        "id": "rag_top_k_cosine",
        "title": "Top-K Cosine Similarity Retriever (RAG)",
        "difficulty": "senior",
        "preset_ids": ["ai_ml_engineer", "backend_senior"],
        "description": (
            "`top_k_similar(query_vec, docs, k)` fonksiyonunu yazın. `docs` listesi `{\"id\": str, \"vec\": list[float]}` "
            "nesnelerinden oluşur. Kosinüs benzerliğine göre en yüksek `k` doküman ID'sini sıralı liste olarak döndürün "
            "(sıfır vektörler için benzerlik 0.0 kabul edilir)."
        ),
        "starter_code": {
            "python": (
                "import math\n\n"
                "def top_k_similar(query_vec, docs, k):\n"
                "    def cosine(a, b):\n"
                "        na = math.sqrt(sum(x * x for x in a))\n"
                "        nb = math.sqrt(sum(y * y for y in b))\n"
                "        if na == 0 or nb == 0:\n"
                "            return 0.0\n"
                "        return sum(x * y for x, y in zip(a, b)) / (na * nb)\n\n"
                "    scored = [(cosine(query_vec, d['vec']), d['id']) for d in docs]\n"
                "    scored.sort(key=lambda item: item[0], reverse=True)\n"
                "    return [doc_id for _, doc_id in scored[:k]]\n"
            ),
            "javascript": (
                "function top_k_similar(queryVec, docs, k) {\n"
                "  const cosine = (a, b) => {\n"
                "    let dot = 0, na = 0, nb = 0;\n"
                "    for (let i = 0; i < a.length; i++) {\n"
                "      dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i];\n"
                "    }\n"
                "    if (na === 0 || nb === 0) return 0;\n"
                "    return dot / (Math.sqrt(na) * Math.sqrt(nb));\n"
                "  };\n"
                "  return docs\n"
                "    .map((d) => ({ id: d.id, score: cosine(queryVec, d.vec) }))\n"
                "    .sort((x, y) => y.score - x.score)\n"
                "    .slice(0, k)\n"
                "    .map((x) => x.id);\n"
                "}\n"
            ),
        },
        "python_test_harness": r'''
def _run_tests():
    results = []
    def _case(name, fn):
        try:
            ok, expected, actual = fn()
            results.append({"name": name, "passed": bool(ok), "expected": expected, "actual": actual, "error": None})
        except Exception as exc:
            results.append({"name": name, "passed": False, "expected": None, "actual": None, "error": f"{type(exc).__name__}: {exc}"})

    def t_ranking():
        docs = [
            {"id": "d1", "vec": [1.0, 0.0]},
            {"id": "d2", "vec": [0.8, 0.6]},
            {"id": "d3", "vec": [0.0, 1.0]},
        ]
        got = top_k_similar([1.0, 0.0], docs, 2)
        exp = ["d1", "d2"]
        return got == exp, exp, got

    def t_scale_invariance():
        docs = [
            {"id": "small", "vec": [0.1, 0.1]},
            {"id": "orth", "vec": [10.0, -10.0]},
        ]
        got = top_k_similar([5.0, 5.0], docs, 1)
        exp = ["small"]
        return got == exp, exp, got

    def t_zero_vector_safe():
        docs = [
            {"id": "zero", "vec": [0.0, 0.0]},
            {"id": "pos", "vec": [1.0, 1.0]},
        ]
        got = top_k_similar([1.0, 0.0], docs, 2)
        exp = ["pos", "zero"]
        return got == exp, exp, got

    def t_k_greater_than_docs():
        docs = [{"id": "only", "vec": [1.0, 0.0]}]
        got = top_k_similar([1.0, 0.0], docs, 5)
        exp = ["only"]
        return got == exp, exp, got

    _case("cosine_ranking_top_2", t_ranking)
    _case("scale_invariance", t_scale_invariance)
    _case("zero_vector_safety", t_zero_vector_safe)
    _case("k_larger_than_corpus", t_k_greater_than_docs)
    return results
''',
        "js_test_harness": r'''
function _runTests() {
  const results = [];
  function _case(name, fn) {
    try {
      const [ok, expected, actual] = fn();
      results.push({ name, passed: Boolean(ok), expected, actual, error: null });
    } catch (err) {
      results.push({ name, passed: false, expected: null, actual: null, error: String(err) });
    }
  }
  _case("cosine_ranking_top_2", () => {
    const docs = [{ id: "d1", vec: [1, 0] }, { id: "d2", vec: [0.8, 0.6] }, { id: "d3", vec: [0, 1] }];
    const got = top_k_similar([1, 0], docs, 2);
    const exp = ["d1", "d2"];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("scale_invariance", () => {
    const docs = [{ id: "small", vec: [0.1, 0.1] }, { id: "orth", vec: [10, -10] }];
    const got = top_k_similar([5, 5], docs, 1);
    const exp = ["small"];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("zero_vector_safety", () => {
    const docs = [{ id: "zero", vec: [0, 0] }, { id: "pos", vec: [1, 1] }];
    const got = top_k_similar([1, 0], docs, 2);
    const exp = ["pos", "zero"];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("k_larger_than_corpus", () => {
    const docs = [{ id: "only", vec: [1, 0] }];
    const got = top_k_similar([1, 0], docs, 5);
    const exp = ["only"];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  return results;
}
''',
    },
    "idempotent_event_dedup": {
        "id": "idempotent_event_dedup",
        "title": "Idempotent Event Deduplication",
        "difficulty": "mid",
        "preset_ids": ["backend_senior", "frontend_fullstack", "system_design"],
        "description": (
            "`deduplicate_events(events)` fonksiyonunu yazın. Her olay `{\"id\": str, \"payload\": Any}` "
            "şeklindedir. İlk görülme sırasını koruyarak tekrarlayan `id`'leri filtreleyin."
        ),
        "starter_code": {
            "python": (
                "def deduplicate_events(events):\n"
                "    seen = set()\n"
                "    output = []\n"
                "    for ev in events:\n"
                "        ev_id = ev.get('id')\n"
                "        if ev_id not in seen:\n"
                "            seen.add(ev_id)\n"
                "            output.append(ev)\n"
                "    return output\n"
            ),
            "javascript": (
                "function deduplicate_events(events) {\n"
                "  const seen = new Set();\n"
                "  const output = [];\n"
                "  for (const ev of events) {\n"
                "    if (!seen.has(ev.id)) {\n"
                "      seen.add(ev.id);\n"
                "      output.push(ev);\n"
                "    }\n"
                "  }\n"
                "  return output;\n"
                "}\n"
            ),
        },
        "python_test_harness": r'''
def _run_tests():
    results = []
    def _case(name, fn):
        try:
            ok, expected, actual = fn()
            results.append({"name": name, "passed": bool(ok), "expected": expected, "actual": actual, "error": None})
        except Exception as exc:
            results.append({"name": name, "passed": False, "expected": None, "actual": None, "error": f"{type(exc).__name__}: {exc}"})

    def t_basic_dedup():
        evs = [{"id": "e1", "payload": 1}, {"id": "e2", "payload": 2}, {"id": "e1", "payload": 99}]
        got = [e["id"] for e in deduplicate_events(evs)]
        exp = ["e1", "e2"]
        return got == exp, exp, got

    def t_keeps_first_payload():
        evs = [{"id": "e1", "payload": "first"}, {"id": "e1", "payload": "second"}]
        got = deduplicate_events(evs)[0]["payload"]
        return got == "first", "first", got

    def t_empty_list():
        got = deduplicate_events([])
        return got == [], [], got

    def t_order_preserved():
        evs = [{"id": "c", "payload": 1}, {"id": "a", "payload": 2}, {"id": "b", "payload": 3}, {"id": "a", "payload": 4}]
        got = [e["id"] for e in deduplicate_events(evs)]
        exp = ["c", "a", "b"]
        return got == exp, exp, got

    _case("basic_duplicate_filter", t_basic_dedup)
    _case("preserves_first_payload", t_keeps_first_payload)
    _case("empty_input", t_empty_list)
    _case("preserves_insertion_order", t_order_preserved)
    return results
''',
        "js_test_harness": r'''
function _runTests() {
  const results = [];
  function _case(name, fn) {
    try {
      const [ok, expected, actual] = fn();
      results.push({ name, passed: Boolean(ok), expected, actual, error: null });
    } catch (err) {
      results.push({ name, passed: false, expected: null, actual: null, error: String(err) });
    }
  }
  _case("basic_duplicate_filter", () => {
    const evs = [{ id: "e1", payload: 1 }, { id: "e2", payload: 2 }, { id: "e1", payload: 99 }];
    const got = deduplicate_events(evs).map((e) => e.id);
    const exp = ["e1", "e2"];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  _case("preserves_first_payload", () => {
    const evs = [{ id: "e1", payload: "first" }, { id: "e1", payload: "second" }];
    const got = deduplicate_events(evs)[0].payload;
    return [got === "first", "first", got];
  });
  _case("empty_input", () => {
    const got = deduplicate_events([]);
    return [JSON.stringify(got) === "[]", [], got];
  });
  _case("preserves_insertion_order", () => {
    const evs = [{ id: "c", payload: 1 }, { id: "a", payload: 2 }, { id: "b", payload: 3 }, { id: "a", payload: 4 }];
    const got = deduplicate_events(evs).map((e) => e.id);
    const exp = ["c", "a", "b"];
    return [JSON.stringify(got) === JSON.stringify(exp), exp, got];
  });
  return results;
}
''',
    },
}


def list_coding_challenges(preset_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Arayüz ve REST API için hazır teknik görev listesini döndürür."""
    items: List[Dict[str, Any]] = []
    for ch in CODING_CHALLENGES.values():
        if preset_id and preset_id not in ch.get("preset_ids", []):
            continue
        items.append(
            {
                "id": ch["id"],
                "title": ch["title"],
                "difficulty": ch["difficulty"],
                "preset_ids": ch["preset_ids"],
                "description": ch["description"],
                "starter_code": ch["starter_code"],
            }
        )
    return items if items else list_coding_challenges(preset_id=None)


def _normalize_language(language: Optional[str]) -> str:
    raw = (language or "python").strip().lower()
    if raw in ("py", "python", "python3"):
        return "python"
    if raw in ("js", "javascript", "node", "typescript", "ts"):
        return "javascript"
    return raw


def _validate_python_safety(code: str) -> Optional[str]:
    """Python AST denetimi ile tehlikeli modül ve yerleşik çağrıları süreç başlamadan engeller."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        # Sözdizimi hatalarını alt süreç net mesajla raporlasın
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = (alias.name or "").split(".", 1)[0]
                if root_mod in _BLOCKED_PYTHON_MODULES:
                    return f"Güvenlik kuralı: '{root_mod}' modülünün içe aktarılması sandbox'ta yasaktır."
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".", 1)[0]
            if root_mod in _BLOCKED_PYTHON_MODULES:
                return f"Güvenlik kuralı: '{root_mod}' modülünden içe aktarma sandbox'ta yasaktır."
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _BLOCKED_PYTHON_CALLS:
                return f"Güvenlik kuralı: '{func.id}()' çağrısı sandbox'ta engellendi."
            if isinstance(func, ast.Attribute) and func.attr in {
                "__subclasses__",
                "__globals__",
                "__builtins__",
                "__import__",
                "system",
                "popen",
            }:
                return f"Güvenlik kuralı: '{func.attr}' erişimi sandbox'ta engellendi."
        elif isinstance(node, ast.Attribute) and node.attr in {
            "__subclasses__",
            "__globals__",
            "__builtins__",
            "__code__",
            "__class__",
            "__bases__",
        }:
            return f"Güvenlik kuralı: '{node.attr}' dunder özniteliği sandbox'ta engellendi."
    return None


def _validate_js_safety(code: str) -> Optional[str]:
    for pat, reason in _BLOCKED_JS_PATTERNS:
        if pat.search(code):
            return f"Güvenlik kuralı: {reason}."
    return None


def _build_safe_subprocess_env() -> Dict[str, str]:
    """Alt sürece .env API anahtarlarını sızdırmayan minimal ortam sözlüğü."""
    allowed_keys = ("PATH", "SYSTEMROOT", "COMSPEC", "WINDIR", "TEMP", "TMP", "HOME", "PATHEXT")
    safe_env: Dict[str, str] = {}
    for k in allowed_keys:
        val = os.environ.get(k)
        if val:
            safe_env[k] = val
    safe_env["PYTHONIOENCODING"] = "utf-8"
    return safe_env


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... [çıktı kırpıldı]"


def _docker_ready():
    try:
        return subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            timeout=3, capture_output=True, check=False,
        ).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _docker_command(name, lang):
    image, command = (
        ("python:3.12-alpine", ["python", "-I", "-B", "-"])
        if lang == "python" else ("node:22-alpine", ["node", "-"])
    )
    return [
        "docker", "run", "--rm", "--pull=never", "-i", "--name", name,
        "--network=none", "--memory=128m", "--memory-swap=128m", "--pids-limit=32",
        "--cpus=0.5", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--user=65534:65534", "--log-driver=none", "--ulimit", "fsize=131072:131072",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=1m", image,
        "sh", "-c", '"$@" >/tmp/out 2>/tmp/err; rc=$?; cat /tmp/out; cat /tmp/err >&2; exit "$rc"',
        "runner", *command,
    ]


def _run_docker(lang, source, timeout):
    name = "interview-" + uuid.uuid4().hex
    try:
        result = subprocess.run(
            _docker_command(name, lang), input=source.encode("utf-8"),
            capture_output=True, timeout=timeout, check=False,
        )
        return result.stdout, result.stderr, result.returncode, False
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=3, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
        return b"", b"", -1, True
    except OSError:
        return b"", b"Docker unavailable", -1, False


async def execute_code_sandboxed(
    code: str,
    language: str = "python",
    challenge_id: Optional[str] = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """
    Kullanıcının gönderdiği kodu zaman aşımı korumalı, izole geçici dizinde ve temiz
    ortam değişkenleriyle çalıştırır; opsiyonel hazır görev testlerini koşar.
    """
    lang = _normalize_language(language)
    cleaned_code = (code or "").strip()
    challenge = CODING_CHALLENGES.get((challenge_id or "").strip())

    if not cleaned_code:
        return {
            "status": "error",
            "language": lang,
            "challenge_id": challenge["id"] if challenge else None,
            "challenge_title": challenge["title"] if challenge else None,
            "stdout": "",
            "stderr": "",
            "error_message": "Çalıştırılacak kod boş.",
            "duration_ms": 0,
            "timed_out": False,
            "blocked_reason": None,
            "tests_total": 0,
            "tests_passed": 0,
            "test_results": [],
            "summary": "Çalıştırılacak kod boş.",
        }

    if len(cleaned_code) > MAX_CODE_CHARS:
        return {
            "status": "blocked",
            "language": lang,
            "challenge_id": challenge["id"] if challenge else None,
            "challenge_title": challenge["title"] if challenge else None,
            "stdout": "",
            "stderr": "",
            "error_message": f"Kod boyutu sınırı ({MAX_CODE_CHARS} karakter) aşıldı.",
            "duration_ms": 0,
            "timed_out": False,
            "blocked_reason": "max_code_length_exceeded",
            "tests_total": 0,
            "tests_passed": 0,
            "test_results": [],
            "summary": "Kod boyutu güvenlik sınırını aşıyor.",
        }

    if lang not in ("python", "javascript"):
        return {
            "status": "error",
            "language": lang,
            "challenge_id": challenge["id"] if challenge else None,
            "challenge_title": challenge["title"] if challenge else None,
            "stdout": "",
            "stderr": "",
            "error_message": f"'{language}' dili için canlı çalıştırma desteklenmiyor (Python veya JavaScript seçin).",
            "duration_ms": 0,
            "timed_out": False,
            "blocked_reason": None,
            "tests_total": 0,
            "tests_passed": 0,
            "test_results": [],
            "summary": f"{language} yalnızca statik kod incelemesi için desteklenir.",
        }

    # 1. Statik güvenlik denetimi
    safety_err = (
        _validate_python_safety(cleaned_code)
        if lang == "python"
        else _validate_js_safety(cleaned_code)
    )
    if safety_err:
        return {
            "status": "blocked",
            "language": lang,
            "challenge_id": challenge["id"] if challenge else None,
            "challenge_title": challenge["title"] if challenge else None,
            "stdout": "",
            "stderr": "",
            "error_message": safety_err,
            "duration_ms": 0,
            "timed_out": False,
            "blocked_reason": safety_err,
            "tests_total": 0,
            "tests_passed": 0,
            "test_results": [],
            "summary": safety_err,
        }

    docker = settings.SANDBOX_RUNTIME == "docker" or settings.SANDBOX_STRICT_DOCKER
    if docker and not await asyncio.to_thread(_docker_ready):
        if settings.SANDBOX_STRICT_DOCKER or settings.APP_ENV not in ("development", "test"):
            reason = "Docker çalıştırıcısı kullanılamıyor."
            return dict(status="blocked", language=lang, challenge_id=challenge_id, challenge_title=None,
                        stdout="", stderr="", error_message=reason, duration_ms=0, timed_out=False,
                        blocked_reason=reason, tests_total=0, tests_passed=0, test_results=[], summary=reason)
        docker = False

    if lang == "javascript" and not docker:
        node_bin = shutil.which("node")
        if not node_bin:
            return {
                "status": "error",
                "language": lang,
                "challenge_id": challenge["id"] if challenge else None,
                "challenge_title": challenge["title"] if challenge else None,
                "stdout": "",
                "stderr": "",
                "error_message": "Sunucuda Node.js bulunamadığı için JavaScript çalıştırılamadı.",
                "duration_ms": 0,
                "timed_out": False,
                "blocked_reason": None,
                "tests_total": 0,
                "tests_passed": 0,
                "test_results": [],
                "summary": "Node.js çalışma zamanı bulunamadı.",
            }
        cmd_base = [node_bin]
    else:
        cmd_base = [sys.executable, "-I"]

    marker = "__SANDBOX_TEST_RESULTS_JSON__="
    safe_timeout = max(0.5, min(8.0, float(timeout_seconds)))

    with tempfile.TemporaryDirectory(prefix="interview_sandbox_") as tmpdir:
        tmp_path = Path(tmpdir)
        if lang == "python":
            script_file = tmp_path / "solution.py"
            if challenge:
                runner_source = (
                    f"{cleaned_code}\n\n"
                    "import json as _sb_json\n"
                    f"{challenge['python_test_harness']}\n"
                    f"print('{marker}' + _sb_json.dumps(_run_tests(), ensure_ascii=False))\n"
                )
            else:
                runner_source = cleaned_code + "\n"
            script_file.write_text(runner_source, encoding="utf-8")
        else:
            script_file = tmp_path / "solution.js"
            if challenge:
                runner_source = (
                    f"{cleaned_code}\n\n"
                    f"{challenge['js_test_harness']}\n"
                    f"console.log('{marker}' + JSON.stringify(_runTests()));\n"
                )
            else:
                runner_source = cleaned_code + "\n"
            script_file.write_text(runner_source, encoding="utf-8")

        started = time.perf_counter()
        if docker:
            raw_out, raw_err, exit_code, timed_out = await asyncio.to_thread(
                _run_docker, lang, runner_source, safe_timeout
            )
        else:
            command = [*cmd_base, str(script_file)]
            safe_env = _build_safe_subprocess_env()
            try:
                proc = await asyncio.create_subprocess_exec(
                    *command,
                    cwd=str(tmp_path),
                    env=safe_env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
            except NotImplementedError:
                # Windows SelectorEventLoop (uvicorn --reload) cannot create async subprocesses.
                # subprocess.run enforces the same timeout and kills the child before returning.
                def run_in_thread() -> tuple[bytes, bytes, int, bool]:
                    try:
                        completed = subprocess.run(
                            command,
                            cwd=str(tmp_path),
                            env=safe_env,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            timeout=safe_timeout,
                            check=False,
                        )
                        return completed.stdout, completed.stderr, completed.returncode, False
                    except subprocess.TimeoutExpired as exc:
                        return exc.stdout or b"", exc.stderr or b"", -1, True

                raw_out, raw_err, exit_code, timed_out = await asyncio.to_thread(run_in_thread)
            else:
                timed_out = False
                try:
                    raw_out, raw_err = await asyncio.wait_for(
                        proc.communicate(), timeout=safe_timeout
                    )
                except asyncio.TimeoutError:
                    timed_out = True
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    try:
                        raw_out, raw_err = await asyncio.wait_for(proc.communicate(), timeout=1.0)
                    except Exception:
                        raw_out, raw_err = b"", b""
                exit_code = proc.returncode if proc.returncode is not None else -1

        duration_ms = int(round((time.perf_counter() - started) * 1000))
        stdout_full = raw_out.decode("utf-8", errors="replace")
        stderr_full = _truncate(raw_err.decode("utf-8", errors="replace").strip())

        if timed_out:
            return {
                "status": "timeout",
                "language": lang,
                "challenge_id": challenge["id"] if challenge else None,
                "challenge_title": challenge["title"] if challenge else None,
                "stdout": _truncate(stdout_full.strip()),
                "stderr": stderr_full,
                "error_message": f"Kod çalıştırma zaman aşımına ({safe_timeout:.1f}s) uğradı (sonsuz döngü kontrolü).",
                "duration_ms": duration_ms,
                "timed_out": True,
                "blocked_reason": None,
                "tests_total": 0,
                "tests_passed": 0,
                "test_results": [],
                "summary": f"Zaman aşımı ({safe_timeout:.1f}s) — sonsuz döngü veya aşırı yavaş yürütme.",
            }

        test_results: List[Dict[str, Any]] = []
        clean_stdout_lines: List[str] = []
        for line in stdout_full.splitlines():
            if line.startswith(marker):
                try:
                    parsed = json.loads(line[len(marker):])
                    if isinstance(parsed, list):
                        test_results = parsed
                except Exception:
                    pass
            else:
                clean_stdout_lines.append(line)

        clean_stdout = _truncate("\n".join(clean_stdout_lines).strip())
        if exit_code != 0 and not test_results:
            err_msg = stderr_full.splitlines()[-1] if stderr_full else f"Çıkış kodu: {exit_code}"
            return {
                "status": "error",
                "language": lang,
                "challenge_id": challenge["id"] if challenge else None,
                "challenge_title": challenge["title"] if challenge else None,
                "stdout": clean_stdout,
                "stderr": stderr_full,
                "error_message": err_msg,
                "duration_ms": duration_ms,
                "timed_out": False,
                "blocked_reason": None,
                "tests_total": 0,
                "tests_passed": 0,
                "test_results": [],
                "summary": f"Çalıştırma hatası ({duration_ms}ms): {err_msg}",
            }

        if test_results:
            total = len(test_results)
            passed = sum(1 for t in test_results if t.get("passed"))
            failed_names = [t.get("name", "test") for t in test_results if not t.get("passed")]
            status_str = "passed" if passed == total else "failed"
            summary = (
                f"{passed}/{total} birim testi geçti ({duration_ms}ms)"
                if passed == total
                else f"{passed}/{total} test geçti ({duration_ms}ms) — Başarısız: {', '.join(failed_names[:3])}"
            )
            return {
                "status": status_str,
                "language": lang,
                "challenge_id": challenge["id"] if challenge else None,
                "challenge_title": challenge["title"] if challenge else None,
                "stdout": clean_stdout,
                "stderr": stderr_full,
                "error_message": None if status_str == "passed" else summary,
                "duration_ms": duration_ms,
                "timed_out": False,
                "blocked_reason": None,
                "tests_total": total,
                "tests_passed": passed,
                "test_results": test_results,
                "summary": summary,
            }

        return {
            "status": "passed",
            "language": lang,
            "challenge_id": challenge["id"] if challenge else None,
            "challenge_title": challenge["title"] if challenge else None,
            "stdout": clean_stdout,
            "stderr": stderr_full,
            "error_message": None,
            "duration_ms": duration_ms,
            "timed_out": False,
            "blocked_reason": None,
            "tests_total": 0,
            "tests_passed": 0,
            "test_results": [],
            "summary": f"Kod hatasız çalıştı ({duration_ms}ms).",
        }
