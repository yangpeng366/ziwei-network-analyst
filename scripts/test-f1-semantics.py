#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""F1 口径语义验：受控扰动，把 `docs/core-factors.md` 的 F1 口径逐句变成可执行断言。

为什么要有这条
--------------
`scripts/test-f1-regression.py` 只验「合成三盘 F1 有序」（community-high > sample > community-low）。
那三张盘本来就是照着 F1 值手工造的，验的是**标签**不是**语义**：若哪天有人把「关系宫内算满权」
改成等权、或把「忌重罚」改成轻罚，三盘只要重新调一下数值，有序照样成立，回归抓不到。

本脚本改用**受控扰动**：拿同一张仓内演示盘，一次只改一颗星的一个字段（`siHua`），
量 F1 的实际响应，再对着口径断言方向与相对幅度。

分类（满权 / 弱计 / 不计）不靠手写盘位规则，而是读**实现自己产出的 hyperedge**：
看这条边打到了哪些宫、源星坐在哪——布局口径改了分类自动跟着改，不会写死成另一套。

口径逐句对应（`docs/core-factors.md`「F1 共同体感」行）
---------------------------------------------------
1. 关系宫内禄/科/权算满权 -> 关系宫内的禄/科/权，F1 明显升；其中禄最高
2. 三方溢出弱计           -> 外宫的禄，若其四方打到关系宫，F1 升但远小于满权（< 满权增益的一半）
3. 防「别处有禄」虚高     -> 四方打不到任何关系宫的外宫，禄对 F1 **精确零影响**
4. 忌直接切割重罚         -> 关系宫内的忌，F1 大降；外宫（打到关系宫）的忌次之（降得轻于关系宫）

自化口径（2026-12-17 定案：口径收窄，不改实现）
--------------------------------------
自化（宫干自转）边在实现里没有 `source`，故关系宫内的自化**不按满权算**：
自化禄与「外宫溢出禄」同档（弱计），自化忌与「外宫（触关系宫）的忌」同档。
这一轮已定案：口径收窄、不改实现（理由与实测见 `docs/core-factors.md`「自化口径」一节），
故此处把「自化 == 外宫档」锁成断言——口径变了必须先改这里，而不是让数字悄悄变。

用法：
  python scripts/test-f1-semantics.py
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
CONV = ROOT / "packages" / "hypergraph" / "chart2hypergraph.py"
BASE_CHART = ROOT / "fixtures" / "sample-chart.json"

# 关系宫集合：与实现同源（packages/hypergraph/chart2hypergraph.py 的 COMMUNITY_PALACES）。
COMMUNITY_NAMES = {"交友", "夫妻", "迁移", "仆役", "奴仆", "仆役宫"}
EPS = 1e-9


class Probe(NamedTuple):
    """一次扰动的结果：F1 变化量，以及该四化边在实现里的分类。"""

    delta: float
    kind: str  # direct=关系宫内发出 / spill=外宫打到关系宫 / none=四方打不到关系宫


