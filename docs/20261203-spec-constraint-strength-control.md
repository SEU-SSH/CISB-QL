# 从手写 Spec 到展开条件的语义约束细化与强度控制方案

保存日期：2026-12-03。状态：研究设计与下一阶段实验扩展方案；配套 17 条 DBLP 原始文献记录已导出至 [20261203-spec-constraint-strength-control.bib](20261203-spec-constraint-strength-control.bib)。

依据：[手写 Spec 目录](../specs/manual/README.md) · [填表式 IR 实验结果](five-case-table-ir-results.md) · [首批真实仓库查询结果](20261126-first-repo-batch.md) · [自动化 PoC 验证实验结果](20261202-poc-verification-results.md) · [早期形式化讨论](20261013-cisb-spec-formalization.md) · [安全会议 IR 调研](20261113-security-conferences-ir-query-generation-survey.md)

---

## 1. 问题背景与核心诊断：双向约束失衡

在首轮冻结的六条查询（[pipeline/final/](../pipeline/final/)）中，手写 Spec（[specs/manual/](../specs/manual/)）经人工整理公共范围（`frozen/scope.md`）与小片段表（`frozen/table.json` + `frozen/catalog.json`）确定性编译为 CodeQL，在 60 个构造回归样例上达到 `60/60` 通过。但将其投入首批 10 个真实 C/C++ 仓库（共返回 24 行，已完成 17 行 / 11 个独立位点单文件差分 PoC 验证）后，暴露出**同一套展开条件同时存在“机理约束过松”与“载体约束过严”的双向失衡**：

| 失衡方向 | 实验表现（数据来源） | 展开过程中的具体根因 | 涉及文件与位置 |
|---|---|---|---|
| **机理过松 → 偏离 CISB 语义（假阳性）** | `b-8` 在 Redis Jemalloc `ctl.c` 命中 5 个位点（10 行），控制组 `-O1 -fno-delete-null-pointer-checks` 同样折叠，实测全部 `not_cisb` | [b-8_spec.md](../specs/manual/b-8_spec.md) 仅要求 `deref` 支配 `check`，未排除“`deref` 本身已被前序显式判空（`VERIFY_READ` 宏）合法支配保护”的情形 | [b-8.ql](../pipeline/final/b-8.ql) `c3` |
| **机理过松 → 量词反转（假阳性）** | `l-8` 在 `zstd` 与 `zlib` 命中 2 个位点（2 行），实测 `-O1..-O3` 均保留 `test` 或转为等价 `cmp + cmovb`，均 `not_cisb` | [l-8_spec.md](../specs/manual/l-8_spec.md) 要求排除重赋值结果，但展开时采用存在路径 `DataFlow::localFlow`；循环体 `>>=` / `-=` 因 0 次迭代直通边穿透 SSA $\phi$ 节点，不满足编译器消除检查所需的全到达定义非零前提 | [l-8.ql](../pipeline/final/l-8.ql) `c2` |
| **机理过松 → 方向与逃逸遗漏（假阳性）** | `b-21_l-9` 在 `zstd`（2 位点）与 `libpcap`（1 位点）全部 `not_cisb`（`calloc` 融合或保留 `memset`） | `endFor` 误用前向支配 `dominates(wipe, end)` 替代后向支配，导致仅错误分支 `free`、正常分支 `return zcs` 的零初始化被匹配；`observes` 遗漏 `ReturnStmt` 返回逃逸与结构体字段赋值逃逸（`conv_state.fstart = fp`） | [b-21_l-9.ql](../pipeline/final/b-21_l-9.ql) `endFor`、`observes` |
| **载体过严 → 扼杀真实召回（零命中 / 漏报隐患）** | `b-6`、`l-2`、`l-15` 在 10 个真实仓库全部 **0 命中**；`b-8` 仅匹配无任何赋值的局部指针声明 | 为保证首轮实现简单与 60 例回归全过，将非 CISB 本质的语法/载体限制硬编码进辅助谓词（如 `stable(v)` 要求全函数 `not exists(v.getAnAssignment())`；`b-6` 仅限标量等宽解引用写；`b-21_l-9` 仅限局部数组与字面 `"malloc"`） | [b-8.ql](../pipeline/final/b-8.ql) `stable` · [b-6.ql](../pipeline/final/b-6.ql) `supportedObject` · [b-21_l-9.ql](../pipeline/final/b-21_l-9.ql) `objectFor` |

