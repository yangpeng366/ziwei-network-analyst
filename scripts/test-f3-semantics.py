#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""F3 口径语义验：受控扰动，把 `docs/core-factors.md` 的 F3 口径逐句变成可执行断言。

为什么要有这条
--------------
`scripts/test-f1-regression.py` 只验「合成三盘 F1 有序」。F3 到本轮为止**连序关系都没验过**，
更没人盯语义：若哪天有人把「忌 = 关键失效算子」改成「权也算失效」，或把
「只认本命 + 当前大限 + 流年活跃层」放宽到历史大限，F3 会照样出数、照样画进提示词。

本脚本改用**受控扰动**：拿仓内演示盘 `fixtures/sample-chart.json`，一次只改一处
（某颗星的 `siHua`、某宫的 `selfSihua`、某个大限层的四化槽），量 F3 的实际响应。

覆盖范围（对应 `docs/core-factors.md` 的 F3 行与全局活跃层口径）
----------------------------------------------------------------
1. 忌 = 关键失效算子  -> 禄/科/权对 F3 **精确零影响**；忌才抬 F3
2. 本命层 忌 重于 时序层 忌 -> 受控对照：同一条忌、同一组覆盖宫，只差层，本命更重
3. 只认活跃层        -> 历史大限（及未来大限）的忌对 F3 **精确零影响**；当前大限的忌算数
4. 忌覆盖宫与三方路径 -> 覆盖集 = 源星宫 + 三方 + 对宫；这些宫压力上升，其余不变
5. 忌/自化忌          -> 自化忌与生年忌同档计入；自化禄对 F3 零影响
6. 关系宫热点加成     -> 关系宫进 top4 热点时额外加成（关系网断裂更值得说）

分类与覆盖集都不靠手写盘位规则，而是读**实现自己产出的 hyperedge**：
看这条边打到了哪些宫、坐在哪 —— 布局口径变了分类自动跟着改。

用法：
  python scripts/test-f3-semantics.py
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

# 关系宫集合：与实现同源（packages/hypergraph/chart2hypergraph.py 的 COMMUNITY_PALACES）。
COMMUNITY_NAMES = {"交友", "夫妻", "迁移", "仆役", "奴仆", "仆役宫"}
EPS = 1e-9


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


def f3_of(payload: dict) -> float:
    return float(payload["factors"]["factors"]["F3_fragility"]["score"])


def node_names(payload: dict) -> dict[str, str]:
    return {n["id"]: n.get("name") for n in payload["hypergraph"]["nodes"]}


def edge_by_id(payload: dict, edge_id: str) -> dict | None:
    for e in payload["hypergraph"]["hyperedges"]:
        if e.get("id") == edge_id:
            return e
    return None


def covered_palaces(payload: dict, edge_id: str) -> set[str]:
    """一条边覆盖到的宫名（读实现自己产出的节点，不手写盘位）。"""
    edge = edge_by_id(payload, edge_id)
    if edge is None:
        return set()
    names = node_names(payload)
    return {names[nid] for nid in (edge.get("nodes") or []) if nid.startswith("palace:")}


def pressures(payload: dict) -> dict[str, float]:
    """宫 -> 忌压（读 metrics 的 ji_fragility）。"""
    return {x["palace"]: float(x["ji_pressure"])
            for x in (payload["metrics"].get("ji_fragility") or [])}


def ji_edge_count(payload: dict, layer_pred) -> int:
    return sum(1 for e in payload["hypergraph"]["hyperedges"]
               if e.get("operator") == "忌" and layer_pred(e.get("layer")))


def star_palace(chart: dict, palace_name: str, star_name: str) -> dict:
    for p in chart["palaces"]:
        if p["name"] == palace_name:
            for s in p.get("stars") or []:
                if s.get("name") == star_name:
                    return s
    raise KeyError("演示盘里没有 {} 的 {}".format(palace_name, star_name))


def set_sihua(chart: dict, palace_name: str, star_name: str, op: str | None) -> dict:
    """只改一颗星的一个字段（siHua）。"""
    out = copy.deepcopy(chart)
    star_palace(out, palace_name, star_name)["siHua"] = op
    return out


