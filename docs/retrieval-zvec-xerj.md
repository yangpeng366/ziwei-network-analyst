# 检索策略：xerj + zvec

## 原则

**能检索就别猜；能抽样就别吞盘。**

## xerj（本机已装）

用途：规则、出处、设计文档、抽样 JSONL 的 BM25/hybrid。

建议 prefix：

| prefix | 内容 |
|---|---|
| `ziwei-rules` | 本仓库 docs + 证据卡 + 上游格局/四化摘要 |
| `ziwei-samples` | v4.0 按年抽样（如每年 100 盘）或结构模板库 |

起节点（auth 默认开；admin key 由 xerj 自行到 data dir 读，不必手抄到环境变量）：

```powershell
$env:PATH = "$env:LOCALAPPDATA\Programs\xerj;$env:PATH"
xerj --data-dir <data 目录> --port 9200   # 用完即停
```

**起之前先确认有没有在跑**（同一台机上第二个节点绑不上 9200，会白等一轮）：

```powershell
Get-CimInstance Win32_Process -Filter "Name='xerj.exe'" |
  Where-Object { $_.CommandLine -match '--port' } |
  Select-Object ProcessId, CommandLine
```

输出里的 `--data-dir/-d` 才是当前节点实际服务的目录，**以它为准**，不要照抄别处的路径。

2026-11-18 复核，在跑的 9200 节点命令行（原文摘录，块内是实测字面量）：

```powershell
xerj --insecure --port 9200 -d "E:\AI-Portable\xerj-data" -c "E:\AI-Portable\xerj-data\xerj.toml" --disable-feedback
```

2026-12-15 复核：这两个路径其实是**同一个目录**——E 盘那个 `AI-Portable\xerj-data`
是 junction，指向内置盘上的同名目录（`Get-Item` 的 Attributes 带 ReparsePoint）。
所以「两处 snapshot 指纹一致」不是巧合，是同一份文件；索引落在内置盘上，
底座盘掉链不会带走它。文档里仍写「先读进程命令行，以它为准」——这步本身没错。

- 已在跑：直接检索。
- 要重建：**加 `--fresh`**（见下节「索引曾经悄悄烂掉」）——不加就是空操作。
- 要换源目录：`--replace-prefix` 重建，别指望增量拼接。
- 没在跑：按上面命令起一个，用完即停，别留后台常驻进程。

索引本仓库文档（一个 prefix 只绑一个源目录）。`--fresh` 不可省——省略它会走客户端 resume journal，
把「已处理过的文件」当无事发生，整轮重建等于空操作：

```powershell
xerj autoindex D:\gitAll\ziwei-network-analyst\docs --prefix ziwei-rules --fresh
```

若报 `--prefix ziwei-rules already indexes a different folder`（历史 F 盘 `github` 目录残留下来的旧记录），
换源目录必须显式接力，否则不会写入：

```powershell
xerj autoindex D:\gitAll\ziwei-network-analyst\docs --prefix ziwei-rules --replace-prefix
```

检索：

```powershell
xerj search --prefix ziwei-rules "忌 = 关键失效算子"
```

**实测（2026-11-16）**：`--replace-prefix` 重建后 23 files / 122 records / 2 datasets
（`ziwei-rules-docs`、`ziwei-rules-examples`）；重建前只有 7 files / 9 records，源目录还指向已不存在的
旧 F 盘 `github\ziwei-network-analyst\docs`（已不存在）。关键句可命中：`忌 = 关键失效算子` → `core-factors.md`，
`唯一数据源 catalog.json version v2` → `matter-lexicon.md:4`。

**复核（2026-11-18，仓库从旧盘迁到当前仓根之后）**：节点在跑即可直接验，不必重建。

| 查询 | 命中 | score |
|---|---|---|
| `忌 = 关键失效算子` | `core-factors.md:1`（F3 行原文） | 2002.00 |
| `唯一数据源 catalog.json version v2` | `matter-lexicon.md:4` | 2001.00 |

重跑索引后本文自己也会被命中（自指命中）：`唯一数据源…` 的首条变成
`retrieval-zvec-xerj.md:60`，第二条才是 `matter-lexicon.md:4`；看到本文件排前面不是故障，
往下读一条即可。