根本原因在于：现有展开层没有在表示上区分**“决定是否为 CISB 的编译器语义核心”**与**“C 源码书写同一对象/值的载体复杂度”**，也没有区分正向条件与否定排除条件相反的单调极性。

---

## 2. 文献检索依据与理论锚点（基于 `mcp-dblp` 2026-11-01 快照）

围绕 CISB 编译器机理、规约精化偏序及静态分析查询调优检索 DBLP 文献（完整 BibTeX 见 [20261203-spec-constraint-strength-control.bib](20261203-spec-constraint-strength-control.bib)），四组核心工作为约束细化与强度控制提供了直接依据：

### 2.1 CISB 语义不变量：双语义差分与全称路径属性

| 文献（DBLP Key） | 核心机制与结论 | 对本项目控制“不偏离 CISB 语义”的约束要求 |
|---|---|---|
| Wang 等，**STACK**，SOSP 2013（`conf/sosp/WangZKS13`） | 形式化定义“优化不稳定代码”：某检查/表达式 $e$ 因 UB 被消除，当且仅当它在**无 UB 假设的机器语义 $\mathcal{M}$ 下可真可假（非平凡）**，而在**叠加 UB 假设的良定义语义 $\mathcal{W}$ 下恒真/恒假** | 静态条件不能只刻画 $\mathcal{W}$ 下的推导（如前序解引用），还必须附加 $\mathcal{M}$ 下的非冗余前提（排除已被前序显式判空守卫合法决定的冗余检查） |
| D'Silva 等，**Correctness-Security Gap**，IEEE S&PW 2015（`conf/sp/DSilvaPS15`）；Simon 等，**What You Get is What You C**，EuroS&P 2018（`conf/eurosp/SimonCA18`） | 剖析编译器保语义变换破坏安全性质（侧信道、清零、冗余检查）的机理：编译器优化以标准抽象机可观察行为等价为前提，是**全路径必成立（Must-Analysis）**推导 | CISB 源码模式中的值保持与无观察区间必须使用**全路径模态（$\forall \pi$）**，不能套用传统污点漏洞检测的存在路径（$\exists \pi$ May-Flow） |
| Yang 等，**Dead Store Elimination (Still) Considered Harmful**，USENIX Security 2017（`conf/uss/YangJOLL17`）；Xu 等，**Silent Bugs Matter**，USENIX Security 2023（`conf/uss/XuLDDLWPM23`） | 系统研究真实 C 项目与 GCC/Clang 报告中的 DSE 及编译器引入安全缺陷：DSE 仅在对象生命周期结束的所有出边均无内存读取且地址未逃逸时触发；语言允许的优化同样构成 CISB | `b-21_l-9` 的生命周期终止必须满足对 `wipe` 的**后向支配（或全出边闭合）**，且逃逸集合必须覆盖返回值、结构体字段挂载与外部调用；同时应区分“敏感使用后的擦除”与“分配后的零初始化” |

### 2.2 模态精化偏序（Must/May）与正负极性反转

| 文献（DBLP Key） | 核心机制与结论 | 对本项目表示细化的启发 |
|---|---|---|
| Larsen & Thomsen，**Modal Process Logic**，LICS 1988（`conf/lics/LarsenT88`）；Godefroid，**May/Must Abstraction**，2014（`series/natosec/Godefroid14`） | 模态转换系统（MTS）将规约拆分为**必然保持的 Must 转换**与**允许精化裁剪的 May 转换**；合法精化要求保留全部 Must 约束并仅在 May 空间内收缩或扩张 | 将 CISB 核心触发关系标定为不可退让的 `MUST` 核，将载体复杂度（局部标量 → 结构体字段 → 多跳 SSA/别名）标定为有序 `MAY` 强度阶梯 |
| Albarghouthi 等，**Maximal Specification Synthesis**，POPL 2016（`conf/popl/AlbarghouthiDG16`）；Livshits 等，**Soundiness Manifesto**，CACM 2015（`journals/cacm/LivshitsSSLACGKMV15`） | 在格（Lattice）上调节含否定公式 $Q = \Phi^+ \land \neg \Psi^-$ 时，$\Phi^+$ 关于 $Q$ **单调（Monotone）**，而 $\Psi^-$ 关于 $Q$ **反单调（Antitone）**：对排除条件 $\Psi^-$ 做欠近似会在取反后放大假阳性 | 必须将正向载体旋钮 $\ell^+$ 与否定保护/逃逸旋钮 $\ell^-$ 分离建模：扩大召回靠提升 $\ell^+$，而守住 CISB 语义底线靠补齐 $\Psi^-(\ell^-_{\min})$，严禁通过删减 $\Psi^-$ 换取命中数 |

