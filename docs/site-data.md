# 静态站数据与缺盘纪律

`docs/data/charts.js` 由 `scripts/build_site.py` 生成，`scripts/check-site-drift.py` 校验它与代码生成结果一致。
三份脚本共用 `build_site.CHARTS` 这一份盘清单，也是「缺 fixture 怎么办」的唯一判据：
静态站构建、漂移校验、以及本地演示页 `web/server.py`（`--list-fixtures` / `/api/fixtures`）都只认它。

## 两类 fixture

| 类别 | 声明 | 缺失时的行为 |
|---|---|---|
| 仓内必需 | `ChartSpec(..., required=True)`（默认），如 `sample` | 构建打红：`BUILD FAIL`，退出 1，**不覆盖** `charts.js`；drift 校验同样打红 |
| 本地私有 | `ChartSpec(..., required=False)`，如 `real-a` / `real-b` | 显式 `WARN` 打到 stderr，并写进产物顶层 `missing_charts`；构建继续，退出 0 |

本地私有盘指 `fixtures/real-1990/`：真实生盘不入仓（`.gitignore` 已排除），因此 CI 上必然缺失，
不能把「CI 没有真实盘」当成构建失败，否则规则永远在喊狼来了。

## 关键判据

- **不再静默 skip**：以前缺盘只打印 `skip (missing)` 然后继续，站点少盘仍报 OK。
  现在缺盘要么打红，要么落进 `missing_charts`，产物里能直接看出少了哪张盘、为什么。
- **少盘可 diff**：`missing_charts` 参与 drift 比对。`charts.js` 曾经带真实盘、后来被重新生成成少盘，
  漂移校验会点名（先报「图表集合不一致」，再报「顶层字段 missing_charts」）。
- **路径不进产物**：`missing_charts[].path` 用仓内相对路径（`fixtures/...`），不写机器盘符。

## 命令

```powershell
python scripts/build_site.py                  # 缺仓内必需盘 -> 打红退出 1，不写 charts.js
python scripts/build_site.py --strict         # 本地私有盘也缺 -> 打红（本地全量站构建用）
python scripts/build_site.py --allow-missing  # 显式放行缺盘（产物不完整；WARN 仍在）
python scripts/build_site.py --allow-duplicate-birth  # 显式放行「同生辰多盘」（C1 默认打红；WARN 仍在）
python scripts/build_site.py --selftest       # 负例自测：缺必需盘必打红、缺本地盘必入 missing_charts、同生辰两盘必打红
python scripts/check-site-drift.py            # 缺必需盘先打红；一致 -> OK
python scripts/check-site-drift.py --selftest # 漂移/缺盘留痕/格式负例自测
```

CI 按默认口径跑：`build_site.py` + `--selftest` + `check-site-drift.py` + `--selftest`。

本地有 `fixtures/real-1990/` 时，默认构建会把真实盘写进 `charts.js`（`missing_charts` 变空）：

- 想本地看三盘全量站：跑 `build_site.py --strict`，只看不提交；
- **不要提交这份本地产物**：发布站与仓都是公开的，真实生辰不该进公开 `charts.js`；
  提交了 CI 也会按预期报漂移（CI 上没有真实盘），这就是缺盘留痕在起作用。

## 演示页与静态站同源

`web/server.py` 以前自己 glob `fixtures/` 发现盘（`sample-chart` + `calibration/community-*` + `real-1990/` 前 36 张），
和静态站是两套判据：id 对不上、演示页能选到站点上没有的盘、站点缺盘也不影响演示。
现在演示页可选盘就是 `build_site.CHARTS` 里实际存在的那几张，`/api/fixtures` 同时返回 `missing`（相对路径），
与产物 `missing_charts` 同口径；缺盘不再静默消失。

- 演示盘 id 跟着 `ChartSpec.id` 走（`sample` / `real-a` / `real-b`），不再用文件名（旧 `sample-chart` 已弃用）。
- `fixtures/calibration/community-*.json` 只服务 F1 校准回归，不在 `CHARTS` 里，因此不上演示页；
  取舍判据与结论见下节「calibration 两盘是否入 CHARTS」。

## calibration 两盘是否入 CHARTS（判据 + 结论）

