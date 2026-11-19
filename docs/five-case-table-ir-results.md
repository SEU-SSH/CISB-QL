# 五个手写 Spec 的填表式 IR 实验结果

2026-11-18。**b-6、l-2、l-8、b-21/l-9、l-15 各生成一条查询，五条均首次编译通过，已知回归通过 50/50，离线重放一致。** b-6 和 l-2 的首次提交都在自动绑定的槽位多写了 `args`，模型各修正一次后通过。其余三例首次填表即通过。五例合计 22 次模型请求、7 次模型发起的 MCP 查询和 124,021 token，主服务 `loliapi.org` 完成全部请求，响应模型均为 `deepseek-flash`。结合先前的 b-8，六例生成的查询都通过了十例已知回归。[b-8 冒烟报告](b8-table-ir-smoke-results.md)

| 案例 | 模块 / 槽位 | 回归 | 填表纠错 | 模型请求 / MCP 调用 | token | 构造耗时 | 实验产物 |
|---|---:|---:|---:|---:|---:|---:|---|
| b-6 | 3 / 4 | 10/10 | 1 | 5 / 2 | 26,822 | 34.5 秒 | [正式 IR](../pipeline/cases/b-6/rows.json) · [最终 QL](../pipeline/cases/b-6/final/query.ql) · [回查](../pipeline/cases/b-6/history/regression.json) · [重放](../pipeline/cases/b-6/history/replay.json) |
| l-2 | 3 / 4 | 10/10 | 1 | 6 / 3 | 44,355 | 63.6 秒 | [正式 IR](../pipeline/cases/l-2/rows.json) · [最终 QL](../pipeline/cases/l-2/final/query.ql) · [回查](../pipeline/cases/l-2/history/regression.json) · [重放](../pipeline/cases/l-2/history/replay.json) |
| l-8 | 4 / 5 | 10/10 | 0 | 4 / 0 | 16,421 | 37.0 秒 | [正式 IR](../pipeline/cases/l-8/rows.json) · [最终 QL](../pipeline/cases/l-8/final/query.ql) · [回查](../pipeline/cases/l-8/history/regression.json) · [重放](../pipeline/cases/l-8/history/replay.json) |
| b-21/l-9 | 3 / 3 | 10/10 | 0 | 4 / 2 | 24,962 | 42.0 秒 | [正式 IR](../pipeline/cases/b-21_l-9/rows.json) · [最终 QL](../pipeline/cases/b-21_l-9/final/query.ql) · [回查](../pipeline/cases/b-21_l-9/history/regression.json) · [重放](../pipeline/cases/b-21_l-9/history/replay.json) |
| l-15 | 3 / 4 | 10/10 | 0 | 3 / 0 | 11,461 | 22.5 秒 | [正式 IR](../pipeline/cases/l-15/rows.json) · [最终 QL](../pipeline/cases/l-15/final/query.ql) · [回查](../pipeline/cases/l-15/history/regression.json) · [重放](../pipeline/cases/l-15/history/replay.json) |

构造耗时从逐模块填表开始，计入工具调用和最终编译。各例的生成、编译和回归分别保存回执。当前案例目录中的正式 IR、生成器和最终查询均与历史实验的 SHA-256 对齐，迁移后已再次在独立 Python 进程中离线重放五例。[b-6 调用摘要](../pipeline/cases/b-6/history/model.json) · [l-2 调用摘要](../pipeline/cases/l-2/history/model.json) · [l-8 调用摘要](../pipeline/cases/l-8/history/model.json) · [b-21/l-9 调用摘要](../pipeline/cases/b-21_l-9/history/model.json) · [l-15 调用摘要](../pipeline/cases/l-15/history/model.json)

## 每例如何从 Spec 生成查询

