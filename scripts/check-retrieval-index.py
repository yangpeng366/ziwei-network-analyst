#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""检索索引守门：`xerj` prefix `ziwei-rules` 的锚句必须真能被检索到。

背景（2026-12-15 实测）
----------------------
「xerj prefix ziwei-rules 可检索到设计文档关键句」这条目标，以前只靠人工仪式维持：
在 `docs/retrieval-zvec-xerj.md` 里写一句「实测命中 core-factors.md」，再偶尔手敲一次
`xerj search`。本轮实测发现三个坑，合计让「检索可用」静默失效了三周：

1. **索引会丢**：`E 盘`上的 `AI-Portable/xerj-data` 实为 junction，指向内置盘上的同名目录
   （底座盘掉线时不受影响，这点是好的）。但 autoindex-catalog 里只剩 2026-10-26 那一次
   run（root 是别的仓库），`ziwei-rules` 的两个 dataset 与 run 记录都不在里面——
   `xerj search --prefix ziwei-rules` 直接报「no indices named ziwei-rules-*」。
2. **重建会变成空操作**：客户端的 resume journal（`~/.xerj/autoindex/<hash>/journal.ndjson`）
   会把「已处理过的文件」直接跳过，只提交变化的那几个。实测重跑后 `autoindex map` 仍报
   24 paths / 24 unique content，真实入索引的却只有 `site-data.md` 一个文件（13 passages），
   `core-factors.md` 查无结果。**`autoindex map` 报的是「发现了多少路径」，不是「索引里真有多少
   文件」**——唯一可信的覆盖判据是 `ax_path` 聚合。重建必须带 `--fresh`。
3. **`=` 会打断查询**：索引残缺时查「忌 = 关键失效算子」是 no match；索引补全后同一句命中
   `core-factors.md`（score 2002.00，与 2026-11-18 记进文档的分数逐字一致）。
   所以「查不到」有两种病因：句子不在源文件里，或索引没建全——本检查把两者分开判。

本脚本把人工仪式拆成两半，各管一半：

- **离线（默认，CI 跑）**：每条锚句的「源侧证据短语」必须在 `docs/<期望文件>` 里逐字存在。
  文档里宣称「命中 core-factors.md」，源文件里却没那句话 -> 打红。
- **在活（`--live`，本地跑）**：每条锚句用 `xerj search --prefix ziwei-rules` 真检索，
  命中的 `ax_path` 里必须出现期望文件。索引丢了、或只索引了一半 -> 打红。

在活模式不打「跳过」而是打红：节点没在跑就是「检索不可用」，静默跳过等于没查。

用法：
  python scripts/check-retrieval-index.py                      # 离线锚句核对（CI）
  python scripts/check-retrieval-index.py --selftest            # 负例自测（CI）
  python scripts/check-retrieval-index.py --live                # 在活探针（需节点在跑）
  python scripts/check-retrieval-index.py --live --reindex      # 先重建（带 --fresh）再探针
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, NamedTuple, Sequence

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
PREFIX = "ziwei-rules"
HIT_LIMIT = 20

# 守门契约（scripts/check-rule-wiring.py 会验）：生产入口必须真调这些规则并消费其返回值。
PRODUCTION_RULES = ("check_anchors_offline", "check_live")


class Anchor(NamedTuple):
    """一条检索锚句。

    query  ：喂给 `xerj search` 的检索串（可与源文件原文不同，那是检索器的分词口径）。
    expect ：期望命中的源文件（相对 `docs/`）。
    phrase ：源侧证据短语，必须在 `docs/<expect>` 里逐字存在（离线可判）。
    """

    query: str
    expect: str
    phrase: str


# 锚句表：query 用于在活检索，phrase 用于离线核对。phrase 必须逐字在 expect 文件里。
ANCHORS: tuple[Anchor, ...] = (
    Anchor("忌 = 关键失效算子", "core-factors.md", "忌 = 关键失效算子"),
    Anchor("大限 = 时序重连", "core-factors.md", "大限 = 时序重连"),
    Anchor("生态关键种", "core-factors.md", "生态关键种"),
    Anchor("唯一数据源 catalog.json version v2", "matter-lexicon.md",
           "唯一数据源：`packages/matter_query/catalog.json`"),
    Anchor("四化算子", "evidence/sihua-operators.md", "四化算子"),
    Anchor("阿德勒社会兴趣", "evidence/F1-community-adler.md", "阿德勒社会兴趣"),
    Anchor("规则真被生产入口调用", "site-data.md", "规则真被生产入口调用"),
    Anchor("索引是快照", "retrieval-zvec-xerj.md", "索引是快照"),
)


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


def phrase_line(text: str, phrase: str) -> int | None:
    """短语首次出现的行号（1 起）；找不到返回 None。"""
    for lineno, line in enumerate(text.splitlines(), 1):
        if phrase in line:
            return lineno
    return None