对象：`fixtures/calibration/community-high.json`、`community-low.json`
（由 `scripts/make-calibration-fixtures.py` 从 `fixtures/sample-chart.json` 深拷贝改四化/空夫妻派生，
只用于 `scripts/test-f1-regression.py` 的高 > 样本 > 低分档回归）。

### 准入判据（四条全中才入 `CHARTS`）

| # | 判据 | 为什么是硬条件 |
|---|---|---|
| C1 | 生盘独立：`birthInfo` 与既有盘不重复，能被单独称呼为「一张盘」 | 站点按盘列表展开展示；同生辰出现多盘会让读者以为「同一张盘算出不同结论」 |
| C2 | 站点叙事需要它：它是给外人看的示例，而不是内部回归器材 | `CHARTS` = 对外演示集合，混进器材等于把量具当展品 |
| C3 | 公开可暴露：盘上不带内部标记（`note: calibration:*` 之类），也不含真实生辰 | `charts.js` 进公开仓与 Pages，写进去就是永久公开 |
| C4 | 进集合后判据仍在喊真话：不与其他自测的负例冲突，或愿意同步改负例 | `web/server.py --selftest` 现在拿「calibration 盘在盘上存在但不在 CHARTS」当负例，硬塞进去会先红 |

### 逐条裁定（本轮结论：两盘都不入 `CHARTS`）

- **C1 不满足**：两盘 `birthInfo` 与 `sample-chart.json` 完全相同（1990-05-15 辰时），只是四化与夫妻宫被人为改动。
  同生辰三盘同屏，读者无法区分「这是改造过的对照样本」还是「引擎前后不一致」。
- **C2 不满足**：两盘的存在理由是给 F1 分档（`>=0.55` 协作 / `[0.35,0.55)` 拉锯 / `<0.35` 割裂）提供一个稳定锚点，
  属于回归器材；公开站需要的是能自洽解释的真实盘（`sample`）与真实生盘（`real-a`/`real-b`，本地私有）。
- **C3 不满足**：两盘 `birthInfo.note` 写着 `calibration:high-community` / `calibration:low-community`，是内部标记，不该出现在产物里。
- **C4 不满足**：`web/server.py --selftest` 已把「calibration 盘存在于盘上、但不出现在演示列表」写成负例；
  入 `CHARTS` 必须先改这条负例，否则 CI 打红——也就是说这不是「加两行」的改动，而是要先推翻一条既有约束。

结论：**维持现状，calibration 两盘留在 `fixtures/calibration/`、不进 `CHARTS`、不重生 `charts.js`**。
`charts.js` 的盘集合不变（CI 上只有 `sample`，本地另有 `real-a`/`real-b`），因此本轮无需重生成。

### 结论落到可执行约束

- `scripts/build_site.py --selftest` 增两条断言：`CHARTS` 内 id/path 不重复；`fixtures/calibration/` 下存在的盘不在 `CHARTS` 里。
  谁把校准盘塞进 `CHARTS`，自测先红，并提示先改本节判据。
- 已存在的 `web/server.py --selftest` 负例保持不动，两处口径一致。

### C1 已落成断言（2026-11-27）

C1 以前只是本节的文字判据，靠人读；现在由构建强制：

- **判据实现**：`build_site.birth_key()` 只取 `year/month/day/hour/gender/city`（`name`/`note`/`longitude` 不参与判重），
  `find_duplicate_births()` 扫产物 `charts`。重复 → 抛 `DuplicateBirthError`，CLI 打印
  `BUILD FAIL：birthInfo 重复：a=b（1990 5 15 4 male 成都）` 并退出 1，**不写** `charts.js`。
- **负例自测**：`build_site.py --selftest` 端到端拷贝两份同生辰 fixture → 必红且点名两盘；
  另测 `birth_key` 无视标签字段、不同生辰不误报、`allow_duplicates=True` 才放行。
- **放行口**：`--allow-duplicate-birth` 显式降级为 stderr `WARN`（与 `--allow-missing` 同风格）；不加即红。
- **同一判据覆盖漂移校验**：`check-site-drift.py` 捕获同一异常，输出 `SITE DATA FAIL`，不再抛 traceback。
- 产物结构不变（无新增顶层字段），因此 `charts.js` 无需重生成。