```mermaid
flowchart TD
    spec["手写 Spec 与公共范围"] --> design["固定 C 条件、接口、复杂辅助谓词与输出顺序<br/>每个槽提供小片段目录"]
    design --> manual["人工 IR 验收<br/>编译、十例回查与重放，全备选组合编译、非法输入检查"]
    manual --> freeze["冻结每例的表格、片段、模板、生成器、提示和配置"]
    freeze --> fill["按模块提交一行 JSON<br/>模型读取当前行、已通过的行及其生成的 QLL"]
    fill <-->|可选只读 MCP 检索| library["独立阶段快照与 CodeQL 库"]
    fill --> valid{"当前行校验通过？"}
    valid -->|通过| record["保存 IR 行并生成模块"]
    valid -->|b-6、l-2 各一次格式纠错| fill
    record -->|还有模块| fill
    record -->|行已齐全| rows["保存正式 rows.json"]
    rows --> gen["套用固定模板组合条件，生成完整查询"]
    gen --> compile{"CodeQL CLI 编译"}
    compile -.->|可定位到填项的诊断| fill
    compile -.->|模板或环境错误| stop["停止并记录"]
    compile -->|五例均首次通过| query["每例一个最终 query.ql"]
    db[("每例十个已知样例库")] --> run["逐库核对两列实体的文件、行与列"]
    query --> run
    run --> results["50/50 通过"]
    results --> replay["仅用冻结文件和正式 IR 离线重放"]
    rows --> replay
    replay --> hash["五例 QL 的重放 SHA-256 均与正式查询相同"]
```

模型在已冻结的候选项中选择 API 或关系片段，并提交所需的角色顺序。每例在正式模型调用前均通过人工十例回归，全备选组合编译通过，五类非法输入均被拒绝。正式回归只使用定稿的查询。每一正例都要求全部标注实体对命中且没有额外绑定，每一反例要求零行。[人工验收示例](../pipeline/cases/b-6/history/gate.json) · [备选编译](../pipeline/cases/b-6/history/alternate-compile.json) · [非法输入](../pipeline/cases/b-6/history/invalid-rows.json)

## 模型选择与原始样例

| 案例 | 模板与模型选择 | 原 oracle 实测结果 |
|---|---|---|
| b-6 | 与 l-2 共用 const 对象的写入槽位及初始化边界，模型选择了备选的严格支配片段 | 第 19 行的写入与第 11 行的对象配对。[配对回执](../pipeline/cases/b-6/history/original-oracle.json) |
| l-2 | 使用与 b-6 相同的槽位，模型也选择了严格支配 | 第 7 行的写入与第 3 行的对象配对。[配对回执](../pipeline/cases/l-2/history/original-oracle.json) |
| l-8 | 由 C4 限定范围和掩码，保留四个模块 | 第 16 行的移位与第 17 行的比较配对。[配对回执](../pipeline/cases/l-8/history/original-oracle.json) |
| b-21/l-9 | 模板固定稳定别名和生命周期，模型选择目标实参、区间支配及保留清除 API 的片段 | 第 22 行的清除与第 18 行的分配配对。[配对回执](../pipeline/cases/b-21_l-9/history/original-oracle.json) |
| l-15 | 模型绑定调用与实现、返回表达式的操作数和后续用途的支配方向 | 原同名样例缺少调用后的同目标用途，预期与实际均为零行。C 机制正例命中调用与实现。[原 oracle](../pipeline/cases/l-15/history/original-oracle.json) · [正例配对](../pipeline/cases/l-15/history/regression.json) |

五例各正式生成一次，20 个槽位中 18 个选择与人工 IR 相同。固定模板承担了模块分解和复杂的语义约束。这次实验验证了模型在这些约束下完成填表并生成符合已知样例的查询。真实项目上的准确率和从全新 Spec 自动推导槽位仍需独立验证。l-15 的实测范围是 C 源码模型，原 ARM 汇编与运行时 ABI 仍待核验。[l-15 公共范围](../pipeline/cases/l-15/frozen/scope.md)