### 2.3 溯源与执行证据驱动的 CodeQL/Datalog 规则调优

| 文献（DBLP Key） | 核心机制与结论 | 对本项目实验扩展闭环的启发 |
|---|---|---|
| Garg 等，**ICE**，CAV 2014（`conf/cav/0001LMN14`）；Si 等，**SyGuS-Datalog**，ESEC/FSE 2018（`conf/sigsoft/SiLZAKN18`）；Raghothaman 等，**Prosynth**，POPL 2020（`journals/pacmpl/RaghothamanMZNS20`）；Bielik 等，CAV 2017（`conf/cav/BielikRV17`） | 利用正例、负例、蕴含对及 Datalog 推导溯源（Why / Why-not Provenance），在语法受限的子句格上定位造成假阳（过宽子句）或漏报（过严子句）的具体谓词 | 在 `pipeline` 中输出 `c1`、`c2`、`c3`、`psi_minus` 各子谓词的独立投影基数，直接诊断 `b-6`/`l-2`/`l-15` 在真实仓库哪一子句断流归零 |
| Sajadi 等，**CodeQL False Positives and Query Refinements**，CoRR 2026（`journals/corr/abs-2609-04535`）；Wang 等，**ARQ: Agentic CodeQL Query Refinement for C/C++**，CoRR 2026（`journals/corr/abs-2608-20637`）；Yang 等，**KNighter**，SOSP 2025（`conf/sosp/YangZXLZ25`）；Wang 等，**QLCoder**，ICLR 2026（`conf/iclr/WangLDN26`） | `SajadiDC26` 统计 500 条 CodeQL 误报发现前两大根因为“遗漏路径约束/保护（36.6%）”与“良性上下文（29.4%）”，模板化谓词精化可消除 81.8% 误报；`WangKYTL26`（ARQ）结合成对可执行见证程序迭代精化 C/C++ CodeQL 谓词，在精度 $\ge 98\%$ 下增加 119.8% 真阳性 | 本项目已落地的 `pipeline/poc/`（双模式 `poc.c` + 控制组差分 DWARF `checker.py`）天然构成了 CISB 领域的编译/执行地面真值见证器，可直接作为强度放宽后的增量裁决门禁 |

---

## 3. 细化后的三层约束表示模型

建议在早期 $S_\theta = K \land C_\theta$（[20261013-cisb-spec-formalization.md](20261013-cisb-spec-formalization.md)）的基础上，显式引入**路径模态标签**与**正负反极性双格参数 $\vec{\ell} = (\ell^+, \ell^-)$**，将手写 Spec 展开后的 IR 表示细化为：

$$
Q(\ell^+, \ell^-) \;=\; \underbrace{\mathcal{K}_{\text{CISB}}}_{\text{不可变机理核 (Must Kernel)}} \;\land\; \underbrace{\Phi^+(\ell^+)}_{\text{正向载体格 (Monotone Recall Rungs)}} \;\land\; \underbrace{\neg \Psi^-(\ell^-)}_{\text{否定屏障格 (Antitone Precision Rungs)}}
$$

