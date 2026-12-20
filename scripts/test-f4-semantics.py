#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""F4 口径语义验：受控扰动，把 `docs/core-factors.md` 的 F4 口径逐句变成可执行断言。

F4 节律窗口 = `phase_proximity`（chart2hypergraph.compute_metrics）：

    phase = min(0.95, 0.2 + 0.55*edge + overlap + ji_touch)
    edge     = max(0, 1 - min(pos, 1-pos)/0.35),  pos=(currentAge-startAge)/(endAge-startAge)
    overlap  = 0.25  当前大限的窗口（三方四正）含关系宫
    ji_touch = 0.2   有一条忌边（不分层）触到窗口
    无 currentDaXianIndex 时 phase 走 0.35 兜底；读法 ≥0.55 接近结构重写，否则 窗口平稳

此前 F1/F2/F3 都有受控扰动语义验，F4 没有。本轮补上：拿 `fixtures/sample-chart.json`
（已修 currentDaXianIndex=3，currentAge=36，窗口 34–43·田宅），一次只改一处，量 F4 的实际响应。

六组断言
--------
1. 窗口边界档 —— 只改 currentAge：两端（34/43）=0.95，中段（38/39）=0.4，两边对称递减
2. 重叠档     —— 大限窗口含关系宫 +0.25（palaceBranch 2→1：0.6008 → 0.8508）
3. 忌触档     —— 有忌边触窗口 +0.2（清忌基线 0.2 → 0.4）
4. 0.95 封顶  —— 边界 + 重叠 + 忌触 = 1.20 也压到 0.95
5. 默认 0.35  —— currentDaXianIndex=None 走 0.35 兜底
6. 读法阈值   —— ≥0.55 接近结构重写，否则 窗口平稳

已知边界（只记录，不锁死）
--------------------------
overlap 的「关系宫」集合与 F1 的 COMMUNITY_PALACES 同源（交友/夫妻/迁移…）。
ji_touch 的忌边**不分层**（历史大限的忌也算）——与 F3 的「只认活跃层」口径不同，是各自的实现选择。

用法：
  python scripts/test-f4-semantics.py
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONV = ROOT / "packages" / "hypergraph" / "chart2hypergraph.py"
BASE_CHART = ROOT / "fixtures" / "sample-chart.json"

COMMUNITY_NAMES = {"交友", "夫妻", "迁移", "仆役", "奴仆", "仆役宫"}
EPS = 1e-9


