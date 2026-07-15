#!/usr/bin/env python3
"""agent-verify 同步脚本——保持与 AIproject-team 技能名册一致。

对标 AIproject-team/scripts/sync_wiki.py。
  export: 测试用例 → Wiki markdown
  refresh: Wiki → 模式库重载
  sync_skills: 同步到所有平台的 skill 目录
"""

import os
import json
import sys
import glob
import shutil

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR) if SCRIPT_DIR.endswith("scripts") else SCRIPT_DIR

AI_TEAM_SKILLS = "E:/WorkBuddy/AIproject-team/skills/agent-verify"
LOCAL_SKILL = f"{ROOT}/.workbuddy/skills/agent-verify/SKILL.md"
WIKI_DIR = f"{ROOT}/.autocode/wiki"
TEST_DIR = f"{ROOT}/tests"

TARGETS = [
    "C:/Users/Soara/.workbuddy/skills/agent-verify",
    "C:/Users/Soara/.trae-cn/skills/agent-verify",
]


def cmd_sync_skills():
    """把 agent-verify skill 同步到所有平台。"""
    src = os.path.join(AI_TEAM_SKILLS, "SKILL.md")
    if not os.path.isfile(src):
        src = LOCAL_SKILL
    if not os.path.isfile(src):
        print("SKILL.md not found")
        return 1

    # 先同步到 AIproject-team 主仓
    os.makedirs(AI_TEAM_SKILLS, exist_ok=True)
    shutil.copy2(src, os.path.join(AI_TEAM_SKILLS, "SKILL.md"))

    # 同步到各平台
    for target in TARGETS:
        os.makedirs(target, exist_ok=True)
        shutil.copy2(src, os.path.join(target, "SKILL.md"))
        print(f"  → {target}")

    # 同步到项目本地
    local_dir = os.path.dirname(LOCAL_SKILL)
    os.makedirs(local_dir, exist_ok=True)
    if src != LOCAL_SKILL:
        shutil.copy2(src, LOCAL_SKILL)
    print("synced to all platforms")
    return 0


def cmd_export():
    """测试用例 → Wiki markdown。"""
    from agent_verify.knowledge import KnowledgeRepo
    from agent_verify.pattern_library import PatternLibrary

    knowledge = KnowledgeRepo(WIKI_DIR)
    patterns = PatternLibrary(TEST_DIR, WIKI_DIR)
    cases = patterns.all_cases()

    for c in cases:
        knowledge.save_case(
            c.get("id", "?"), c.get("name", "?"),
            c.get("task", ""), c.get("assertions", []),
            c.get("acceptance", {}).get("criteria", "") if isinstance(c.get("acceptance"), dict) else "",
            c.get("flags_on", []), c.get("flags_off", []),
            c.get("scenario", "general"), "exported")

    knowledge.update_index(cases)
    print(f"exported {len(cases)} cases to Wiki")
    return 0


def cmd_status():
    """展示同步状态。"""
    print(f"AIproject-team 主仓: {'OK' if os.path.isdir(AI_TEAM_SKILLS) else 'MISSING'}")
    for t in TARGETS:
        print(f"  {t}: {'OK' if os.path.isdir(t) else 'MISSING'}")
    print(f"Wiki: {WIKI_DIR} ({len(glob.glob(WIKI_DIR + '/test-cases/*.md'))} cases)")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    {
        "sync": cmd_sync_skills,
        "export": cmd_export,
        "status": cmd_status,
    }.get(cmd, lambda: print(f"unknown: {cmd}"))()
