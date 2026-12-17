#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build calibration charts from sample-chart.json.

三张盘，各有各的用处：

- community-high / community-low：F1 高/低对照（照着 F1 值手工搭的四化，回归用）
- community-selfsihua：**四化层自洽版**，且关系宫内有自化——用来量「自化在 F1 里算不算、算多重」

第四化层自洽（community-selfsihua）的含义
------------------------------------------
本盘与演示盘同生辰（1990-05-15 辰时），但四化层按干支重推了一遍：

- 生年四化：按**年干**（1990 → 庚）推，落到盘上对应的星
- 自化：按各宫**宫干**推——宫干四化落在本宫内的星即自化
- 大限四化：按**大限宫干**推（演示盘本来就一致，本盘只做核对不改）

演示盘的生年四化（文昌科/武曲权/廉贞忌/太阴禄）是为演示 F1 手搭的，与年干庚对不上
（庚年应是 太阳禄/武曲权/太阴科/天同忌）。本盘把那层修正过来。

边界（本盘不是排盘，是器材）
----------------------------
星曜落位与宫干沿用演示盘自带值（上游引擎 ziwei-doushu 本机不可用，无法重排），
故本盘只保证「四化层自洽」，不保证落位层自洽。它与演示盘同生辰不同四化，
所以只能待在校准器材目录里（C1 生盘独立 / C2 器材目录规则会拦住它进公开站点）。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
from hypergraph.constants import SI_HUA_TABLE  # noqa: E402

SAMPLE = ROOT / "fixtures" / "sample-chart.json"
OUT_DIR = ROOT / "fixtures" / "calibration"

# SI_HUA_TABLE 的元组顺序：禄 权 科 忌
OPS = ("禄", "权", "科", "忌")


def palace_map(chart: dict) -> dict[str, dict]:
    return {p["name"]: p for p in chart["palaces"]}


def clear_sihua(palace: dict) -> None:
    for s in palace.get("stars") or []:
        if "siHua" in s:
            s["siHua"] = None
    palace["selfSihua"] = []


def set_star_sihua(palace: dict, star_name: str, sihua: str | None) -> None:
    for s in palace.get("stars") or []:
        if s.get("name") == star_name:
            s["siHua"] = sihua
            return
    # append a marker star if missing
    palace.setdefault("stars", []).append(
        {
            "name": star_name,
            "type": "main",
            "brightness": "bright",
            "brightnessRaw": "旺",
            "siHua": sihua,
        }
    )


def make_high(base: dict) -> dict:
    chart = copy.deepcopy(base)
    chart["birthInfo"] = {
        **chart.get("birthInfo", {}),
        "note": "calibration:high-community",
    }
    pm = palace_map(chart)
    for name in ("交友", "夫妻", "迁移"):
        if name in pm:
            clear_sihua(pm[name])
            pm[name]["isEmpty"] = False
    # positive flow into community
    set_star_sihua(pm["交友"], "贪狼", "禄")
    set_star_sihua(pm["夫妻"], "巨门", "科")
    set_star_sihua(pm["迁移"], "破军", "权")
    # move 忌 off community if present
    if "廉贞" in [s.get("name") for s in pm["迁移"].get("stars") or []]:
        set_star_sihua(pm["迁移"], "廉贞", None)
    # park 忌 on 疾厄 instead
    if "疾厄" in pm:
        set_star_sihua(pm["疾厄"], "太阳", "忌")
    return chart


def make_low(base: dict) -> dict:
    chart = copy.deepcopy(base)
    chart["birthInfo"] = {
        **chart.get("birthInfo", {}),
        "note": "calibration:low-community",
    }
    pm = palace_map(chart)
    for name in ("交友", "夫妻", "迁移"):
        if name in pm:
            clear_sihua(pm[name])
    set_star_sihua(pm["交友"], "贪狼", "忌")
    set_star_sihua(pm["迁移"], "廉贞", "忌")
    set_star_sihua(pm["迁移"], "破军", None)
    # empty 夫妻 with borrow friction
    pm["夫妻"]["isEmpty"] = True
    pm["夫妻"]["stars"] = []
    pm["夫妻"]["borrowedFromBranch"] = pm["兄弟"]["branch"]
    pm["夫妻"]["borrowedStars"] = ["天相"]
    # strip positive community feeders from 财帛禄 if it spills via sanfang — keep natal 禄 but away is ok
    return chart


