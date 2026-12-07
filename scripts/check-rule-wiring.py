#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守门：规则真被生产入口调用（selftest 绿 ≠ 生产在守）。

为什么要这条：仓里已有一串守门脚本（判据↔断言一致性、判据负例真被 CI 执行、
selftest 无孤儿），它们证明得了「规则写了」「负例被 CI 跑了」「selftest 不孤儿」，
但没人证明「生产入口真的调了那条规则」。

实测过的症状（2026-12-07）：把 scripts/check-site-drift.py 的生产入口改成不调规则
（diff = None），python scripts/check-site-drift.py 与 --selftest 两步 CI 仍全绿——
规则被改成永远 OK，selftest 却查不出来。本脚本补这一刀。

判定口径（静态调用图，AST 分析）：

1. 守门脚本：仓内 scripts/*.py 与 web/*.py 中，同时具备 selftest 入口函数、
   `--selftest` 参数字面量、main 入口的脚本。
2. 声明义务：每个守门脚本必须声明 PRODUCTION_RULES —— 它承诺「由生产入口执行」的
   规则函数名。没声明、声明为空、名字对不上函数 → 打红。
3. 生产可达：声明的规则函数必须能从 main() 到达，且路径不得经过 selftest 分支
   （否则等于「只有自测在用，生产没在用」）→ 否则打红。
4. 取值消费：规则函数在生产路径上的调用必须消费它的返回值（赋值 / 解包 / 比较 /
   进容器）；裸调用把返回值丢了，等于没调 → 打红。函数只抛异常不返回值时跳过本条。
5. 漏声明扫尾：名字像规则（find_/check_/verify_/describe_/detect_ 前缀）却只在
   selftest 里被用的函数，要么接进生产路径，要么在 def 行标 `# [test-only]`
   说明它只是测试夹具 → 否则打红。
6. 声明表失真：规则函数已经在生产路径上跑，却没进 PRODUCTION_RULES → 打红。
7. 守门本身失效：仓内一个守门脚本都认不出来 → 打红。

已知边界（静态分析的固有局限，认账）：本检查看的是「调用点存在且返回值被消费」，
它抓得住「生产入口不调规则」与「调了但不用结果」；抓不住「调用之后又被覆盖」
（先 diff = describe_diff(...) 又 diff = None）这种更深的语义突变——那类靠 selftest
与评审兜底。

用法：
  python scripts/check-rule-wiring.py             # 闭环 -> OK / 退出 0；有断链 -> 退出 1 并逐条列
  python scripts/check-rule-wiring.py --selftest  # 规则自测：七类断链负例必红
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path
from typing import NamedTuple, Sequence

ROOT = Path(__file__).resolve().parents[1]
CODE_FILES = sorted([*(ROOT / "scripts").glob("*.py"), *(ROOT / "web").glob("*.py")])

SELFTEST_FLAG = re.compile(r"--selftest")
SELFTEST_ENTRY = re.compile(r"^_?selftest$")
RULEISH = re.compile(r"^(find_|check_|verify_|describe_|detect_)")
TEST_ONLY = re.compile(r"#\s*\[test-only\]")
DECL_NAME = "PRODUCTION_RULES"
ENTRY = "main"

# 守门契约（scripts/check-rule-wiring.py 会验）：生产入口必须真调这些规则并消费其返回值。
PRODUCTION_RULES = ("check_repo", "check_module")


class Func(NamedTuple):
    """一个模块级函数：名字、AST 节点、def 所在行号。"""

    name: str
    node: ast.FunctionDef
    line: int


class Mod(NamedTuple):
    """一个被分析的脚本。"""

    path: str
    funcs: dict[str, Func]
    selftest: str | None
    declared: tuple[str, ...] | None
    exempt: set[str]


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


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


class _Calls(ast.NodeVisitor):
    """收集函数体里的直接调用，并标记返回值有没有被消费。

    不下钻嵌套函数/lambda：那是局部夹具，不是模块级规则函数。
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, bool]] = []

    def visit_Expr(self, node: ast.Expr) -> None:
        if isinstance(node.value, ast.Call):
            # 裸表达式语句：返回值直接丢掉
            self.calls.append((_call_name(node.value), False))
            self.generic_visit(node.value)
            return
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        self.calls.append((_call_name(node), True))
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        return

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        return

    def visit_Lambda(self, node: ast.Lambda) -> None:
        return


def calls_of(func: ast.FunctionDef) -> list[tuple[str, bool]]:
    """函数体内直接调用的模块级函数名 + 返回值是否被消费。"""
    collector = _Calls()
    for stmt in func.body:
        collector.visit(stmt)
    return collector.calls


def has_value_return(func: ast.FunctionDef) -> bool:
    """函数是否真的返回一个值（只抛异常 / 裸 return 的断言型函数不算）。"""
    found = False

    class _Ret(ast.NodeVisitor):
        def visit_Return(self, node: ast.Return) -> None:
            nonlocal found
            if node.value is None:
                return
            if isinstance(node.value, ast.Constant) and node.value.value is None:
                return
            found = True

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            return

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            return

        def visit_Lambda(self, node: ast.Lambda) -> None:
            return

    visitor = _Ret()
    for stmt in func.body:
        visitor.visit(stmt)
    return found


def _declared_rules(tree: ast.Module) -> tuple[str, ...] | None:
    """读 PRODUCTION_RULES 声明。返回 None = 没声明；空元组 = 声明了但无效。"""
    for node in tree.body:
        value = None
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
            value = node.value
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
            value = node.value
        else:
            continue
        if not any(isinstance(t, ast.Name) and t.id == DECL_NAME for t in targets):
            continue
        if value is None or not isinstance(value, (ast.List, ast.Tuple)):
            return ()
        out: list[str] = []
        for elt in value.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                out.append(elt.value)
            else:
                return ()
        return tuple(out)
    return None


def analyze(path: str, text: str) -> Mod | None:
    """分析一个脚本。返回 None = 不是守门脚本（没有 selftest 入口 / 没有 main）。"""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None
    funcs: dict[str, Func] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            funcs[node.name] = Func(node.name, node, node.lineno)
    selftest = None
    for name in funcs:
        if SELFTEST_ENTRY.match(name):
            selftest = name
            break
    if selftest is None or ENTRY not in funcs:
        return None
    if not SELFTEST_FLAG.search(text):
        return None
    lines = text.splitlines()
    exempt = {
        name for name, fn in funcs.items()
        if fn.line - 1 < len(lines) and TEST_ONLY.search(lines[fn.line - 1])
    }
    return Mod(path, funcs, selftest, _declared_rules(tree), exempt)


def reachable(funcs: dict[str, Func], start: str, barrier: frozenset[str] = frozenset()) -> set[str]:
    """从 start 出发能调用到的模块级函数名（barrier 里的函数不进去）。"""
    seen: set[str] = set()
    stack = [start]
    while stack:
        current = stack.pop()
        for name, _consumed in calls_of(funcs[current].node):
            if name in barrier or name not in funcs or name in seen:
                continue
            seen.add(name)
            stack.append(name)
    return seen


def _prod_call_sites(funcs: dict[str, Func], prod: set[str], rule: str) -> list[tuple[str, bool]]:
    """生产可达函数里对 rule 的调用点：(所在函数名, 返回值是否被消费)。"""
    sites: list[tuple[str, bool]] = []
    for fname in prod:
        for name, consumed in calls_of(funcs[fname].node):
            if name == rule:
                sites.append((fname, consumed))
    return sites


def check_module(mod: Mod) -> list[str]:
    """一个守门脚本的调用链判定。返回问题列表（空 = 闭环）。"""
    issues: list[str] = []
    funcs = mod.funcs
    selftest = mod.selftest
    assert selftest is not None
    prod = reachable(funcs, ENTRY, frozenset({selftest}))
    all_reach = reachable(funcs, ENTRY)

    # 规则 7 之半：selftest 入口必须真的被 main 调用，否则自测一次都没跑过
    if selftest not in all_reach:
        issues.append("{}: selftest 入口 {}() 没被生产入口调用（自测一次都没跑过）"
                      .format(mod.path, selftest))

    # 规则 2：声明义务
    if mod.declared is None:
        issues.append("{}: 没声明 {}（这个守门脚本承诺由生产入口执行哪些规则，没人记）"
                      .format(mod.path, DECL_NAME))
        declared: tuple[str, ...] = ()
    else:
        declared = mod.declared
        if not declared:
            issues.append("{}: {} 声明为空（等于没承诺任何规则）".format(mod.path, DECL_NAME))

    for name in declared:
        if name not in funcs:
            issues.append("{}: 声明的规则函数 {} 不存在（拼错或已被删）".format(mod.path, name))
            continue
        # 规则 3：生产可达
        if name not in prod:
            issues.append("{}: 规则函数 {}() 只在 selftest 里被调用，生产入口 {}() 根本没调它"
                          "（selftest 绿 ≠ 生产在守）".format(mod.path, name, ENTRY))
            continue
        # 规则 4：取值消费
        if has_value_return(funcs[name].node):
            # 扫调用点时别漏了 main 本身：规则常直接在 main 里调
            for where, consumed in _prod_call_sites(funcs, prod | {ENTRY}, name):
                if not consumed:
                    issues.append("{}: 规则函数 {}() 在生产路径 {} 里被裸调用，返回值被丢掉"
                                  "（调了等于没调）".format(mod.path, name, where))

    # 规则 5 / 6：扫尾
    selftest_reach = reachable(funcs, selftest)
    for fname, fn in sorted(funcs.items(), key=lambda kv: kv[1].line):
        if not RULEISH.match(fname):
            continue
        if fname in declared:
            continue
        if fname in prod:
            issues.append("{}: 规则函数 {}() 已在生产路径上跑，却没进 {} 声明（声明表失真）"
                          .format(mod.path, fname, DECL_NAME))
            continue
        if fname in selftest_reach and fname not in mod.exempt:
            issues.append("{}: 规则函数 {}() 只在 selftest 里被用，生产入口不调它"
                          "（要么接进生产路径，要么在 def 行标 # [test-only] 说明它只是测试夹具）"
                          .format(mod.path, fname))
    return issues


def check_repo(mods: Sequence[Mod]) -> list[str]:
    """全仓判定。返回问题列表（空 = 闭环）。"""
    issues: list[str] = []
    if not mods:
        return ["仓内一个守门脚本都没认出来（守门本身失效：口径坏了，不是「都覆盖了」）"]
    for mod in mods:
        issues.extend(check_module(mod))
    return issues


def _load_code() -> list[Mod]:
    mods: list[Mod] = []
    for path in CODE_FILES:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        mod = analyze(rel(path), text)
        if mod is not None:
            mods.append(mod)
    return mods


def _selftest() -> int:
    """负例自测：七类断链必红；齐备放行。全部喂合成脚本，不碰真文件。"""
    good = """SELFTEST = "--selftest"


def rule_one(things):
    return [t for t in things if t]


def _selftest():
    expect('x', rule_one([]), [])


def main(argv=None):
    if argv and argv[0] == '--selftest':
        return _selftest()
    issues = rule_one(argv or [])
    if issues:
        print('FAIL')
        return 1
    print('OK')
    return 0


PRODUCTION_RULES = ('rule_one',)
"""
    no_decl = good.replace("PRODUCTION_RULES = ('rule_one',)\n", "")
    empty_decl = good.replace("PRODUCTION_RULES = ('rule_one',)", "PRODUCTION_RULES = ()")
    bad_name = good.replace("PRODUCTION_RULES = ('rule_one',)", "PRODUCTION_RULES = ('rule_onee',)")
    prod_drop = good.replace("    issues = rule_one(argv or [])", "    issues = []")
    bare_call = good.replace("    issues = rule_one(argv or [])", "    rule_one(argv or [])")
    dead_selftest = good.replace(
        "    if argv and argv[0] == '--selftest':\n        return _selftest()\n", "    pass\n")
    assert_only = """SELFTEST = "--selftest"


def check_rule(things):
    if things:
        raise ValueError('x')
    return


def _selftest():
    expect('x', check_rule([]), None)


def main(argv=None):
    if argv and argv[0] == '--selftest':
        return _selftest()
    check_rule(argv or [])
    return 0


PRODUCTION_RULES = ('check_rule',)
"""
    new_rule = """SELFTEST = "--selftest"


def check_new_rule(things):
    return [t for t in things if t]


def rule_one(things):
    return [t for t in things if t]


def _selftest():
    expect('x', rule_one([]), [])
    expect('y', check_new_rule([]), [])


def main(argv=None):
    if argv and argv[0] == '--selftest':
        return _selftest()
    issues = rule_one(argv or [])
    return 1 if issues else 0


PRODUCTION_RULES = ('rule_one',)
"""
    test_only = new_rule.replace(
        "def check_new_rule(things):",
        "def check_new_rule(things):  # [test-only] 造样本用，生产不依赖")
    undeclared = """SELFTEST = "--selftest"


def check_rule(things):
    return [t for t in things if t]


def rule_one(things):
    return [t for t in things if t]


def _selftest():
    expect('x', rule_one([]), [])


def main(argv=None):
    if argv and argv[0] == '--selftest':
        return _selftest()
    issues = rule_one(argv or [])
    other = check_rule(argv or [])
    return 1 if issues or other else 0


PRODUCTION_RULES = ('rule_one',)
"""
    cases: list[tuple[str, list[Mod], list[str]]] = [
        ("齐备 -> 放行", [analyze("<selftest>", good)], []),
        ("没声明 PRODUCTION_RULES -> 红", [analyze("<selftest>", no_decl)], ["没声明"]),
        ("声明为空 -> 红", [analyze("<selftest>", empty_decl)], ["声明为空"]),
        ("声明的名字不存在 -> 红", [analyze("<selftest>", bad_name)], ["不存在"]),
        ("生产入口不调规则 -> 红", [analyze("<selftest>", prod_drop)], ["根本没调它"]),
        ("生产路径裸调用（返回值丢掉）-> 红", [analyze("<selftest>", bare_call)], ["返回值被丢掉"]),
        ("只抛异常不返回值的断言型规则裸调用 -> 放行", [analyze("<selftest>", assert_only)], []),
        ("新增规则只在 selftest 用 -> 红", [analyze("<selftest>", new_rule)], ["只在 selftest 里被用"]),
        ("同上但标了 # [test-only] -> 放行", [analyze("<selftest>", test_only)], []),
        ("规则在生产跑却没进声明 -> 红", [analyze("<selftest>", undeclared)], ["声明表失真"]),
        ("selftest 入口没被 main 调用 -> 红", [analyze("<selftest>", dead_selftest)], ["自测一次都没跑过"]),
        ("仓内一个守门脚本都没有 -> 红", [], ["守门本身失效"]),
    ]

    failures: list[str] = []
    total = 0
    for name, mods, want in cases:
        issues = check_repo(mods)
        total += 1
        if want:
            hit = [w for w in want if any(w in issue for issue in issues)]
            if len(hit) != len(want):
                failures.append("{}：期望命中 {!r}，实际 {!r}".format(name, want, issues))
        elif issues:
            failures.append("{}：期望放行，实际 {!r}".format(name, issues))

    if failures:
        print("RULE WIRING SELFTEST FAIL：{}/{} 条不符".format(len(failures), total))
        for item in failures:
            print("  - " + item)
        return 1
    print("RULE WIRING SELFTEST OK：{} 项（没声明/空声明/名字不存在/生产不调/裸调用/漏声明/失真 必红）"
          .format(total))
    return 0


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] in (["--selftest"], ["selftest"]):
        return _selftest()
    if args:
        print("未知参数：{}（用法：python scripts/check-rule-wiring.py [--selftest]）"
              .format(" ".join(args)))
        return 2

    mods = _load_code()
    issues = check_repo(mods)
    if issues:
        print("RULE WIRING FAIL：{} 条不符".format(len(issues)))
        for item in issues:
            print("  - " + item)
        print("  修法：规则函数接进生产入口（main 的非 selftest 分支）并消费它的返回值；"
              "纯测试夹具在 def 行标 # [test-only]；每个守门脚本用 PRODUCTION_RULES 声明它守哪些规则")
        return 1
    print("RULE WIRING OK：{} 个守门脚本，声明的规则函数全部被生产入口调到且返回值被消费"
          .format(len(mods)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