```mermaid
flowchart TD
    S["手写 Spec (@specs/manual/*.md)<br/>原理与触发 + 角色声明 + 抽象条件"] --> K["Layer 1: 不可变机理核 K_CISB<br/>模态量词 (ALL_PATHS / ALL_DEFS)<br/>双语义非平凡前提 + 角色细粒度类型"]
    S --> P["Layer 2: 正向载体扩展格 Phi+(l+)<br/>L0 基线 ⊆ L1 过程内值/子对象 ⊆ L2 多跳流/封装原语"]
    S --> N["Layer 3: 否定保护与逃逸屏障格 ¬Psi-(l-)<br/>l-_min 语义必选底线 ⊇ l-_strict 良性上下文过滤"]
    K --> G["确定性组合与静态类型/模态校验器"]
    P --> G
    N --> G
    G --> QL["参数化 CodeQL 查询簇 Q(l+, l-)"]
    QL --> V1["门禁 1: 60 例回归 + 集合单调包含检查"]
    V1 --> V2["门禁 2: 子谓词基数溯源 (Why / Why-not)"]
    V2 --> V3["门禁 3: 真实仓库增量命中 ΔM 送入 pipeline/poc 差分编译裁决"]
```

### 3.1 Layer 1：不可变机理核 $\mathcal{K}_{\text{CISB}}$ 的静态类型与模态约束

在 `table.json` 与 `catalog.json` 的槽位 Schema 中增加三项强制元数据，由生成器在编译前做静态拒绝检查：

1. **`modality`（路径与定义量词）**
   - `ALL_PATHS_FWD`：前向 CFG 支配（`dominates(a, b)`），如 `b-8` 的 `deref → check`、`l-8` 的 `shift → check`、`b-6` 的 `init → write`。
   - `ALL_PATHS_BWD`：后向 CFG 支配或全出边闭合（`postDominates(end, wipe)` 或 `forall` 出边终止于释放/返回），如 `b-21_l-9` 的 `wipe → end`。
   - `ALL_REACHING_DEFS`：目标表达式引用的 SSA 变量全部到达定义均满足源性质（无循环体/分支污染定义汇入 $\phi$），如 `l-8` 的移位结果传递。
   - `EXISTS_PATH`：仅允许用于正向地址/别名派生（如 `b-6` 的指针中转），**严禁填入标有 `ALL_*` 的优化前提槽位**。
2. **`role_sort`（细粒度实体种类）**
   - 区分 `MemoryObject`（底层分配点或声明实体，禁止绑定为保存地址的局部指针变量）、`SSAValue`（特定控制流点的值版本）、`CarrierVar`（语法变量符号）与 `EvalExpr`（实际求值表达式，自动注入 `not isUnevaluated()` 与非直接取址保护）。
3. **`non_trivial_in_M`（STACK 机器语义非平凡标记）**
   - 要求任何检测“安全检查被编译器删除”的模式（`b-8`、`l-8`），必须配对绑定一条针对前序合法显式保护的否定屏障槽位，不允许空缺。

### 3.2 Layer 2 & Layer 3：双格强度定义与单调偏序定律

在相同数据库 $D$ 上，令 $M_D(Q)$ 表示查询 $Q$ 返回的规范化实体配对集合。强度旋钮 $(\ell^+, \ell^-)$ 必须满足以下**偏序单调定律**：

- **正向载体单调放宽（提升召回，保持机理核不变）**：当固定 $\ell^-$，将 $\ell^+$ 从低阶切向高阶（$L_0 \prec L_1 \prec L_2$）时，逻辑上满足 $\Phi^+(L_0) \Rightarrow \Phi^+(L_1) \Rightarrow \Phi^+(L_2)$，因此在任意数据库上必须满足：
  $$M_D(Q(L_0, \ell^-)) \;\subseteq\; M_D(Q(L_1, \ell^-)) \;\subseteq\; M_D(Q(L_2, \ell^-))$$
- **否定屏障反单调收紧（提升精度，修正语义漏口）**：当固定 $\ell^+$，扩充排除谓词集合（$\Psi^-(\ell^-_{\min}) \Rightarrow \Psi^-(\ell^-_{\text{strict}})$）时，经外层 $\neg$ 翻转后整体查询变强，必须满足：
  $$M_D(Q(\ell^+, \ell^-_{\text{strict}})) \;\subseteq\; M_D(Q(\ell^+, \ell^-_{\min}))$$

