import json
from dataclasses import dataclass
from typing import Dict, List


@dataclass
class FlagDef:
    name: str
    description: str
    default: bool


class FlagManager:
    """Feature Flag 管理：同一测试集下开关开闭，对比运行结果以定位隐性破坏。"""

    def __init__(self, defs: Dict[str, dict]):
        self.defs = {
            k: FlagDef(k, v.get("description", ""), bool(v.get("default", False)))
            for k, v in defs.items()
        }

    @classmethod
    def load(cls, path: str) -> "FlagManager":
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(data.get("flags", data))

    def resolve(self, on: List[str], off: List[str]) -> Dict[str, bool]:
        state = {k: d.default for k, d in self.defs.items()}
        for k in on:
            if k in state:
                state[k] = True
        for k in off:
            if k in state:
                state[k] = False
        return state

    def all_names(self) -> List[str]:
        return list(self.defs.keys())
