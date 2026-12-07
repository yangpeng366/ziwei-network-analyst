#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成静态站数据：docs/data/charts.js（双击 index.html 亦可运行，无需服务器）。

同一份数据也用于本地演示与 GitHub Pages，因此生成必须可复现：
- 浮点统一四舍五入到 4 位
- 固定 LF 换行

缺盘纪律（曾经是静默 skip，站点少盘也照样 OK，谁都不知道）：
- required=True：仓内必需的 fixture。缺 → 抛 MissingFixtureError / CLI 退出 1，且不写 charts.js
- required=False：本地私有 fixture（fixtures/real-1990/ 被 .gitignore 排除，CI 上必然没有）。
  缺 → 显式 WARN 并写进产物顶层 missing_charts，让「站点少了哪张盘」变成可 diff 的事实，而不是沉默
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, NamedTuple, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
from plain_reading.explain import explain_payload  # noqa: E402
from matter_query.map import MATTER_CATALOG, TIME_KEYWORDS, FALLBACK_HINT  # noqa: E402
from matter_query.facts import build_facts, twelve_palaces  # noqa: E402
from matter_query.prompt_pack import render_facts_text  # noqa: E402
from timeline.sweep import sweep_payload, chart_for_year  # noqa: E402
from hypergraph.chart2hypergraph import build_hypergraph, compute_core_factors, compute_metrics  # noqa: E402

OUT = ROOT / "docs" / "data" / "charts.js"

class ChartSpec(NamedTuple):
    """一张要进站点的盘。required 决定缺盘时是打红还是只告警（见模块 docstring）。"""

    id: str
    label: str
    path: Path
    required: bool = True
    note: str = ""


# 演示盘列表：样例盘（仓内必需）+ 两个真实 1990 生盘（本地私有，gitignore，CI 上没有）
CHARTS: list[ChartSpec] = [
    ChartSpec("sample", "演示盘（1990-05-15 辰时）", ROOT / "fixtures" / "sample-chart.json"),
    ChartSpec(
        "real-a",
        "真实盘 A（1990-01-01 子时）",
        ROOT / "fixtures" / "real-1990" / "1990-01-01-0-male.json",
        required=False,
        note="真实生盘，fixtures/real-1990/ 不入仓，仅本地构建可见",
    ),
    ChartSpec(
        "real-b",
        "真实盘 B（1990-09-20 巳时）",
        ROOT / "fixtures" / "real-1990" / "1990-09-20-6-male.json",
        required=False,
        note="真实生盘，fixtures/real-1990/ 不入仓，仅本地构建可见",
    ),
]
SWEEP_FROM, SWEEP_TO = 2015, 2050

MISSING_HINT = "修法：补齐 fixture；确要生成不完整站请显式加 --allow-missing"

# C1 生盘独立（docs/site-data.md「calibration 两盘是否入 CHARTS」）：这些字段相同就是同一张「生盘」。
# name/note 是标签，longitude 随 city 走，都不参与判重——只认读者在页面上看到的那几个生辰字段。
BIRTH_KEY_FIELDS = ("year", "month", "day", "hour", "gender", "city")
DUPLICATE_BIRTH_HINT = (
    "修法：给盘换一张独立生辰的 fixture，或从 CHARTS 移除；"
    "确要生成「同生辰多盘」请显式加 --allow-duplicate-birth（会 WARN）"
)

# C3 公开可暴露（docs/site-data.md「准入判据」）：charts.js 进公开仓与 GitHub Pages，写进去即永久公开。
# 公开产物里的 birth 只准有这几个生辰字段；note / name / longitude / calibration:* 这类内部标签
# 一旦漏进产物，就等于把量具当展品、把别人的真实姓名带上公开页。
PUBLIC_BIRTH_FIELDS = BIRTH_KEY_FIELDS
INTERNAL_MARK_PREFIXES = ("calibration:", "note:", "internal:", "private:")
INTERNAL_MARK_HINT = (
    "修法：产物 birth 只保留生辰字段（year/month/day/hour/gender/city），把 note/name/longitude 去掉；"
    "确要生成带内部标记的产物请显式加 --allow-internal-marks（会 WARN）"
)
# 真实生辰只准待在 gitignore 的本地私有盘里（required=False）：改成 required=True 就等于要求公开仓带上真生辰。
PRIVATE_FIXTURE_DIRS = ("fixtures/real-1990/",)
PRIVATE_BIRTH_HINT = (
    "修法：把私有盘的 required 改回 False（真实生辰不该进公开仓）；"
    "确要生成带真实生辰的产物请显式加 --allow-internal-marks（会 WARN，勿提交）"
)

# C2 站点叙事需要它（docs/site-data.md「准入判据」）：CHARTS 是给外人看的展品集合，不是回归器材柜。
# 展品必须有一句外人看得懂的称呼，且不能从器材目录里搬来充数。
EQUIPMENT_DIRS = ("fixtures/calibration/",)
INTERNAL_LABEL_WORDS = ("校准", "calibration", "回归", "器材", "内部", "selftest", "__")
CHART_NARRATIVE_HINT = (
    "修法：给这张盘换一句给外人看的 label，或把它放回 fixtures/calibration/ 当回归器材；"
    "确要生成请显式加 --allow-unnarrated（会 WARN）"
)

