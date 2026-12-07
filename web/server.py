#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local demo UI for ziwei-network-analyst four factors.

盘清单不自己发现：可选盘一律取 `build_site.CHARTS`（与静态站同一份判据），
缺盘也按站点口径报 `missing`。命令行自测：`python web/server.py --selftest`。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
WEB = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "packages"))
from plain_reading.explain import explain_payload  # noqa: E402
from matter_query.map import explain_matter  # noqa: E402
from matter_query.facts import facts_for  # noqa: E402
from matter_query.prompt_pack import build_system_prompt, build_user_prompt  # noqa: E402
from timeline.sweep import sweep_payload  # noqa: E402
from timeline.curve_svg import curve_svg  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from build_site import CHARTS as SITE_CHARTS, ChartSpec, collect_missing, rel_path  # noqa: E402

CONV = ROOT / "packages" / "hypergraph" / "chart2hypergraph.py"
ENGINE = Path(os.environ.get("ZIWEI_ENGINE_ROOT") or (ROOT.parent / "ziwei-doushu"))
GEN = ENGINE / "scripts" / "gen-one-for-ui.ts"
HOST = "127.0.0.1"
PORT = int(os.environ.get("ZIWEI_DEMO_PORT", "8765"))

# 守门契约（scripts/check-rule-wiring.py 会验）：生产入口必须真调这些规则并消费其返回值。
PRODUCTION_RULES = ("list_fixtures", "missing_fixtures")


def _sweep_range(qs) -> tuple[int, int] | None:
    frm = (qs.get("from") or [None])[0]
    to = (qs.get("to") or [None])[0]
    try:
        if frm not in (None, "") and to not in (None, ""):
            a, b = int(frm), int(to)
            if a > b:
                a, b = b, a
            return (a, b)
    except (TypeError, ValueError):
        return None
    return None


def list_fixtures(charts: list[ChartSpec] | None = None) -> list[dict]:
    """演示页可选盘 = `build_site.CHARTS` 里实际存在的那几张（盘清单唯一判据）。

    以前这里自己 glob `fixtures/`（sample + calibration/community-* + real-1990/ 前 36 张），
    和静态站是两套判据：id 对不上（`sample-chart` vs `sample`）、演示页能选到站点上没有的盘、
    站点缺盘也不影响演示。现在一律取 CHARTS，缺哪张由 `missing_fixtures()` 显式报出，
    与静态站 `missing_charts` 同口径。
    """
    specs = SITE_CHARTS if charts is None else list(charts)
    items = []
    for spec in specs:
        path = Path(spec.path)
        if not path.exists():
            continue
        items.append(
            {
                "id": spec.id,
                "label": spec.label,
                "path": str(path),
                "required": bool(spec.required),
                "note": spec.note,
            }
        )
    return items


def missing_fixtures(charts: list[ChartSpec] | None = None) -> list[dict]:
    """CHARTS 里缺的盘（仓内相对路径），口径同静态站 missing_charts。"""
    required, local = collect_missing(charts)
    return [
        {"id": spec.id, "required": bool(spec.required), "path": rel_path(Path(spec.path))}
        for spec in list(required) + list(local)
    ]


def enrich(payload: dict, matter: str | None = None, timeline: dict | None = None,
           chart: dict | None = None) -> dict:
    payload["plain"] = explain_payload(payload)
    payload["matter"] = explain_matter(payload, matter)
    if chart is not None:
        payload["facts"] = facts_for(chart, payload["matter"].get("focus") or {})
    if timeline:
        payload["timeline"] = timeline
        rng = timeline.get("range") or [None, None]
        payload["timeline"]["svg"] = curve_svg(
            timeline.get("rows") or [],
            timeline.get("daxian_transitions"),
            title=f"逐年推演 {rng[0]}–{rng[1]}",
        )
    system_prompt = build_system_prompt()
    user_prompt = build_user_prompt(payload, matter, payload.get("timeline"))
    payload["prompt_pack"] = {
        "system": system_prompt,
        "user": user_prompt,
        "mode": "paste-to-any-ai",
        "combined_markdown": (
            "# 可粘贴给任意 AI 的提示包\n\n"
            "## System\n\n"
            f"{system_prompt}\n"
            "## User\n\n"
            f"{user_prompt}"
        ),
    }
    return payload


