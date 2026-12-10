# Spec 到 Condition 分层生成：机理层与实现层隔离设计方案

保存日期：2026-12-04。状态：架构设计与讨论纪要（尚未实施）；按 [项目工作记忆](../AGENTS.md) 约定，本文面向**优先减少漏报（FN）、容忍适度误报（FP）**的探索阶段目标，覆盖当前活跃的四个核心机制（`b-8`、`b-21_l-9`、`l-8`、`b-6`/`l-2`，暂不含搁置的 `l-15`）。

依据：[语义约束细化与强度控制方案](20261203-spec-constraint-strength-control.md) · [自动化 PoC 验证实验结果](20261202-poc-verification-results.md) · [b-8 冻结渲染器](../pipeline/cases/b-8/frozen/ir.py) · [b-6 冻结布局](../pipeline/cases/b-6/frozen/layout.json) · [b-6 冻结表格](../pipeline/cases/b-6/frozen/table.json)

---

## 1. 概念辨析：何谓“机理不变量”与“语法/载体限制”混写在同一层

在从手写 Spec（[specs/manual/](../specs/manual/)）展开为 `frozen/scope.md` 再编译为 [pipeline/final/](../pipeline/final/) 查询的过程中，当前实现将两类性质截然不同的约束无差别地用 `and` 拼进同一个 `c1`/`c2`/`c3` 谓词和同一份范围说明中，未做层级隔离：

| 对比维度 | **CISB 编译器触发不变量**（机理层） | **为简化 QL 实现而引入的语法/载体限制**（实现层） |
|---|---|---|
| **决定者** | C/C++ 语言规范 + 编译器优化 Pass（DSE、空指针消除、常量传播等） | 当前 CodeQL 查询编写成本（规避复杂别名、SSA、跨过程分析） |
| **违背它的后果** | **根本不是该类 CISB**（编译器不会触发该优化，或属于合法折叠） | **依然是真实 CISB**（编译器照样会触发优化，只是当前查询“看不见”） |
| **与 FP/FN 的关系** | 漏写或写松 → **偏离 CISB 语义，产生假阳性（FP）** | 写得过死 → **扼杀常见 C 写法，产生大量漏报（FN）** |
| **约束调节原则** | **死线，不可放宽**（仅能修补漏口） | **可调节扩展面，优先放开以降低 FN** |

### 1.1 现有查询中的三组典型“混写”实例

1. **`b-8`（[b-8.ql](../pipeline/final/b-8.ql)）**：
   - **机理不变量**：`not deref.isUnevaluated()`、排除 `&*p` 直接取址、`dominates(deref, check)`（不满足则编译器不会由解引用推断非空并消除后续判空）。
   - **混写的载体限制**：`stable(v)` 要求全函数 `not exists(v.getAnAssignment())` 且无 `&v`（一刀切排除了 `p = zmalloc(...)` 与末尾 `p = NULL`）；`c1` 仅支持 `PointerDereferenceExpr`（`*p`）和 `ArrayExpr`（`p[i]`），漏掉了 CodeQL `cpp-all` 中单独归类为 `PointerFieldAccess` 的 `p->field`；`c2` 裸指针分支限定 `IfStmt.getCondition()` 顶层，排除了 `if (p && ...)`。
2. **`b-21_l-9`（[b-21_l-9.ql](../pipeline/final/b-21_l-9.ql)）**：
   - **机理不变量**：写零操作不具编译器保留语义；从清零点到对象生命周期结束的所有路径上无内容读取与地址逃逸。
   - **混写的载体限制**：`objectFor` 仅接受 `ArrayType` 和字面 `"malloc"`，`endFor` 对堆对象硬性要求同函数调用 `"free"`（连 [b-21/original.c](../data/oracles/b-21/original.c) 无 `free` 直接返回的情形也会漏报）；`stable(v)` 中的 `not exists(AddressOfExpr ...)` 将 C 密码学最常见的栈结构体清零 `memset(&ctx, 0, sizeof(ctx))` 直接封杀。
3. **`b-6` / `l-2`（[b-6.ql](../pipeline/final/b-6.ql)）**：
   - **机理不变量**：被写对象实际定义带 `const`（非仅访问指针带 `const`）；写入指向该对象且发生在初始化完成之后。
   - **混写的载体限制**：`supportedObject` 仅限标量整数或指针（排除了 `const struct` 与 `const` 数组）；`c2` 要求左值解引用宽度严格等于对象总字节数 `target.getType().getSize() = obj...getSize()`（排除了字段写入与 `memcpy` 覆盖），且中转指针最多 1 跳且全函数零赋值（`stableRelay`）。