# 守门契约（scripts/check-rule-wiring.py 会验）：下面这些规则函数必须由生产入口真正调用，
# 且返回值要被消费。新增规则函数请一并写进这里，否则守门先红。
PRODUCTION_RULES = (
    "collect_missing",
    "check_narrative",
    "check_private_births",
    "find_duplicate_births",
    "find_fixture_marks",
    "find_internal_marks",
    "find_narrative_gaps",
    "find_private_but_required",
)


class MissingFixtureError(RuntimeError):
    """必需 fixture 缺失：拒绝生成，避免站点静默少盘。"""

    def __init__(self, specs: Sequence[ChartSpec]) -> None:
        self.specs = list(specs)
        super().__init__("缺少必需 fixture：" + "、".join(s.id for s in self.specs))


class DuplicateBirthError(RuntimeError):
    """产物内两张盘 birthInfo 相同（C1 生盘独立被破坏）：拒绝生成。

    站点按盘逐张展示，同生辰多盘会让读者以为「同一张盘算出不同结论」。
    """

    def __init__(self, groups: Sequence[tuple[tuple, list[str]]]) -> None:
        self.groups = [(tuple(key), list(ids)) for key, ids in groups]
        detail = "；".join(
            "{}（{}）".format("=".join(ids), format_birth_key(key)) for key, ids in self.groups
        )
        super().__init__("birthInfo 重复：" + detail)


class InternalMarkError(RuntimeError):
    """产物 birth 带内部标记或非公开字段（C3 公开可暴露被破坏）：拒绝生成。

    charts.js 是要进公开仓与 Pages 的生成物，内部标记写进去就收不回来了。
    """

    def __init__(self, marks: Sequence[tuple[str, str]]) -> None:
        self.marks = [(str(cid), str(detail)) for cid, detail in marks]
        detail = "；".join("{}（{}）".format(cid, d) for cid, d in self.marks)
        super().__init__("birth 含内部标记：" + detail)


class PrivateBirthError(RuntimeError):
    """C3 真实生辰口径被破坏：本地私有 fixture 被声明 required=True：拒绝生成。

    fixtures/real-1990/ 是 gitignore 的本地私有盘（真实生辰不进公开仓）。把它写成
    required=True，构建就会把真实生辰写进 charts.js 并随 Pages 公开出去。
    """

    def __init__(self, offenders: Sequence[tuple[str, str]]) -> None:
        self.offenders = [(str(cid), str(detail)) for cid, detail in offenders]
        detail = "；".join("{}（{}）".format(cid, d) for cid, d in self.offenders)
        super().__init__("私有 fixture 被声明 required=True：" + detail)


def birth_key(birth: dict | None) -> tuple:
    """生盘身份键：只取 BIRTH_KEY_FIELDS，缺字段按 None 处理（不算「不同」）。"""
    b = birth or {}
    return tuple(b.get(field) for field in BIRTH_KEY_FIELDS)


def format_birth_key(key: tuple) -> str:
    return " ".join(str(v) for v in key)


def find_duplicate_births(charts: Sequence[dict]) -> list[tuple[tuple, list[str]]]:
    """产物内 birthInfo 重复的盘组（C1）。入参是 payload['charts']，判其中的 birth 子字典。"""
    seen: dict[tuple, list[str]] = {}
    for chart in charts:
        seen.setdefault(birth_key(chart.get("birth")), []).append(str(chart.get("id") or "?"))
    return [(key, ids) for key, ids in seen.items() if len(ids) > 1]


class ChartNarrativeError(RuntimeError):
    """CHARTS 里的盘没有对外叙事（C2 站点叙事需要它被破坏）：拒绝生成。

    展品得有外人看得懂的称呼；从器材目录搬来的盘只是量具，不该占一个展位。
    """

    def __init__(self, gaps: Sequence[tuple[str, str]]) -> None:
        self.gaps = [(str(cid), str(detail)) for cid, detail in gaps]
        detail = "；".join("{}（{}）".format(cid, d) for cid, d in self.gaps)
        super().__init__("盘缺对外叙事：" + detail)


def find_internal_marks(charts: Sequence[dict]) -> list[tuple[str, str]]:
    """产物 charts 里 birth 越界的字段与内部标记值（C3）。返回 [(chart_id, 说明)]。

    判据：字段必须在 PUBLIC_BIRTH_FIELDS 白名单内；字符串值不得以 calibration:/note: 之类前缀开头。
    """
    marks: list[tuple[str, str]] = []
    for chart in charts:
        if not isinstance(chart, dict):
            continue
        cid = str(chart.get("id") or "?")
        if "birth" not in chart:
            continue
        birth = chart.get("birth")
        if not isinstance(birth, dict):
            marks.append((cid, "birth 不是对象"))
            continue
        for field in birth:
            if field not in PUBLIC_BIRTH_FIELDS:
                marks.append((cid, "多出非公开字段 {}".format(field)))
        for field, value in birth.items():
            if isinstance(value, str):
                low = value.strip().lower()
                if any(low.startswith(prefix) for prefix in INTERNAL_MARK_PREFIXES):
                    marks.append((cid, "{} 含内部标记 {!r}".format(field, value)))
    return marks


