#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验「判据 ↔ 负例 selftest ↔ CI 执行」闭环：每条判据的负例必须真被 CI 跑过。

为什么要这条：scripts/check-criteria-parity.py 管的是「文档写了判据，代码里有断言标记」，
但它只证明断言存在，不证明那条断言的负例真被执行。链会断成几种：
  1) 判据只有正例断言，没有负例（规则其实没人证伪）；
  2) 负例写在某个脚本的 --selftest 里，可 CI 压根没跑那个 selftest（负例从未执行）；
  3) CI 跑了，但该步骤 continue-on-error（失败不阻断，等于没跑）；
  4) CI 写了 `python x.py --selftest`，可 x.py 压根不认这个参数（参数被忽略、脚本正常
     退出 0），CI 显示绿，其实负例一次都没跑。

本检查把三段绑成一条链：

- 文档侧：docs/site-data.md 准入判据表（`| C1 | ... |` 行）里的每个 C 编号
  （判据表解析复用 check-criteria-parity.py 的 parse_criteria，两处口径不各写一份）；
- 代码侧：scripts/*.py 与 web/*.py 的「C 编号 + -selftest 后缀」标记——必须落在该文件的
  selftest 函数体内（`def _selftest`），且紧邻 expect/assert/raise（标签不许白挂）；
- CI 侧：.github/workflows/ci.yml 里必须真跑该文件的 `--selftest`，该步骤不得
  continue-on-error，且该文件自身得认得 `--selftest` 这个参数。

标记本身就是「这条判据的负例落在哪个脚本的 selftest」这份记录：落在哪个文件，就由哪个
文件的标记说了算——不另设清单文件，免得清单与代码各走各的。

用法：
  python scripts/check-criteria-selftest.py             # 闭环 -> OK / 退出 0；断链 -> 退出 1 并逐条列
  python scripts/check-criteria-selftest.py --selftest  # 规则自测：八类断链必红
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, Sequence

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "site-data.md"

# 守门契约（scripts/check-rule-wiring.py 会验）：生产入口必须真调这些规则并消费其返回值。
PRODUCTION_RULES = ("check_chain", "scan_markers", "parse_steps", "ci_selftest_scripts")
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
PARITY = ROOT / "scripts" / "check-criteria-parity.py"
CODE_FILES = sorted([*(ROOT / "scripts").glob("*.py"), *(ROOT / "web").glob("*.py")])

# 负例落点标记：C 编号 + `-selftest` 后缀。刻意与断言标记（方括号里只有 C 编号）区分开：
# 断言标记说「这条判据会打红」，selftest 标记说「这条判据的负例真跑过」。
# 注意：本文件里不要出现「方括号里只有 C 编号」的写法——那会被 check-criteria-parity.py
# 当成断言标记扫进去，反过来把本文件判成「标签白挂」。
SELFTEST_TAG = re.compile(r"\[(C\d+)-selftest\]")
ASSERT_LINE = re.compile(r"(expect\(|^\s*assert\s|^\s*raise\s)")
SELFTEST_DEF = re.compile(r"^\s*def\s+_?selftest\s*\(")
# 命令行入口判据：文件里得有引号包着的 '--selftest' 字面量，才算真接得住这个参数
SELFTEST_FLAG = re.compile(r"['\"]--selftest['\"]")
WINDOW = 6

# CI：run 命令与 continue-on-error
RUN_BLOCK = re.compile(r"^(\s*)run:\s*\|\s*$")
RUN_ONE = re.compile(r"^\s*run:\s*(\S.*)$")
CONT_ON_ERROR = re.compile(r"^\s*continue-on-error:\s*(\S.*)$")
STEP_START = re.compile(r"^(\s*)-\s+(.*)$")
# 「CI 用 --selftest 跑了哪个脚本」。python / python3 / python3.11 都算；
# python 与脚本路径之间允许夹运行参数（-u / -X utf8 等），否则换种写法就被误判成「没跑」。
PY_SELFTEST = re.compile(r"python[\d.]*\s+(?:-\S+\s+)*([^\s]+\.py)\s+--selftest")


class Marker(NamedTuple):
    """一条负例落点标记：文件、行号（1 起）、判据编号、是否在 selftest 函数体内、有没有断言。"""

    path: str
    line: int
    cid: str
    in_selftest: bool
    asserted: bool


class Step(NamedTuple):
    """CI 的一个 step：名字、跑的命令、是否 continue-on-error（失败不阻断）。"""

    name: str
    commands: tuple[str, ...]
    soft: bool


def _force_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _load_parity() -> ModuleType:
    """加载 check-criteria-parity.py，复用它的判据表解析（判据表的唯一口径）。"""
    spec = importlib.util.spec_from_file_location("check_criteria_parity", PARITY)
    if spec is None or spec.loader is None:
        raise SystemExit("无法加载：{}".format(PARITY))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _truthy(value: str) -> bool:
    return value.strip().strip("\"'").lower() in {"true", "yes", "on", "1"}


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip())


def _selftest_ranges(lines: Sequence[str]) -> list[tuple[int, int]]:
    """每个 `def _selftest` 函数体的行号区间（0 起，含头不含尾）。"""
    ranges: list[tuple[int, int]] = []
    for idx, line in enumerate(lines):
        if not SELFTEST_DEF.match(line):
            continue
        end = len(lines)
        for j in range(idx + 1, len(lines)):
            stripped = lines[j]
            if stripped.strip() and not stripped[:1].isspace():
                end = j
                break
        ranges.append((idx, end))
    return ranges


def scan_markers(files: Sequence[tuple[str, str]]) -> list[Marker]:
    """扫代码里的负例落点标记。入参是 [(显示路径, 全文)]。"""
    markers: list[Marker] = []
    for name, text in files:
        lines = text.splitlines()
        ranges = _selftest_ranges(lines)
        for idx, line in enumerate(lines):
            for match in SELFTEST_TAG.finditer(line):
                window = lines[idx: idx + 1 + WINDOW]
                markers.append(Marker(
                    name,
                    idx + 1,
                    match.group(1),
                    any(start <= idx < end for start, end in ranges),
                    any(ASSERT_LINE.search(item) for item in window),
                ))
    return markers


def parse_steps(text: str) -> list[Step]:
    """把 workflow 文本解析成 step 列表（名字 / 命令 / 是否 continue-on-error）。

    step 以 `- ` 起始；step 体是它下面更深的缩进，直到下一个同级 `- ` 或更浅的行。
    `run: |` 的块标量按缩进取到块尾。不引第三方 YAML 依赖：仓内只跑标准库
    （requirements.txt 如此声明）。
    """
    lines = text.splitlines()
    steps: list[Step] = []
    idx = 0
    while idx < len(lines):
        match = STEP_START.match(lines[idx])
        if not match:
            idx += 1
            continue
        dash_indent = len(match.group(1))
        body: list[str] = []
        j = idx + 1
        while j < len(lines):
            line = lines[j]
            if not line.strip():
                j += 1
                continue
            if _indent_of(line) <= dash_indent:
                break
            body.append(line)
            j += 1
        commands: list[str] = []
        soft = False
        k = 0
        while k < len(body):
            raw = body[k]
            block = RUN_BLOCK.match(raw)
            if block:
                base = _indent_of(raw)
                k += 1
                while k < len(body):
                    nxt = body[k]
                    if nxt.strip() and _indent_of(nxt) <= base:
                        break
                    commands.append(nxt.strip())
                    k += 1
                continue
            one = RUN_ONE.match(raw)
            if one:
                commands.append(one.group(1).strip())
            err = CONT_ON_ERROR.match(raw)
            if err and _truthy(err.group(1)):
                soft = True
            k += 1
        head = match.group(2).strip()
        name = head.split(":", 1)[1].strip().strip("\"'") if ":" in head else head
        steps.append(Step(name, tuple(commands), soft))
        idx = j
    return steps


def ci_selftest_scripts(steps: Sequence[Step]) -> dict[str, bool]:
    """CI 里被 `--selftest` 跑到的脚本 -> 该脚本是否只被软化步骤跑到。

    同一脚本被多个 step 跑到时，只要有一个硬步骤（失败即红），就算真执行。
    """
    flags: dict[str, list[bool]] = {}
    for step in steps:
        for command in step.commands:
            for hit in PY_SELFTEST.finditer(command):
                path = hit.group(1).replace("\\", "/")
                while path.startswith("./"):
                    path = path[2:]
                flags.setdefault(path, []).append(step.soft)
    return {path: all(items) for path, items in flags.items()}


def check_chain(
    criteria: dict[str, str],
    duplicates: Sequence[str],
    markers: Sequence[Marker],
    steps: Sequence[Step],
    file_texts: dict[str, str],
) -> list[str]:
    """三段链的判定。返回问题列表（空 = 闭环）。"""
    issues: list[str] = []

    if not criteria:
        issues.append("判据表解析为空（docs/site-data.md 准入判据表的判据行没被认出来）")
    for cid in duplicates:
        issues.append("判据 {} 在文档里出现多次（同一编号只能有一条判据）".format(cid))

    ci_scripts = ci_selftest_scripts(steps)

    # 规则 1：文档有判据，代码里必须有负例落点
    landed: dict[str, set[str]] = {}
    for marker in markers:
        landed.setdefault(marker.cid, set()).add(marker.path)
    for cid in sorted(criteria):
        if cid not in landed:
            issues.append("判据 {} 文档里有，但代码里没有负例落点（缺带 -selftest 后缀的标记："
                          "这条判据没人证伪）".format(cid))

    # 规则 2-7：逐条标记
    for marker in markers:
        where = "{}:{}".format(marker.path, marker.line)
        if marker.cid not in criteria:
            issues.append("负例标记 {}-selftest（{}）在文档判据表里没有这条（标记死链）"
                          .format(marker.cid, where))
        if not marker.in_selftest:
            issues.append("负例标记 {}-selftest（{}）不在任何 `def _selftest` 函数体内"
                          "（负例写得没人调用）".format(marker.cid, where))
        if not marker.asserted:
            issues.append("负例标记 {}-selftest（{}）后面 {} 行内没有 expect/assert/raise（标签白挂）"
                          .format(marker.cid, where, WINDOW))
        text = file_texts.get(marker.path, "")
        if not SELFTEST_FLAG.search(text):
            issues.append("负例标记 {}-selftest（{}）所在文件不认 `--selftest` 这个参数"
                          "（CI 调了也白调，负例跑不起来）".format(marker.cid, where))
        if marker.path not in ci_scripts:
            issues.append("负例标记 {}-selftest（{}）所在文件 {} 没被 CI 用 `--selftest` 跑"
                          "（判据 {} 的负例从未在 CI 执行）"
                          .format(marker.cid, where, marker.path, marker.cid))
        elif ci_scripts[marker.path]:
            issues.append("CI 里跑 {} --selftest 的步骤全带 continue-on-error（失败不阻断，"
                          "判据 {} 的负例等于没跑）".format(marker.path, marker.cid))

    return issues


def _load_code() -> list[tuple[str, str]]:
    me = Path(__file__).resolve()
    files: list[tuple[str, str]] = []
    for path in CODE_FILES:
        if path.resolve() == me:
            continue
        try:
            files.append((rel(path), path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            continue
    return files


def _selftest() -> int:
    """负例自测：八类断链必红；齐备时放行。只喂合成文本，不碰真文件。"""
    doc = "\n".join([
        "| # | 判据 | 为什么是硬条件 |",
        "|---|---|---|",
        "| C1 | 生盘独立 | x |",
    ])
    ok_code = "\n".join([
        "def _selftest():",
        "    # [C1-selftest] 同生辰两盘打红",
        "    expect('x', 1, 1)",
        "",
        "if __name__ == '__main__':",
        "    if '--selftest' in sys.argv:",
        "        raise SystemExit(_selftest())",
    ])
    ok_ci = "\n".join([
        "jobs:",
        "  test:",
        "    steps:",
        "      - name: selftest",
        "        run: python scripts/a.py --selftest",
    ])

    cases: list[tuple[str, str, str, str, str, list[str]]] = [
        # (名称, 判据表, 代码文件路径, 代码, CI, 期望命中的问题关键词)
        ("齐备 -> 放行", doc, "scripts/a.py", ok_code, ok_ci, []),
        ("CI 用 python -u 跑也算真跑 -> 放行", doc, "scripts/a.py", ok_code,
         ok_ci.replace("run: python scripts/a.py", "run: python -u scripts/a.py"), []),
        ("判据无负例落点 -> 红", doc, "scripts/a.py",
         "def _selftest():\n    pass\n", ok_ci, ["没有负例落点"]),
        ("负例标记死链（文档无此判据）-> 红", doc, "scripts/a.py",
         ok_code.replace("C1-selftest", "C9-selftest"), ok_ci, ["标记死链"]),
        ("标记不在 selftest 函数体内 -> 红", doc, "scripts/a.py",
         "def helper():\n    # [C1-selftest] 挂在这儿\n    expect('x', 1, 1)\n", ok_ci,
         ["不在任何 `def _selftest`"]),
        ("标签白挂（旁边没断言）-> 红", doc, "scripts/a.py",
         "def _selftest():\n    # [C1-selftest] 光挂着\n    x = 1\n", ok_ci, ["标签白挂"]),
        ("CI 没跑那个 selftest -> 红", doc, "scripts/other.py", ok_code, ok_ci,
         ["没被 CI 用 `--selftest` 跑"]),
        ("CI 步骤 continue-on-error -> 红", doc, "scripts/a.py", ok_code,
         ok_ci.replace("        run: python scripts/a.py --selftest",
                       "        run: python scripts/a.py --selftest\n"
                       "        continue-on-error: true"),
         ["continue-on-error"]),
        ("文件不认 --selftest 参数 -> 红", doc, "scripts/a.py",
         "def other():\n    # [C1-selftest] 挂了\n    expect('x', 1, 1)\n", ok_ci,
         ["不认 `--selftest` 这个参数"]),
        ("判据表解析为空 -> 红", "没有表格", "scripts/a.py", ok_code, ok_ci, ["判据表解析为空"]),
    ]

    failures: list[str] = []
    total = 0
    parity = _load_parity()
    for name, md, path, code, ci, want in cases:
        criteria, dups = parity.parse_criteria(md)
        markers = scan_markers([(path, code)])
        steps = parse_steps(ci)
        issues = check_chain(criteria, dups, markers, steps, {path: code})
        total += 1
        if want:
            hit = [w for w in want if any(w in issue for issue in issues)]
            if len(hit) != len(want):
                failures.append("{}：期望命中 {!r}，实际 {!r}".format(name, want, issues))
        elif issues:
            failures.append("{}：期望放行，实际 {!r}".format(name, issues))

    if failures:
        print("CRITERIA SELFTEST FAIL：{}/{} 条不符".format(len(failures), total))
        for item in failures:
            print("  - " + item)
        return 1
    print("CRITERIA SELFTEST OK：{} 项（无落点/死链/不在selftest/标签白挂/CI未跑/"
          "continue-on-error/不认参数/判据表空 必红）".format(total))
    return 0


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] in (["--selftest"], ["selftest"]):
        return _selftest()
    if args:
        print("未知参数：{}（用法：python scripts/check-criteria-selftest.py [--selftest]）"
              .format(" ".join(args)))
        return 2

    if not DOC.exists():
        print("CRITERIA SELFTEST FAIL：缺 {}".format(rel(DOC)))
        return 1
    if not WORKFLOW.exists():
        print("CRITERIA SELFTEST FAIL：缺 {}（判据的负例无从证明被 CI 执行）".format(rel(WORKFLOW)))
        return 1

    parity = _load_parity()
    criteria, duplicates = parity.parse_criteria(DOC.read_text(encoding="utf-8"))
    files = _load_code()
    markers = scan_markers(files)
    steps = parse_steps(WORKFLOW.read_text(encoding="utf-8"))
    issues = check_chain(criteria, duplicates, markers, steps, dict(files))

    if issues:
        print("CRITERIA SELFTEST FAIL：{} 条不符".format(len(issues)))
        for item in issues:
            print("  - " + item)
        print("  修法：在某个脚本的 `def _selftest` 里写该判据的负例并贴带 -selftest 后缀的标记，"
              "再确认 CI 用 `--selftest` 跑了那个脚本（该步骤不 continue-on-error，且脚本认这个参数）")
        return 1

    landed: dict[str, list[str]] = {}
    for marker in markers:
        landed.setdefault(marker.cid, []).append(marker.path)
    mapping = "；".join(
        "{}->{}".format(cid, "、".join(sorted(set(paths)))) for cid, paths in sorted(landed.items())
    )
    print("CRITERIA SELFTEST OK：判据 {} 条（{}）全部有负例落点且被 CI 执行；{}"
          .format(len(criteria), "、".join(sorted(criteria)), mapping))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