def year_stem_index(year: int) -> int:
    """年干序号：0=甲 … 9=癸。与 chart2hypergraph.year_stem_index 同式。"""
    return ((int(year) - 4) % 10 + 10) % 10


def sihua_by_stem(stem_index) -> dict[str, str]:
    """天干序号 → {禄/权/科/忌: 星名}。无此天干（宫干占位 10/11）则空。"""
    if stem_index is None:
        return {}
    arr = SI_HUA_TABLE.get(int(stem_index))
    if not arr:
        return {}
    return dict(zip(OPS, arr))


def apply_natal_sihua(chart: dict) -> None:
    """生年四化按年干重推：清掉全部旧四化，再按年干落到对应星上。"""
    stem = year_stem_index(chart["birthInfo"]["year"])
    by_star = {star: op for op, star in sihua_by_stem(stem).items()}
    for palace in chart["palaces"]:
        for star in palace.get("stars") or []:
            star["siHua"] = by_star.get(star.get("name"))
        palace["selfSihua"] = []


def apply_self_sihua(chart: dict) -> list[str]:
    """自化按宫干重推：宫干四化落在本宫内的星即自化。返回自化标记清单。"""
    marks: list[str] = []
    for palace in chart["palaces"]:
        by_star = {star: op for op, star in sihua_by_stem(palace.get("stem")).items()}
        found = []
        for star in palace.get("stars") or []:
            op = by_star.get(star.get("name"))
            if op:
                found.append({"starName": star["name"], "siHua": op})
        palace["selfSihua"] = found
        for mark in found:
            marks.append("{}:{}:{}".format(palace["name"], mark["starName"], mark["siHua"]))
    return marks


def check_daxian_sihua(chart: dict) -> list[str]:
    """核对大限四化与大限宫干是否一致（不一致就报出来，别悄悄放过）。"""
    problems = []
    for index, dx in enumerate(chart.get("daXians") or []):
        expect = sihua_by_stem(dx.get("stemIndex"))
        got = dx.get("siHua") or {}
        actual = {"禄": got.get("lu"), "权": got.get("quan"), "科": got.get("ke"), "忌": got.get("ji")}
        if expect and actual != expect:
            problems.append("大限{} 宫干{} 期望{} 实际{}".format(index, dx.get("stemIndex"), expect, actual))
    return problems


def make_selfsihua(base: dict) -> tuple[dict, list[str]]:
    chart = copy.deepcopy(base)
    chart["birthInfo"] = {
        **chart.get("birthInfo", {}),
        "name": "fixture-selfsihua",
        "note": "calibration:selfsihua-community",
    }
    apply_natal_sihua(chart)
    marks = apply_self_sihua(chart)
    problems = check_daxian_sihua(chart)
    if problems:
        raise SystemExit("大限四化与大限宫干对不上：{}".format("；".join(problems)))
    return chart, marks


def main() -> int:
    base = json.loads(SAMPLE.read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    high = make_high(base)
    low = make_low(base)
    selfsihua, marks = make_selfsihua(base)
    (OUT_DIR / "community-high.json").write_text(
        json.dumps(high, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "community-low.json").write_text(
        json.dumps(low, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (OUT_DIR / "community-selfsihua.json").write_text(
        json.dumps(selfsihua, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("wrote", OUT_DIR / "community-high.json")
    print("wrote", OUT_DIR / "community-low.json")
    print("wrote", OUT_DIR / "community-selfsihua.json")
    print("  自化标记（宫:星:四化）：", "、".join(marks))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
