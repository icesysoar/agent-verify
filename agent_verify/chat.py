"""AI 聊天服务——SSE 流式桥接到 Ollama（零 Python 新依赖）。

支持多模型切换：前端选模型 → POST /api/chat 带 model 参数 → 动态切换。
"""

import json
import urllib.request
import urllib.error
from typing import Any, Dict, Generator, List, Optional

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3.6-35b-uncensored:IQ2_M"

_ollama_url = DEFAULT_OLLAMA_URL
_ollama_model = DEFAULT_MODEL
_cached_models: List[Dict[str, Any]] = []
_cache_time = 0.0


def configure(url: str = None, model: str = None):
    """配置 Ollama 连接参数。"""
    global _ollama_url, _ollama_model
    if url:
        _ollama_url = url.rstrip("/")
    if model:
        _ollama_model = model


def get_model() -> str:
    """返回当前默认模型名。"""
    return _ollama_model


def list_models(refresh: bool = False) -> List[Dict[str, Any]]:
    """从 Ollama 获取可用模型列表（缓存 60 秒）。"""
    global _cached_models, _cache_time
    import time
    if not refresh and _cached_models and time.time() - _cache_time < 60:
        return _cached_models
    try:
        req = urllib.request.Request(f"{_ollama_url}/api/tags")
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read())
        models = data.get("models", [])
        _cached_models = [
            {
                "name": m["name"],
                "size_gb": round(m["size"] / (1024 ** 3), 1),
                "family": m.get("details", {}).get("family", ""),
            }
            for m in models
            if "embed" not in m.get("name", "").lower()
        ]
        _cache_time = time.time()
        return _cached_models
    except Exception:
        return _cached_models if _cached_models else [
            {"name": _ollama_model, "size_gb": 0, "family": ""}
        ]


SYSTEM_PROMPT = """你是一个 AI Agent 验证分析助手。用户会给你验证报告的数据，请你：

1. 总结整体验证结果（门禁 PASS/REJECTED、质量分、通过率）
2. 分析失败用例的可能原因
3. 比较不同 Flag 组合的表现差异
4. 给出具体的修复建议

回答要简洁、结构化，使用中文。"""


def stream_chat(prompt: str, context: str = "", model: str = "") -> Generator[str, None, None]:
    """生成 SSE 格式的流式聊天响应。model 参数为空时使用默认模型。"""
    global _ollama_model
    use_model = model.strip() if model else _ollama_model
    if use_model != _ollama_model:
        _ollama_model = use_model  # 记住用户选择

    full_system = SYSTEM_PROMPT
    if context:
        full_system += f"\n\n当前验证报告数据：\n{context}"
    messages = [
        {"role": "system", "content": full_system},
        {"role": "user", "content": prompt},
    ]

    payload = json.dumps({
        "model": use_model,
        "messages": messages,
        "stream": True,
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            f"{_ollama_url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=180) as resp:
            for raw_line in resp:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue

                if "error" in data:
                    yield json.dumps({"error": data["error"]}, ensure_ascii=False)
                    return

                msg = data.get("message", {})
                content = msg.get("content", "")
                if content:
                    yield json.dumps({"chunk": content}, ensure_ascii=False)

                if data.get("done", False):
                    yield json.dumps({"done": True}, ensure_ascii=False)
                    return

        yield json.dumps({"done": True}, ensure_ascii=False)

    except urllib.error.HTTPError as e:
        err_body = ""
        try:
            err_body = e.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        yield json.dumps({
            "error": f"Ollama HTTP {e.code} ({e.reason})。\n{err_body[:300]}"
        }, ensure_ascii=False)
    except urllib.error.URLError as e:
        yield json.dumps({
            "error": f"无法连接 Ollama ({_ollama_url})。\n错误: {e.reason}"
        }, ensure_ascii=False)
    except Exception as e:
        yield json.dumps({"error": str(e)}, ensure_ascii=False)
