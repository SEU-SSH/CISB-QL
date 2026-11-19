# CISB 查询生成与验证

项目使用表格式 IR，由模型逐条件选择 CodeQL API 和角色绑定，程序检查填项并确定生成查询。真实仓库测试从 `pipeline/` 启动。

```bash
python3 -m pipeline list
python3 -m pipeline run b-8 --database databases/oracles/b-8 --out runs/b8-check
```

把数据库路径换为真实项目的 CodeQL C/C++ 数据库即可复用正式查询。输出保留原始结果、源码位置和运行回执。[完整命令与配置](pipeline/README.md)

| 资源 | 入口 |
|---|---|
| 六个案例的冻结生成资料、IR 与 QL | [案例目录](pipeline/cases/) |
| 单库 oracle 和逐例回归 | [48 个原始 oracle](data/oracles/README.md) · [60 项回归](pipeline/regression/) |
| 已验证的方案与历史方案的取舍 | [研究记录](docs/README.md) · [旧实验效果摘要](docs/retired-experiments.md) |
| Spec 与数据来源 | [手写 Spec](specs/manual/README.md) · [数据来源记录](data/provenance.json) |
