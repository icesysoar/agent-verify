import os
import json
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class Verdict:
    score: float        # 0-100
    verdict: str        # PASS / PARTIAL / FAIL
    reason: str
    source: str = ""    # "llm" | "heuristic" | "dummy"


class Supervisor:
    def judge(self, task: str, output: str, criteria: str,
              context: Optional[Dict[str, Any]] = None) -> Verdict:
        raise NotImplementedError


# 中文停用字：过滤后仅保留有判别力的内容 bigram
_STOP = set(
    "的了着过将把被给与和或对其则为应并但且若如由于因为所以及之于此在从向对于"
    "该各每任何某个这那此等当以被使让叫请不也又还就都再很更最太非没别勿莫乃方才"
    "仅徒唯独恰才虽顾乃况兼抑然则虽但顾乃方才恰才仅徒唯独孰谁何曷盍安焉胡奚恶"
    "之乎者也矣焉耳而已兮咦哦哎哟嘿嗯嘛呢吧啊呀哇哪噻呗咯咧呦噶咋出产物显事实"
    "误绝请败"
)


def _bigrams(text: str) -> set:
    for ch in " \t\n，。；、：！？'\"()（）【】[]/\\|":
        text = text.replace(ch, "")
    out = set()
    for i in range(len(text) - 1):
        b = text[i:i + 2]
        if b[0] in _STOP or b[1] in _STOP:
            continue
        out.add(b)
    if not out and text:
        out = {text[:2]}
    return out


class HeuristicSupervisor(Supervisor):
    """第二层兜底裁判：无需联网，基于验收标准内容词覆盖度 + 工作流结构信号打分。

    用于无 LLM 密钥时的演示；真实场景请改用 LLMSupervisor 获得可靠 PASS/FAIL。
    """

    def judge(self, task: str, output: str, criteria: str,
              context: Optional[Dict[str, Any]] = None) -> Verdict:
        desired = _bigrams(criteria)
        if not desired:
            desired = {criteria[:2]}
        if not output:
            return Verdict(0.0, "FAIL", "无输出", source="heuristic")

        matched = [b for b in desired if b in output]
        ratio = len(matched) / len(desired)
        score = 40.0 + 60.0 * ratio
        if len(output) < 20:
            score -= 20

        # 结构信号：工作流未正常结束，强制压分（不确定性的客观暴露）
        capped = False
        if context and context.get("workflow_finished") is False:
            score = min(score, 45.0)
            capped = True

        score = max(0.0, min(100.0, score))
        v = "PASS" if score >= 50 else ("PARTIAL" if score >= 30 else "FAIL")
        reason = "验收关键词覆盖 %d/%d；命中：%s" % (
            len(matched), len(desired), ("、".join(matched[:4]) if matched else "无"))
        if capped:
            reason += "（工作流未正常结束，已扣分）"
        return Verdict(round(score, 1), v, reason, source="heuristic")


class LLMSupervisor(Supervisor):
    """调用 OpenAI 兼容接口做独立、中立裁判。

    支持 OpenAI、Ollama 等兼容端。环境变量：
      AV_LLM_URL — 必填，如 https://api.openai.com/v1/chat/completions
                    Ollama: http://127.0.0.1:11434/v1/chat/completions
      AV_LLM_KEY — 可选，不填则不发送 Auth
      AV_LLM_MODEL — 模型名，默认 qwen2.5:7b
      AV_LLM_USE_JSON_FORMAT=0 — 禁用 response_format（Ollama 需设为 0）
      AV_LLM_TIMEOUT — 超时秒数，默认 120
    未配 URL 或全部异常时回退到 HeuristicSupervisor。

    已知限制：
      - Ollama 需用 127.0.0.1 而非 localhost（Windows Git Bash 解析问题）
      - qwen2.5:7b 速度较快，校准精度足够；qwen3.5:9b 精度更高但加载慢
    """

    def __init__(self):
        self.url = os.environ.get("AV_LLM_URL")
        self.key = os.environ.get("AV_LLM_KEY", "")
        self.model = os.environ.get("AV_LLM_MODEL", "qwen3.6-35b-uncensored:IQ2_M")
        self.use_json_format = os.environ.get("AV_LLM_USE_JSON_FORMAT", "1") != "0"
        self.timeout = int(os.environ.get("AV_LLM_TIMEOUT", "120"))
        self.fallback = HeuristicSupervisor()

    def pre_warm(self):
        """向 LLM 发送极短预热请求，确保模型已加载到显存。"""
        if not self.url:
            return False
        try:
            self._try_call("ping（请回复 ok）", use_json_format=False)
            return True
        except Exception:
            return False

    def judge(self, task: str, output: str, criteria: str,
              context: Optional[Dict[str, Any]] = None) -> Verdict:
        if not self.url:
            return self.fallback.judge(task, output, criteria, context)
        note = ""
        if context:
            note = f"\n（结构备注：workflow_finished={context.get('workflow_finished')}）"
        prompt = (
            "你是一个独立、中立的 AI Agent 验收裁判。仅依据下方验收标准对输出打分，"
            "不要参考任何开发过程。返回严格 JSON："
            "{\"score\":0-100, \"verdict\":\"PASS|PARTIAL|FAIL\", \"reason\":\"中文简述\"}。\n"
            f"任务：{task}\n验收标准：{criteria}\nAgent 输出：{output}{note}"
        )
        # 策略 A：带 response_format（OpenAI 原生）
        if self.use_json_format:
            verdict = self._try_call(prompt, use_json_format=True)
            if verdict is not None:
                return verdict
        # 策略 B：不带 response_format（Ollama 等兼容降级）
        verdict = self._try_call(prompt, use_json_format=False)
        if verdict is not None:
            return verdict
        return self.fallback.judge(task, output, criteria, context)

    def _try_call(self, prompt: str, use_json_format: bool) -> Optional[Verdict]:
        import re
        body_dict: Dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        }
        if use_json_format:
            body_dict["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        try:
            req = urllib.request.Request(
                self.url, data=json.dumps(body_dict).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            # 尝试多种 JSON 解析方式（qwen2.5 可能输出 markdown 包裹的 JSON）
            obj = self._parse_llm_json(content)
            if obj is None:
                return None
            return Verdict(float(obj.get("score", 0)),
                           obj.get("verdict", "FAIL"),
                           obj.get("reason", ""),
                           source="llm")
        except Exception as e:
            import sys as _sys
            print(f"  [llm] {type(e).__name__}: {e}", file=_sys.stderr)
            return None

    @staticmethod
    def _parse_llm_json(content: str) -> Optional[dict]:
        """稳健的 LLM JSON 解析——处理 markdown 代码块包裹等情况。"""
        import re
        # 策略 1: 直接解析
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass
        # 策略 2: 从 ```json ... ``` 中提取
        m = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', content)
        if m:
            try:
                return json.loads(m.group(1))
            except json.JSONDecodeError:
                pass
        # 策略 3: 从 { ... } 中提取第一个 JSON 对象
        m = re.search(r'\{[\s\S]*\}', content)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        return None
