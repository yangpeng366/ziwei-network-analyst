#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""F2 口径语义验：受控扰动，把 `docs/core-factors.md` 的 F2 口径逐句变成可执行断言。

F2 口径（core-factors.md 四因子表「盘上取什么」一列）：
  主星 `state × degree`，忌/权加权
输出说什么：
  哪 2～3 颗星在扛系统；倒哪颗会雪崩

此前 F1/F3 有了受控扰动语义验，F2 一条没有：口径行里的 `state × degree`、忌/权加权、
top3 集中度，全靠读代码才知道。本脚本拿 `fixtures/sample-chart.json`，一次只改一处
（某颗星的 `siHua` / `brightnessRaw`），量 F2 与 keystone 分数的实际响应。

六组断言
--------
1. state × degree —— 每颗 keystone 的 score == state × degree（未加权时逐颗对得上）；
   degree 就是「该星被多少条 hyperedge 碰到」
2. 忌/权加权     —— 同一颗星挂 忌 ×1.35 / 权 ×1.15；禄、科不加权（×1.0）
3. 加权抬位     —— 一颗星挂上忌能从第 4 名顶到头名（「哪 2～3 颗星在扛」被加权改写）
4. top3 集中度  —— F2 = 0.35 + 0.65 × top3 分数 / top5 分数；top 就是 keystones 前三
5. state 改了就按比例变 —— 改亮度 → state 变 → 分数按 state 的倍率变
6. reading 阈值 —— ≥0.7 负荷集中，否则 负荷较分散
7. 辅星也参与排名 —— 口径「主星」已改「星曜」（所有 kind=star，含 lucky 辅星）：辅星挂忌能进 keystones

已知边界（只记录，不锁死）
--------------------------
口径写「主星」；实现是对**所有** kind=star 的节点排名（含 `type=lucky` 的辅星）。
本盘前 5 无 lucky 星（第 6 名文昌 2.55 才差 0.45）；实测把文昌挂忌 → 3.4425，进第 5。
要改成「只排主星」会动 F2 分数（本盘没差别，别盘可能有）——本轮只记录，不锁死。

用法：
  python scripts/test-f2-semantics.py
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

EPS = 1e-9
TOL = 5e-4  # score 在产物里 round(…, 4)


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


def f2_of(payload: dict) -> float:
    return float(payload["factors"]["factors"]["F2_keystone"]["score"])


def keystones(payload: dict) -> list[dict]:
    return payload["metrics"].get("keystones") or []


def by_id(payload: dict, kid: str) -> dict | None:
    for k in keystones(payload):
        if k.get("id") == kid:
            return k
    return None


def set_sihua(chart: dict, palace_name: str, star_name: str, op: str | None) -> dict:
    out = copy.deepcopy(chart)
    for p in out["palaces"]:
        if p["name"] == palace_name:
            for s in p.get("stars") or []:
                if s.get("name") == star_name:
                    s["siHua"] = op
                    return out
    raise KeyError((palace_name, star_name))


def set_brightness(chart: dict, palace_name: str, star_name: str, raw: str) -> dict:
    out = copy.deepcopy(chart)
    for p in out["palaces"]:
        if p["name"] == palace_name:
            for s in p.get("stars") or []:
                if s.get("name") == star_name:
                    s["brightnessRaw"] = raw
                    return out
    raise KeyError((palace_name, star_name))


def degree_from_hypergraph(payload: dict, star_id: str) -> int:
    """实现自己产出的 hyperedge 里，这条星被多少条边碰到。"""
    return sum(1 for e in payload["hypergraph"]["hyperedges"] if star_id in (e.get("nodes") or []))