def check_anchors_offline(anchors: Sequence[Anchor] = ANCHORS,
                          docs_root: Path = DOCS) -> list[str]:
    """离线核对：每条锚句的源侧证据短语必须在期望文件里逐字存在。

    返回问题列表（空 = 闭环）。
    """
    issues: list[str] = []
    if not anchors:
        return ["锚句表是空的（等于什么都没查）"]
    for anchor in anchors:
        src = docs_root / anchor.expect
        if not src.exists():
            issues.append("期望文件不存在：docs/{}（锚句「{}」）".format(anchor.expect, anchor.query))
            continue
        try:
            text = src.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            issues.append("读不了 docs/{}：{}".format(anchor.expect, exc))
            continue
        if phrase_line(text, anchor.phrase) is None:
            issues.append("docs/{} 里找不到证据短语「{}」（锚句「{}」的源侧证据已失效）"
                          .format(anchor.expect, anchor.phrase, anchor.query))
    return issues


def xerj_cmd() -> list[str]:
    """xerj 可执行文件：先找 PATH，再找本机默认安装位置（不写死盘符）。"""
    found = shutil.which("xerj")
    if found:
        return [found]
    local = os.environ.get("LOCALAPPDATA", "")
    candidate = Path(local) / "Programs" / "xerj" / "xerj.exe"
    return [str(candidate) if candidate.exists() else "xerj"]


def parse_hit_paths(raw: str) -> list[str]:
    """从 `xerj search --json` 的输出里取命中的 ax_path 列表（按命中次序去重）。

    输出前面可能有一行 admin key 提示，那不是 JSON；从第一个 `{` 开始切。
    """
    start = raw.find("{")
    if start < 0:
        return []
    try:
        data = json.loads(raw[start:])
    except (json.JSONDecodeError, ValueError):
        return []
    hits = ((data.get("hits") or {}).get("hits") or [])
    out: list[str] = []
    for hit in hits:
        path = ((hit.get("_source") or {}).get("ax_path") or "")
        if path and path not in out:
            out.append(path)
    return out


def search_paths(query: str, prefix: str = PREFIX, limit: int = HIT_LIMIT) -> list[str]:
    """在活检索：跑一次 `xerj search`，返回命中 passage 的 ax_path 列表。"""
    cmd = xerj_cmd() + ["search", "--prefix", prefix, "--json", "-k", str(limit), query]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)
    return parse_hit_paths(proc.stdout)


def run_reindex(prefix: str = PREFIX) -> tuple[int, str]:
    """重建索引。`--fresh` 是关键：没有它，客户端 resume journal 会让重跑变空操作。"""
    cmd = xerj_cmd() + ["autoindex", str(DOCS), "--prefix", prefix, "--fresh"]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=1800)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def check_live(anchors: Sequence[Anchor] = ANCHORS, prefix: str = PREFIX,
               probe: Callable[[str], list[str]] | None = None) -> list[str]:
    """在活核对：每条锚句真检索，命中文件里必须有期望的那一份。

    返回问题列表（空 = 闭环）。
    """
    issues: list[str] = []
    if not anchors:
        return ["锚句表是空的（等于什么都没查）"]
    if probe is None:
        # 别把 prefix 绑死在默认参数上：默认参数在建函数时就定死了，
        # --prefix 传进来的前缀会被忽略（实测：--prefix oe 也报 OK）。
        probe = lambda query: search_paths(query, prefix)  # noqa: E731
    for anchor in anchors:
        try:
            paths = probe(anchor.query)
        except Exception as exc:  # 节点没在跑 / CLI 缺失 / 超时，都算「检索不可用」
            issues.append("检索「{}」失败：{}（节点没在跑？先起节点再 --live）"
                          .format(anchor.query, exc))
            continue
        if not paths:
            issues.append("检索「{}」零命中（索引里没有这一句）".format(anchor.query))
            continue
        if anchor.expect not in paths:
            issues.append("检索「{}」命中的文件里没有 docs/{}（命中：{}）——索引缺了或只索引了一半"
                          .format(anchor.query, anchor.expect, "、".join(paths[:6])))
    return issues


