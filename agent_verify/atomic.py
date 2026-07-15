"""原子文件写入——AIproject-team WAL 模式。

每次写文件用 mkstemp + os.replace，确保:
1. 写入中崩溃 → 旧文件完整保留
2. 不会出现半写（partial-write）文件
3. 跨平台兼容（Windows/Linux/macOS）

应保护的数据文件: evidence.db, flow_templates.json, audit.log,
agent_capabilities.json, 所有 JSON/MD 输出文件。
"""

import os
import tempfile


def atomic_write(path: str, content: str, mode: str = "w", encoding: str = "utf-8"):
    """原子写入文件——先写临时文件，成功后再原子替换旧文件。

    AIproject-team 模式: 任何时候不会出现损坏的半写文件。
    """
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)

    fd, tmp = tempfile.mkstemp(dir=d, prefix=".atomic_")
    try:
        with os.fdopen(fd, mode, encoding=encoding) as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())  # 强制落盘
        os.replace(tmp, path)    # 原子替换
    except Exception:
        if os.path.isfile(tmp):
            os.unlink(tmp)
        raise


def atomic_json(path: str, data, **kwargs):
    """原子写入 JSON 文件。"""
    import json
    content = json.dumps(data, ensure_ascii=False, indent=kwargs.pop("indent", 2), **kwargs)
    atomic_write(path, content)


def safe_load_json(path: str, default=None) -> dict:
    """安全读取 JSON——文件不存在或损坏时不抛异常。"""
    import json
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default if default is not None else {}
