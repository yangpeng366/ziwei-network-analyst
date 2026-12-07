#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验「判据 ↔ 断言」一致：docs/site-data.md 准入判据表里每条 C 编号，代码里都得有对应断言。

为什么要这条：判据表曾经只是文字（C1/C3 靠人读），后来逐条落成断言，但表项和代码可以各走各的——
文档写了「C2 已落成断言」而代码没有，或判据改名了注释标记还挂着指向旧编号，两边都不会红。
本检查让「文档里写了」和「代码里真会打红」绑在一起：

- 文档侧：docs/site-data.md 准入判据表（`| C1 | ... |` 行）里的每个 C 编号
- 代码侧：scripts/*.py 与 web/*.py 里的 `# [C1]` 标记（标记要贴在断言旁边）

四条规则，任一不满足即红：
1. 文档判据编号不得重复；表解析为空也算红（表头被改/表被删）
2. 文档有的编号，代码里必须有标记（否则「写了判据没人守」）
3. 代码标记的编号，文档里必须还有这条（否则标记成了死链）
4. 标记后 WINDOW 行内必须出现断言（expect(...) / raise / assert / check_*()），
   否则只是「标签挂在那儿」，没有真会打红的代码

用法：
  python scripts/check-criteria-parity.py             # 一致 → OK / 退出 0；不一致 → 退出 1 并逐条列
  python scripts/check-criteria-parity.py --selftest  # 规则自测：判据无断言 / 标记死链 / 标签后面没断言 必红
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import NamedTuple, Sequence

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "site-data.md"
CODE_FILES = sorted([*(ROOT / "scripts").glob("*.py"), *(ROOT / "web").glob("*.py")])

CRITERIA_ROW = re.compile(r"^\|\s*(C\d+)\s*\|")
TAG = re.compile(r"\[(C\d+)\]")
ASSERT_LINE = re.compile(r"(expect\(|^\s*raise\s|^\s*assert\s|check_[a-z_]+\(|_emit_or_raise\()")
WINDOW = 6

# 守门契约（scripts/check-rule-wiring.py 会验）：生产入口必须真调这些规则并消费其返回值。
PRODUCTION_RULES = ("check_parity", "parse_criteria", "scan_tags")


class Tag(NamedTuple):
    """一条代码标记：文件、行号（1 起）、判据编号、标记后面 WINDOW 行内有没有断言。"""

    path: str
    line: int
    cid: str
    asserted: bool


def _force_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def parse_criteria(md_text: str) -> tuple[dict[str, str], list[str]]:
    """从判据表解出 {C编号: 一句话判据}，以及重复出现的编号列表。"""
    found: dict[str, str] = {}
    duplicates: list[str] = []
    for raw in md_text.splitlines():
        if not CRITERIA_ROW.match(raw):
            continue
        cells = [c.strip() for c in raw.strip().strip("|").split("|")]
        if len(cells) < 2:
            continue
        cid, text = cells[0], cells[1]
        if cid in found:
            if cid not in duplicates:
                duplicates.append(cid)
            continue
        found[cid] = text
    return found, duplicates


def scan_tags(files: Sequence[tuple[str, str]]) -> list[Tag]:
    """扫代码里的 `[Cx]` 标记，并判断标记后 WINDOW 行内有没有断言。入参是 [(显示路径, 全文)]。"""
    tags: list[Tag] = []
    for name, text in files:
        lines = text.splitlines()
        for idx, line in enumerate(lines):
            match = TAG.search(line)
            if not match:
                continue
            tail = lines[idx + 1: idx + 1 + WINDOW]
            asserted = any(ASSERT_LINE.search(item) for item in tail)
            tags.append(Tag(name, idx + 1, match.group(1), asserted))
    return tags


def check_parity(
    criteria: dict[str, str],
    duplicates: Sequence[str],
    tags: Sequence[Tag],
) -> list[str]:
    """四条规则的判定。返回问题列表（空 = 一致）。"""
    issues: list[str] = []
    if not criteria:
        issues.append("文档判据表解析为空（docs/site-data.md 准入判据表的 `| C1 | ... |` 行没被认出来）")
    for cid in duplicates:
        issues.append("判据 {} 在文档里出现多次（同一编号只能有一条判据）".format(cid))

    tagged_ids = {tag.cid for tag in tags}
    for cid in sorted(criteria):
        if cid not in tagged_ids:
            issues.append("判据 {} 文档里有，代码里没有 `[{}]` 断言标记（写了判据没人守）".format(cid, cid))
    for tag in tags:
        where = "{}:{}".format(tag.path, tag.line)
        if tag.cid not in criteria:
            issues.append("代码标记 [{}]（{}）在文档判据表里没有这条（标记死链）".format(tag.cid, where))
        if not tag.asserted:
            issues.append("标记 [{}]（{}）后面 {} 行内没有断言（expect/raise/assert/check_*），标签白挂"
                          .format(tag.cid, where, WINDOW))
    return issues


def _load_code() -> list[tuple[str, str]]:
    me = Path(__file__).resolve()
    files = []
    for path in CODE_FILES:
        if path.resolve() == me:
            continue
        try:
            files.append((rel(path), path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            continue
    return files


def _selftest() -> int:
    """负例自测：缺断言、死链、标签白挂、判据重复、表解析为空，五种都得红；齐备时放行。"""
    doc = "\n".join([
        "| # | 判据 | 为什么是硬条件 |",
        "|---|---|---|",
        "| C1 | 生盘独立 | x |",
        "| C2 | 站点叙事需要它 | y |",
    ])
    ok_code = "\n".join([
        "def a():",
        "    # [C1] 生盘独立",
        "    expect('同生辰打红', 1, 1)",
        "def b():",
        "    # [C2] 叙事",
        "    check_narrative()",
    ])
    cases: list[tuple[str, str, str, list[str]]] = [
        ("齐备 -> 放行", doc, ok_code, []),
        ("文档有 C3、代码没标记 -> 红",
         doc + "\n| C3 | 公开可暴露 | z |\n", ok_code, ["判据 C3 文档里有"]),
        ("代码标了 C9、文档没有 -> 红",
         doc, ok_code + "\n# [C9] 死链\nraise ValueError('x')\n", ["标记死链"]),
        ("标签后面 6 行内无断言 -> 红",
         doc, "\n".join(["# [C2] 白挂"] + ["x = {}".format(i) for i in range(8)]), ["没有断言"]),
        ("判据编号重复 -> 红", doc + "\n| C1 | 又一版生盘独立 | z |\n", ok_code, ["出现多次"]),
        ("判据表解析为空 -> 红", "没有表格的文档", ok_code, ["解析为空"]),
    ]

    failures: list[str] = []
    total = 0
    for name, md, code, want in cases:
        criteria, dups = parse_criteria(md)
        tags = scan_tags([("<selftest>", code)])
        issues = check_parity(criteria, dups, tags)
        total += 1
        if want:
            hit = [w for w in want if any(w in issue for issue in issues)]
            if len(hit) != len(want):
                failures.append("{}：期望命中 {!r}，实际 {!r}".format(name, want, issues))
        elif issues:
            failures.append("{}：期望放行，实际 {!r}".format(name, issues))

    if failures:
        print("CRITERIA PARITY SELFTEST FAIL：{}/{} 条不符".format(len(failures), total))
        for item in failures:
            print("  - " + item)
        return 1
    print("CRITERIA PARITY SELFTEST OK：{} 项（缺断言/死链/标签白挂/编号重复/表解析为空 必红）".format(total))
    return 0


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    if list(sys.argv[1:] if argv is None else argv)[:1] in (["--selftest"], ["selftest"]):
        return _selftest()
    if list(sys.argv[1:] if argv is None else argv):
        print("未知参数：{}（用法：python scripts/check-criteria-parity.py [--selftest]）"
              .format(" ".join(sys.argv[1:] if argv is None else argv)))
        return 2

    if not DOC.exists():
        print("CRITERIA PARITY FAIL：缺 {}".format(rel(DOC)))
        return 1
    criteria, duplicates = parse_criteria(DOC.read_text(encoding="utf-8"))
    tags = scan_tags(_load_code())
    issues = check_parity(criteria, duplicates, tags)
    if issues:
        print("CRITERIA PARITY FAIL：{} 条不符".format(len(issues)))
        for item in issues:
            print("  - " + item)
        print("  修法：把 `# [Cx]` 贴到真会打红的断言旁边（expect/raise/assert/check_*），或补/删判据表对应行")
        return 1
    print("CRITERIA PARITY OK：判据 {} 条（{}）全部有断言；代码标记 {} 处，无死链"
          .format(len(criteria), "、".join(sorted(criteria)), len(tags)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