def add_selfsihua(chart: dict, palace_name: str, star_name: str, op: str) -> dict:
    """给某宫加一条自化标记。"""
    out = copy.deepcopy(chart)
    for p in out["palaces"]:
        if p["name"] == palace_name:
            p.setdefault("selfSihua", []).append({"starName": star_name, "siHua": op})
            return out
    raise KeyError(palace_name)


def set_daxian_ji(chart: dict, index: int, star_name: str) -> dict:
    """改某个大限层的忌槽。star_name 传空串 = 该层没有忌边。"""
    out = copy.deepcopy(chart)
    si = dict(out["daXians"][index].get("siHua") or {})
    si["ji"] = star_name
    out["daXians"][index]["siHua"] = si
    return out


def clear_all_ji(chart: dict) -> dict:
    """把盘上所有能压到 F3 的忌清空（生年忌 + 当前大限忌 + 流年层）。

    流年层由「年干」推出，盘上改不掉；把 currentAge 摘掉即可让该层不生成。
    """
    out = copy.deepcopy(chart)
    for p in out["palaces"]:
        for s in p.get("stars") or []:
            if s.get("siHua") == "忌":
                s["siHua"] = None
    out["currentAge"] = None
    current = out.get("currentDaXianIndex")
    if isinstance(current, int):
        out = set_daxian_ji(out, current, "")
    return out