def _emit_or_raise(marks: Sequence[tuple[str, str]], allow_internal: bool = False, log: bool = True) -> None:
    if not marks:
        return
    if not allow_internal:
        raise InternalMarkError(marks)
    if log:
        print("WARN 产物 birth 含内部标记（--allow-internal-marks 放行，勿提交此产物）：", file=sys.stderr)
        for cid, detail in marks:
            print("  - {}（{}）".format(cid, detail), file=sys.stderr)


def check_public_births(charts: Sequence[dict], allow_internal: bool = False, log: bool = True) -> None:  # [test-only] 薄封装：判红由 find_internal_marks + _emit_or_raise 承担，二者生产可达
    """C3 断言：产物 birth 带内部标记 -> 抛 InternalMarkError；显式放行才 WARN。"""
    _emit_or_raise(find_internal_marks(charts), allow_internal=allow_internal, log=log)


def find_fixture_marks(specs: Sequence[ChartSpec] | None = None) -> list[tuple[str, str]]:
    """公开盘（required=True）fixture 自带的内部标记：note 字段 / calibration: 前缀值（C3 源侧）。

    产物侧白名单只能拦住已漏出的字段；这里拦的是一开始就不该喂给公开盘的 fixture。
    私有盘（required=False，gitignore）不在此列：那个目录本来就是回归器材。
    """
    marks: list[tuple[str, str]] = []
    for spec in (CHARTS if specs is None else specs):
        if not spec.required or not spec.path.exists():
            continue
        try:
            birth = json.loads(spec.path.read_text(encoding="utf-8")).get("birthInfo") or {}
        except (OSError, ValueError):
            continue
        if not isinstance(birth, dict):
            continue
        for field, value in birth.items():
            if field == "note":
                marks.append((spec.id, "fixture birthInfo 带 note={!r}".format(value)))
            elif isinstance(value, str) and value.strip().lower().startswith(INTERNAL_MARK_PREFIXES):
                marks.append((spec.id, "fixture birthInfo.{} 带内部标记 {!r}".format(field, value)))
    return marks


def find_private_but_required(charts: Sequence[ChartSpec] | None = None) -> list[str]:
    """C3 另一半（真实生辰）：本地私有 fixture 被改成 required=True 的盘 id 列表。"""
    specs = tuple(CHARTS if charts is None else charts)
    return [
        spec.id
        for spec in specs
        if spec.required and any(rel_path(spec.path).startswith(d) for d in PRIVATE_FIXTURE_DIRS)
    ]


def check_private_births(specs: Sequence[ChartSpec] | None = None,
                       allow_internal: bool = False, log: bool = True) -> None:
    """C3 真实生辰口径断言：私有 fixture 被声明 required=True -> 抛 PrivateBirthError。

    这条以前只有 --selftest 断言，生产构建根本不查（洞）：真生辰盘一被改成 required=True，
    本地构建就会把真实生辰写进 charts.js。显式放行才 WARN。
    """
    offenders = [
        (cid, "私有 fixture 被声明 required=True（公开仓会带上真实生辰）")
        for cid in find_private_but_required(specs)
    ]
    if not offenders:
        return
    if not allow_internal:
        raise PrivateBirthError(offenders)
    if log:
        print("WARN 私有 fixture 被声明 required=True（--allow-internal-marks 放行，勿提交此产物）：",
              file=sys.stderr)
        for cid, why in offenders:
            print("  - {}（{}）".format(cid, why), file=sys.stderr)


def find_narrative_gaps(specs: Sequence[ChartSpec] | None = None) -> list[tuple[str, str]]:
    """CHARTS 里每张盘的对外叙事缺口（C2）：label 空/含内部词，或 fixture 来自器材目录。"""
    gaps: list[tuple[str, str]] = []
    for spec in (CHARTS if specs is None else specs):
        label = (spec.label or "").strip()
        if not label:
            gaps.append((spec.id, "label 为空，读者不知道这张盘是什么"))
            continue
        low = label.lower()
        for word in INTERNAL_LABEL_WORDS:
            if word.lower() in low:
                gaps.append((spec.id, "label 含内部词 {!r}：{!r}".format(word, spec.label)))
                break
        rel = rel_path(spec.path)
        for equipment in EQUIPMENT_DIRS:
            if rel.startswith(equipment):
                gaps.append((spec.id, "fixture 来自回归器材目录 {}（量具不当展品）".format(equipment)))
                break
    return gaps