### 1.2 混写带来的两个直接后果

- **放宽约束时极易“放错对象”**：由于机理线与简化假设在 `scope.md` 与 `table.json` 中处于平级，无论是人工还是 LLM 想降 FN 时，容易误把机理不变量放水（如早期用行号顺序替换 `dominates`、用 `localFlow` 替代全到达定义），却不敢拆真正导致漏报的 `stable(v)` 或 `supportedObject`。
- **漏报无法归因**：在真实仓库跑出 0 命中（如 `b-6`/`l-2` 在首批 10 仓库全为 0）时，无法判断是“仓库确实不存在该 CISB 机理”，还是“撞上了 QL 的临时语法限幅”。

---

## 2. 围绕两点核心思考的工程诊断

针对“拆分机理层与实现层”以及“为何现有填表 IR 生成的约束过强、如何让模型生成更多语义等价的实现/载体层”两点思考，核查冻结代码（[b-8/frozen/ir.py](../pipeline/cases/b-8/frozen/ir.py)、[b-6/frozen/layout.json](../pipeline/cases/b-6/frozen/layout.json)、[b-6/frozen/table.json](../pipeline/cases/b-6/frozen/table.json)）可确认：

1. **现有填表 IR 的卡点不在“模型不敢放宽”，而在“框架把窄实现写死进了不可变骨架”**：
   - `layout.json` 的 `header` 与 `modules`（以及 `b-8` 的 `HEADER` 与 `TEMPLATES`）把 `stable(v)`、`supportedObject`、`stableRelay` 和固定 2 分支 `or` 结构固化成了只读脚手架；
   - 开放给模型填写的槽位绝大多数是**同义 API 拼写二选一**（例如 `PointerDereferenceExpr.getOperand` vs `getChild[0]`、`assignment_target.getLValue` vs `assignmentChild`），且 `validate_row` 强制单选一格并拒绝任何新增分支或自定义谓词。
2. **因此改造的关键不是抛弃确定性拼装退回整段自由写 QL，而是“重切冻结边界”**：把真正必须锁死的**机理不变量**留在只读骨架，把**载体与语法实现**全部解放出来作为受控的可扩展层。

---

## 3. 架构改造：冻结机理层（`mechanism.qll`）+ 抽象 Hook 接口

将当前每例混写在一起的 `layout.json` 拆分为两个显式层次，二者仅通过固定的 CodeQL 抽象谓词签名（Hook）对接：

```mermaid
flowchart TD
    S["手写 Spec (@specs/manual/*.md)"] --> M["冻结机理层 mechanism.qll<br/>(只读：不变量 + 组合逻辑 + select)"]
    S --> H["抽象接口与正交维度卡 hooks.json<br/>(Hook 签名 + import 白名单 + 载体维度)"]
    H --> G1["轨道 1：表式多选析取 + 策略档位<br/>(multi_select + L0/L1/L2 目录)"]
    H --> G2["轨道 2：单 Hook 受限谓词合成<br/>(维度卡片驱动 + 只读 MCP 查库)"]
    G1 --> V["变体库 variants/*.qll<br/>(独立子谓词 impl_hook_v1, v2, ...)"]
    G2 --> Q{"变体级隔离门禁<br/>静态签名检查 + 单变体编译<br/>+ 机理负例零破防 + witness_c 增量验证"}
    Q -->|"通过"| V
    Q -->|"失败：隔离丢弃，不污染其余变体"| X["记录失败原因"]
    M --> R["确定性渲染器 ir.py<br/>自动 or 拼接选中变体 + 记录 manifest.json"]
    V --> R
    R --> QL["高召回可执行查询 query.ql<br/>(保留 SHA-256 离线重放与变体来源标注)"]
    QL --> POC["真实仓库扫描 -> pipeline/poc 差分编译去假阳"]
```

### 3.1 机理层设计原则与 `b-8` 重切示例