> [!IMPORTANT]
> 凡是在两个候选查询之间既存在新增命中又存在丢失命中（$M_D(Q_a) \not\subseteq M_D(Q_b) \land M_D(Q_b) \not\subseteq M_D(Q_a)$）的改动，均属于**未经验证的语义替换**（如用源码行号替换 CFG 支配，或改变核心算子），不得作为强度档位混入参数格。

---

## 4. 六个案例的具体约束强度阶梯表

下表将现有六个手写 Spec（`b-6` 与 `l-2` 共享同一机制核）拆解为可直接落入 `frozen/table.json` 与 `catalog.json` 的 $(\mathcal{K}_{\text{CISB}}, \Phi^+(\ell^+), \Psi^-(\ell^-))$ 阶梯：

### 4.1 `b-8`（解引用后的空指针检查）
- **不可变核 $\mathcal{K}_{\text{CISB}}$**：`deref` 实际求值访问内存（非 `sizeof`/非直接 `&*p`） $\land$ `check` 判空 $\land$ `ALL_PATHS_FWD: dominates(deref, check)` $\land$ 两者作用于同一运行时指针值。
- **正向载体格 $\Phi^+(\ell^+)$**：
  - `L0`（现基线）：`stable(v)`——同一局部/参数变量 `v`，全函数无任何 `AssignExpr`、自增减或 `&v`。
  - `L1`（区间值保持）：允许 `v` 在 `deref` 之前被赋值（如 `p = zmalloc(...)`）或在 `check` 之后被重赋值（如 `p = NULL`），仅要求在 `deref → check` 可达区间内无重定义且无逃逸取址。
  - `L2`（SSA 值版本与局部别名）：基于 CodeQL `SsaDefinition`（及零偏移局部指针副本 `q = p`）绑定同一指针值版本，覆盖结构体字段读取缓存到局部变量再判空的写法。
- **否定屏障格 $\Psi^-(\ell^-)$**：
  - $\ell^-_{\min}$（必选语义底线）：排除存在支配 `deref` 的同值显式非空守卫（例如 `if (p == NULL) goto out;` 或短路逻辑 `p == NULL || *p != ...` 保证到达 `deref` 时已显式判非空）——**直接消除 Redis Jemalloc 5 个位点 / 10 行假阳性**。
  - $\ell^-_{\text{strict}}$（项目环境降噪档）：可选排除紧邻永不返回 `NULL` 的 `abort`-on-OOM 分配器（需显式配置项目分配器契约，默认不开启以保留嵌入式/可替换分配器候选）。

### 4.2 `b-21_l-9`（安全清除被死存储删除）
- **不可变核 $\mathcal{K}_{\text{CISB}}$**：`wipe` 对实际内存对象 `obj` 写零 $\land$ 不具编译器强制保留语义 $\land$ `ALL_PATHS_BWD`：从 `wipe` 出发的所有正常/异常路径在 `obj` 生命周期结束前均无内容观察与地址逃逸。
- **正向载体格 $\Phi^+(\ell^+)$**：
  - `L0`（现基线）：局部数组或直接 `malloc` 调用 + `memset(..., 0, ...)`，$\le 1$ 跳单次赋值副本。
  - `L1`（扩展对象与分配器）：纳入局部栈上 `struct`/标量敏感缓冲区、`bzero`，以及命名匹配的堆分配器族（`malloc`/`calloc`/`realloc`/`zmalloc`/`OPENSSL_malloc` 等后接匹配的释放函数）。
  - `L2`（扩展写零形态与子区域）：纳入显式 `for`/`while` 逐字节清零循环及结构体敏感字段级清零。
- **否定屏障格 $\Psi^-(\ell^-)$**：
  - $\ell^-_{\min}$（必选语义底线）：① `end` 后向支配 `wipe`（或 `wipe` 到达函数出口的每条路径均经过匹配的 `free(obj)`）；② 观察/逃逸集合 `observes` 完整覆盖解引用读、下标/字段读、外部调用传参、**`ReturnStmt` 返回该对象地址**（消除 `zstd` 2 位点）、以及**向非局部/逃逸结构体字段或二级指针写入该地址**（消除 `libpcap` `conv_state.fstart = fp` 位点）；③ 同函数后续非清零覆写 `E1`。
  - $\ell^-_{\text{strict}}$（意图精化档）：要求 `obj` 在 `alloc`/声明之后、`wipe` 之前至少存在一次写入或外部填充调用，排除刚分配即 `memset(0)` 的纯零初始化（过滤 `-O2` 下等价融合为 `calloc` 的良性代码）。