def _selftest() -> int:
    """负例自测：源侧证据失效 / 在活零命中 / 在活命中错文件 / 空锚句表 必红。"""
    good_anchor = Anchor("忌 = 关键失效算子", "core-factors.md", "忌 = 关键失效算子")
    other_anchor = Anchor("四化算子", "evidence/sihua-operators.md", "四化算子")

    with tempfile.TemporaryDirectory() as tmp:
        docs_root = Path(tmp)
        (docs_root / "core-factors.md").write_text(
            "# 核心因素\n\n| F3 | 冲击脆弱 | 忌 = 关键失效算子 | 说明 |\n", encoding="utf-8")
        (docs_root / "evidence").mkdir()
        (docs_root / "evidence" / "sihua-operators.md").write_text(
            "# 四化算子\n\n忌是四化里的牵扯力。\n", encoding="utf-8")

        cases: list[tuple[str, list[str], list[str]]] = [
            ("源侧证据齐全 -> 放行",
             check_anchors_offline([good_anchor, other_anchor], docs_root), []),
            ("源侧证据短语被删 -> 红",
             check_anchors_offline([Anchor("x", "core-factors.md", "查无此句")], docs_root),
             ["找不到证据短语"]),
            ("期望文件不存在 -> 红",
             check_anchors_offline([Anchor("x", "nope.md", "任意")], docs_root),
             ["期望文件不存在"]),
            ("锚句表为空 -> 红",
             check_anchors_offline([], docs_root), ["锚句表是空的"]),
        ]
        for name, issues, want in cases:
            if want:
                hit = [w for w in want if any(w in issue for issue in issues)]
                if len(hit) != len(want):
                    print("SELFTEST FAIL：{}：期望命中 {!r}，实际 {!r}".format(name, want, issues))
                    return 1
            elif issues:
                print("SELFTEST FAIL：{}：期望放行，实际 {!r}".format(name, issues))
                return 1

    live_cases: list[tuple[str, list[str], list[str]]] = [
        ("在活命中期望文件 -> 放行",
         check_live([good_anchor], probe=lambda q: ["core-factors.md", "site-data.md"]), []),
        ("在活零命中 -> 红",
         check_live([good_anchor], probe=lambda q: []), ["零命中"]),
        ("在活命中的是别的文件 -> 红",
         check_live([good_anchor], probe=lambda q: ["site-data.md"]), ["没有 docs/core-factors.md"]),
        ("在活探针抛错 -> 红",
         check_live([good_anchor], probe=lambda q: (_ for _ in ()).throw(RuntimeError("节点没在跑"))),
         ["节点没在跑"]),
        ("在活锚句表为空 -> 红",
         check_live([], probe=lambda q: []), ["锚句表是空的"]),
    ]
    for name, issues, want in live_cases:
        if want:
            hit = [w for w in want if any(w in issue for issue in issues)]
            if len(hit) != len(want):
                print("SELFTEST FAIL：{}：期望命中 {!r}，实际 {!r}".format(name, want, issues))
                return 1
        elif issues:
            print("SELFTEST FAIL：{}：期望放行，实际 {!r}".format(name, issues))
            return 1

    print("RETRIEVAL INDEX SELFTEST OK：{} 项（源侧证据失效/文件缺失/空表/零命中/命中错文件/探针挂 必红）"
          .format(len(cases) + len(live_cases)))
    return 0


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] in (["--selftest"], ["selftest"]):
        return _selftest()

    live = False
    reindex = False
    prefix = PREFIX
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--live":
            live = True
        elif arg == "--reindex":
            reindex = True
        elif arg == "--prefix":
            index += 1
            if index >= len(args):
                print("--prefix 后面要给前缀名")
                return 2
            prefix = args[index]
        else:
            print("未知参数：{}（用法：python scripts/check-retrieval-index.py "
                  "[--live] [--reindex] [--prefix P] [--selftest]）".format(arg))
            return 2
        index += 1
    if reindex and not live:
        print("--reindex 只与 --live 同用（重建之后要探针）")
        return 2

    if live:
        if reindex:
            code, out = run_reindex(prefix)
            tail = [ln for ln in out.splitlines() if "xerj-done" in ln]
            print("重建索引：exit={}".format(code))
            for ln in tail[:1]:
                print("  " + ln.strip())
            if code != 0:
                print("  重建失败，先修索引再探针（末尾输出见上）")
                return 1
        issues = check_live(prefix=prefix)
        if issues:
            print("RETRIEVAL INDEX FAIL：{} 条不符".format(len(issues)))
            for item in issues:
                print("  - " + item)
            print("  修法：重建索引（--fresh，别信增量重跑），"
                  "再核对 docs 源文件里那句话还在不在")
            return 1
        print("RETRIEVAL INDEX OK：{} 条锚句全部被 prefix {} 检索到（命中文件符合预期）"
              .format(len(ANCHORS), prefix))
        return 0

    issues = check_anchors_offline()
    if issues:
        print("RETRIEVAL INDEX FAIL：{} 条不符".format(len(issues)))
        for item in issues:
            print("  - " + item)
        print("  修法：锚句的源侧证据短语必须逐字在 docs/<期望文件> 里；"
              "源文件改了句子就同步改 scripts/check-retrieval-index.py 的锚句表")
        return 1
    print("RETRIEVAL INDEX OK：{} 条锚句的源侧证据都在 docs 对应文件里（检索在活核对见 --live）"
          .format(len(ANCHORS)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