- **机理层去载体化**：`mechanism.qll` 中不再出现 `stable(v)`、`VariableAccess`、`PointerDereferenceExpr`、`ArrayType` 等具体语法或载体类型；跨条件连接也从固定 `Variable v` 升级为抽象表达式对 + `impl_same_value` 谓词，使实现层可自由采用 `stable(v)`、区间无重定义、`SsaDefinition` 或 `GlobalValueNumbering`。

```ql
// mechanism.qll（冻结，模型只读不可修改）
predicate matches(Expr check, Expr deref) {
  exists(Expr p_deref, Expr p_check |
    // ---- 可变实现层 Hook（支持多变体 or 拼装） ----
    impl_deref(deref, p_deref) and
    impl_null_check(check, p_check) and
    impl_same_value(p_deref, p_check) and
    // ---- 冻结机理不变量 ----
    not deref.isUnevaluated() and
    not exists(AddressOfExpr a | a.getOperand().getUnconverted() = deref) and
    deref.getEnclosingFunction() = check.getEnclosingFunction() and
    deref != check and
    dominates(deref, check) and
    // ---- 可选机理级否定屏障 ----
    not impl_prior_null_guard(deref, p_deref)
  )
}
```

### 3.2 四个活跃机制的机理核与抽象 Hook 划分

| 案例 | 冻结在 `mechanism.qll` 的不变量 | 开放给实现层生成的抽象 Hook 签名 |
|---|---|---|
| **`b-8`** | 实际求值、非直接取址、同函数不同事件、`dominates(deref, check)` | `impl_deref(deref, p)`、`impl_null_check(check, p)`、`impl_same_value(p1, p2)`、`impl_prior_null_guard(deref, p)` |
| **`b-21_l-9`** | 写零不具编译器保留语义；清零至生命周期终点无后续观察与逃逸 | `impl_target_obj(e, obj)`、`impl_zero_wipe(wipe, dst)`、`impl_lifecycle_end(wipe, obj, end)`、`impl_observes_or_escapes(use, obj)` |
| **`l-8`** | 提升后左操作数真实位宽、`dominates(shift, check)`、移位前未证出安全界 | `impl_nonzero_lshift(shift, amount, width)`、`impl_zero_or_overflow_check(check, val)`、`impl_result_flows(shift, val)`、`impl_safe_guard(shift, amount, width)` |
| **`b-6` / `l-2`** | 对象实际定义带 `const`、排除自身 `Initializer` 子树、初始化完成后写入 | `impl_const_obj(obj)`、`impl_write_op(write, target_addr)`、`impl_addr_binds_to(target_addr, obj)` |

### 3.3 多变体确定性拼装

实现层的每条载体变体都声明为遵循同一签名的独立子谓词（如 `impl_deref_v1_star`、`impl_deref_v2_subscript`、`impl_deref_v3_arrow_field`），由 `ir.py` 按 `manifest.json` 确定性 `or` 拼接为主 Hook：

```ql
predicate impl_deref(Expr deref, Expr p) {
  impl_deref_v1_star(deref, p) or
  impl_deref_v2_subscript(deref, p) or
  impl_deref_v3_arrow_field(deref, p) or
  impl_deref_v4_nonnull_arg(deref, p)
}
```

这保证每个变体可**独立开关、独立统计命中与消融归因**，同时完整保留离线重放的 SHA-256 确定性。

### 3.4 与三层格结构表示的关系（理论模型 $\leftrightarrow$ 工程架构）

本文的“机理层与实现层隔离”与 [语义约束细化与强度控制方案](20261203-spec-constraint-strength-control.md) 中提出的三层格结构表示 $Q(\ell^+, \ell^-) = \mathcal{K}_{\text{CISB}} \land \Phi^+(\ell^+) \land \neg \Psi^-(\ell^-)$ 并非两套独立方案，而是**同一设计的“工程落地架构”与“语义抽象模型”**：

