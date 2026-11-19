# CISB spec 形式化结构与受控泛化：对话记录

保存日期：2026-10-13（Asia/Shanghai）。日期表示本次归档时间。

用途：作为新对话的记忆内容，保存上一轮关于“单条 CISB dataset 记录如何抽象为形式化 spec，并控制泛化强度”的讨论。下方包含接续摘要、用户问题及助手最终答复；不包含中间检索日志。

排版说明：公式定界符已适配 VS Code Markdown 预览，问答内容与公式含义不变。

## 接续摘要

- 用户的下一阶段目标：从 CISB dataset 的单个记录提取 specification，使其忠实描述该案例的语义，同时通过形式化结构和受控变异获得一定泛用性。
- 已有工作的边界：此前主要验证了 spec 到 QL 的编译有效性，尚不能认定语义正确性已经完成。移位案例 `d50f2ab6f0` 在修复中把 CFG 支配条件替换为源码行号顺序，是关键反例。
- 最近实验背景：2026-10-09 单轮五案例 A/B，两组最终均编译通过 5/5；MCP 首次通过 3/5，无 MCP 为 1/5，修复次数从 6 降到 3，总 token 为无 MCP 的约 2.33 倍。详见 [实验分析](../../qlcoder-cpp-ab-20261009/runs/report/analysis.md)。这些结果不等于语义准确率。
- 建议的 spec 结构：有类型的实体与作用域、必须成立的关系、保护与排除条件、语义环境、CISB 机制、逐条件证据、泛化策略及独立判据。每个谓词需要明确真值条件，结构化 JSON 本身不构成形式化语义。
- 建议用逻辑蕴含和匹配集合包含关系定义约束强弱，而不是简单计算条件数量。`S_theta = K AND C_theta` 中，`K` 为经确认的故障家族核心，`C_theta` 为可调整上下文。支配与行号先后通常互不蕴含，不能当作合法的强弱替换。
- 单条正例不能唯一确定泛化规则。应使用经确认的修复前后差异、等价变异和边界反例限制候选规则；保留未知项，避免把“未证明有保护”当成“已证明无保护”。测试预期不能只由生成 spec 的同一个 LLM 自行决定。
- 建议从移位案例开始，手工确定少量领域谓词及其测试，让 LLM 提取实体角色、约束和证据；后续将约束编号对应到 QL 实现及测试，防止修复时偷换关系。
- 实施状态：上一轮属于方案讨论，没有实现新的 spec schema、提取器、谓词库、变异器或语义验收。上述结构和阅读顺序是研究建议，不应被新对话误当作已经完成或验证的功能。

## 用户问题原文

现在语义正确这个任务基本完成了，下一步我需要实现从 cisb dataset 中的单个记录抽象出 cisb specification（spec）形成形式化语义约束，保证 spec 能正确描述单个 cisb 对应的语义。同时为了使得 spec 的有一定的泛用性，约束的强度需要得到控制，这一点由于 LLM 泛化能力较弱，因此难以做到的。
我的思路是首先要定义形式化语义约束的构成部分，这样约束强度可以形式化结构的条件和对应的变异来控制。
结合之前的测试结果，形式化的约束结构应该如何定义？可以去哪些学术会议、用什么关键词参考相关文献？

## 助手答复原文

先校准一点：目前已经验证的是 **QL 的编译有效性**，语义正确性仍有支配关系被替换等缺口。你现在提出的结构化 spec，正好可以成为后续检验这些语义缺口的依据。

另外，困难不仅在于 LLM：**单条正例本身不能唯一确定泛化边界**。很多不同的规则都能描述同一个案例，需要修复前后差异、反例和不变性要求，才能约束哪些规则合理。

**建议采用“有类型的关系约束＋证据＋受控变异”的 spec。** 以下是结合本轮实验提出的设计建议，不是某篇论文已有的统一标准。

### 1. 形式化结构

| 组成 | 应明确表达的内容 |
|---|---|
| 语义环境 | 语言版本、整数提升与位宽、内存模型、相关编译选项和优化假设；未知项明确标记 |
| 实体与作用域 | 操作、值及其定义版本、内存对象、检查、函数、线程；用角色绑定实体，避免依赖具体变量名 |
| 必须成立的关系 | 同一对象、数据依赖、可达性、支配、控制依赖、生命周期等；明确量词和作用域 |
| 保护与排除条件 | 什么检查、同步或其他机制能排除该模式，以及它必须约束哪个值、在哪些路径上生效 |
| CISB 机制 | 编译器采用的假设 → 相关变换 → 开发者期望的安全性质受到何种影响 |
| 案例证据 | 每个条件对应的源码、补丁、报告或编译结果；区分已确认事实和推测 |
| 泛化策略与判据 | 哪些条件必须保留、哪些参数允许变化，以及变化后预期仍命中还是不再命中 |

前五个案例可以共享这个外壳，但使用不同的核心谓词：const 写入侧重对象身份和别名；空检查侧重 CFG；共享读取侧重同步与内存模型；内存清除侧重生命周期及可观察性；移位侧重类型、范围和控制关系。

每条约束还应有固定编号，并记录：

`predicate、arguments、quantifier、scope、evidence、mutation_policy`

其中谓词必须有明确含义。例如“存在一个比较”不能等同于“目标操作受到有效范围保护”。结构化 JSON 只是载体，**谓词的真值条件才是形式化的关键**。