def _force_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def run_conversion(chart: dict) -> dict:
    """跑一次 chart -> 超图转换，返回产物（只读，不落仓内）。"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "chart.json"
        path.write_text(json.dumps(chart, ensure_ascii=False), encoding="utf-8")
        subprocess.run([sys.executable, str(CONV), str(path)], cwd=str(ROOT),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        out = Path(tmp) / "chart.hypergraph.json"
        return json.loads(out.read_text(encoding="utf-8"))


def f1_of(payload: dict) -> float:
    return float(payload["factors"]["factors"]["F1_community"]["score"])


def community_ids(payload: dict) -> set[str]:
    """产物里属于关系宫的宫位节点 id。"""
    return {n["id"] for n in payload["hypergraph"]["nodes"]
            if n.get("kind") == "palace" and n.get("name") in COMMUNITY_NAMES}


def classify_edge(payload: dict, star_name: str, branch: int, op: str) -> str:
    """读实现自己产出的四化边，判它属于哪一类。"""
    edge_id = "sihua:{}:{}@{}".format(op, star_name, branch)
    edges = {e.get("id"): e for e in payload["hypergraph"]["hyperedges"]}
    edge = edges.get(edge_id)
    if edge is None:
        return "none"
    if not community_ids(payload).intersection(edge.get("nodes") or []):
        return "none"
    source = edge.get("source")
    nodes = {n["id"]: n for n in payload["hypergraph"]["nodes"]}
    source_node = nodes.get(source or "", {})
    return "direct" if source_node.get("palace") in COMMUNITY_NAMES else "spill"


def perturb(chart: dict, palace_name: str, star_index: int, op: str) -> dict:
    """只改一颗星的一个字段（siHua），其余逐字不动。"""
    out = copy.deepcopy(chart)
    for palace in out["palaces"]:
        if palace["name"] == palace_name:
            palace["stars"][star_index]["siHua"] = op
            break
    return out


def add_selfsihua(chart: dict, palace_name: str, star_name: str, op: str) -> dict:
    """给某宫加一条自化标记（宫干自转）；同一颗星已有标记则改写，不重复加边。"""
    out = copy.deepcopy(chart)
    for palace in out["palaces"]:
        if palace["name"] != palace_name:
            continue
        marks = palace.setdefault("selfSihua", [])
        for mark in marks:
            if mark.get("starName") == star_name:
                mark["siHua"] = op
                return out
        marks.append({"starName": star_name, "siHua": op})
        return out
    raise KeyError(palace_name)


def free_stars(chart: dict) -> list[tuple[str, int, str, int]]:
    """尚未带四化的星：(宫名, 下标, 星名, 宫支)。只扰动这些，得到的都是「新增一条边」。"""
    out = []
    for palace in chart["palaces"]:
        for index, star in enumerate(palace.get("stars", []) or []):
            if not star.get("siHua"):
                out.append((palace["name"], index, star["name"], int(palace["branch"])))
    return out


def measure(chart: dict, base_f1: float, candidate: tuple[str, int, str, int], op: str) -> Probe:
    palace_name, index, star_name, branch = candidate
    payload = run_conversion(perturb(chart, palace_name, index, op))
    return Probe(f1_of(payload) - base_f1, classify_edge(payload, star_name, branch, op))


def main() -> int:
    _force_utf8_stdout()
    chart = json.loads(BASE_CHART.read_text(encoding="utf-8"))
    base_f1 = f1_of(run_conversion(chart))
    candidates = free_stars(chart)
    if not candidates:
        print("FAIL：演示盘里没有可扰动的星（口径验无从下手）")
        return 1

    # 先扫一遍，找出每类各一个代表（分类由实现自己的边决定）
    reps: dict[str, tuple[str, int, str, int]] = {}
    for candidate in candidates:
        probe = measure(chart, base_f1, candidate, "禄")
        reps.setdefault(probe.kind, candidate)
        if len(reps) == 3:
            break
    missing = {"direct", "spill", "none"} - set(reps)
    if missing:
        print("FAIL：演示盘里凑不齐三类扰动（缺 {}）——口径验无法覆盖，改盘或改口径后再来"
              .format("、".join(sorted(missing))))
        return 1

    direct = measure(chart, base_f1, reps["direct"], "禄")
    direct_ke = measure(chart, base_f1, reps["direct"], "科")
    direct_quan = measure(chart, base_f1, reps["direct"], "权")
    direct_ji = measure(chart, base_f1, reps["direct"], "忌")
    spill = measure(chart, base_f1, reps["spill"], "禄")
    spill_ji = measure(chart, base_f1, reps["spill"], "忌")
    none = measure(chart, base_f1, reps["none"], "禄")

    print("演示盘 F1 基线 = {:.4f}".format(base_f1))
    for label, probe in (("关系宫内 禄", direct), ("关系宫内 科", direct_ke), ("关系宫内 权", direct_quan),
                          ("关系宫内 忌", direct_ji), ("外宫(触关系宫) 禄", spill),
                          ("外宫(触关系宫) 忌", spill_ji), ("外宫(不触关系宫) 禄", none)):
        print("  {:<20} delta={:+.5f}  [{}]".format(label, probe.delta, probe.kind))

    # 自化口径（2026-12-17 定案）：自化边无 source，与外宫同档，不按关系宫内的满权/重罚算
    direct_palace, _direct_index, direct_star, _direct_branch = reps["direct"]
    self_lu = f1_of(run_conversion(add_selfsihua(chart, direct_palace, direct_star, "禄"))) - base_f1
    self_ji = f1_of(run_conversion(add_selfsihua(chart, direct_palace, direct_star, "忌"))) - base_f1
    print("  {:<20} delta={:+.5f}  [{}]".format("关系宫内 自化禄", self_lu, "self"))
    print("  {:<20} delta={:+.5f}  [{}]".format("关系宫内 自化忌", self_ji, "self"))

    failures: list[str] = []

    def want(ok: bool, message: str) -> None:
        if not ok:
            failures.append(message)

    # 1. 关系宫内禄/科/权算满权：都要明显升
    for label, probe in (("禄", direct), ("科", direct_ke), ("权", direct_quan)):
        want(probe.delta > 0.01,
             "关系宫内的{}应明显拉高 F1（口径：关系宫内禄/科/权算满权），实测 delta={:+.5f}"
             .format(label, probe.delta))

    # 1b. 禄是三者中最高的（科与权接近，不强序）
    want(direct.delta > direct_ke.delta and direct.delta > direct_quan.delta,
         "关系宫内禄应高于科与权（口径：社会兴趣更看互惠与缓冲，权控次之），实测 禄={:+.5f} 科={:+.5f} 权={:+.5f}"
         .format(direct.delta, direct_ke.delta, direct_quan.delta))

    # 2. 三方溢出弱计：升，但不到满权的一半
    want(0 < spill.delta < direct.delta * 0.5,
         "外宫（其四方打到关系宫）的禄只算弱计：应升且小于满权增益的一半，实测 弱计={:+.5f} 满权={:+.5f}"
         .format(spill.delta, direct.delta))

    # 3. 防「别处有禄」虚高：打不到关系宫的外宫，四化对 F1 精确零影响
    want(abs(none.delta) < EPS,
         "四方打不到任何关系宫的外宫，其禄对 F1 应零影响（防「别处有禄」虚高共同体感），实测 delta={:+.8f}"
         .format(none.delta))

    # 4. 忌直接切割重罚
    want(direct_ji.delta < -0.01,
         "关系宫内的忌应明显拉低 F1（口径：忌直接切割重罚），实测 delta={:+.5f}".format(direct_ji.delta))

    # 4b. 外宫忌次之：降，但轻于关系宫内的忌
    want(abs(spill_ji.delta) < abs(direct_ji.delta),
         "外宫（其四方打到关系宫）的忌应次之：降幅小于关系宫内的忌，实测 外宫={:+.5f} 关系宫={:+.5f}"
         .format(spill_ji.delta, direct_ji.delta))

    # 5. 自化口径（2026-12-17 定案）：关系宫内的自化与外宫同档，不按满权/重罚算
    want(abs(self_lu - spill.delta) < EPS,
         "关系宫内的自化禄应与外宫溢出禄同档（自化边无 source，按弱计），实测 自化={:+.5f} 外宫={:+.5f}"
         .format(self_lu, spill.delta))
    want(self_lu < direct.delta * 0.5,
         "关系宫内的自化禄远小于满权（口径：自化按弱计，不按满权），实测 自化={:+.5f} 满权={:+.5f}"
         .format(self_lu, direct.delta))
    want(abs(self_ji - spill_ji.delta) < EPS,
         "关系宫内的自化忌应与外宫（触关系宫）的忌同档（自化边无 source），实测 自化={:+.5f} 外宫={:+.5f}"
         .format(self_ji, spill_ji.delta))
    want(abs(self_ji) < abs(direct_ji.delta),
         "关系宫内的自化忌应轻于关系宫内的生年忌（自化按外宫级，不按重罚），实测 自化={:+.5f} 生年={:+.5f}"
         .format(self_ji, direct_ji.delta))

    if failures:
        print("F1 SEMANTICS FAIL：{} 条不符".format(len(failures)))
        for item in failures:
            print("  - " + item)
        return 1
    print("F1 SEMANTICS PASS：11 项（满权升 / 禄最高 / 弱计不足半 / 别处零影响 / 忌重罚 / 外宫忌次之 / "
          "自化禄同外宫档 / 自化忌同外宫档）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