| 三层格结构表示（语义约束模型） | 两层隔离架构（`pipeline/` 工程落地） | 映射与保障机制 |
|---|---|---|
| **$\mathcal{K}_{\text{CISB}}$（不可变机理核）** | **冻结机理层 `mechanism.qll`** | 模态量词（`dominates` / 后向支配）、`not isUnevaluated()` 及顶层 `and`/`not` 组合写死在只读文件中，从物理上锁死不变量 |
| **$\Phi^+(\ell^+)$（正向载体格：`L0 ⊆ L1 ⊆ L2`）** | **实现层的正向 Hook 多变体 `or` 并集**（如 `impl_deref`、`impl_same_value`、`impl_const_obj`） | 在 `manifest.json` 中往同一正向 Hook 增量 `or` 追加已验收变体，**由构造本身保证单调集合包含** $M_D(L_0) \subseteq M_D(L_1) \subseteq M_D(L_2)$ |
| **$\neg \Psi^-(\ell^-)$（否定屏障格：$\ell^-_{\min} \sqsubseteq \ell^-_{\text{strict}}$）** | **实现层挂载在 `not` 下的否定 Hook**（如 `not impl_prior_null_guard`、`not impl_observes_or_escapes`） | 同属实现层 Hook 管理但受反单调极性约束：在 `not (...)` 内 `or` 追加排除变体（如补 `ReturnStmt`/字段逃逸），外层结果集单调收缩 |

以 `b-8` 为例，在冻结 `mechanism.qll` 后，通过 `manifest.json` 挑选实现层变体集合，实质上就是在格上选定一个强度坐标 $(\ell^+, \ell^-)$：

- `L0`：`{v1_star, v2_subscript}` + `stable(v)`；
- `L1`：`L0 ∪ {v3_arrow_field, v4_compound_null_check}` + `interval_no_redef`；
- `L2`：`L1 ∪ {v5_nonnull_arg}` + `gvn_or_ssa`。

二者互为前提：**格结构为实现层多变体扩展划定了“只做单调增量 `or` 并集、区分正负 Hook 相反极性”的语义纪律**（探索阶段可固定否定 Hook 在最小底线 $\ell^-_{\min}$，集中扩充正向 Hook 变体以抬升 $\ell^+$、降低 FN）；而**机理/实现两层隔离使格结构能够直接接入现有的确定性 `ir.py`、工具源码变体生成与模型微调闭环**。

---

## 4. 生成机制调整：让模型产出更多语义相同的实现/载体层

在 `mechanism.qll` 锁死语义主干后，可通过“双轨受控生成”逐步放开实现层的表达自由度，专攻降低 FN：

### 4.1 轨道 1（低风险表式升级）：多选析取槽位 + 策略目录化

- **取消单选分支写死**：将 `table.json` 中的单选槽位改为 `multi_select` 开放数组槽位（如 `deref_forms: ["indirect", "subscript", "pointer_field", "nonnull_arg"]`），`ir.py` 自动用 `or` 渲染所有选中片段。
- **将 `HEADER` 辅助谓词下放为可选策略槽**：把 `stable(v)`、`supportedObject`、`stableRelay` 移入 `catalog.json` 作为 `L0` 选项，并列提供 `L1`（区间无重定义、`const struct`/数组、栈 `struct`）和 `L2`（`GlobalValueNumbering`、`SsaDefinition`、`DataFlow::localFlow`、`memcpy`）。

### 4.2 轨道 2（释放 LLM 泛化能力）：单 Hook 维度卡片驱动的受限谓词合成

为避免人工维护 `catalog.json` 仍遗漏 C 写法（如此前漏掉 `PointerFieldAccess`），开放**单个 Hook 局部谓词体（约 5–15 行 QL）**给模型合成，并配置四项防失控机制：

1. **正交载体维度卡片（Axis Cards）驱动多样化提案**
   - 不采用模糊的“请生成更多写法”（容易只产出 `p == 0` / `0 == p` 类表面同义改写），而是在 `hooks.json` 中按正交维度分批提示模型提案：
     - **语法操作维度**：如解引用按 `{一元 *, 下标 [], 结构体指针 ->, 标准 nonnull 库调用实参}` 提案；写操作按 `{普通赋值 =, 复合赋值/自增减, 字段/下标写, memcpy/memset 写}` 提案；
     - **对象形态维度**：按 `{标量, 数组, 结构体/联合体, 结构体成员, 自定义堆分配器族}` 提案；
     - **值/地址绑定维度**：按 `{同变量零赋值, 区间无重定义, SSA 同版本, GVN 同值, localFlow 强转传播}` 提案。
2. **开放只读 CodeQL MCP 查标准库类继承树**
   - 引导模型通过只读 MCP 检索 `cpp-all` 类层次（如 `FieldAccess` 子类、`AssignExpr`、`semmle.code.cpp.valuenumbering.GlobalValueNumbering`、`semmle.code.cpp.controlflow.SSA`），主动发现人工编写目录时容易遗漏的 AST 与数据流原语。