def check_narrative(specs: Sequence[ChartSpec] | None = None,
                    allow_unnarrated: bool = False, log: bool = True) -> None:
    """C2 断言：CHARTS 缺对外叙事 -> 抛 ChartNarrativeError；显式放行才 WARN。"""
    gaps = find_narrative_gaps(specs)
    if not gaps:
        return
    if not allow_unnarrated:
        raise ChartNarrativeError(gaps)
    if log:
        print("WARN 盘缺对外叙事（--allow-unnarrated 放行）：", file=sys.stderr)
        for cid, detail in gaps:
            print("  - {}（{}）".format(cid, detail), file=sys.stderr)


def _force_utf8_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def rel_path(path: Path) -> str:
    """仓内相对路径（正斜杠）；仓外路径原样返回。产物里不留机器绝对路径。"""
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def collect_missing(
    charts: Sequence[ChartSpec] | None = None,
    exists=None,
) -> tuple[list[ChartSpec], list[ChartSpec]]:
    """(必需缺失, 本地私有缺失)。exists 可注入，便于自测不碰磁盘。"""
    specs = tuple(CHARTS if charts is None else charts)
    probe = (lambda p: Path(p).exists()) if exists is None else exists
    required, local = [], []
    for spec in specs:
        if probe(spec.path):
            continue
        (required if spec.required else local).append(spec)
    return required, local


def format_missing(specs: Sequence[ChartSpec]) -> str:
    return "\n".join("  - {}（{}）{}".format(s.id, rel_path(s.path), ("：" + s.note) if s.note else "") for s in specs)