def analyze_chart_file(chart_path: Path, as_of_year: int | None = None, matter: str | None = None,
                      sweep_range: tuple[int, int] | None = None) -> dict:
    chart = json.loads(chart_path.read_text(encoding="utf-8"))
    if as_of_year is not None:
        chart["asOfYear"] = int(as_of_year)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "chart.json"
        tmp.write_text(json.dumps(chart, ensure_ascii=False), encoding="utf-8")
        subprocess.check_call([sys.executable, str(CONV), str(tmp), "--no-prompt"], cwd=str(ROOT), stdout=subprocess.DEVNULL)
        payload = json.loads((tmp.with_name("chart.hypergraph.json")).read_text(encoding="utf-8"))
    payload["source"] = {"kind": "fixture", "path": str(chart_path)}
    timeline = sweep_payload(chart, sweep_range[0], sweep_range[1]) if sweep_range else None
    return enrich(payload, matter, timeline, chart)


def analyze_birth(y: int, m: int, d: int, h: int, gender: str, age: int | None, as_of_year: int | None,
                  matter: str | None = None, sweep_range: tuple[int, int] | None = None) -> dict:
    tsx_cmd = ENGINE / "node_modules" / ".bin" / ("tsx.cmd" if sys.platform.startswith("win") else "tsx")
    if tsx_cmd.exists():
        cmd = [str(tsx_cmd), str(GEN), str(y), str(m), str(d), str(h), gender]
    else:
        npm = "npm.cmd" if sys.platform.startswith("win") else "npm"
        cmd = [npm, "exec", "--yes", "--", "tsx@4.19.4", str(GEN), str(y), str(m), str(d), str(h), gender]
    if age is not None:
        cmd.append(str(age))
    proc = subprocess.run(
        cmd,
        cwd=str(ENGINE),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "generateChart failed")[-2000:])
    chart = json.loads(proc.stdout)
    if age is not None:
        chart["currentAge"] = int(age)
    if as_of_year is not None:
        chart["asOfYear"] = int(as_of_year)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td) / "chart.json"
        tmp.write_text(json.dumps(chart, ensure_ascii=False), encoding="utf-8")
        subprocess.check_call([sys.executable, str(CONV), str(tmp), "--no-prompt"], cwd=str(ROOT), stdout=subprocess.DEVNULL)
        payload = json.loads((tmp.with_name("chart.hypergraph.json")).read_text(encoding="utf-8"))
    payload["source"] = {
        "kind": "birth",
        "year": y,
        "month": m,
        "day": d,
        "hour": h,
        "gender": gender,
        "age": age,
        "asOfYear": as_of_year,
    }
    timeline = sweep_payload(chart, sweep_range[0], sweep_range[1]) if sweep_range else None
    return enrich(payload, matter, timeline, chart)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict | list) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(code, raw, "application/json; charset=utf-8")

    def do_GET(self) -> None:
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            html = (WEB / "index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8")
            return
        if u.path == "/api/health":
            self._json(
                200,
                {
                    "ok": True,
                    "engine": ENGINE.exists(),
                    "conv": CONV.exists(),
                    "engine_root": str(ENGINE),
                    "pid": os.getpid(),
                },
            )
            return
        if u.path == "/api/fixtures":
            self._json(200, {"items": list_fixtures(), "missing": missing_fixtures()})
            return
        if u.path == "/api/analyze":
            qs = parse_qs(u.query)
            fid = (qs.get("id") or [None])[0]
            as_of = (qs.get("asOfYear") or [None])[0]
            matter = (qs.get("matter") or [""])[0].strip() or None
            as_of_i = int(as_of) if as_of not in (None, "") else None
            items = {x["id"]: x for x in list_fixtures()}
            if not fid or fid not in items:
                msg = "unknown fixture id"
                if not items:
                    msg = "没有可用盘：fixtures 缺失，先跑 python scripts/build_site.py --selftest 看缺哪张"
                self._json(400, {"error": msg, "available": sorted(items)})
                return
            try:
                payload = analyze_chart_file(Path(items[fid]["path"]), as_of_i, matter, _sweep_range(qs))
                self._json(200, payload)
            except Exception as e:
                self._json(500, {"error": str(e)})
            return
        if u.path == "/api/sweep":
            qs = parse_qs(u.query)
            fid = (qs.get("id") or [None])[0]
            rng = _sweep_range(qs)
            items = {x["id"]: x for x in list_fixtures()}
            if not fid or fid not in items:
                self._json(400, {"error": "unknown fixture id"})
                return
            if not rng:
                self._json(400, {"error": "need from/to"})
                return
            try:
                chart = json.loads(Path(items[fid]["path"]).read_text(encoding="utf-8"))
                data = sweep_payload(chart, rng[0], rng[1])
                data["svg"] = curve_svg(data["rows"], data.get("daxian_transitions"),
                                        title=f"逐年推演 {rng[0]}–{rng[1]}")
                self._json(200, data)
            except Exception as e:
                self._json(500, {"error": str(e)})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        u = urlparse(self.path)
        if u.path != "/api/analyze-birth":
            self._json(404, {"error": "not found"})
            return
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
            y = int(body["year"])
            m = int(body["month"])
            d = int(body["day"])
            h = int(body["hour"])
            gender = str(body.get("gender") or "male")
            age = body.get("age")
            age_i = int(age) if age not in (None, "") else None
            as_of = body.get("asOfYear")
            as_of_i = int(as_of) if as_of not in (None, "") else None
            matter = str(body.get("matter") or "").strip() or None
            rng = None
            if body.get("sweepFrom") and body.get("sweepTo"):
                rng = (int(body["sweepFrom"]), int(body["sweepTo"]))
            payload = analyze_birth(y, m, d, h, gender, age_i, as_of_i, matter, rng)
            self._json(200, payload)
        except Exception as e:
            self._json(500, {"error": str(e)})