3. **变体级权限围栏与编译隔离（Per-Variant Quarantine）**
   - 模型每次提交固定结构：`{"hook", "variant_id", "imports", "predicate_body", "witness_c"}`；
   - `ir.py` 静态校验仅允许白名单 `import`、签名与 `hooks.json` 完全一致、严禁覆盖 `mechanism.qll` 保留谓词；
   - 每个变体单独与 `mechanism.qll` 组合编译；单变体编译失败仅消耗局部小预算（最多 2 轮修复），失败即隔离丢弃，不影响其余已通过变体。
4. **成对最小 C 见证 + 三道准入门禁**
   - 要求模型随每条新变体附带一段 10–20 行最小 C 见证代码 `witness_c`（旧变体抓不到、新变体能抓到），依次通过三道自动检查才合入最终查询：
     1. **机理负例零破防**：新变体接入 `mechanism.qll` 后，重跑该案例核心机理反例集（如 `b-8` 的 `sizeof(*p)`、`&*p`、不支配反例；`b-6` 的仅视图 `const` 反例）必须保持 **0 误报**；
     2. **相对旧变体净增量有效**：在 `witness_c` 上旧变体集合未命中而新变体精准命中（自动滤除等价废话变体）；
     3. **编译器因果抽检**：用宿主机 `gcc`/`clang` 对 `witness_c` 做控制组 vs 优化组汇编对比，确认该 C 载体写法确实会触发对应 CISB 优化，避免引入无编译效应的纯语法变体。

---

## 5. 借助现成工具生成多形态 C 源码变体（“工具确定性生成 + 模型选择与微调”）

在轨道 2 中，如果完全依赖 LLM 从零编写不同写法的 C 见证代码 `witness_c` 或凭空想象 C 载体，仍容易出现覆盖盲区或引入非预期语法错误。更稳妥的工程分工是**不让模型直接从零生成整段源码，而是将源码的物理生成交给现成确定性工具，让模型聚焦于“选变换规则、筛代表样本、做局部微调”**（与 [11 月 13 日讨论](discussion-11-13.md) 中“AI 给参数/种子 + 确定性工具生成”的思路一致）。

### 5.1 可直接利用的五类现成工具

#### 1. 直接源码级保语义重写工具（Source-to-Source）

| 工具 / 家族 | 核心原理与出处 | 适配的 CISB 活跃案例与可生成载体形态 | 接入成本与特点 |
|---|---|---|---|
| **Coccinelle（SmPL）** | Linux 内核官方级 C 语义补丁与 AST/CFG 模式重写引擎（Ubuntu 可直接 `apt install coccinelle`） | **`b-8`**：`*p` $\leftrightarrow$ `p[0]` $\leftrightarrow$ 封装进 `struct` 形成 `s->f`；`T *p = e;` $\leftrightarrow$ 声明赋值分离；`if (p)` $\leftrightarrow$ `if (p != NULL)` / `if (p && cond)` / 三目<br>**`b-21_l-9`**：局部数组 $\leftrightarrow$ `struct ctx; memset(&ctx, 0, sizeof(ctx))`；`memset` $\leftrightarrow$ `bzero` / `for` 清零循环<br>**`b-6`/`l-2`**：`*(T *)&c = v` $\leftrightarrow$ 多跳指针中转 / `memcpy` | **成本最低、最推荐**；确定性、可组合，一套通用指针/变量载体 `.cocci` 规则可跨案例复用 |
| **Tigress** | 学术界成熟的 C-to-C 保语义多样化框架（免费可用） | 局部标量/指针打包进结构体成员（自然产生 `p->field` 与 `const struct` 变体）；`if-else` / `switch` / 条件表达式互转；临时变量注入与函数切分 | 一行命令做结构级变形；需仅启用轻量保语义变换，避免重度混淆扭曲原优化点 |
| **Clang LibTooling 变异器（`GrayC` / EMI 家族）** | 基于 Clang AST 的保语义源码变异器，代表工作包括 `GrayC`（ISSTA 2023，`conf/issta/Even-MendozaSDC23`）与 EMI 家族 `Orion`（PLDI 2014，`conf/pldi/LeAS14`）、`Hermes`（OOPSLA 2016，`conf/oopsla/SunLS16`） | 在保持输入等价前提下注入死/活控制流分支、额外赋值、别名中转与表达式改写，专攻 **`b-8` 支配与重赋值边界**、**`l-8` 移位结果跨分支传递** | 本仓库 [extractor.py](../pipeline/poc/extractor.py) 已接通 `libclang`，也可直接编写轻量级 Clang AST Rewriter |
| **`egg`（E-graph 等价饱和引擎）** | 给出代数/位运算/布尔重写规则，毫秒级枚举同一语义表达式的全部等价语法树（POPL 2021，`journals/pacmpl/WillseyNWFTP21`） | **`l-8`**：枚举 `1 << k`、`res == 0`、`!res`、`res != 0`、`k & 31` vs `(unsigned)k < 32` 等等价移位、判零与掩码形式<br>**`b-8`**：枚举空指针判空的全部布尔等价形 | 擅长表达式级完备枚举，适合作为 `l-8` 与 `b-8` 的条件表达式扩展器 |

