#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""反向守门：仓内每个认 `--selftest` 的脚本，都必须被 CI 真跑（孤儿 selftest 即打红）。

为什么要这条：`scripts/check-criteria-selftest.py` 查的是正向——「文档写了判据 C，代码里有这条
判据的负例落点，CI 真跑那个落点文件」。正向查不到反向的漏洞：一个脚本自个儿写了 `--selftest`
（负例写得挺齐），CI 却压根没跑它。那这个 selftest 就是孤儿——负例一次都没执行过，规则照样
「看起来有守着」。仓里每加一个 `check-*.py --selftest`，都可能踩这个坑。

本检查的反向规则：

- 代码侧：`scripts/*.py` 与 `web/*.py` 里「真有 selftest 函数 + 认 `--selftest` 参数」的脚本。
  两个条件都要——只看字面量的话，合成文本里的 `--selftest` 也会被算进来；
- CI 侧：`.github/workflows/ci.yml` 里必须有一步用 `--selftest` 跑它，且该步不得
  `continue-on-error`（失败不阻断 = 等于没跑）。

CI 文本的解析口径复用 `check-criteria-selftest.py`（同一份 YAML 解析，不另写一份）。

用法：
  python scripts/check-selftest-coverage.py             # 闭环 -> OK / 退出 0；有孤儿 -> 退出 1 并逐条列
  python scripts/check-selftest-coverage.py --selftest  # 规则自测：孤儿 selftest 必红
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
LIB = ROOT / "scripts" / "check-criteria-selftest.py"
CODE_FILES = sorted([*(ROOT / "scripts").glob("*.py"), *(ROOT / "web").glob("*.py")])

# 「真有 selftest 函数」的判据：行首 def，函数名里含 selftest
# （_selftest / selftest / run_selftest 都算，别把命名风格当契约）。
SELFTEST_DEF = re.compile(r"^\s*def\s+\w*selftest\w*\s*\(")

# 守门契约（scripts/check-rule-wiring.py 会验）：生产入口必须真调这些规则并消费其返回值。
PRODUCTION_RULES = ("check_coverage", "selftest_capable")


def _force_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _load_lib() -> ModuleType:
    """加载 check-criteria-selftest.py，复用它的 CI 解析口径（不另写一份 YAML 解析）。"""
    spec = importlib.util.spec_from_file_location("check_criteria_selftest", LIB)
    if spec is None or spec.loader is None:
        raise SystemExit("无法加载：{}".format(LIB))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def rel(path: Path) -> str:
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def selftest_capable(lib: ModuleType, files: Sequence[tuple[str, str]]) -> list[str]:
    """认 `--selftest` 的脚本 -> 相对路径列表。

    两个条件都要：文件里得有真 selftest 函数（`def xxx_selftest(...)`），也得有被引用的
    `--selftest` 字面量（命令行入口真接得住这个参数）。只看字面量的话，合成文本里的
    `--selftest` 会被算进来，白白把 CI 判成漏跑。
    """
    out: list[str] = []
    for name, text in files:
        if not lib.SELFTEST_FLAG.search(text):
            continue
        if not any(SELFTEST_DEF.match(line) for line in text.splitlines()):
            continue
        out.append(name)
    return out


def check_coverage(capable: Sequence[str], ci_scripts: dict[str, bool]) -> list[str]:
    """反向规则判定。返回问题列表（空 = 闭环）。"""
    issues: list[str] = []

    if not capable:
        issues.append("仓内一个认 `--selftest` 的脚本都没有（守门本身失效：口径坏了，"
                      "不是「都覆盖了」而是「压根没认出来」）")

    for name in capable:
        if name not in ci_scripts:
            issues.append("孤儿 selftest：{} 认 `--selftest`，但 CI 没用 `--selftest` 跑它"
                          "（这个负例一次都没在 CI 执行过）".format(name))
        elif ci_scripts[name]:
            issues.append("孤儿 selftest：CI 里跑 {} --selftest 的步骤全带 continue-on-error"
                          "（失败不阻断，等于没跑）".format(name))

    return issues