### C3 已落成断言（2026-11-28）

C3（公开可暴露）以前也只是文字判据，靠人读；现在由构建强制，三道口子：

- **源头口径**：`build_site.find_fixture_marks()` 查公开盘（`required=True`）的 `birthInfo`：带 `note` 字段、
  或任何字段值以 `calibration:`/`note:`/`internal:`/`private:` 开头即报。私有盘（`fixtures/real-1990/`、
  `fixtures/calibration/`）不在此列——那本来就是回归器材目录。
- **产物口径**：`build_site.find_internal_marks()` 扫产物 `charts[].birth`。字段必须在白名单
  `PUBLIC_BIRTH_FIELDS`（`year/month/day/hour/gender/city`）内——多出 `note`/`name`/`longitude` 即报；
  字符串值以 `calibration:`/`note:`/`internal:`/`private:` 开头也报。`build_payload` 把源头与产物两组命中合并后
  交 `_emit_or_raise()`：命中 → 抛 `InternalMarkError`，CLI 打印
  `BUILD FAIL：birth 含内部标记：<盘>（<字段>）` 并退出 1，**不写** `charts.js`。
- **真实生辰口径**：`find_private_but_required()` 抓「`fixtures/real-1990/` 下的盘被写成 `required=True`」——
  那等于要求公开仓带上真生辰。`--selftest` 断言该列表为空、且 CHARTS 里的私有盘 `required` 全为 `False`；
  **生产构建也守这条**（2026-12-07 起）：`build_payload` 里由 `check_private_births()` 把关，命中即抛
  `PrivateBirthError`，构建打红且不写 `charts.js`——见下节「守门链：规则真被生产入口调用」。
- **负例自测**：`build_site.py --selftest`（44 项）覆盖：干净 `birth` 不误报；多出 `note`（字段越界 + 值带前缀两条都报）；
  多出 `name`/`longitude`；字段值带 `calibration:` 前缀；普通地名（成都）不误报；`InternalMarkError` 点名；
  `allow_internal=True` 才放行；端到端（出口）把带 `note`/`name`/`longitude` 的 fixture 喂进 `build_payload`，
  断言产物 `birth` 的键正好是白名单六个；端到端（源头）公开盘 fixture 带 `note` 必红、私有盘同样内容不报；
  且断言现有 `CHARTS` 的公开盘 fixture 一个内部标记都没有。
- **放行口**：`--allow-internal-marks` 显式降级为 stderr `WARN`（提示「勿提交此产物」），不加即红。
- **漂移校验同口径**：`check-site-drift.py` 捕获同一异常，输出 `SITE DATA FAIL`，不再抛 traceback。
- 现有 fixture 的 `birthInfo.note`（calibration 两盘）与 `name`/`longitude`（`sample-chart.json`）本来就**不**进产物，
  因此 `charts.js` 内容不变、无需重生成。

```powershell
python scripts/build_site.py --selftest      # 含 C3 负例（birth 带内部标记打红）
python scripts/build_site.py --allow-internal-marks   # 应急放行；产物带内部标记，禁止提交
```

### C2 已落成断言（2026-11-28）

C2（站点叙事需要它）原来只是一句「给外人看的示例，不是内部回归器材」，无法判；现在落成两个可判的点：

- **展品要有对外称呼**：`build_site.find_narrative_gaps()` 要求 `CHARTS` 每张盘的 `label` 非空，
  且不含内部词（`校准`/`calibration`/`回归`/`器材`/`内部`/`selftest`/`__`）——
  内部词意味着这个名字是写给维护者看的，不是写给读者看的。
- **器材不当展品**：fixture 落在器材目录 `EQUIPMENT_DIRS`（`fixtures/calibration/`）就不准进 `CHARTS`。
- **失败形态**：命中 → 抛 `ChartNarrativeError`，CLI 打印 `BUILD FAIL：盘缺对外叙事：<盘>（<原因>）` 并退出 1，不写 `charts.js`；
  放行口 `--allow-unnarrated`（stderr `WARN`）；`check-site-drift.py` 同口径输出 `SITE DATA FAIL`。
