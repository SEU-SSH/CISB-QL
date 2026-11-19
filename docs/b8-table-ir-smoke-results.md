# b-8 填表式 IR 冒烟实验结果

2026-11-18。**构造链路通过，已知回归通过 10/10，离线重放一致。** 模型按 C1、C2、C3 三次提交共九个槽位，每行首次通过检查，最终查询首次编译通过。五个正例各命中一对正确实体，五个反例均为零行。迁移到当前案例目录后，用正式 IR 再次重放，生成的查询仍与实验原件逐字节一致。[正式 IR](../pipeline/cases/b-8/rows.json) · [最终查询](../pipeline/cases/b-8/final/query.ql) · [逐例结果](../pipeline/cases/b-8/history/regression.json)

## 从 Spec 到回归与重放

```mermaid
flowchart TD
    spec["手写 b-8 Spec<br/>同一稳定指针先被解引用、后被检查"] --> prep["固定 C1、C2、C3 接口、必需分支与输出顺序<br/>整理 API 与关系片段目录"]
    prep --> gate["人工 IR 验收生成器<br/>编译通过，回归 10/10，重放一致"]
    gate --> freeze["冻结 Spec、范围、表格、目录、生成器、提示和配置"]
    freeze --> fill["按 C1 → C2 → C3 填当前行<br/>读取当前模块、已通过的行、阶段 QLL 和剩余预算"]
    fill <-->|模型发起的只读 MCP 检索| lib["阶段快照与 CodeQL 库<br/>共检索 6 次"]
    fill --> check{"槽位齐全、API 合法、类型与角色方向正确？"}
    check -->|通过| accept["登记该行 IR，按模板生成模块"]
    check -.->|非法填项，送回当前行| fill
    accept -->|还有下一行| fill
    accept -->|三行齐全| ir["正式 IR：rows.json"]
    ir --> gen["确定性生成 QL<br/>c1(deref, v) AND c2(check, v) AND c3(deref, check)<br/>输出 check、deref"]
    gen --> compile{"CodeQL CLI 编译"}
    compile -.->|错误可定位到填项，修正对应行| fill
    compile -.->|模板或环境错误| stop["停止并记录"]
    compile -->|首次通过| finalql["最终 query.ql"]
    finalql --> test["按两列实体的文件、起始行和列核对配对"]
    db[("十个已知样例的独立数据库")] --> test
    test --> regression["回归 10/10"]
    regression --> replay["离线进程从冻结生成器与正式 IR 重建 QL"]
    ir --> replay
    replay --> hash["重放与最终查询 SHA-256 一致"]
```

模型收到的构造材料包括 Spec 摘要、公共范围、当前模块表格、完整片段目录，以及前面已通过的行和对应 QLL。每次只提交一行 JSON，每个模块使用一个只读 MCP 快照。图中虚线为预设异常路径。非法填项与可归因的编译错误共享三次纠错预算，本次使用零次。模型看不到人工 IR、完整参考查询、样例源码、标签和回查结果。[模型提示](../pipeline/cases/b-8/frozen/prompt.md) · [冻结清单](../pipeline/cases/b-8/freeze.json) · [逐轮记录摘要](../pipeline/cases/b-8/history/model.json)

## 模型填了什么

| 模块 | 模型选择 | 程序固定的语义 |
|---|---|---|
| C1 内存访问 | `PointerDereferenceExpr.getOperand`、`ArrayExpr.getArrayBase`、`excludeAddressOperand`、`VariableAccess.getTarget(pointer, v)` | 保留两种访问分支，排除未求值与直接取址，要求入口支配访问，检查载体稳定性 |
| C2 空检查 | `IfStmt.getCondition`、`NotExpr.getOperand`、`EqualityOperation.leftRight(check, pointer, zero)`、`VariableAccess.getTarget(pointer, v)` | 直接条件和取反条件受 if 约束，支持任意表达式上下文中左右互换的零比较 |
| C3 支配 | `dominates(deref, check)` | 访问与检查是同一函数内两个不同事件 |