#### 2. 间接生成 C 源码的两条高价值路线

| 路线与现成工具 | 间接生成机制 | 对本项目的独特价值 |
|---|---|---|
| **编译降级 → IR 变换 → 反吐 C 源码**（`clang` + `opt` + **`llvm-cbe`** / **CIL**） | `oracle.c` $\xrightarrow{\text{clang -emit-llvm}}$ LLVM IR $\xrightarrow{\text{opt (mem2reg/sroa/simplifycfg)}}$ 变形 IR $\xrightarrow{\text{llvm-cbe}}$ 新 C 源码（或用 CIL 做 C-to-C 规范化降级） | `llvm-cbe` 产出的 C 天然包含分离声明与赋值、显式指针/整数强转、临时指针中转与拆解后的控制流，可把干净的玩具 oracle 自动变为接近真实工程复杂度的载体，精准拷打 `stable(v)` 与单跳中转假设的 FN |
| **真实仓库粗筛 → 差分最小化缩减**（`clang-query`/`Semgrep` + **`C-Reduce`** / **`Perses`**） | 先在真实仓库或 [dataset-info.csv](../data/dataset-info.csv) 的历史提交（如 `l-9` 的 15 个 Linux DSE 提交、`l-2` 的 2 个 `const` 提交）中粗筛候选，再以“GCC/Clang 控制组 vs 优化组差分触发 CISB”作为判定脚本，用 `C-Reduce`（PLDI 2012，`conf/pldi/RegehrCCEEY12`）或 `Perses`（ICSE 2018，`conf/icse/SunLZGS18`）缩减出 15 行级最小真实 C 变体 | 产物 100% 源自真实代码库且经编译器实证触发 CISB，彻底避免人造语法与真实项目脱节 |

### 5.2 “工具确定性生成 + 模型选择与微调”四步协同闭环

```mermaid
flowchart TD
    S["手写 Spec + 已知漏报维度"] --> P["Step 1: 模型选变换配方<br/>(仅输出工具规则/参数 JSON，不从零写 C)"]
    P --> T["Step 2: 现成工具确定性生成 C 变体<br/>(Coccinelle / Tigress / egg / llvm-cbe / C-Reduce)"]
    T --> C{"Step 3: GCC/Clang 差分门禁 + CodeQL 试跑<br/>筛出“仍触发 CISB 但当前查询漏报 (FN)”的真变体"}
    C -->|"不触发优化：自动丢弃"| D1["无效变形"]
    C -->|"当前查询已命中：归档回归"| D2["已覆盖回归集"]
    C -->|"真触发且漏报 (FN)"| F["Step 4: 模型选择与定点微调<br/>① 剔除怪异样本并挑选 Top-K 代表 C 变体<br/>② 必要时对工具产物做局部清洗（重过编译差分）<br/>③ 对照真实 AST 多选或小步微调 impl_* 谓词"]
    F --> G["重跑机理负例零破防 + 增量命中验收 -> 合入 variants/"]
```

