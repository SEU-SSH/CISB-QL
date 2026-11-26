# 真实仓库测试基座

该目录包含当前使用的六份表格式 IR、确定性生成器、逐步填表驱动、CodeQL 验证器及回归样例。从项目根目录调用 `python -m pipeline`。复制整个 `pipeline/` 到另一工作区也可使用同一入口。

## 对已有数据库运行查询

全部命令在仓库根目录执行。当前发布的六个案例共用一个包 `pipeline/final/`，查询文件按案例编号命名，例如 `pipeline/final/b-8.ql` 与 `pipeline/final/b-21_l-9.ql`。包使用 `codeql/cpp-all@12.4.0`，对应 CodeQL CLI 2.27.4。[查询文件与依赖锁](final/)

**整包运行**。在下面的命令中换入目标 C/C++ 数据库路径，即可一次运行全部查询。CLI 将每条查询的结果写到数据库的 `results/local/cisb-final/<案例ID>.bqrs`。在 VS Code 中先选择数据库，再到资源管理器右键 `pipeline/final/` 文件夹，选择 **CodeQL: Run Queries in Selected Files**。

```bash
codeql database run-queries databases/oracles/b-8 ./pipeline/final/
```

**运行单个案例**。以下命令检查 b-8 编译，并在新的 `--out` 目录写入 `result.bqrs`、原始结果 `rows.json`、源码位置 `locations.json` 和命令回执 `receipt.json`。查询输出的前两列是该 Spec 约定的两个源码实体。

```bash
python3 -m pipeline list
python3 -m pipeline compile b-8
python3 -m pipeline run b-8 --database databases/oracles/b-8 --out runs/b8-original
```

`compile`、`run` 和 `regress` 默认读取 `pipeline/final/<案例ID>.ql`。指定其他查询时可使用 `--query /path/to/pack/file.ql`。设置环境变量 `CODEQL_PATH` 可指定这些命令调用的 CLI。

## 离线重放与回归

```bash
python3 -m pipeline replay b-8 --out runs/b8-replayed
python3 -m pipeline regress b-8 --out runs/b8-regression
```

默认重放读取 `pipeline/cases/<案例ID>/rows.json` 中的原始 IR，校验冻结文件与历史记录的 SHA-256，并按历史查询的哈希核对重放结果。生成的查询和包配置只写入本次 `--out` 目录。

回归逐例按文件、起始行和列核对两列实体，同时检查额外绑定。每个样例使用独立数据库，默认路径为 `databases/regression/<案例ID>/<样例>`。缺失时从随附 C 源码建库，需安装 GCC。

## 预览和新生成

```bash
python3 -m pipeline preview b-8 --out runs/b8-input
.venv/bin/python -m pip install -r pipeline/requirements.txt
.venv/bin/python -m pipeline generate b-8 --out runs/b8-new
python3 -m pipeline regress b-8 --query runs/b8-new/final/query.ql --out runs/b8-new-regression
```

`preview` 将首条请求的构造资料写入 `preview.json`。`generate` 会访问已配置的主、备用模型服务，依次请求各条件的一行 IR，并通过只读 MCP 查库。请使用独立的新生成目录。新查询编译成功后，驱动将其发布为 `pipeline/final/<案例ID>.ql`。单次运行目录保留 `rows.json`、当次查询 `final/query.ql` 及调用、填项和编译回执。要离线重放这次生成的 IR，可向 `replay` 传入 `--rows runs/b8-new/rows.json`。

本机使用项目根目录的 `.env` 中的 `DS_API_KEY`、`DS_API_URL` 及可选的 `FALLBACK_DS_*`。MCP 启动配置位于 `.vscode/mcp.json`，迁移到其他机器时也可设置 `MCP_SERVER_ENTRY` 和 `MCP_NODE`。补丁版本和重建命令见[MCP 部署说明](tools/README.md)。

| 目录 | 内容 |
|---|---|
| `cases/<案例>/frozen/` | 语义输入、模块表格、API/关系目录、生成模板、QL 包锁 |
| `final/<案例ID>.ql` | 单个共享 CodeQL 包中的当前发布查询 |
| `cases/<案例>/history/` | 原始生成、编译、回归与重放记录 |
| `generation/` | 模型请求、只读 MCP、填表纠错及编译驱动 |
| `regression/<案例>/` | 十例 C 源码和预期实体配对 |
| `evidence/` | 迁移验证与六条正式查询的历史生成记录 |

2026-11-20，使用 CodeQL CLI 2.27.4 和 `codeql/cpp-all@12.4.0` 重跑六个案例的正式查询，60 项全部通过。30 个正例各命中一对预期源码实体，30 个反例均为零行。运行 `python3 -m unittest pipeline.tests.test_replay` 可复核查询重放、依赖锁和反向支配检查。[12.4.0 回归结果](evidence/cpp-all-12.4.0.json)

上一版 CLI 2.27.3 与 `codeql/cpp-all@12.3.0` 的 60 项回归结果、QL 包清单、依赖锁及六份冻结哈希均已归档。[12.3.0 回归结果](evidence/cpp-all-12.3.0.json) · [12.3.0 依赖归档](evidence/pack-12.3.0.tar.gz)

原始实验使用 CLI 2.27.2 和 `codeql/cpp-all@7.0.0`。历史归档保存了当时的包清单、依赖锁和六例冻结文件的哈希。[原始依赖归档](evidence/pack-7.0.0.tar.gz) · [原始回归结果](evidence/verification.json) · [原始 oracle 实测结果](evidence/original-oracles.json)