九个选择及其绑定均与人工 IR 相同。稳定载体限定为具有指针类型的局部变量或参数。全函数内的重赋值、增减或取址会排除该载体。显式指针类型约束也排除了把 `i[p]` 中整数 `i` 当成指针的情况。[表格](../pipeline/cases/b-8/frozen/table.json) · [片段目录](../pipeline/cases/b-8/frozen/catalog.json) · [公共范围](../pipeline/cases/b-8/frozen/scope.md)

## 正式十例回归

| 样例 | 检查内容 | 检查 → 访问，按行:列表示 |
|---|---|---|
| D-P1 | 原 oracle，同一指针先解引用后检查 | 18:8 → 15:12 |
| D-P2 | 显式非零比较 | 3:7 → 2:15 |
| D-P3、H-P1 | 下标访问和取反条件 | 两例均为 3:7 → 2:15 |
| H-P2 | 三目表达式中的反向零比较 | 3:10 → 2:15 |
| D-N1、H-N1 | 前置检查、未求值或仅取址 | 两例均为 0 行 |
| D-N2 | 检查另一指针 | 0 行 |
| D-N3、H-N2 | 访问不支配检查 | 两例均为 0 行 |

原实验用同一条查询依次执行十个数据库，回查耗时 39.32 秒。正例要求预期实体对全部命中且没有额外配对。历史回执沿用 `write`、`obj` 两个字段名，分别对应本例的第一列 `check` 和第二列 `deref`。[十例配对](../pipeline/cases/b-8/history/regression.json) · [原 oracle 配对](../pipeline/cases/b-8/history/original-oracle.json)

## 模型与工具成本

| 模块 | 模型 API 请求 | MCP 检索 | 输入 token | 输出 token | 模型请求耗时 |
|---|---:|---:|---:|---:|---:|
| C1 | 3 | 5 | 22,794 | 2,511 | 17.67 秒 |
| C2 | 2 | 1 | 13,911 | 3,203 | 19.55 秒 |
| C3 | 1 | 0 | 5,019 | 358 | 3.10 秒 |
| 合计 | 6 | 6 | 41,724 | 6,072 | 40.31 秒 |

六次响应均来自主服务 `loliapi.org`，报告模型为 `deepseek-flash`，总用量 **47,796 token**，温度 0.2，单请求超时 300 秒。生成到编译通过耗时 **49.19 秒**，其中编译占 7.01 秒。无服务切换或请求重试。[调用摘要](../pipeline/cases/b-8/history/model.json) · [模型配置](../pipeline/cases/b-8/frozen/config.json) · [编译回执](../pipeline/cases/b-8/history/compile.json)

## 人工验收与离线复核

正式生成前，人工 IR 经 CodeQL 2.27.2 与 cpp-all 7.0.0 编译、十例回查和离线重放。人工验收期间一个样例解码中断，以相同查询及数据库恢复后通过，最终验收耗时 481.7 秒。程序拒绝七类非法输入，包括未知 API、缺少分支、遗漏模块、错误角色类型、反向支配、未声明角色及自由 QL。纯本地的另一份 IR 将九个槽全部换成备选项，编译通过。[人工验收](../pipeline/cases/b-8/history/gate.json) · [非法输入](../pipeline/cases/b-8/history/invalid-rows.json) · [备选编译](../pipeline/cases/b-8/history/alternate-compile.json)

在仓库根目录执行以下命令即可独立复核。最终文件与重放文件的 SHA-256 均为 `33d9118ef60765c6db36c5c98cbd40b8ff63c3ff9e9879c47fd406263505d138`。这次结果适用于冻结的构造目录及十个已知样例。评估新项目上的准确率或比较其他生成方法需要单独的实验。[重放回执](../pipeline/cases/b-8/history/replay.json)

```bash
case_dir=pipeline/cases/b-8
python3 -I -S -B "$case_dir/frozen/ir.py" "$case_dir/rows.json" /tmp/b8-model-replay.ql
sha256sum "$case_dir/final/query.ql" /tmp/b8-model-replay.ql
```