当前索引属于 `run-20261116T112652Z-af58-0000`（`xerj autoindex map` 可查）：root 就是仓内 `docs`
（xerj 会以 `\\?\` 前缀的绝对路径原样打印），23 paths / 121 records（2026-11-18 增量重跑后；此前 122）。
**索引是快照，不是活视图**：仓库里改了 docs 就要重跑 autoindex，否则检索到的是旧句子
（判据：搜本轮新写入的句子 → `no match`，同时老句子仍命中）。而 `check-matter-lexicon.py` /
`check-site-drift.py` 抓不到这种漂移——它们只比对仓内文件，不比对 xerj 索引。

**复核（2026-11-22，本轮改了 `docs/site-data.md`）**：节点在跑，增量重跑 `xerj autoindex docs --prefix ziwei-rules`
→ `ok=true files=3 records=124 wall=20.1s`；重跑前搜新句只命中 `charts.js`/`app.js`（score 1.00 噪声），
重跑后命中 `site-data.md:28`（score 1002.00）。旧句回归未受影响：
`忌 = 关键失效算子` → `core-factors.md:1`（2002.00）、`以前缺盘只打印 skip (missing) 然后继续` → `site-data.md:19`（2002.00）。
注意：search 自动读的 admin key 与节点 data dir 指向同一份目录（junction，前一节已述），
指纹一致，所以检索结果不受影响。

## 索引曾经悄悄烂掉（2026-12-15 实测）

上面那串「实测（2026-11-16）/（11-18）/（11-22）」在本轮全部复现不了——不是文档记错了，
是**索引本身没了**。三个坑，逐条实测：

1. **索引会丢**。节点起来后 `xerj search --prefix ziwei-rules` 报
   `no indices named ziwei-rules-* —— this is not a search result; prefixes on this node: oe`。
   `xerj autoindex map` 里只剩 2026-10-26 那一次 run（root 是另一个仓库的 openeyes 目录），
   `ziwei-rules` 的两个 dataset 与 run 记录都不在；autoindex-catalog 的 snapshot 还停在
   generation 9 / max_seq_no 109——本文记的 generation 31 / max_seq_no 158 早已不是现状。
2. **重建会变成空操作**。按老文档直接跑 `autoindex ... --prefix ziwei-rules`，输出是
   `resuming from journal ... (24 files already done)`，看着像干完了；随后 `autoindex map`
   仍报 24 paths / 24 unique content，可**真实入索引的只有 `site-data.md` 一个文件**
   （`ax_path` 聚合实测：102 passages 里 13 条属 site-data.md，其余 23 个文件一条没有）。
   客户端 journal 在 `~/.xerj/autoindex/<hash>/journal.ndjson`，它把「已处理过的文件」直接跳过，
   只提交变化的那几个。**重建必须带 `--fresh`**。
3. **`=` 会打断查询**。索引残缺时查 `忌 = 关键失效算子` 是 no match（拆成 `关键失效算子`
   才有命中，而且只有 site-data.md）；索引补全后同一句命中 `core-factors.md`，score 2002.00——
   与 2026-11-18 记进本文的分数逐字一致。所以「查不到」有两种病因，别混。

补全后的实测（`--fresh` 重建）：`ok=true files=24 records=125 datasets=2 wall=20.9s`；
`ax_path` 聚合实测 24 个文件全部入索引（102 passages + examples 一份）；
`忌 = 关键失效算子` → `core-factors.md`（2002.00）、`唯一数据源 catalog.json version v2` →
`matter-lexicon.md`（43.19）、`规则真被生产入口调用` → `site-data.md:217`（17.73，本轮新写的句子）。

**`autoindex map` 报的是「发现了多少路径」，不是「索引里真有多少文件」**——它报 24 paths 时
真实入库可能只有 1 个文件。唯一可信的覆盖判据是 `ax_path` 聚合：

```powershell
$body = '{"size":0,"aggs":{"p":{"terms":{"field":"ax_path","size":60}}}}'
Invoke-RestMethod -Uri 'http://127.0.0.1:9200/ziwei-rules-docs/_search' -Method Post -Body $body -ContentType 'application/json'
```

## 守门：检索锚句（2026-12-15 起）

既然「检索可用」会静默失效，就别再靠人工在本文记一句「实测命中」——
`scripts/check-retrieval-index.py` 把这件事拆成两半，各管一半：

| 模式 | 判什么 | 谁能跑 |
|---|---|---|
| 默认（离线） | 每条锚句的**源侧证据短语**必须逐字在 `docs/<期望文件>` 里 | CI（无需节点） |
| `--live`（在活） | 每条锚句真检索，命中文件里必须有期望的那一份 | 本地（需节点在跑） |
| `--live --reindex` | 先带 `--fresh` 重建，再探针 | 本地 |

```powershell
python scripts/check-retrieval-index.py                  # 离线锚句核对（CI）
python scripts/check-retrieval-index.py --selftest        # 负例自测（CI）
python scripts/check-retrieval-index.py --live            # 在活探针
python scripts/check-retrieval-index.py --live --reindex  # 重建后探针
```

在活模式不打「跳过」而是打红：节点没在跑就是「检索不可用」，静默跳过等于没查。
锚句表在脚本头部（`ANCHORS`）：query 是检索串，expect 是期望命中的 `docs` 内文件，
phrase 是必须逐字存在的源侧证据。**改了 docs 里的句子，记得同步锚句表。**

**查询写法**：写一句原文连续片段最好命中；把多个中文词用空格拼成 OR 时弱命中会混进
`app.js` / `index.html`（score `1.00`）。看到 `1.00` 就换成原文整句重查，别当成语料缺失。

## v4.0 语料怎么用（1990 年样例已落地）

本地样例：`data/v4-sample/year-1990.jsonl`（约 742MB，gitignore）。

每行压缩字段：

| 字段 | 含义 |
|---|---|
| `k` | `YYYY-MM-DD-hour-gender` |
| `y/m/d/h/g` | 生辰 |
| `ms` | 命主星名 |
| `t` | **各主题字数**（int） |
| `c` | **各主题正文**（string） |

主题键：`overview personality love career wealth health family children move friends home spirit parents`

**正确用法**

1. 用 `y/m/d/h/g` 调上游 `generateChart()` 得结构盘
2. 本仓库算四因子
3. `c.love / c.friends / c.move` 只引用位置、作 prompt 参考（短摘+出处），**不**当 F1 回归标签

**错误用法**

- 把整段断语关键词频率当 ground truth（已实测：与 F1 Pearson 弱负相关，噪声大）
- 默认加载全量 56.6GB

## zvec（可选）

结构指纹 → 短解读。先 fixtures + 小样本。

## 与 Agent 的接口

1. 先算超图/`factors`
2. xerj 取规则证据
3. 可选：同结构 `c.*` 短摘
4. LLM 只翻译，标注 `retrieval`