def main() -> int:
    _force_utf8_stdout()
    chart = json.loads(BASE_CHART.read_text(encoding="utf-8"))
    base = run_conversion(chart)
    base_f3 = f3_of(base)
    base_press = pressures(base)
    current_dx = chart.get("currentDaXianIndex")
    if not isinstance(current_dx, int):
        print("FAIL：演示盘没有 currentDaXianIndex，时序层对照无从下手")
        return 1

    failures: list[str] = []

    def want(ok: bool, message: str) -> None:
        if not ok:
            failures.append(message)

    print("演示盘 F3 基线 = {:.4f}".format(base_f3))
    print("  基线忌压：" + "、".join(
        "{}={:.4f}".format(k, v) for k, v in base_press.items()))

    # ---- 1. 忌 = 关键失效算子；禄/科/权对 F3 精确零影响 ----
    # 探针从「当前大限那个宫」里挑一颗无四化的星——只有它的三方四正恰等于大限组，
    # 下面第 2 组「同一覆盖宫组、只差层」的受控对照才成立（不写死宫名，换盘也能跑）。
    dx_branch = chart["daXians"][current_dx].get("palaceBranch")
    probe_palace = next(p["name"] for p in chart["palaces"] if int(p["branch"]) == int(dx_branch))
    probe_star = next(s["name"] for s in next(p for p in chart["palaces"] if p["name"] == probe_palace).get("stars", []) if not s.get("siHua"))
    print("  探针：{}@{}".format(probe_star, probe_palace))
    d_ji = f3_of(run_conversion(set_sihua(chart, probe_palace, probe_star, "忌"))) - base_f3
    zero_ops = {}
    for op in ("禄", "科", "权"):
        zero_ops[op] = f3_of(run_conversion(set_sihua(chart, probe_palace, probe_star, op))) - base_f3
    print("  忌 +{:.5f} / 禄 {:+.5f} / 科 {:+.5f} / 权 {:+.5f}".format(
        d_ji, zero_ops["禄"], zero_ops["科"], zero_ops["权"]))
    want(d_ji > 0.01,
         "一颗星挂上忌应明显抬 F3（口径：忌 = 关键失效算子），实测 delta={:+.5f}".format(d_ji))
    for op, delta in zero_ops.items():
        want(abs(delta) < EPS,
             "禄/科/权不该抬 F3（口径：只有忌是失效算子），实测 {} delta={:+.8f}".format(op, delta))

    # ---- 2. 本命层 忌 重于 时序层 忌（同一覆盖宫组，只差层） ----
    # 基线用「全忌清空」盘（0.12）：没有既存忌压/社区加成干扰，两条边只差一层。
    z_chart = clear_all_ji(chart)
    z_f3 = f3_of(run_conversion(z_chart))
    n_chart = set_sihua(z_chart, probe_palace, probe_star, "忌")   # 本命层挂忌
    t_chart = set_daxian_ji(z_chart, current_dx, "贪狼")           # 时序层挂忌
    n_payload, t_payload = run_conversion(n_chart), run_conversion(t_chart)
    n_f3, t_f3 = f3_of(n_payload), f3_of(t_payload)
    # 覆盖集从实现产出的边读：本命边 id 带宫支，时序边 id 带大限层
    n_edge = next(e for e in n_payload["hypergraph"]["hyperedges"]
                  if e.get("kind") == "sihua_flow" and e.get("operator") == "忌"
                  and e.get("id", "").endswith("@{}".format(
                      _branch_of(chart, probe_palace))))
    t_edge = next(e for e in t_payload["hypergraph"]["hyperedges"]
                  if e.get("kind") == "daxian_sihua" and e.get("operator") == "忌"
                  and e.get("layer") == "daxian:{}".format(current_dx))
    n_cover = covered_palaces(n_payload, n_edge["id"])
    t_cover = covered_palaces(t_payload, t_edge["id"])
    print("  受控对照：本命忌 Δ={:+.5f} / 时序忌 Δ={:+.5f}（覆盖宫组相同：{}）".format(
        n_f3 - z_f3, t_f3 - z_f3, "、".join(sorted(n_cover))))
    want(n_cover == t_cover and len(n_cover) == 4,
         "受控对照的前提没成立：两条边的覆盖宫组应相同（各 4 宫），实测 本命{} vs 时序{}"
         .format(sorted(n_cover), sorted(t_cover)))
    want(n_f3 - z_f3 > t_f3 - z_f3 > 0,
         "同一条忌、同一组覆盖宫，挂本命层应比挂时序层抬得更多（口径：本命 忌 weighs more），"
         "实测 本命 Δ={:+.5f} vs 时序 Δ={:+.5f}".format(n_f3 - z_f3, t_f3 - z_f3))

    # ---- 3. 只认活跃层：历史/未来大限的忌不进打分 ----
    inactive_deltas = {}
    for index in range(len(chart["daXians"])):
        if index == current_dx:
            continue
        payload = run_conversion(set_daxian_ji(chart, index, ""))
        inactive_deltas[index] = f3_of(payload) - base_f3
        want(abs(inactive_deltas[index]) < EPS,
             "非活跃大限层（第 {} 层）的忌不该进 F3 打分（口径：历史大限留在超图里做时间线），"
             "实测 delta={:+.8f}".format(index, inactive_deltas[index]))
    active_delta = f3_of(run_conversion(set_daxian_ji(chart, current_dx, ""))) - base_f3
    print("  活跃层对照：当前大限忌清空 Δ={:+.5f}；非活跃层忌清空 Δ={}".format(
        active_delta, {k: round(v, 8) for k, v in inactive_deltas.items()}))
    want(active_delta < -0.01,
         "当前大限的忌应计入 F3（口径：只认本命 + 当前大限 + 流年活跃层），"
         "实测清空后 Δ={:+.5f}".format(active_delta))

    # ---- 4. 忌覆盖宫与三方路径 ----
    pert = run_conversion(set_sihua(chart, probe_palace, probe_star, "忌"))
    p_press = pressures(pert)
    covered = covered_palaces(pert, "sihua:忌:{}@{}".format(probe_star, _branch_of(chart, probe_palace)))
    branch = _branch_of(chart, probe_palace)
    expect = {branch, (branch + 6) % 12, (branch + 4) % 12, (branch + 8) % 12}
    got_branches = {_branch_of(chart, name) for name in covered}
    print("  忌覆盖宫：" + "、".join(sorted(covered)) + "（压力 " + "、".join(
        "{}={:.4f}".format(k, p_press.get(k, 0.0)) for k in sorted(covered)) + "）")
    want(got_branches == expect,
         "一条生年忌应覆盖源星宫 + 三方 + 对宫（各 4 宫），实测分支{} 期望{}"
         .format(sorted(got_branches), sorted(expect)))
    want(all(name in p_press for name in covered),
         "被忌覆盖的宫都该出现在忌压排序里（口径：忌/自化忌覆盖的宫与三方路径），实测缺 {}"
         .format(sorted(set(covered) - set(p_press))))
    for name, value in base_press.items():
        if name not in covered:
            want(abs(p_press.get(name, 0.0) - value) < EPS,
                 "未被这条忌覆盖的宫压力不该变：{} 基线{} 现{}".format(name, value, p_press.get(name)))
    for name in covered:
        want(abs(p_press.get(name, 0.0) - base_press.get(name, 0.0) - 1.0) < 1e-6,
             "被本命忌覆盖的宫压力应 +1.0（忌权 1.0 × 本命层权重 1.0），实测 {} 基线{} 现{}"
             .format(name, base_press.get(name), p_press.get(name)))

    # ---- 5. 自化忌计入 F3；自化禄对 F3 零影响 ----
    d_self_ji = f3_of(run_conversion(add_selfsihua(chart, "交友", "贪狼", "忌"))) - base_f3
    d_self_lu = f3_of(run_conversion(add_selfsihua(chart, "交友", "贪狼", "禄"))) - base_f3
    d_natal_ji_same = f3_of(run_conversion(set_sihua(chart, "交友", "贪狼", "忌"))) - base_f3
    print("  自化忌 Δ={:+.5f} / 自化禄 Δ={:+.5f}".format(d_self_ji, d_self_lu))
    want(abs(d_self_ji - d_natal_ji_same) < 1e-6,
         "自化忌应与同星生年忌同档计入 F3（口径：忌/自化忌），实测 自化 Δ={:+.5f} vs 生年 Δ={:+.5f}"
         .format(d_self_ji, d_natal_ji_same))
    want(abs(d_self_lu) < EPS,
         "自化禄不该影响 F3（F3 只认忌），实测 delta={:+.8f}".format(d_self_lu))

    # ---- 6. 关系宫进 top4 热点有额外加成 ----
    b0_chart = clear_all_ji(chart)
    b0 = run_conversion(b0_chart)
    b0_f3 = f3_of(b0)
    a_payload = run_conversion(set_sihua(b0_chart, "交友", "贪狼", "忌"))
    b_payload = run_conversion(set_sihua(b0_chart, "田宅", "紫微", "忌"))
    a_f3, b_f3 = f3_of(a_payload), f3_of(b_payload)
    a_cover = {name for name in pressures(a_payload)}
    b_cover = {name for name in pressures(b_payload)}
    a_hit = bool(a_cover & COMMUNITY_NAMES)
    b_hit = bool(b_cover & COMMUNITY_NAMES)
    print("  关系宫热点：忌在关系宫 F3={:.4f}（命中 {}）/ 忌在别宫 F3={:.4f}（命中 {}）/ 差 {:+.5f}".format(
        a_f3, a_hit, b_f3, b_hit, a_f3 - b_f3))
    want(a_hit and not b_hit,
         "对照前提没成立：一侧该命中关系宫、另一侧不该，实测 关系宫侧={} 别宫侧={}"
         .format(a_hit, b_hit))
    want(len(a_cover) == len(b_cover) == 4,
         "对照前提没成立：两侧覆盖宫数应相同（各 4 宫），实测 {} vs {}".format(
             len(a_cover), len(b_cover)))
    want(a_f3 - b_f3 > 0.05,
         "关系宫进 top4 忌压热点应有额外加成（关系网断裂比别处断裂更值得说），实测差 {:+.5f}"
         .format(a_f3 - b_f3))
    want(abs(b0_f3 - 0.12) < 1e-6,
         "清空所有忌后 F3 应落到基线 0.12（无脆弱源），实测 {:.4f}".format(b0_f3))

    if failures:
        print("F3 SEMANTICS FAIL：{} 条不符".format(len(failures)))
        for item in failures:
            print("  - " + item)
        return 1
    print("F3 SEMANTICS PASS：6 项（只有忌算数 / 本命重于时序 / 非活跃层零影响 / "
          "覆盖三方四正 / 自化忌计入 / 关系宫热点加成）")
    return 0


def _branch_of(chart: dict, palace_name: str) -> int:
    for p in chart["palaces"]:
        if p["name"] == palace_name:
            return int(p["branch"])
    raise KeyError(palace_name)


if __name__ == "__main__":
    raise SystemExit(main())