def _round_floats(obj: Any) -> Any:
    """递归四舍五入浮点，保证跨 Python 版本一致。"""
    if isinstance(obj, float):
        return round(obj, 4)
    if isinstance(obj, dict):
        return {k: _round_floats(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round_floats(v) for v in obj]
    return obj


def build_payload(
    charts: Sequence[ChartSpec] | None = None,
    strict: bool = True,
    log: bool = True,
    allow_duplicates: bool = False,
    allow_internal: bool = False,
    allow_unnarrated: bool = False,
) -> dict:
    """生成站点数据。

    strict=True：必需 fixture 缺失直接抛 MissingFixtureError（默认，不写盘）。
    allow_duplicates=False：产物内 birthInfo 重复直接抛 DuplicateBirthError（C1 生盘独立）。
    allow_internal=False：产物 birth 带内部标记直接抛 InternalMarkError（C3 公开可暴露）。
    allow_unnarrated=False：CHARTS 缺对外叙事直接抛 ChartNarrativeError（C2 站点叙事需要它）。
    """
    specs = tuple(CHARTS if charts is None else charts)
    missing_required, missing_local = collect_missing(specs)
    if missing_required and strict:
        raise MissingFixtureError(missing_required)
    if log:
        if missing_required:
            print("WARN 缺必需 fixture（--allow-missing 放行，产物不完整）：", file=sys.stderr)
            print(format_missing(missing_required), file=sys.stderr)
        for spec in missing_local:
            print("WARN 缺本地私有 fixture：{}（{}）：已记入 missing_charts".format(
                spec.id, rel_path(spec.path)), file=sys.stderr)
    # [C3] 真实生辰口径：私有 fixture 被声明 required=True = 要求公开仓带上真实生辰。
    # 这条以前只有 --selftest 断言，生产构建根本不查——真生辰盘一被改成 required=True，
    # 本地构建就把真实生辰写进 charts.js 并随 Pages 公开出去。
    check_private_births(specs, allow_internal=allow_internal, log=log)
    missing_ids = {s.id for s in missing_required} | {s.id for s in missing_local}

    out_charts = []
    added: list[tuple[str, str]] = []
    fixture_marks: list[tuple[str, str]] = []
    for spec in specs:
        if spec.id in missing_ids:
            continue
        cid, label, path = spec.id, spec.label, spec.path
        chart = json.loads(path.read_text(encoding="utf-8"))
        birth = chart.get("birthInfo") or {}
        base = {
            "id": cid,
            "label": label,
            "birth": {
                "year": birth.get("year"),
                "month": birth.get("month"),
                "day": birth.get("day"),
                "hour": birth.get("hour"),
                "gender": birth.get("gender"),
                "city": birth.get("city"),
            },
            "daXian": [
                {
                    "startAge": dx.get("startAge"),
                    "endAge": dx.get("endAge"),
                    "palaceName": dx.get("palaceName"),
                }
                for dx in (chart.get("daXians") or [])
            ],
        }
        tl = sweep_payload(chart, SWEEP_FROM, SWEEP_TO)
        base["timeline"] = {
            "range": tl["range"],
            "rows": tl["rows"],
            "daxian_transitions": tl["daxian_transitions"],
            "transition_years": tl.get("transition_years") or [],
            "move_years": tl.get("move_years") or [],
            "hold_years": tl.get("hold_years") or [],
            "risk_years": tl.get("risk_years") or [],
            "summary": tl["summary"],
        }
        cur_year = int(birth.get("year") or 2000) + int(chart.get("currentAge") or 30) - 1
        c3 = chart_for_year(chart, cur_year)
        hg = build_hypergraph(c3)
        metrics = compute_metrics(hg)
        factors = compute_core_factors(hg, metrics)
        payload = {"hypergraph": hg, "metrics": metrics, "factors": factors}
        plain = explain_payload(payload)
        all_names = [row["name"] for row in twelve_palaces(chart)]
        facts = build_facts(chart, all_names, cards_title="全盘十二宫（详卡）")
        base["facts_text"] = render_facts_text(facts)
        base["current"] = {
            "year": cur_year,
            "one_liner": factors.get("one_liner"),
            "factors": factors.get("factors"),
            "plain": plain,
            "keystones": metrics.get("keystones") or [],
            "ji_fragility": metrics.get("ji_fragility") or [],
            "metrics": {
                "connectivity": metrics.get("connectivity"),
                "resilience": metrics.get("resilience"),
                "phase_proximity": metrics.get("phase_proximity"),
            },
            "meta": (hg.get("meta") or {}),
        }
        out_charts.append(base)
        added.append((cid, label))

    # [C1] 生盘独立：产物里同生辰两张盘 = 站点自相矛盾。默认打红，显式放行才 WARN。
    duplicates = find_duplicate_births(out_charts)
    if duplicates:
        if not allow_duplicates:
            raise DuplicateBirthError(duplicates)
        print("WARN 产物内 birthInfo 重复（--allow-duplicate-birth 放行）：", file=sys.stderr)
        for key, ids in duplicates:
            print("  - {}（{}）".format("=".join(ids), format_birth_key(key)), file=sys.stderr)

    # [C2] 站点叙事需要它：CHARTS 是展品集合，展品必须有对外称呼、不能从器材目录搬来充数。
    check_narrative(specs, allow_unnarrated=allow_unnarrated, log=log)

    # [C3] 公开可暴露：charts.js 进公开仓。两道口子：公开盘 fixture 自带 note/calibration:* -> 源头拦；
    # 产物 birth 越界字段/内部标记值 -> 出口拦。
    _emit_or_raise(
        [*find_fixture_marks(specs), *find_internal_marks(out_charts)],
        allow_internal=allow_internal,
        log=log,
    )

    if log:
        for cid, label in added:
            print("added:", cid, label)

    data = {
        "generated_by": "scripts/build_site.py",
        # 缺盘留痕：站点少了哪张盘、为什么，必须能从产物里看出来（也参与 drift 比对）
        "missing_charts": [
            {"id": s.id, "path": rel_path(s.path), "required": bool(s.required), "note": s.note}
            for s in [*missing_required, *missing_local]
        ],
        "sweep_range": [SWEEP_FROM, SWEEP_TO],
        "time_keywords": list(TIME_KEYWORDS),
        # 兜底提示文案的唯一来源（catalog.json 的 fallback_hint），前端只做渲染
        "matter_hint": dict(FALLBACK_HINT),
        "matters": [
            {
                "id": c["id"],
                "label": c["label"],
                "keywords": c["keywords"],
                "palaces": c["palaces"],
                "focus_factors": c["focus_factors"],
                "lens": c["lens"],
                "fallback": bool(c.get("fallback")),
            }
            for c in MATTER_CATALOG
        ],
        "charts": out_charts,
    }
    return _round_floats(data)


def serialize(data: dict) -> str:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
    return "window.ZIWEI_DATA = " + body + ";\n"


def write_payload(data: dict, path: Path = OUT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(serialize(data), encoding="utf-8", newline="\n")
    return path


USAGE = """用法：
  python scripts/build_site.py                  # 缺必需 fixture -> 打红退出 1，且不写 charts.js
  python scripts/build_site.py --strict         # 本地私有盘（real-1990）也缺 -> 打红（全量站构建用）
  python scripts/build_site.py --allow-missing  # 显式放行缺盘（产物不完整，仅应急；会打印 WARN）
  python scripts/build_site.py --allow-duplicate-birth  # 显式放行「同生辰多盘」（C1 默认打红；会打印 WARN）
  python scripts/build_site.py --allow-internal-marks   # 显式放行「birth 带内部标记」（C3 默认打红；会打印 WARN）
  python scripts/build_site.py --allow-unnarrated       # 显式放行「盘缺对外叙事」（C2 默认打红；会打印 WARN）
  python scripts/build_site.py --selftest       # 规则自测：缺必需盘必打红、缺本地盘必入 missing_charts、同生辰两盘必打红、birth 带内部标记必打红
"""


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    args = list(sys.argv[1:] if argv is None else argv)
    strict_local = allow_missing = allow_duplicates = allow_internal = allow_unnarrated = False
    for arg in args:
        if arg in ("--selftest", "selftest"):
            return _selftest()
        if arg in ("-h", "--help", "help"):
            print(USAGE)
            return 0
        if arg == "--strict":
            strict_local = True
        elif arg == "--allow-missing":
            allow_missing = True
        elif arg == "--allow-duplicate-birth":
            allow_duplicates = True
        elif arg == "--allow-internal-marks":
            allow_internal = True
        elif arg == "--allow-unnarrated":
            allow_unnarrated = True
        else:
            print("未知参数：{}".format(arg))
            print(USAGE)
            return 2

    missing_required, missing_local = collect_missing()
    if missing_required and not allow_missing:
        print("BUILD FAIL：缺少必需 fixture，拒绝写 {}".format(rel_path(OUT)))
        print(format_missing(missing_required))
        print("  " + MISSING_HINT)
        return 1
    if missing_local and strict_local:
        print("BUILD FAIL（--strict）：本地私有 fixture 缺失，站点会少盘")
        print(format_missing(missing_local))
        print("  {}；或去掉 --strict 只告警".format(MISSING_HINT))
        return 1

    try:
        data = build_payload(
            strict=not allow_missing,
            allow_duplicates=allow_duplicates,
            allow_internal=allow_internal,
            allow_unnarrated=allow_unnarrated,
        )
    except DuplicateBirthError as exc:
        print("BUILD FAIL：{}，拒绝写 {}".format(exc, rel_path(OUT)))
        print("  " + DUPLICATE_BIRTH_HINT)
        return 1
    except InternalMarkError as exc:
        print("BUILD FAIL：{}，拒绝写 {}".format(exc, rel_path(OUT)))
        print("  " + INTERNAL_MARK_HINT)
        return 1
    except PrivateBirthError as exc:
        print("BUILD FAIL：{}，拒绝写 {}".format(exc, rel_path(OUT)))
        print("  " + PRIVATE_BIRTH_HINT)
        return 1
    except ChartNarrativeError as exc:
        print("BUILD FAIL：{}，拒绝写 {}".format(exc, rel_path(OUT)))
        print("  " + CHART_NARRATIVE_HINT)
        return 1
    path = write_payload(data)
    print("wrote:", rel_path(path), path.stat().st_size, "bytes")
    if data.get("missing_charts"):
        print("note: 产物缺 {} 张盘，见 missing_charts".format(len(data["missing_charts"])))
    return 0


def _selftest() -> int:
    """负例自测：缺必需盘必须打红且点名；缺本地私有盘必须入 missing_charts；齐备时不得误报。

    规则哪天被改成「缺盘照样安静跳过」，这里先红。
    """
    ok_path = ROOT / "fixtures" / "sample-chart.json"
    ghost = ROOT / "fixtures" / "__selftest_missing__.json"
    specs = [
        ChartSpec("ok", "仓内盘", ok_path),
        ChartSpec("ghost-required", "必需但缺", ghost),
        ChartSpec("ghost-local", "本地私有且缺", ghost.with_name("__selftest_local__.json"),
                  required=False, note="selftest"),
    ]

    failures: list[str] = []
    total = 0

    def expect(name: str, got, want) -> None:
        nonlocal total
        total += 1
        if got != want:
            failures.append("{}：期望 {!r}，实际 {!r}".format(name, want, got))

    required, local = collect_missing(specs)
    expect("必需缺失归入 required", [s.id for s in required], ["ghost-required"])
    expect("可选缺失归入 local", [s.id for s in local], ["ghost-local"])
    expect("全部存在时无缺失", collect_missing(specs, exists=lambda p: True), ([], []))
    expect("全缺时按 required 分流",
           [len(x) for x in collect_missing(specs, exists=lambda p: False)], [2, 1])

    try:
        build_payload(specs, strict=True, log=False)
        got: object = "未抛错"
    except MissingFixtureError as exc:
        got = [s.id for s in exc.specs]
    expect("strict 缺必需盘 -> 抛 MissingFixtureError 且点名", got, ["ghost-required"])

    data = build_payload(specs, strict=False, log=False)
    expect("放行后缺盘计入 missing_charts",
           [(m["id"], m["required"]) for m in data["missing_charts"]],
           [("ghost-required", True), ("ghost-local", False)])
    expect("放行后 charts 只含齐备盘", [c["id"] for c in data["charts"]], ["ok"])
    expect("missing_charts 用仓内相对路径（无盘符/绝对路径）",
           all(not m["path"].startswith(("/", "\\")) and ":" not in m["path"]
               for m in data["missing_charts"]), True)

    # 判据固化（docs/site-data.md「calibration 两盘是否入 CHARTS」）：CHARTS 是演示集合，
    # 校准盘是回归器材。谁把器材当展品塞进来，这里先红。
    expect("CHARTS 内 id 不重复",
           len({s.id for s in CHARTS}), len(CHARTS))
    expect("CHARTS 内 path 不重复",
           len({str(s.path).lower() for s in CHARTS}), len(CHARTS))
    calib_dir = (ROOT / "fixtures" / "calibration").resolve()
    calib_on_disk = sorted(p.name for p in calib_dir.glob("community-*.json"))
    calib_in_charts = [s.id for s in CHARTS if calib_dir in Path(s.path).resolve().parents]
    expect("calibration 盘存在但不在 CHARTS（否则先改 docs/site-data.md 判据与 web/server 负例）",
           (bool(calib_on_disk), calib_in_charts), (True, []))

    # C1 生盘独立：产物内 birthInfo 重复必须打红（docs/site-data.md「C1 生盘独立」）。
    same = {"year": 1990, "month": 5, "day": 15, "hour": 4, "gender": "male", "city": "x"}
    expect("birth_key 只认生辰字段（name/note/longitude 不参与判重）",
           birth_key({**same, "name": "a", "note": "calibration:x", "longitude": 104.06}),
           birth_key(same))
    expect("birth_key 生辰不同则键不同", birth_key({**same, "hour": 6}) != birth_key(same), True)
    expect("find_duplicate_births 点名重复组",
           [ids for _, ids in find_duplicate_births([
               {"id": "a", "birth": same},
               {"id": "b", "birth": dict(same)},
               {"id": "c", "birth": {**same, "gender": "female"}},
           ])], [["a", "b"]])
    expect("单盘/不同生辰不误报",
           find_duplicate_births([{"id": "a", "birth": same}, {"id": "c", "birth": {**same, "hour": 6}}]), [])

    # 端到端负例：真拷贝两份同生辰 fixture，build_payload 必须抛 DuplicateBirthError 且点名两盘
    import tempfile

    template = json.loads(ok_path.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)

        def dump(name: str, patch: dict) -> Path:
            chart = json.loads(json.dumps(template))
            chart["birthInfo"] = {**(chart.get("birthInfo") or {}), **patch}
            path = tdir / name
            path.write_text(json.dumps(chart, ensure_ascii=False), encoding="utf-8")
            return path

        twins = [
            ChartSpec("twin-1", "同生辰盘 1", dump("twin-1.json", {})),
            ChartSpec("twin-2", "同生辰盘 2", dump("twin-2.json", {"name": "另一份拷贝"})),
        ]
        try:
            build_payload(twins, strict=True, log=False)
            got_dup: object = "未抛错"
        except DuplicateBirthError as exc:
            got_dup = [ids for _, ids in exc.groups]
        # [C1-selftest] C1 生盘独立：同生辰两盘必须打红且点名两盘（负例落点：紧邻下面这行断言）
        expect("产物内 birthInfo 重复 -> 抛 DuplicateBirthError 且点名两盘", got_dup, [["twin-1", "twin-2"]])
        expect("显式放行重复（allow_duplicates）才产出两盘",
               [c["id"] for c in build_payload(twins, log=False, allow_duplicates=True)["charts"]],
               ["twin-1", "twin-2"])

        distinct = [
            ChartSpec("dist-1", "不同生辰盘 1", dump("dist-1.json", {})),
            ChartSpec("dist-2", "不同生辰盘 2", dump("dist-2.json", {"hour": 6})),
        ]
        expect("不同生辰两盘不误报",
               [c["id"] for c in build_payload(distinct, log=False)["charts"]], ["dist-1", "dist-2"])

        # C3 端到端（出口）：fixture 里带 note/name/longitude，产物 birth 必须只剩公开生辰字段
        marked = [ChartSpec("marked", "带注释的私有盘", dump("marked.json", {
            "note": "calibration:high-community", "name": "张三", "longitude": 104.06}), required=False)]
        marked_chart = build_payload(marked, log=False)["charts"][0]
        expect("fixture 的 note/name/longitude 不进产物 birth",
               sorted(marked_chart["birth"]), sorted(PUBLIC_BIRTH_FIELDS))
        expect("产物 birth 过 C3 断言（无内部标记）", find_internal_marks([marked_chart]), [])

        # C3 端到端（源头）：公开盘（required=True）fixture 自带 note -> 先红，不写产物
        leaky = [ChartSpec("leaky", "公开盘带注释", dump("leaky.json", {"note": "calibration:low"}))]
        expect("公开盘 fixture 带 note -> find_fixture_marks 点名",
               [cid for cid, _ in find_fixture_marks(leaky)], ["leaky"])
        try:
            build_payload(leaky, log=False)
            got_leak: object = "未抛错"
        except InternalMarkError as exc:
            got_leak = [cid for cid, _ in exc.marks]
        # [C3-selftest] C3 公开可暴露：公开盘 fixture 自带 note 必须打红（负例落点：紧邻下面这行断言）
        expect("公开盘 fixture 带 note -> 抛 InternalMarkError", got_leak, ["leaky"])
        expect("私有盘 fixture 带 note 不算（器材目录本就不是公开盘）",
               find_fixture_marks(marked), [])

    # C3 公开可暴露：birth 越界字段 / calibration 前缀值必须打红（docs/site-data.md「C3」）
    clean_birth = {field: same[field] for field in PUBLIC_BIRTH_FIELDS}
    expect("干净 birth 不误报", find_internal_marks([{"id": "ok", "birth": clean_birth}]), [])
    expect("birth 多出 note 字段 -> 点名该盘（字段越界 + 值带 calibration: 前缀两条都得报）",
           sorted({cid for cid, _ in find_internal_marks([{"id": "cal", "birth": {**clean_birth, "note": "calibration:low"}}])}),
           ["cal"])
    expect("birth 多出 name/longitude -> 点名该盘",
           [cid for cid, _ in find_internal_marks([
               {"id": "real", "birth": {**clean_birth, "name": "张三", "longitude": 104.06}}])],
           ["real", "real"])
    expect("birth 字段值带 calibration: 前缀 -> 点名该盘",
           [cid for cid, _ in find_internal_marks([{"id": "tag", "birth": {**clean_birth, "city": "calibration:high"}}])],
           ["tag"])
    expect("birth 值只是普通地名不误报",
           find_internal_marks([{"id": "ok", "birth": {**clean_birth, "city": "成都"}}]), [])
    try:
        check_public_births([{"id": "leak", "birth": {**clean_birth, "note": "x"}}], log=False)
        got_mark: object = "未抛错"
    except InternalMarkError as exc:
        got_mark = [cid for cid, _ in exc.marks]
    expect("产物 birth 带内部标记 -> 抛 InternalMarkError 且点名", got_mark, ["leak"])
    expect("显式放行（allow_internal）才放行内部标记",
           check_public_births([{"id": "leak", "birth": {**clean_birth, "note": "x"}}],
                               allow_internal=True, log=False), None)
    # C3 另一半：真实生辰只能在 gitignore 的本地私有盘（required=False），不得被改成必需公开盘
    expect("私有目录 fixture 不得 required=True（否则公开仓带真生辰）", find_private_but_required(), [])
    # C3 真实生辰口径（生产也守）：私有 fixture 被声明 required=True 时，构建必须打红
    private_specs = [ChartSpec("real-x", "私有盘",
                            ROOT / "fixtures" / "real-1990" / "1990-01-01-0-male.json",
                            required=True)]
    expect("私有盘 required=True 被点名", find_private_but_required(private_specs), ["real-x"])
    try:
        check_private_births(private_specs)
        got_private: object = "未抛错"
    except PrivateBirthError as exc:
        got_private = [cid for cid, _ in exc.offenders]
    expect("私有盘 required=True -> 抛 PrivateBirthError 且点名", got_private, ["real-x"])
    try:
        check_private_births(private_specs, allow_internal=True, log=False)
        got_private = "放行"
    except PrivateBirthError:
        got_private = "仍抛错"
    expect("显式放行（allow_internal）才放行私有真生辰", got_private, "放行")
    expect("CHARTS 里的公开盘 fixture 不带 note/calibration 标记", find_fixture_marks(), [])
    expect("CHARTS 里的私有盘仍是 required=False",
           [s.required for s in CHARTS if rel_path(s.path).startswith(PRIVATE_FIXTURE_DIRS)],
           [False] * len([s for s in CHARTS if rel_path(s.path).startswith(PRIVATE_FIXTURE_DIRS)]))

    # C2 站点叙事需要它：CHARTS 是展品集合，展品必须有对外称呼、不能从器材目录搬来
    expect("现有 CHARTS 都有对外叙事（label 非空且不带内部词）", find_narrative_gaps(), [])
    expect("label 为空 -> 点名该盘",
           [cid for cid, _ in find_narrative_gaps([
               ChartSpec("blank", "  ", ok_path)])], ["blank"])
    expect("label 含内部词（校准/calibration/回归/器材）-> 点名该盘",
           [cid for cid, _ in find_narrative_gaps([
               ChartSpec("cal", "校准对照盘", ok_path),
               ChartSpec("en", "calibration sample", ok_path)])], ["cal", "en"])
    expect("fixture 来自器材目录（fixtures/calibration/）-> 点名该盘",
           [cid for cid, _ in find_narrative_gaps([
               ChartSpec("moved", "对照盘", ROOT / "fixtures" / "calibration" / "community-high.json")])],
           ["moved"])
    expect("正常 label + 正常目录不误报",
           find_narrative_gaps([ChartSpec("ok", "演示盘（1990-05-15 辰时）", ok_path)]), [])
    try:
        check_narrative([ChartSpec("blank", "", ok_path)], log=False)
        got_gap: object = "未抛错"
    except ChartNarrativeError as exc:
        got_gap = [cid for cid, _ in exc.gaps]
    # [C2-selftest] C2 站点叙事需要它：缺对外叙事的盘必须打红并点名（负例落点：紧邻下面这行断言）
    expect("CHARTS 缺对外叙事 -> 抛 ChartNarrativeError 且点名", got_gap, ["blank"])
    expect("显式放行（allow_unnarrated）才放行缺叙事盘",
           check_narrative([ChartSpec("blank", "", ok_path)], allow_unnarrated=True, log=False), None)
    try:
        build_payload([ChartSpec("blank", "", ok_path)], log=False)
        got_build_gap: object = "未抛错"
    except ChartNarrativeError as exc:
        got_build_gap = [cid for cid, _ in exc.gaps]
    expect("build_payload 里的 C2 真会拦（不只是函数层）", got_build_gap, ["blank"])

    if failures:
        print("SITE BUILD SELFTEST FAIL：{}/{} 条不符".format(len(failures), total))
        for item in failures:
            print("  - " + item)
        return 1
    print("SITE BUILD SELFTEST OK：{} 项（缺必需盘打红、缺本地盘入 missing_charts、齐备不误报、CHARTS 不含校准盘、同生辰两盘打红、birth 带内部标记打红（源头 fixture + 出口产物）、私有盘不得 required=True）".format(total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