### 4.3 `l-8`（移位量未受保护，依赖移位结果零比较检查溢出）
- **不可变核 $\mathcal{K}_{\text{CISB}}$**：左移表达式计算非零基数左移 `C << k`（按整数提升后左操作数真实位宽 `width` 计） $\land$ `ALL_PATHS_FWD: dominates(shift, check)` $\land$ `ALL_REACHING_DEFS`：`check` 比较的值在所有到达路径上均保持该次左移结果 $\land$ 移位前未证出 `0 <= k < width`。
- **正向载体格 $\Phi^+(\ell^+)$**：
  - `L0`（现基线）：左操作数字面量 `1`（`1`/`1U`/`1ULL`），且 `SimpleRangeAnalysis` 同时给出上下界并超界。
  - `L1`（常量基数与单侧失守）：左操作数为任意编译期非零常量（含宏展开常量转换）；范围分析只要有符号下界 `< 0` 或上界 `>= width` 任一成立即纳入。
  - `L2`（未界定外部输入）：当移位量来自函数参数或外部输入且 `SimpleRangeAnalysis` 上界开放/溢出时，只要缺失支配 `shift` 的有效掩码或显式上下界 `GuardCondition`，即纳入候选。
- **否定屏障格 $\Psi^-(\ell^-)$**：
  - $\ell^-_{\min}$（必选语义底线）：① 有效位掩码 `safeMask` 与前置上下界条件守卫；② **SSA 值纯度排除**——若被检变量在 `shift` 与 `check` 之间存在汇入 `check` 的其他到达定义（如循环内 `>>=`、`-=`、重赋值），立即排除（**直接消除 `zlib` `inflate_table` 与 `zstd` `FSE_decode_header` 两处假阳性**）。

### 4.4 `b-6` / `l-2`（对实际定义为 `const` 的对象进行非初始化写入）
- **不可变核 $\mathcal{K}_{\text{CISB}}$**：`obj` 的实际定义带 `const` 限定（非仅访问指针视图带 `const`） $\land$ `write` 通过地址别名写入 `obj` 的 `const` 存储区间 $\land$ `ALL_PATHS_FWD`：`write` 严格发生在 `obj` 语言层初始化完成之后。
- **正向载体格 $\Phi^+(\ell^+)$（重点解决当前 10 仓库 0 命中问题）**：
  - `L0`（现基线）：全局/局部标量整数或指针顶层 `const` + 等字节宽度 `*p = v` 普通赋值 + 至多 1 跳无重赋值局部指针中转。
  - `L1`（聚合类型与子对象写）：放开 `supportedObject` 至**顶层 `const struct`、`const` 数组以及带 `const` 限定的结构体成员定义**；写入操作放开至字段赋值 `p->field = ...`、下标赋值 `p[i] = ...`、复合赋值（`+=` 等）与自增减，取消写入大小必须等于整个对象大小的限制。
  - `L2`（内存写 API 与多跳局部流）：纳入 `memcpy`/`memset`/`memmove` 对强转去 `const` 目标地址的写入，并用过程内 `DataFlow::localFlow` 追踪从 `&obj`（经显式类型强转）到写目标指针的多跳传递。
- **否定屏障格 $\Psi^-(\ell^-)$**：
  - $\ell^-_{\min}$（必选语义底线）：排除 `obj` 自身 `Initializer` AST 子树内的表达式（保留 R3-v2 修正），排除 C++ `mutable` 成员写入，并要求局部对象满足 `strictlyDominates(localObj.getInitializer(), write)`。