CISB 机制应独立记录：源码匹配只能发现候选模式，不能自动证明优化造成了安全影响。尤其要区分错误编译与合法优化违背开发者安全意图；翻译正确性并不覆盖全部安全性质。[Silent Bugs Matter，USENIX Security 2023](https://www.usenix.org/conference/usenixsecurity23/presentation/xu-jianhao)

### 2. 如何控制约束强度

对于一个已经确认的故障家族，可以把检测条件写成：

$$
S_\theta = K \land C_\theta
$$

这里，$K$ 是该家族必须保留的语义核心，$C_\theta$ 是允许调整的上下文条件。**核心的选择也必须经过证据和反例检验，不能直接由 LLM 宣布。**

在相同语义环境中，用逻辑蕴含定义强弱：

$$
S_a \Rightarrow S_b
\quad\Longrightarrow\quad
S_a\text{ 更强，其匹配集合包含于 }S_b
$$

这是一种偏序，不一定能用单个“泛化等级”表示。建议把变异分成三类：

| 变异 | 例子 | 要求 |
|---|---|---|
| 等价变化 | 保持绑定关系的变量重命名、已验证等价的表达形式 | 匹配结果保持一致 |
| 上下文放宽 | 放宽经确认不属于故障机制的项目、函数名限制 | 保留核心，并验证匹配集合的包含关系 |
| 核心条件改变 | 改变数据依赖、保护有效性或控制关系 | 用于构造边界测试；不能自动当作同一模式的泛化 |

前面的“支配关系弱化”，严格说是**未经验证的语义替换**：行号先后与 CFG 支配一般不存在单向蕴含。它不应成为允许的泛化操作。对于包含否定的条件，也必须检查整个公式的强弱，不能仅凭“删除了一个条件”判断。

以移位案例为例，核心应绑定移位操作、移位量、结果检查及其关系。有效范围保护还要考虑实际提升后的位宽、分支方向，以及检查后值是否改变。**分析器无法证明存在有效保护，不等于已经证明不存在有效保护**；这里需要保留 `unknown`，避免把分析能力不足误写成案例事实。

### 3. 如何确认 spec 忠实且可泛化

建议先建立一个小型、独立复核的判据集：

- **案例忠实性：**原始实例满足条件；已确认修复该机制的对应实例不再满足，且能指出改变的是哪条条件。
- **泛化稳定性：**对允许的等价变化保持结果一致，避免记住名称、位置和无关代码形状。
- **边界辨别力：**针对核心关系逐项构造反例，检查 spec 能否区分。反例只表示不属于该模式，不意味着整个程序安全。

这些预期不能全部由生成 spec 的同一个 LLM 自行认定，否则容易形成循环验证。进入 QL 阶段后，再把约束编号对应到实现和测试；某个核心谓词无法实现时，应明确报告缺失，不能替换成方便编译的近似条件。

### 4. 会议与检索方向

| 研究问题 | 优先会议 | 英文关键词与阅读起点 |
|---|---|---|
| CISB 的语义与安全机制 | USENIX Security、SOSP、CCS、NDSS | `compiler-introduced security bugs`、`optimization-unstable code`；先读上面的 **Silent Bugs Matter** |
| 用程序关系表达漏洞模式 | IEEE S&P、CCS、PLDI | `code property graph`、`vulnerability specification`、`program dependence graph`；[CPG，S&P 2014](https://www.ieee-security.org/TC/SP2014/papers/ModelingandDiscoveringVulnerabilitieswithCodePropertyGraphs.pdf) |
| 从具体案例归纳一般模式 | OOPSLA、ICSE、FSE、ASE、USENIX ATC | `anti-unification`、`least general generalization`、`semantic patch inference`；[Getafix，OOPSLA 2019](https://2019.splashcon.org/details/splash-2019-oopsla/43/Getafix-Learning-to-Fix-Bugs-Automatically)、[SPINFER，ATC 2020](https://www.usenix.org/conference/atc20/presentation/serrano) |
| 限制候选空间与控制规则强弱 | POPL、CAV、TACAS、FMCAD | `predicate abstraction`、`specification synthesis`、`counterexample-guided inductive synthesis`；[SyGuS，FMCAD 2013](https://people.eecs.berkeley.edu/~sseshia/pubs/b2hd-alur-fmcad13.html)、[ICE，CAV 2014](https://experts.illinois.edu/en/publications/ice-a-robust-framework-for-learning-invariants/) |
| 验证变异和泛化边界 | ISSTA、ICST、PLDI | `specification mutation`、`metamorphic testing`、`equivalence modulo inputs`；[EMI，PLDI 2014](https://people.inf.ethz.ch/suz/emi/index.html)，注意其等价性限定于指定输入集 |

对你最直接的阅读顺序是 **Getafix/SPINFER → SyGuS/ICE**：前者帮助设计“实例怎样变成模式”，后者帮助设计“候选模式怎样受到规则和反例约束”。这些工作提供可借鉴的方法，并没有直接解决单条 CISB 记录的正确泛化。

第一版可以只选移位案例，手工确定少量语义谓词及其测试，让 LLM 负责从记录中提取角色、条件和证据。先验证这套结构能阻止“支配改行号”，再扩展到其他四类机制。
