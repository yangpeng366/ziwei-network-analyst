# 真实盘验证流水线（本地一次性）

> 真实盘 = `fixtures/real-1990/` 下的真生辰盘，**gitignore，不入仓**。本文写清楚「要跑真实盘
> 验证，需要什么、按什么顺序跑、产物落在哪、为什么不进 CI」。
> 相关口径见 [core-factors.md](core-factors.md)「F1 口径与验证边界」。

## 一句话

F1 在**真实盘上的判别力尚未验证**；仓内可复现的验证只有两条（合成盘序关系 + 受控扰动语义验，
都不需要引擎与网络）。想看真实盘数据，按下面三步走一遍——**这是本地一次性动作，不进 CI、不作口径依据**。

## 前置（三件，缺一即止）

| 前置 | 是什么 | 怎么来 | 落点 |
|---|---|---|---|
| 上游排盘引擎 | `ziwei-doushu`（`generateChart()`） | `git clone https://github.com/Renhuai123/ziwei-doushu`，再 `npm install`；另需 `npm install iztro@2.5.8 lunar-javascript@1.7.3 tsx@4.19.0 --no-save --no-package-lock`（`scripts/install-engine-deps.ps1`） | 引擎根：`$env:ZIWEI_ENGINE_ROOT`，不设则取**仓的同级目录** `..\ziwei-doushu` |
| 语料 | `year-1990.jsonl`（约 742MB，解压后同量级） | `scripts/download-year-1990.ps1`（走上游 GitHub Release，需 `curl.exe` 与 `zstd`） | `data/v4-sample/`（gitignore） |
| 私有盘目录 | 真生辰盘的存放处 | 由 dump 步骤生成 | `fixtures/real-1990/`（gitignore） |

引擎缺失时脚本会自己喊：`Assert-EngineRoot` 抛「Upstream chart engine not found…」（见
`scripts/lib/repo-paths.ps1`），不必等到 tsx 在空目录里乱跑。

## 顺序（四条命令）

```powershell
# 1) 语料：下载 + 解压到 data/v4-sample/year-1990.jsonl
pwsh -File scripts/download-year-1990.ps1

# 2) 真盘：调上游 generateChart() 出一批真生辰盘（需要引擎；产物落在 fixtures/real-1990/）
pwsh -File scripts/run-dump-real.ps1        # 进度与退出码见 work/dump-real.meta

# 3) 转换：把真盘逐个转成 .hypergraph.json
pwsh -File scripts/run-recompute.ps1        # 进度见 work/recompute.meta

# 4) 看分布（只读，不改因子）
python scripts/inspect-real-distribution.py  # -> progress/real-1990-distribution.json
python scripts/calibrate-real-1990.py       # -> progress/calibration-real-1990.json（仅相关性参考）
```

## 产物落在哪（全部 gitignore）

| 路径 | 内容 | 大小量级 |
|---|---|---|
| `data/v4-sample/` | 语料（`.zst` 与解压后的 `.jsonl`） | 约 742MB ×2 |
| `fixtures/real-1990/` | 真生辰盘 + 各自的 `.hypergraph.json` | 数十张盘 |
| `progress/*.json` | 分布巡检与相关性结果 | 几十 KB |
| `work/*.meta`、`work/*.out` | 两条脚本的运行痕迹 | 小 |

## 为什么这些不进 CI

1. **口径不许**：`calibrate-real-1990.py` 拿语料里的「人缘好/贵人/合作」这类软标签算相关性，
   只作参考。本项目口径是「语料只引用位置、作 prompt 参考，不对语料软标签冻权重」——
   拿软标签当判别力依据，等于对软标签拟合权重，与口径相反。
2. **会静默腐烂**：私有盘与语料都只在本机。2026-12-15 同类事故：xerj 索引只剩一份文件，
   三周没人发现。CI 依赖一个「本机才有的目录」等于把这种腐烂写进流水线。
3. **太重**：语料 742MB + 引擎安装，进 CI 矩阵不划算。

仓内因此只留两条不依赖引擎与网络的验证：`scripts/test-f1-regression.py`（序关系）、
`scripts/test-f1-semantics.py`（口径语义）。

## 注意事项

- **重 IO 别放底座盘**：语料解压、批量转换都是元数据密集型操作。若 `data/` 落在外接底座两盘（E 盘 / F 盘），
  按主规约「勿在外接底座盘上跑构建与大文件拷贝」，先放到内置盘。
- **别提交**：以上目录都在 `.gitignore`；真生辰绝不可进公开仓。构建期有 `C3` 守门拦着
  （私有盘被声明 `required=True` 时构建打红且不写 `charts.js`，见 [site-data.md](site-data.md)）。
- **回滚**：删掉 `data/v4-sample/`、`fixtures/real-1990/`、`progress/` 即可；仓内文件不受影响。
