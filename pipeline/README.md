# 真实仓库测试基座

该目录包含当前使用的六份表格式 IR、确定性生成器、逐步填表驱动、CodeQL 验证器及回归样例。从项目根目录调用 `python -m pipeline`。复制整个 `pipeline/` 到另一工作区也可使用同一入口。

## 对已有数据库运行查询

以下命令运行保存的 b-8 正式查询，在新目录中写入 `result.bqrs`、原始结果 `rows.json`、源码位置 `locations.json` 和命令回执 `receipt.json`。真实项目数据库可直接替换例子中的 oracle 库路径。查询输出的前两列按各个 Spec 的约定关联两个源码实体。

```bash
python3 -m pipeline list
python3 -m pipeline compile b-8
python3 -m pipeline run b-8 --database databases/oracles/b-8 --out runs/b8-original
python3 -m pipeline run b-8 --database /path/to/project-codeql-db --out runs/b8-project
```

运行自定义查询时用 `--query /path/to/pack/query.ql` 指定已配好依赖的包内文件。扫描只需 Python、CodeQL CLI 和数据库。当前实测 CLI 为 2.27.2，查询包锁定 `codeql/cpp-all@7.0.0`。可以用环境变量 `CODEQL_PATH` 指定 CLI。

## 离线重放与回归

```bash
python3 -m pipeline replay b-8 --out runs/b8-replayed
python3 -m pipeline regress b-8 --out runs/b8-regression
```

重放使用该案例的冻结目录和 `rows.json`，校验冻结输入的 SHA-256，并将生成的文件与保存的正式 QL 比对。回归按文件、起始行和起始列核对两个实体，同时检查额外绑定。每例使用独立数据库，默认路径为 `databases/regression/<案例>/<样例>`。缺失时从随附 C 源码静态建库，需安装 GCC。历史模型结果位于每例的 `history/`。三个入口均可离线使用。

## 预览和新生成

```bash
python3 -m pipeline preview b-8 --out runs/b8-input
.venv/bin/python -m pip install -r pipeline/requirements.txt
.venv/bin/python -m pipeline generate b-8 --out runs/b8-new
python3 -m pipeline regress b-8 --query runs/b8-new/final/query.ql --out runs/b8-new-regression
```

`preview` 将首条请求的构造资料写入 `preview.json`。`generate` 会访问已配置的主、备用模型服务，依次请求各条件的一行 IR，并通过只读 MCP 查库。请使用独立的新生成目录。成功后得到 `rows.json`、`final/query.ql` 及逐次调用、填项和编译回执。对新行离线重放时，向 `replay` 传入 `--rows runs/b8-new/rows.json`。

本机使用项目根目录的 `.env` 中的 `DS_API_KEY`、`DS_API_URL` 及可选的 `FALLBACK_DS_*`。MCP 启动配置位于 `.vscode/mcp.json`，迁移到其他机器时也可设置 `MCP_SERVER_ENTRY` 和 `MCP_NODE`。补丁版本和重建命令见[MCP 部署说明](tools/README.md)。

| 目录 | 内容 |
|---|---|
| `cases/<案例>/frozen/` | 语义输入、模块表格、API/关系目录、生成模板、QL 包锁 |
| `cases/<案例>/final/query.ql` | 可在 VS Code 或 CLI 直接运行的正式查询 |
| `generation/` | 模型请求、只读 MCP、填表纠错及编译驱动 |
| `regression/<案例>/` | 十例 C 源码和预期实体配对 |
| `evidence/` | 迁移验证与六条正式查询的历史生成记录 |

本次迁移的[编译及 60 项回归结果](evidence/verification.json)和[六个原始 oracle 实测结果](evidence/original-oracles.json)可用于核对新环境。运行 `python3 -m unittest pipeline.tests.test_replay` 可快速复核六条冻结查询。