def _force_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def run_conversion(chart: dict) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "chart.json"
        path.write_text(json.dumps(chart, ensure_ascii=False), encoding="utf-8")
        subprocess.run([sys.executable, str(CONV), str(path)], cwd=str(ROOT),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        out = Path(tmp) / "chart.hypergraph.json"
        return json.loads(out.read_text(encoding="utf-8"))


def f4_of(payload: dict) -> float:
    return float(payload["factors"]["factors"]["F4_tempo"]["score"])


def window_names(payload: dict, cur: int) -> set[str]:
    """当前大限窗口（daxian-window:{cur} 边）上的宫名——读实现自己产出的边。"""
    names = {n["id"]: n.get("name") for n in payload["hypergraph"]["nodes"]}
    for e in payload["hypergraph"]["hyperedges"]:
        if e.get("id") == "daxian-window:{}".format(cur):
            return {names[nid] for nid in (e.get("nodes") or []) if nid in names}
    return set()


def set_age(chart: dict, age: int) -> dict:
    out = copy.deepcopy(chart)
    out["currentAge"] = age
    return out


def set_palace_branch(chart: dict, index: int, branch: int) -> dict:
    out = copy.deepcopy(chart)
    out["daXians"][index]["palaceBranch"] = branch
    return out


def clear_daxian_ji(chart: dict) -> dict:
    out = copy.deepcopy(chart)
    for dx in out.get("daXians") or []:
        si = dict(dx.get("siHua") or {})
        si["ji"] = ""
        dx["siHua"] = si
    return out


def add_natal_ji(chart: dict, palace_name: str, star_name: str) -> dict:
    out = copy.deepcopy(chart)
    for p in out["palaces"]:
        if p["name"] == palace_name:
            for s in p.get("stars") or []:
                if s["name"] == star_name:
                    s["siHua"] = "忌"
                    return out
    raise KeyError((palace_name, star_name))


def main() -> int:
    _force_utf8_stdout()
    chart = json.loads(BASE_CHART.read_text(encoding="utf-8"))
    base = run_conversion(chart)
    base_f4 = f4_of(base)
    cur = chart.get("currentDaXianIndex")
    if not isinstance(cur, int):
        print("FAIL：演示盘没有 currentDaXianIndex，F4 语义验无从下手")
        return 1
    dx = chart["daXians"][cur]
    start, end = int(dx["startAge"]), int(dx["endAge"])

    failures: list[str] = []

    def want(ok: bool, message: str) -> None:
        if not ok:
            failures.append(message)

    print("演示盘 F4 基线 = {:.4f}（{}） · 当前大限 {}（{}–{} 岁）".format(
        base_f4, base["factors"]["factors"]["F4_tempo"]["reading"], cur, start, end))
    print("  窗口宫：" + "、".join(sorted(window_names(base, cur))))

    # ---- 1. 窗口边界档：只改 currentAge ----
    vals = {age: f4_of(run_conversion(set_age(chart, age))) for age in range(start, end + 1)}
    print("  age 扫描：" + " ".join("{}:{:.4f}".format(a, vals[a]) for a in sorted(vals)))
    want(abs(vals[start] - 0.95) < EPS and abs(vals[end] - 0.95) < EPS,
         "大限窗口两端（{} / {} 岁）应到 0.95 顶格，实测 {:.4f} / {:.4f}".format(
             start, end, vals[start], vals[end]))
    lo = min(vals.values())
    mid_ages = sorted(a for a, v in vals.items() if abs(v - lo) < EPS)
    want(abs(lo - (0.2 + 0.2)) < EPS,
         "窗口中部（离边界最远）应落到 0.2 底 + 忌触 0.2 = 0.4，实测最低 {:.4f}".format(lo))
    want(len(mid_ages) >= 1 and all(abs(a - (start + end) / 2.0) <= 0.5 for a in mid_ages),
         "最低点应落在窗口中段，实测 {}".format(mid_ages))
    sym = all(abs(vals[a] - vals[end - (a - start)]) < EPS for a in vals)
    want(sym, "边界的抬高应左右对称（离边界同远就同分）")
    want(all(vals[a] > vals[a + 1] for a in range(start, mid_ages[0])),
         "从中段越往边界 F4 应越高（单调）")

    # ---- 2. 重叠档：大限窗口含关系宫 +0.25 ----
    # 换一个 palaceBranch 让窗口三方四正含关系宫（2→1: 田宅窗口 → 福德窗口，含迁移/夫妻）
    ov = run_conversion(set_palace_branch(chart, cur, 1))
    ov_names = window_names(ov, cur)
    hit_before = bool(window_names(base, cur) & COMMUNITY_NAMES)
    hit_after = bool(ov_names & COMMUNITY_NAMES)
    print("  重叠档：palaceBranch {}→1 窗口 {} → F4 {:.4f}（Δ{:+.4f}）".format(
        dx.get("palaceBranch"), "、".join(sorted(ov_names)), f4_of(ov), f4_of(ov) - base_f4))
    want((not hit_before) and hit_after,
         "对照前提没成立：原窗口不该含关系宫、改后该含（{} → {}）".format(hit_before, hit_after))
    want(abs(f4_of(ov) - base_f4 - 0.25) < 1e-6,
         "大限窗口含关系宫应 +0.25，实测 Δ={:+.4f}".format(f4_of(ov) - base_f4))

    # ---- 3. 忌触档：有忌边触窗口 +0.2 ----
    # 清掉所有大限层的忌 + 摘掉 currentAge（去流年层）→ 只剩生年忌（打不到窗口）→ 0.2 底
    x_chart = clear_daxian_ji(chart)
    x_chart["currentAge"] = None
    x = run_conversion(x_chart)
    y = run_conversion(add_natal_ji(x_chart, "田宅", "紫微"))   # 紫微@田宅 的三方四正 == 窗口
    print("  忌触档：清忌基线 {:.4f} → 加一条触窗忌 {:.4f}（Δ{:+.4f}）".format(
        f4_of(x), f4_of(y), f4_of(y) - f4_of(x)))
    want(abs(f4_of(x) - 0.2) < EPS,
         "忌清空后 F4 应回 0.2 底（0.2 + 0），实测 {:.4f}".format(f4_of(x)))
    want(abs(f4_of(y) - f4_of(x) - 0.2) < 1e-6,
         "有忌边触窗口应 +0.2，实测 Δ={:+.4f}".format(f4_of(y) - f4_of(x)))

    # ---- 4. 0.95 封顶 ----
    cap = run_conversion(set_palace_branch(set_age(chart, start), cur, 1))
    print("  封顶：age={} + 重叠 → F4 {:.4f}（未裁 0.2+0.55+0.25+0.2=1.20）".format(start, f4_of(cap)))
    want(abs(f4_of(cap) - 0.95) < EPS,
         "边缘 + 重叠 + 忌触 的未裁和 1.20 应被 0.95 封顶，实测 {:.4f}".format(f4_of(cap)))
    want(max(max(vals.values()), f4_of(cap), f4_of(ov), f4_of(y)) <= 0.95 + EPS,
         "F4 任何扰动下都不得超过 0.95")

    # ---- 5. 默认 0.35 ----
    none_chart = copy.deepcopy(chart)
    none_chart["currentDaXianIndex"] = None
    print("  currentDaXianIndex=None → F4 {:.4f}".format(f4_of(run_conversion(none_chart))))
    want(abs(f4_of(run_conversion(none_chart)) - 0.35) < EPS,
         "无 currentDaXianIndex 时 phase 应走 0.35 兜底，实测 {:.4f}".format(
             f4_of(run_conversion(none_chart))))

    # ---- 6. 读法阈值 ----
    reading = base["factors"]["factors"]["F4_tempo"]["reading"]
    want(reading == ("接近结构重写" if base_f4 >= 0.55 else "窗口平稳"),
         "F4 读法阈值：≥0.55 接近结构重写，否则 窗口平稳；实得 {:.4f} {!r}".format(base_f4, reading))
    mid_reading = run_conversion(set_age(chart, mid_ages[0]))["factors"]["factors"]["F4_tempo"]["reading"]
    want(mid_reading == "窗口平稳",
         "中段（{:.4f}）应读 窗口平稳，实测 {!r}".format(lo, mid_reading))

    if failures:
        print("F4 SEMANTICS FAIL：{} 条不符".format(len(failures)))
        for item in failures:
            print("  - " + item)
        return 1
    print("F4 SEMANTICS PASS：6 项（窗口边界 / 重叠 +0.25 / 忌触 +0.2 / 0.95 封顶 / 默认 0.35 / 读法阈值）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