- `--selftest` 断言：现有 `CHARTS` 零缺口；空 label、含内部词的 label、器材目录 fixture 各自点名；
  `allow_unnarrated` 才放行；并验证 `build_payload` 里真会拦（不只函数层）。

### C4 已落成断言（2026-11-28）

C4（进集合后判据仍在喊真话）不新增机制，而是把已有负例当成判据的守门：

- `web/server.py --selftest` 里那条「calibration 盘在盘上真实存在、但不得出现在演示列表」，就是 C4 的断言——
  它同时证明 C1（不按目录 glob 发现）与 C3（器材不进展位）的默认配置没被推翻。
- `build_site.py --selftest` 另有同口径断言：「calibration 盘存在但不在 CHARTS」。

### 判据 ↔ 断言一致性（2026-11-28）

前面几节能一条条成立，靠的是人记得；现在靠 `scripts/check-criteria-parity.py` 强制：

- 文档侧：本文件「准入判据」表里每个 `C编号`（`| C1 | ... |` 行）；
- 代码侧：`scripts/*.py`、`web/*.py` 里的 `# [C1]` 标记，且标记必须贴在断言旁边（后 6 行内要有
  `expect(...)`/`raise`/`assert`/`check_*()`）；
- 四条规则任一不满足即红：判据表解析为空或编号重复、文档有而代码无标记（写了判据没人守）、
  代码标记在文档里已经没有这条（死链）、标记后面没有断言（标签白挂）。
- 自带负例自测（6 项）：`python scripts/check-criteria-parity.py --selftest`。

新增判据时的手顺序：先在本文写上 C 编号 → 在代码里写出会打红的断言 → 把 `# [Cx]` 贴在断言上方 → 跑本检查。

### 判据的负例真被 CI 执行（2026-12-05）

上一节只证明「标记贴住断言」，证不了「那条断言真被执行过」——负例可能写在一个 CI 根本不跑
的脚本里，或那个步骤带着 `continue-on-error`（失败不阻断，等于没跑）。现在由
`scripts/check-criteria-selftest.py` 把三段绑成一条链：

- 文档侧：本文「准入判据」表里的每个 `C编号`（与上一节同一份表，解析口径复用 `check-criteria-parity.py`，不另写一份）；
- 代码侧：`scripts/*.py`、`web/*.py` 里的 `# [C1-selftest]` 标记——必须落在某个 `def _selftest` 函数体内，
  且紧邻 `expect(...)`/`assert`/`raise`（标签不许白挂）；
- CI 侧：`.github/workflows/ci.yml` 里必须真跑该文件的 `--selftest`，该步骤不得 `continue-on-error`，
  且该文件自己得认得 `--selftest` 这个参数（参数被忽略、脚本照常退出 0 的情形也算没跑）。

标记本身就是「这条判据的负例住在哪个脚本的 selftest」这份记录——不另设清单文件，免得清单与代码各走各的：

- `C1` 生盘独立 → `scripts/build_site.py --selftest`：「产物内 birthInfo 重复 -> 抛 DuplicateBirthError 且点名两盘」
- `C2` 站点叙事需要它 → `scripts/build_site.py --selftest`：「CHARTS 缺对外叙事 -> 抛 ChartNarrativeError 且点名」
- `C3` 公开可暴露 → `scripts/build_site.py --selftest`：「公开盘 fixture 带 note -> 抛 InternalMarkError」
- `C4` 进集合后判据仍在喊真话 → `web/server.py --selftest`：「calibration 盘存在但不在 CHARTS 时不上演示页」

> 别把上面这份落点表写成 `| C1 | ... |` 的表格：判据表解析器扫的是全文里 `| C编号 |` 开头的行，
> 多一张表就等于把同一条判据定义了两遍，两个检查都会打红。

八类断链各自必红（判据无落点、标记死链、不在 selftest 函数体内、标签白挂、CI 没跑那个 selftest、
CI 步骤 continue-on-error、文件不认 `--selftest` 参数、判据表解析为空），自带负例自测：
`python scripts/check-criteria-selftest.py --selftest`。