def _load_code() -> list[tuple[str, str]]:
    files: list[tuple[str, str]] = []
    for path in CODE_FILES:
        try:
            files.append((rel(path), path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            continue
    return files


def _selftest() -> int:
    """负例自测：孤儿 selftest 必红、continue-on-error 必红；齐备与「压根不是 selftest 脚本」放行。"""
    ok_code = "\n".join([
        "def _selftest():",
        "    expect('x', 1, 1)",
        "",
        "if __name__ == '__main__':",
        "    if '--selftest' in sys.argv:",
        "        raise SystemExit(_selftest())",
    ])
    # 有 selftest 函数、但没有 `--selftest` 字面量：它压根不是「认 --selftest 的脚本」，不该被算。
    no_flag_code = "def _selftest():\n    expect('x', 1, 1)\n"
    ok_ci = "\n".join([
        "jobs:",
        "  test:",
        "    steps:",
        "      - name: selftest",
        "        run: python scripts/a.py --selftest",
    ])
    empty_ci = "\n".join([
        "jobs:",
        "  test:",
        "    steps:",
        "      - name: 别的活",
        "        run: python scripts/other.py",
    ])

    cases: list[tuple[str, list[tuple[str, str]], str, list[str]]] = [
        # (名称, 代码文件, CI, 期望命中的问题关键词)
        ("齐备 -> 放行", [("scripts/a.py", ok_code)], ok_ci, []),
        ("CI 没跑那个 selftest -> 红", [("scripts/a.py", ok_code)],
         ok_ci.replace("scripts/a.py", "scripts/b.py"), ["孤儿 selftest"]),
        ("CI 里压根没有 --selftest 步骤 -> 红", [("scripts/a.py", ok_code)], empty_ci,
         ["孤儿 selftest"]),
        ("CI 步骤 continue-on-error -> 红", [("scripts/a.py", ok_code)],
         ok_ci.replace("        run: python scripts/a.py --selftest",
                       "        run: python scripts/a.py --selftest\n"
                       "        continue-on-error: true"),
         ["continue-on-error"]),
        ("CI 用 python -u 跑也算真跑 -> 放行", [("scripts/a.py", ok_code)],
         ok_ci.replace("run: python scripts/a.py", "run: python -u scripts/a.py"), []),
        ("只认 selftest 函数、没认 --selftest 参数 -> 不算，不误报",
         [("scripts/a.py", no_flag_code), ("scripts/b.py", ok_code)],
         ok_ci.replace("scripts/a.py", "scripts/b.py"), []),
        ("仓内一个 selftest 脚本都没有 -> 红（守门失效）", [("scripts/a.py", no_flag_code)],
         empty_ci, ["守门本身失效"]),
        ("两个脚本只覆盖一个 -> 只点名漏的那个", [("scripts/a.py", ok_code), ("scripts/b.py", ok_code)],
         ok_ci, ["scripts/b.py"]),
    ]

    failures: list[str] = []
    total = 0
    lib = _load_lib()
    for name, files, ci, want in cases:
        capable = selftest_capable(lib, files)
        steps = lib.parse_steps(ci)
        issues = check_coverage(capable, lib.ci_selftest_scripts(steps))
        total += 1
        if want:
            hit = [w for w in want if any(w in issue for issue in issues)]
            if len(hit) != len(want):
                failures.append("{}：期望命中 {!r}，实际 {!r}".format(name, want, issues))
        elif issues:
            failures.append("{}：期望放行，实际 {!r}".format(name, issues))

    if failures:
        print("SELFTEST COVERAGE SELFTEST FAIL：{}/{} 条不符".format(len(failures), total))
        for item in failures:
            print("  - " + item)
        return 1
    print("SELFTEST COVERAGE SELFTEST OK：{} 项（孤儿 selftest / continue-on-error 必红；"
          "非 selftest 脚本与带参写法不误报）".format(total))
    return 0


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] in (["--selftest"], ["selftest"]):
        return _selftest()
    if args:
        print("未知参数：{}（用法：python scripts/check-selftest-coverage.py [--selftest]）"
              .format(" ".join(args)))
        return 2

    if not WORKFLOW.exists():
        print("SELFTEST COVERAGE FAIL：缺 {}（selftest 有没有被 CI 跑，无从判定）".format(rel(WORKFLOW)))
        return 1

    lib = _load_lib()
    files = _load_code()
    capable = selftest_capable(lib, files)
    steps = lib.parse_steps(WORKFLOW.read_text(encoding="utf-8"))
    ci_scripts = lib.ci_selftest_scripts(steps)
    issues = check_coverage(capable, ci_scripts)

    if issues:
        print("SELFTEST COVERAGE FAIL：{} 条不符".format(len(issues)))
        for item in issues:
            print("  - " + item)
        print("  修法：把该脚本用 `--selftest` 接进 .github/workflows/ci.yml"
              "（该步骤不得 continue-on-error，脚本自身须认这个参数）")
        return 1

    print("SELFTEST COVERAGE OK：仓内认 --selftest 的脚本 {} 个（{}），全部被 CI 真跑"
          .format(len(capable), "、".join(capable)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