def main() -> int:
    _force_utf8_stdout()
    chart = json.loads(BASE_CHART.read_text(encoding="utf-8"))
    base = run_conversion(chart)
    base_f2 = f2_of(base)
    ks = keystones(base)

    failures: list[str] = []

    def want(ok: bool, message: str) -> None:
        if not ok:
            failures.append(message)

    if len(ks) < 5:
        print("FAIL：keystones 不足 5 颗（{}），F2 语义验无从下手".format(len(ks)))
        return 1

    print("演示盘 F2 基线 = {:.4f}（{}）".format(
        base_f2, base["factors"]["factors"]["F2_keystone"]["reading"]))
    print("  keystones：" + "、".join(
        "{}({})={}".format(k["name"], k.get("palace"), k["score"]) for k in ks))

    # ---- 1. state × degree ----
    bad = []
    for k in ks:
        mul = 1.35 if k.get("sihua") == "忌" else (1.15 if k.get("sihua") == "权" else 1.0)
        expect = float(k.get("state", 0)) * float(k.get("degree", 0)) * mul
        if abs(float(k.get("score", 0)) - expect) > TOL:
            bad.append("{}: score={} vs state×degree×{}={:.4f}".format(
                k.get("name"), k.get("score"), mul, expect))
        d = degree_from_hypergraph(base, k.get("id"))
        if d != k.get("degree"):
            bad.append("{}: degree={} 但 hyperedge 里被 {} 条边碰到".format(k.get("name"), k.get("degree"), d))
    print("  state×degree：{} 颗 keystone 逐颗对账{}".format(len(ks), " OK" if not bad else " FAIL"))
    want(not bad, "score 应等于 state × degree（未加权者）或加权后的值：{}".format("；".join(bad[:4])))

    # ---- 2. 忌/权加权（同一颗星，只改 siHua） ----
    probe = next((k for k in ks[3:] if not k.get("sihua")), None)
    if probe is None:
        print("FAIL：找不到无四化的中游 keystone 做探针")
        return 1
    pid = probe["id"]
    probe_palace, probe_name = probe.get("palace"), probe.get("name")
    print("  探针：{}@{}（原 score {}）".format(probe_name, probe_palace, probe.get("score")))
    scores = {}
    for op in ("禄", "科", "权", "忌"):
        kk = by_id(run_conversion(set_sihua(chart, probe_palace, probe_name, op)), pid)
        scores[op] = None if kk is None else float(kk["score"])
    print("  加权响应：禄={} 科={} 权={} 忌={}".format(
        scores["禄"], scores["科"], scores["权"], scores["忌"]))
    if any(v is None for v in scores.values()):
        print("FAIL：挂四化后探针掉出 keystones，读不到分数")
        return 1
    want(abs(scores["权"] / scores["禄"] - 1.15) < 1e-6,
         "权 应是 禄 的 1.15 倍（口径：忌/权加权），实测 {:.4f} vs {:.4f}".format(scores["权"], scores["禄"]))
    want(abs(scores["忌"] / scores["禄"] - 1.35) < 1e-6,
         "忌 应是 禄 的 1.35 倍（口径：忌/权加权），实测 {:.4f} vs {:.4f}".format(scores["忌"], scores["禄"]))
    want(abs(scores["科"] - scores["禄"]) < 1e-6,
         "科 不该加权：应与 禄 同分（只 忌/权 加权），实测 科={:.4f} 禄={:.4f}".format(
             scores["科"], scores["禄"]))
    # 禄/科 的无权分 = state × 新 degree（挂一条四化边 → degree +1）
    lu_k = by_id(run_conversion(set_sihua(chart, probe_palace, probe_name, "禄")), pid)
    want(abs(scores["禄"] - float(lu_k["state"]) * float(lu_k["degree"])) < TOL,
         "禄 这一档应是纯 state×degree（不加权）：{:.4f} vs {:.4f}".format(
             scores["禄"], float(lu_k["state"]) * float(lu_k["degree"])))

    # ---- 3. 加权抬位 ----
    jip = run_conversion(set_sihua(chart, probe_palace, probe_name, "忌"))
    top_ji = (jip["factors"]["factors"]["F2_keystone"].get("top") or [{}])[0]
    print("  挂忌后头名：{}@{} score={}".format(top_ji.get("name"), top_ji.get("palace"), top_ji.get("score")))
    want(top_ji.get("id") == pid,
         "给中游星挂忌应把它顶成头名（口径：忌/权加权 → 哪 2～3 颗星在扛），实测头名 {!r}".format(top_ji.get("id")))

    # ---- 4. top3 集中度 ----
    f2_block = base["factors"]["factors"]["F2_keystone"]
    top = f2_block.get("top") or []
    want([k.get("id") for k in top] == [k.get("id") for k in ks[:3]],
         "F2 的 top 应就是 keystones 的前三（口径：哪 2～3 颗星在扛系统）")
    want(all(float(top[i]["score"]) >= float(top[i + 1]["score"]) for i in range(len(top) - 1)),
         "top 应按分数降序")
    s3 = sum(float(k["score"]) for k in ks[:3])
    s5 = sum(float(k["score"]) for k in ks[:5]) or 1.0
    expect_f2 = round(0.35 + 0.65 * s3 / s5, 4)
    print("  top3/top5 = {:.4f}/{:.4f} → 0.35+0.65×占比 = {:.4f}（实得 {:.4f}）".format(s3, s5, expect_f2, base_f2))
    want(abs(base_f2 - expect_f2) <= TOL,
         "F2 应等于 0.35 + 0.65 × top3/top5 集中度，实测 {:.4f} vs {:.4f}".format(base_f2, expect_f2))

    # ---- 5. state 改 → 分数按 state 倍率变 ----
    up = by_id(run_conversion(set_brightness(chart, probe_palace, probe_name, "庙")), pid)
    if up is None:
        print("FAIL：改亮度后探针掉出 keystones，读不到分数")
        return 1
    ratio = float(up["score"]) / float(probe["score"])
    want(abs(ratio - 1.0 / 0.85) < 1e-6,
         "亮度 旺(0.85)→庙(1.0) 应让 score 按 state 倍率变（1/0.85），实测 ratio={:.4f}".format(ratio))
    down = run_conversion(set_brightness(chart, "田宅", "紫微", "陷"))
    gone = by_id(down, "star:紫微@2")
    want(gone is None,
         "把 紫微@田宅 的亮度改 陷(state 0.1) 应让它掉出 keystones（state 是乘数），实测仍在 {}".format(
             None if gone is None else gone.get("score")))

    # ---- 6. reading 阈值 ----
    reading = f2_block.get("reading")
    want(reading == ("负荷集中" if base_f2 >= 0.7 else "负荷较分散"),
         "F2 读法阈值：≥0.7 负荷集中，否则 负荷较分散；实得 score={} reading={!r}".format(base_f2, reading))

    # ---- 7. 辅星也参与排名（2026-12-20 口径收窄：「主星」→「星曜」） ----
    star_nodes = [n for n in base["hypergraph"]["nodes"] if n["kind"] == "star"]
    lucky_players = [n for n in star_nodes if n.get("type") != "major"]
    lucky_hit = None
    for nn in lucky_players:
        p7 = run_conversion(set_sihua(chart, nn.get("palace"), nn["name"], "忌"))
        if nn["name"] in [k["name"] for k in keystones(p7)]:
            lucky_hit = nn["name"]
            break
    want(lucky_hit is not None,
         "口径写「星曜」（所有 kind=star，含辅星）：把辅星挂忌应能进 keystones，实测一颗也没进")
    if lucky_hit:
        print("  辅星参与排名：{} 挂忌 → 进 keystones".format(lucky_hit))

    if failures:
        print("F2 SEMANTICS FAIL：{} 条不符".format(len(failures)))
        for item in failures:
            print("  - " + item)
        return 1
    print("F2 SEMANTICS PASS：7 项（state×degree / 忌权加权 / 加权抬位 / top3 集中度 / state 倍率 / reading 阈值 / 辅星亦参与）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
