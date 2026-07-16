"""共享布尔转换 —— 参考 Hermes utils.py TRUTHY_STRINGS 设计。

集中化项目中的所有布尔值解析，防止裸 `value == "true"` 检查不一致。
"""

from typing import Any

# 真值字符串集合 —— 与 Hermes TRUTHY_STRINGS 保持一致
TRUTHY_STRINGS = frozenset({"1", "true", "yes", "on", "enabled"})
FALSY_STRINGS = frozenset({"0", "false", "no", "off", "disabled", "none", ""})


def is_truthy(value: Any, default: bool = False) -> bool:
    """集中化的布尔值强制转换。

    处理 None、bool、int、float、str 和任意类型。
    与 Hermes is_truthy_value() 保持一致的行为。
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in TRUTHY_STRINGS:
            return True
        if lowered in FALSY_STRINGS:
            return False
    return bool(value) if default else default


def env_enabled(var_name: str, default: bool = False) -> bool:
    """从环境变量读取布尔值。

    参考 Hermes env_var_enabled() 模式。
    """
    import os
    return is_truthy(os.environ.get(var_name), default=default)