| 协同环节 | 现成工具职责（确定性执行与硬校验） | 模型职责（仅做规划、挑选与小步微调） |
|---|---|---|
| **1. 变换规划** | 维护固定 C 变换算子库（`.cocci` 规则包、`Tigress` 开关、`egg` 规则、`opt` pass） | 读 Spec 与当前盲区，**仅输出结构化变换配方 JSON**，不手写整段 C 代码 |
| **2. 源码产出** | 工具按配方对种子 oracle 重写，或经 `llvm-cbe`/`C-Reduce` 间接产出新 C 源码 | 不直接生成完整 C 文件，消除源码层语法幻觉 |
| **3. 语义筛查** | 复用 [pipeline/poc/](../pipeline/poc/) 的 GCC/Clang 控制组差分剔除破坏优化的变体，CodeQL 自动标出 FN 变体并导出 AST | 从通过编译验证的候选中**筛选结构差异大、贴近真实 C 习惯的 Top-K 代表变体**，剔除机械变形引入的冗余怪异样本 |
| **4. 局部微调** | `ir.py` / CodeQL 编译器做签名与权限检查；核心机理负例集做零破防门禁 | ① 对 `llvm-cbe` 等工具产出的少量不自然写法做**局部清洗微调**（微调后必须重过编译差分）；<br>② 对照 FN 变体的真实 CodeQL AST，优先从 `catalog.json` 多选组合，缺口处再对单个 `impl_*` 谓词做**局部小步微调** |

---

## 6. 具体工程设置清单与最小试点路线

### 6.1 对照 `pipeline/` 的五项配置调整

| 配置维度 | 现有填表 IR 设置 | 双层隔离改造设置 |
|---|---|---|
| **冻结文件划分** | `table.json` + `catalog.json` + `layout.json`（机理与载体混写） | 拆为 `mechanism.qll`（只读机理核）+ `hooks.json`（抽象签名、import 白名单、正交维度卡）+ `variants/`（已验收变体库，兼容旧 `catalog.json`） |
| **校验器与渲染器** | `validate_row` 强制单选同义词，拒绝额外分支 | 支持 `multi_select` 析取数组与 `custom_variant` 受限谓词体；静态拦截对 `mechanism.qll` 保留名的越权修改 |
| **模型采样参数** | 全程低温 `0.2`，每模块提交单一 JSON 行 | **两阶段温度**：变体提案/配方规划阶段 `T = 0.4–0.6` 激发多载体多样性；单变体微调与编译修复阶段 `T = 0.0–0.2` 保证收敛 |
| **可重放与版本锁** | `rows.json` 决定性渲染 QL | 新增 `manifest.json` 记录入选 `variant_id` 列表及内容哈希，`ir.py` 确定性 `or` 拼装，完整保留 SHA-256 离线重放能力 |
| **真实库溯源与熔断** | 输出仅含两列实体，无来源变体归因 | 查询结果可附加 `variant_id` 来源列；单变体在单仓库命中超过阈值（如 `> 200` 行）自动标记“高噪待审”熔断，其余变体直接送入 [pipeline/poc/](../pipeline/poc/) 差分编译验证 |

### 6.2 推荐的第一批最小试点

建议不一次性重构全部案例，优先选取两个最具代表性的活跃机制在现有 10 个真实仓库上做端到端对照试点：

1. **`b-8`（验证 AST 盲区 + 值载体解绑的召回增量）**：先用少量 `Coccinelle`（或 `libclang`）通用规则把 `b-8` oracle 确定性变形为 `p->field`、声明赋值分离、复合逻辑判空（`&&`/`||`/三目）等 C 变体并过 GCC/Clang 差分门禁；随后将 `stable(v)` 从机理层剥离，通过双层隔离让模型对照漏报变体 AST 微调接入 `PointerFieldAccess` 与 `GVN`/`SSA` 同值绑定，观察原本 0 命中的 `nginx`、`curl`、`tmux`、`libpng` 等结构体密集型仓库的真实命中与 `pipeline/poc/` 证实 CISB 增量。
2. **`b-6` / `l-2`（验证聚合对象与多跳流打破 10 仓库 0 命中）**：结合 `Coccinelle` 载体变换与 [dataset-info.csv](../data/dataset-info.csv) 中 `l-2` 历史提交的 `C-Reduce`/`Perses` 最小变体，剥离 `supportedObject` 标量/等宽限制与 `stableRelay` 单跳限制，通过双层隔离接入 `const struct`/数组、字段写入、`memcpy`/`memset` 目标与 `DataFlow::localFlow` 地址传递，检验能否在真实 C 工程中首次召回并由差分编译验证真实 `const` 覆写候选。
