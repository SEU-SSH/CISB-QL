# CISB 查询生成与验证

六个案例当前发布的 CodeQL 查询集中在 `pipeline/final/`，每个案例一个同名 QL 文件。联合案例 b-21/l-9 的文件名为 `b-21_l-9.ql`。[查询包](pipeline/final/)

在仓库根目录运行以下命令，可对同一个 C/C++ 数据库一次执行六条查询。每条查询的 BQRS 结果保存在该数据库的 `results/` 目录下。

```bash
codeql database run-queries databases/oracles/b-8 ./pipeline/final/
```

在 VS Code 中先选择目标 CodeQL 数据库，再到资源管理器右键 `pipeline/final/` 文件夹，选择 **CodeQL: Run Queries in Selected Files**。单例运行、生成发布与离线重放见[操作说明](pipeline/README.md)。

| 资源 | 入口 |
|---|---|
| 六个案例的冻结生成资料与 IR | [案例目录](pipeline/cases/) |
| 单库 oracle 和逐例回归 | [48 个原始 oracle](data/oracles/README.md) · [60 项回归](pipeline/regression/) |
| 已验证的方案与历史方案的取舍 | [研究记录](docs/README.md) · [旧实验效果摘要](docs/retired-experiments.md) |
| Spec 与数据来源 | [手写 Spec](specs/manual/README.md) · [数据来源记录](data/provenance.json) |