### 4.5 `l-15`（自定义 `memset` 实现违反返回值约定）
- **不可变核 $\mathcal{K}_{\text{CISB}}$**：调用点调用 `memset` 传入 `dst` $\land$ 实际链接的自定义实现存在返回值 $\neq \text{dst}$ 的返回路径 $\land$ `ALL_PATHS_FWD: dominates(call, use)` 且 `use` 继续使用同一 `dst` 指针值。
- **正向载体格 $\Phi^+(\ell^+)$**：
  - `L0`（现基线）：同数据库 C 函数定义 `memset`，返回 `dst + offset`（正整数字面量或第 3 参数长度），调用方 `v` 全函数无赋值。
  - `L1`（泛化错误返回形态与 SSA 值保持）：将 `c2` 从“仅匹配 `dst + offset`”泛化为**“存在 `ReturnStmt` 其返回值的局部数据流不源自 `impl.getParameter(0)` 的零偏移恒等传递（如返回 `0`/`NULL`、返回循环游标指针或剩余长度）”**；调用方 `dst` 改用 `b-8` 同款 `L1`/`L2` SSA 值保持。
  - `L2`（跨语言/汇编实现摘要槽位）：针对 Linux ARM `arch/arm/lib/memset.S` 等汇编实现，支持在数据库中匹配 C 调用方 `C1 + C3`，并通过外部构建/符号表清单注入已核实的非标准汇编实现符号，补齐纯 C AST 无法解析 `.S` 文件的能力边界。

---

## 5. 面向实验扩展的四步验证与推进协议

为使扩展实验可量化、可归因且严格不偏离 CISB 语义，建议按以下顺序执行对照实验：

1. **阶段一：在 `L0` 上补齐 $\ell^-_{\min}$ 基线（消融假阳性）**
   - 保持正向载体 $\ell^+ = L_0$ 不变，仅合入 `b-8`、`b-21_l-9`、`l-8` 的 $\Psi^-(\ell^-_{\min})$ 修正。
   - 验收标准：① 原 60 项构造回归保持 `60/60` 通过，并把 Jemalloc 前置判空、`zstd` `return` 逃逸、`libpcap` 字段逃逸、`zlib` 循环右移缩减为新的标准负例并入回归集；② 重扫首批 10 个仓库，核验 `redis` `clusterManagerAddSlots` 真实 CISB 继续命中，而已确认的 10 个 `not_cisb` 位点被静态消除。
2. **阶段二：子谓词基数溯源与单步放宽 $\ell^+ : L_0 \to L_1 \to L_2$（扩展召回）**
   - 在 `pipeline` 中增加模块级中间投影统计（分别统计 `|C1|`、`|C1 ∧ C2|`、`|C1 ∧ C2 ∧ C3|`、`|Match|`），记录每个仓库在 `L0`、`L1`、`L2` 三档下的候选漏斗变化，解释 `b-6`/`l-2`/`l-15` 在何处产生新候选。
   - 每次仅切换单一维度的一档强度，自动运行数据库级集合包含检查 $M_D(L_k) \subseteq M_D(L_{k+1})$，确保不存在隐式漏报回退。
3. **阶段三：增量命中 $\Delta M$ 的自动化差分编译验证（守住 CISB 真值边界）**
   - 对 `L1`、`L2` 产生的新增命中 $\Delta M = M_D(L_{k+1}) \setminus M_D(L_k)$，直接调用 `pipeline poc` 生成双模式单文件 `poc.c` 与控制组差分 `checker.py`（如 `b-8` 对照 `-O1 -fno-delete-null-pointer-checks`、`b-21_l-9` 对照 `-O1 -fno-tree-dse -fno-builtin-memset`、`b-6` 对照读写折叠前后汇编）。
4. **阶段四：按 `(档位, 静态命中位点数, 编译证实 CISB 数, 新增假阳根因)` 报账**
   - 若某档放宽（如 `L1`）带来新的 `cisb_verified` 位点且假阳可控，则将其确立为推荐生产档；
   - 若某档（如 `L2`）引入新的系统性 `not_cisb` 类别，不盲目回退 $\Phi^+$，而是利用 `poc.c` 控制组证据提炼缺失的排除条件补入 $\Psi^-$，形成“正向格扩召回、否定格保语义、差分编译做裁决”的完整闭环。