反向的漏洞另由 `scripts/check-selftest-coverage.py` 守：仓内每个认 `--selftest` 的脚本（不止本节这四个 C）
都得被 CI 真跑，否则那个 selftest 就是孤儿——负例一次都没执行过，规则却「看起来有守着」。

新增判据时的手顺序（接上一节）：先在本文写上 C 编号 → 在代码里写出会打红的断言 → 把 `# [Cx]` 贴在断言上方 →
在同一个 `def _selftest` 里贴上 `# [Cx-selftest]` → 确认 CI 用 `--selftest` 跑了那个脚本 → 跑本检查。

### 何时重议（满足任一才翻案）

1. 真要做公开的「高/低共同体感 A/B 对照」：另建独立 `birthInfo` 的对照盘（或做成一页对照视图而非两张独立盘），并同步改本判据、
   `build_site` 自测与 `web/server.py` 负例；
2. `test-f1-regression.py` 不再依赖这两盘（例如改用真实盘锚点），器材退役；
3. 站点叙事从「逐盘展示」变成「指标对照」，`CHARTS` 语义本身改变。

三条都未发生前，不要「顺手加进 CHARTS 让它可演示」。

```powershell
python web/server.py --list-fixtures        # 不起服务，直接看可选盘 + 缺盘
python web/server.py --selftest             # 盘清单只认 CHARTS 的负例自测（CI 跑这条）
```

## 守门链：规则真被生产入口调用（2026-12-07）

前面几节能证明「规则写了」「负例被 CI 跑了」「selftest 不孤儿」，但都没证明一件事：
**生产入口真的调了那条规则**。实测过的症状：把 `scripts/check-site-drift.py` 的生产入口改成不调规则
（`diff = None`），`python scripts/check-site-drift.py` 与 `--selftest` 两步 CI 仍全绿——
规则被改成永远 OK，selftest 却查不出来。

现在由 `scripts/check-rule-wiring.py` 补这一刀（静态调用图，AST 分析），七条判定：

1. 守门脚本 = 同时具备 selftest 入口、`--selftest` 参数字面量、`main` 入口的 `scripts/*.py` 与 `web/*.py`；
2. 声明义务：每个守门脚本必须声明 `PRODUCTION_RULES`（它承诺由生产入口执行的规则函数名），
   没声明 / 声明为空 / 名字对不上函数 → 红；
3. 生产可达：声明的规则函数必须能从 `main()` 到达，且路径不得经过 selftest 分支（否则等于「只有自测在用」）→ 红；
4. 取值消费：生产路径上的调用必须消费返回值，裸调用（把结果丢了）等同没调 → 红；
5. 漏声明扫尾：名字像规则（`find_` / `check_` / `verify_` / `describe_` / `detect_` 前缀）却只在 selftest 里被用的函数，
   要么接进生产路径，要么在 def 行标 `# [test-only]` 说明它只是测试夹具 → 红；
6. 声明表失真：规则函数已在生产路径上跑，却没进 `PRODUCTION_RULES` → 红；
7. 守门本身失效：仓内一个守门脚本都认不出来 → 红。

已知边界（静态分析的固有局限）：抓得住「不调规则」与「调了不用结果」，抓不住「调用之后又被覆盖」——
那类语义突变靠 selftest 与评审兜底。

### 本轮抓到的真洞：C3 真实生辰口径（已修）

新守门第一遍就抓出一个真洞：`find_private_but_required()`（C3 真实生辰口径）以前**只在 selftest 里断言**，
生产构建根本不查——本地把真生辰盘改成 `required=True`，构建照样把真实生辰写进 `charts.js` 并随 Pages 公开出去。
现在它接进了生产路径：`build_payload` 里由 `check_private_births()` 把关，命中即抛 `PrivateBirthError`，
构建打红且不写 `charts.js`；显式 `--allow-internal-marks` 才降级为 WARN（与 C3 其余两道口子同一个放行口）。

### 命令

```powershell
python scripts/check-rule-wiring.py           # 规则真被生产入口调用（生产不调规则 / 只调不消费 / 漏声明 必红）
python scripts/check-rule-wiring.py --selftest # 负例自测（12 项）
```

## 回滚

`charts.js` 是生成物，回滚只需 `git checkout -- docs/data/charts.js` 或重新跑 `build_site.py`，不要手改。