def _force_utf8_stdout() -> None:
    """Windows CI 控制台默认非 UTF-8，中文输出会抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

USAGE = """用法：
  python web/server.py                    # 起本地演示页（http://127.0.0.1:8765/）
  python web/server.py --list-fixtures    # 打印演示页可选盘 + 缺盘（JSON，不起服务）
  python web/server.py --selftest         # 规则自测：盘清单只认 build_site.CHARTS
"""


def _selftest() -> int:
    """负例自测：演示盘清单只认 build_site.CHARTS。

    规则哪天被改回「自己 glob fixtures/」，或缺盘又被静默吞掉，这里先红。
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

    expect("缺盘不进演示列表", [x["id"] for x in list_fixtures(specs)], ["ok"])
    expect("缺盘全部进 missing（含本地私有）",
           [x["id"] for x in missing_fixtures(specs)], ["ghost-required", "ghost-local"])
    expect("missing 用仓内相对路径（无盘符）",
           all(not m["path"].startswith(("/", "\\")) and ":" not in m["path"]
               for m in missing_fixtures(specs)), True)
    # [C4] 进集合后判据仍在喊真话：calibration 盘在盘上真实存在，但没进 CHARTS，就不得出现在演示列表
    # （证明已不再按目录 glob 发现，也证明 C1/C3 的负例没有被这条默认配置推翻）
    # [C4-selftest] C4 负例落点：紧邻下面这行断言，证明 calibration 盘在盘上但不上演示页
    calibration = sorted((ROOT / "fixtures" / "calibration").glob("community-*.json"))
    expect("calibration 盘存在但不在 CHARTS 时不上演示页",
           bool(calibration) and any(x["id"].startswith("community-") for x in list_fixtures()), False)

    real = list_fixtures()
    chart_ids = {spec.id for spec in SITE_CHARTS}
    expect("演示盘 id 全部来自 CHARTS", [x["id"] for x in real if x["id"] not in chart_ids], [])
    expect("演示盘 id 不重复", len({x["id"] for x in real}), len(real))
    expect("仓内必需盘 sample 必须在演示列表里", "sample" in [x["id"] for x in real], True)

    if failures:
        print("DEMO FIXTURES SELFTEST FAIL：{}/{} 条不符".format(len(failures), total))
        for item in failures:
            print("  - " + item)
        return 1
    print("DEMO FIXTURES SELFTEST OK：{} 项（盘清单只认 CHARTS、缺盘点名不静默）".format(total))
    return 0


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdout()
    args = list(sys.argv[1:] if argv is None else argv)
    for arg in args:
        if arg in ("--selftest", "selftest"):
            return _selftest()
        if arg in ("--list-fixtures", "list-fixtures"):
            print(json.dumps({"items": list_fixtures(), "missing": missing_fixtures()},
                             ensure_ascii=False, indent=2))
            return 0
        if arg in ("-h", "--help", "help"):
            print(USAGE)
            return 0
        print("未知参数：{}".format(arg))
        print(USAGE)
        return 2
    try:
        import socket

        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.settimeout(1.5)
        if probe.connect_ex((HOST, PORT)) == 0:
            probe.close()
            print(f"[提示] 端口 {PORT} 已被占用。可能已有一个演示页在跑：")
            print(f"       http://{HOST}:{PORT}/")
            print("       若需重启，请先结束占用进程。")
            return 1
        probe.close()
    except Exception:
        pass
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"ziwei-network-analyst demo: http://{HOST}:{PORT}/")
    print("Ctrl+C to stop")
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
