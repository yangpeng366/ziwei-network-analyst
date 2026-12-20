# 参与 Ziwei Network Analyst

感谢参与。本项目定位是**解释层**：确定性算因子，LLM 只做翻译。

## 规矩（不可破）

1. **不重排盘**：星曜位置、亮度、四化、大限只信 `ziwei-doushu` 引擎输出或 `fixtures/`。
2. **不拟合软标签**：禁止用解读语料的断语软标签去调四因子权重。
3. **不绝对断言**：只写势能方向、风险带宽、可干预点。
4. **不改分数**：LLM 只能润色措辞，不能改 `score` / `reading`。
5. **语料只引用位置**：短摘 + 出处；倪师原话非商用。
6. **六亲参考受限**：不作为唯一依据。

## 改因子后必跑

```powershell
python scripts/test-f1-regression.py
python scripts/test-f1-semantics.py
python scripts/test-f3-semantics.py
python scripts/test-f2-semantics.py
python scripts/test-f4-semantics.py
```

第一条校验 高协作 > 样本 > 低协作 的**排序**（合成盘造的，验的是标签）；
第二条用**受控扰动**验 F1 口径**语义**（关系宫内满权 / 三方溢出弱计 / 别处零影响 / 忌重罚 / 自化同外宫档）；
第三条验 F3 口径**语义**（只有忌算数 / 本命重于时序 / 非活跃层零影响 / 覆盖三方四正 / 自化忌计入 / 关系宫热点加成）。
第四条验 F2 口径**语义**（state×degree / 忌权加权 / 加权抬位 / top3 集中度 / state 倍率 / reading 阈值）。
第五条验 F4 口径**语义**（窗口边界 / 重叠 +0.25 / 忌触 +0.2 / 0.95 封顶 / 默认 0.35 / 读法阈值）。
五条都挂了不要提交；口径明细见 `docs/core-factors.md`。

## 提交前自检

```powershell
python scripts/check-no-abs-paths.py            # 禁盘符硬编码 + 每个 .ps1 均 dot-source repo-paths.ps1 + 文档正文（docs/、skill/、仓根 *.md）禁绝对路径
python scripts/check-no-abs-paths.py --selftest # 规则自身的负例自测（负例打红 / 围栏放行 / 白名单放行 / URL 不误判）
python scripts/check-matter-lexicon.py            # 速查表与 catalog 生成结果逐字一致（改词/多行/少行会打红并点名行号）
python scripts/check-matter-lexicon.py --selftest # 负例自测（CRLF 只归一、BOM/改词/多行/末尾空行必红）
python scripts/check-site-drift.py                # 静态站数据与生成结果一致（集合/顺序/字段/顶层字段/缺盘留痕）
python scripts/check-site-drift.py --selftest     # 负例自测（格式异常必红，BOM/无分号/空白变体放行）
python scripts/build_site.py --selftest           # 缺盘纪律自测（缺仓内必需盘必红，缺本地私有盘必入 missing_charts）
python scripts/check-criteria-parity.py           # 文档判据表 ↔ 代码断言标记一致（缺断言/死链/标签白挂必红）
python scripts/check-criteria-parity.py --selftest # 判据↔断言规则的负例自测
python scripts/check-criteria-selftest.py       # 判据的负例真被 CI 执行（C 编号 → selftest 落点 → CI 真跑）
python scripts/check-criteria-selftest.py --selftest # 负例自测（八类断链必红：CI 未跑/continue-on-error 等）
python scripts/check-selftest-coverage.py         # 无孤儿 selftest：仓内每个认 --selftest 的脚本都得被 CI 真跑
python scripts/check-selftest-coverage.py --selftest # 负例自测（孤儿 selftest / continue-on-error 必红）
python scripts/check-rule-wiring.py             # 规则真被生产入口调用（生产不调规则 / 只调不消费 / 漏声明 必红）
python scripts/check-rule-wiring.py --selftest   # 负例自测（生产不调规则 / 裸调用丢返回值 / 漏声明 / 声明失真 必红）
python scripts/check-retrieval-index.py           # 检索锚句的源侧证据还在 docs 里（索引烂掉时靠 --live 在活核对）
python scripts/check-retrieval-index.py --selftest # 负例自测（源侧证据失效 / 零命中 / 命中错文件 必红）
```

缺 fixture 不再静默 skip：仓内必需盘缺了构建直接打红且不写 `charts.js`；本地私有盘（`fixtures/real-1990/`，
不入仓）缺了会显式 WARN 并记进产物顶层 `missing_charts`，让少盘可 diff。细则见 `docs/site-data.md`。

改了任一 `check-*.py` 的规则（正则 / 放行口 / 扫描范围 / 比对口径）必须跑对应 `--selftest`，CI 也会跑。
只在真实文件上「看着没报错」不算验证——规则被改成永远 OK 也是没报错。

- [ ] 没有硬编码机器路径：仓库内路径由脚本自身位置派生，引擎路径请走 `ZIWEI_ENGINE_ROOT`
- [ ] PowerShell 脚本先 `. (Join-Path $PSScriptRoot 'lib\repo-paths.ps1')` 取 `$RepoRoot` / `$EngineRoot`，不写盘符
- [ ] `.ps1` 只写 ASCII（Windows PowerShell 5.1 把无 BOM 文件按 ANSI 解码，中文会解析失败；要写中文请落到 `.md`）
- [ ] 新增文件 UTF-8 无 BOM
- [ ] 演示页仍能出白话与提示包
- [ ] README 的用法与实际命令一致

## 代码布局

- `packages/hypergraph/chart2hypergraph.py`：chart→超图→因子（纯函数，无 IO）
- `packages/plain_reading/explain.py`：白话生成
- `packages/matter_query/map.py`：事项→宫位
- `packages/matter_query/prompt_pack.py`：可粘贴提示包
- `scripts/lib/repo-paths.ps1`：仓根 / 引擎根的单一派生点（`$RepoRoot`、`$EngineRoot`、`Assert-EngineRoot`）
- `web/server.py`：本地演示页

## 提交信息

中文或英文均可，动词开头，说明「改了什么行为」而非「改了哪些文件」。
