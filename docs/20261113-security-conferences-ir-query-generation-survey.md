# 2025–2026 安全会议调研：用语义 IR 和确定构造引导 Spec 到 QL

调研日期：2026-11-13。范围：IEEE S&P、NDSS、USENIX Security、ACM CCS 的 2025、2026 年工作。本文是围绕当前设计问题的定向调研，不是全部相关论文的系统性综述；未复现实验，未审计完整实现。

接续依据：[最初讨论](discussion-11-06.md)、[规则指导试验计划](20261110-rule-guided-query-pilot.md)、[六例试验结果](20261111-six-case-rule-guided-results.md)、[查询构造方向](20261111-spec-to-ql-construction-direction.md)、[MoCQ 阅读笔记](MoCQ_阅读笔记.md)。

**主要判断。** 引入一个位于抽象 Spec 与 QL 之间的表示层，有直接的研究先例。最有帮助的组合是：借鉴 **VulGenie、SynapseFlow、Ta’veren** 对程序关系、条件和状态的表达，借鉴 **BINREX、GPTAid、RGFuzz** 将规则落实为实际构造操作。关键不只是“多生成一份 IR”，而是让模型的输出成为程序可以检查、组合和翻译的有限操作。

对当前项目，值得研究的是一个小型的**触发关系 IR**：保留 Spec 中的对象／值、事件、属性、数据与控制关系，以及必要的否定条件；模型选择受支持的关系实现并绑定角色，程序负责检查与生成 QL。它不需要一开始成为通用编程语言，也不要求重建完整 CFG。最终语义验收和修正仍按此前约定另行设计。

这里的“新 IR”首先指补上面向 CISB 的语义表示与 QL 映射；图、类型、谓词和变量绑定等现有抽象可以复用，无须从零设计一套语言语法。

**一、检索范围与证据口径**

从用户提供的四个 DBLP 会议索引进入年度目录，以 `specification`、`state`、`rule`、`synthesis`、`static analysis`、`LLM`、`constraint` 等筛选，再查看会议官网、作者论文和项目入口。选入标准是能回答以下至少一个问题：怎样表示语义；怎样逐步展开；怎样限制合法操作；怎样把表示落实到分析代码。

| 会议 | 2025 年入口 | 2026 年入口及本次核查状态 |
|---|---|---|
| IEEE S&P | [DBLP 2025](https://dblp.org/db/conf/sp/sp2025.html) | [DBLP 2026](https://dblp.org/db/conf/sp/sp2026.html)，已收录年度论文 |
| NDSS | [DBLP 2025](https://dblp.org/db/conf/ndss/ndss2025.html) | [DBLP 2026](https://dblp.org/db/conf/ndss/ndss2026.html)，已收录年度论文 |
| USENIX Security | [DBLP 2025](https://dblp.org/db/conf/uss/uss2025.html) | [DBLP 2026](https://dblp.org/db/conf/uss/uss2026.html)，所选论文已有正式论文集 PDF |
| ACM CCS | [DBLP 2025](https://dblp.uni-trier.de/db/conf/ccs/ccs2025.html) | DBLP 索引本次最新列到 2025，补查 [2026 官方日程](https://www.sigsac.org/ccs/CCS2026/program/schedule.html)；截至调研日，主会 11 月 16–18 日尚未举行 |

部分 `dblp.uni-trier.de` 页面访问失败时，使用同一 DBLP 数据库的 `dblp.org` 年度页。不能把“2025 年上传预印本”直接当作“2025 年会议论文”，也不能把所有 2026 工作统称为尚未发表。

下文将论文机制与“对本项目的推论”分别说明。论文提供 artifact 链接不等于本次验证了代码；例如 BINREX 的 [Zenodo artifact](https://doi.org/10.5281/zenodo.20340098) 本次未能读取，相关判断来自正式论文。不同工作的成功率、召回率和漏洞数不作横向排名，因为任务、输入和评估口径不同。

**二、优先阅读的六项工作**

| 工作 | 会议 | 优先阅读的问题 |
|---|---|---|
| BINREX | USENIX Security 2026 | 模型生成的 IR 怎样经固定机制变成分析脚本？ |
| GPTAid | NDSS 2025 | 有限语义规则怎样自动实例化为 QL？ |
| SynapseFlow | CCS 2026，已列入正式日程 | 怎样先组织程序关系图，再分解生成任务？ |
| VulGenie | USENIX Security 2026 | 怎样把安全条件附着到程序角色，并沿关系传递？ |
| RGFuzz | IEEE S&P 2025 | 展开规则怎样直接约束逐步构造？ |
| Ta’veren | NDSS 2026 | 真正的程序状态、转移条件和环境假设怎样定义？ |

**1. BINREX：最接近“IR 到分析代码的确定翻译”。**

论文：*Towards Generality: Task-Adaptive Binary Analysis via Semantic Retrieval and Verifiable Reasoning*。阅读 [官方论文 §3.4、§3.6、§6](https://www.usenix.org/system/files/usenixsecurity26-liu-yuzhe.pdf)，尤其印刷页 2788–2789；[会议页面](https://www.usenix.org/conference/usenixsecurity26/presentation/liu-yuzhe)。

BINREX 将分析子任务表示为带类型、封闭词汇的 S 表达式 IR，固定操作、参数和输出 schema；变量绑定连接前后操作，输出回指证据。规则驱动的编译器检查类型并翻译为 IDAPython。论文报告，118 个子任务中代码成功率为 98.3%，直接生成基线为 82.2%；这是可执行性指标，不能当作语义正确率。其跨基本块解码器状态机仍被列为未来扩展。

```text
分析意图 → 子任务 IR → 类型与参数检查 → 固定翻译规则 → IDAPython
              ↑ 模型决定                  ↑ 程序执行
```

**对本项目的推论：** 可以把“模型写整段 QL”缩小为“选择关系操作、给出参数和角色绑定”。不过 BINREX 的 IR 主要表示分析操作，不能直接承担 CISB 触发语义。我们需要把 Spec 要求与所选操作明确关联，并为 QL 后端实现相应翻译。其检索系统和多角色流程不必一并复制。

**2. GPTAid：语义模式到 QL 的直接先例。**

论文：*Generating API Parameter Security Rules with LLM for API Misuse Detection*。阅读 [官方论文 §III-E、图 12、§IV](https://www.ndss-symposium.org/wp-content/uploads/2025-465-paper.pdf)；[会议页面](https://www.ndss-symposium.org/ndss-paper/generating-api-parameter-security-rules-with-llm-for-api-misuse-detection/)。

模型从 API 源码提炼参数安全规则，并通过执行反馈及调用代码差异修订。检测阶段由研究者归纳五类高频模式、手写 QL 模板，工具自动组合模板并填入 API 名和参数位置。模式涉及调用前后、禁止某值、后续禁止使用、必须初始化等；检测采用过程内分析。

```text
API 语义 → 具体参数安全规则 → 匹配有限模式 → 实例化／组合模板 → QL
             模型与反馈                        固定程序
```

**对本项目的推论：** 这是可采用的轻量起点：先支持少数关系原语。需要保留它的人工准备成本，不能称为端到端自动学习了全部翻译规则。我们应尽量复用“对象身份、初始化关系、支配”等单元，避免每类都手写一份完整答案。运行时错误筛选规则也不适合直接照搬：CISB 的源码触发条件未必立即产生运行错误。

**3. SynapseFlow：程序关系图与生成流程分开建模。**

正式会议标题：*Thinking More, Harnessing Better: Automatic Harness Generation with Dataflow Aggregation and Workflow Decomposition*。见 [CCS 2026 日程，F3 / A#1690](https://www.sigsac.org/ccs/CCS2026/program/schedule.html)、[作者论文 §3.2–3.3、算法 1–2](https://arxiv.org/html/2607.07007v1)。摘要页曾使用含 *State Machine Guided* 的标题，本文按会议标题引用。

它从 C 项目构建 Structural Flow Graph：节点是结构体类型，边是消费／产生这些类型的函数。模型参与参数方向和函数角色判断，固定图算法提取函数组合，再分阶段生成、组装 harness，失败时回滚。局部代码和组装仍由模型生成，最终有编译与基本运行检查；不是固定的图到代码编译器。

**对本项目的推论：** 很适合借鉴“先确定关系，再安排局部任务”。但要分清：图里的程序关系，与生成器处于哪个阶段，是两个不同层次。将 CISB 触发图放入提示后让模型自由写 QL，仍缺少结构保持机制；需要另设角色绑定、关系覆盖和固定组合检查。

**4. VulGenie：将条件绑定到程序角色并沿关系传递。**

论文：*Patch-Guided Vulnerability Detection: Extracting Java API Security Rules via Attack–Defense Cross-Analysis*。阅读 [官方论文 §3.1、§3.2.2](https://www.usenix.org/system/files/usenixsecurity26-chen-bofei.pdf)；[会议页面](https://www.usenix.org/conference/usenixsecurity26/presentation/chen-bofei)。

VulGenie 从补丁建立 Modification Behavior Graph：节点表示原子修复动作，边记录数据、控制、结构及修复行为关系。提取的 API 安全规则包含签名、敏感参数位置、条件类型和参考防护；模型结合调用链推断条件如何传播，下游静态分析消费规则。

**对本项目的推论：** 它接近用户提出的“沿程序关系逐步补齐约束”。可借鉴条件附着于明确角色，以及条件与防护的区分。不过它有补丁和具体代码证据，我们的输入是抽象 Spec；这些证据不能被默认补齐。它的部分规则仍含自然语言，不应据此声称已经实现确定的 QL 翻译。

**5. RGFuzz：让展开规则成为生成器的一部分。**

论文：*RGFuzz: Rule-Guided Fuzzer for WebAssembly Runtimes*。阅读 [作者论文 §4.2–4.3、图 7–8](https://insuyun.github.io/pubs/2025/park:rgfuzz.pdf)；[DBLP 条目](https://dblp.org/rec/conf/sp/ParkKY25)、[作者代码](https://github.com/kaist-hacking/RGFuzz)。

它解析 Cranelift ISLE 规则和操作数条件，经指令映射、递归替换形成 Wasm 产生式；生成器逆向维护类型栈，满足操作数与分支类型要求。它不使用 LLM，部分解析处理器由人工编写，展开也有剪枝。规则选择可以随机，但合法组合由程序维护。

**对本项目的推论：** 这直接回应 [discussion.md](discussion-11-06.md) 中的“信息展开规则”：每次展开应有适用前提、输入、输出和保留条件。LLM 可以决定选哪条规则，程序执行规则并检查状态。无需复制 Wasm 栈；只有确实遇到嵌套作用域需求时，再决定栈是否必要。FSM 加一个栈也不能被当作解决任意编程问题的保证。

**6. Ta’veren：状态必须有明确的程序语义。**

论文：*Discovering Blind-Trust Vulnerabilities in PLC Binaries via State Machine Recovery*。阅读 [官方论文 §V、§VI-C/D、表 III](https://www.ndss-symposium.org/wp-content/uploads/2026-f1624-paper.pdf)；[DBLP 条目](https://dblp.org/rec/conf/ndss/DongRLLSBDOW26)。

它从 PLC 二进制恢复状态变量，以状态变量与输出变量的元组表达抽象状态，转移边携带输入条件，再检查状态、转移与时间间隔策略。该方法不使用 LLM、不生成查询；用户提供环境模型与安全策略，抽象保持行为的论证依赖选中变量等假设。

**对本项目的推论：** 状态图应先回答“状态保存什么事实、边由什么条件触发、哪些信息允许忽略”。这支持用户希望建模程序语义的方向。但 CISB 的编译器变换通常不是源码运行时 CFG 上的一条边；应把可能促成优化的源码条件，和实际发生的编译器优化分开。

**三、其他相近方案：能借鉴什么，不能据此推出什么**

| 工作与出处 | 核查到的机制 | 对当前问题的用途与边界 |
|---|---|---|
| **Cottontail: Large Language Model-Driven Concolic Execution for Highly Structured Test Input Generation**，S&P 2026；[论文 §3.1–3.2](https://haoxintu.github.io/files/sp2026-cottontail.pdf) | Expressive Coverage Tree 保存分支、调用上下文和覆盖信息；选出路径约束，模型按 Solve-Complete 生成输入，独立 validator 检查，失败部分由传统求解器结果替换 | 表示既指导选择，也提供检查依据。但生成是提示引导，ECT 不是 Spec 触发图，约束验证不同于 QL 编译；评估限于八个结构化输入解析库 |
| **PropertyGPT: LLM-driven Formal Verification of Smart Contracts through Retrieval-Augmented Property Generation**，NDSS 2025；[论文 §IV、§V-B、附录 C](https://www.ndss-symposium.org/wp-content/uploads/2025-1357-paper.pdf) | 小型 PSL 表达不变量、前后置条件、`old(v)` 和场景规则；模型生成，编译反馈修复，再交验证器 | 可借前后状态和条件种类的明确表达。验证对象是生成的公式；公式通过验证不等于自然语言意图被完整表达 |
| **ProtocolGuard: Detecting Protocol Non-compliance Bugs via LLM-guided Static Analysis and Dynamic Verification**，NDSS 2026；[论文 §III-A/B](https://www.ndss-symposium.org/wp-content/uploads/2026-f521-paper.pdf) | 规则 JSON 保存规则文本及消息／字段；模型映射到处理函数和变量，LLVM 分析执行切片，之后分析与验证不一致性 | 适合借“模型做语义定位，工具算程序关系”。JSON 中的核心规则仍是自然语言，不能视为确定编译的查询 IR |
| **LLMxCPG: Context-Aware Vulnerability Detection Through Code Property Graph-Guided Large Language Models**，USENIX Security 2025；[论文 §3.2、§4.3.1、附录 E](https://www.usenix.org/system/files/usenixsecurity25-lekssays.pdf) | 微调模型生成 CPGQL 查询，再由程序执行路径分析和切片，供模型分类 | CPG 是被分析代码的事实图，不是从 Spec 派生的构造规范。使用程序图与强制查询保持语义图是两回事；当前无需因此引入微调 |
| **SPAR: Generating Precise Format Specification for Network Protocols Through Adversarial LLM Interactions**，USENIX Security 2026；[论文 §3–4、§6](https://www.usenix.org/system/files/usenixsecurity26-ye.pdf) | 从 RFC 生成 3D 格式规格和参考解析器，用测试输入与解析结果交替修订；规格分离字段结构和语义谓词 | 支持在语法之外显式保存关系条件。双产物互验更适合以后研究语义验收；两者一致也不保证均符合原规格 |
| **XSmir / SMIR: Augmenting Search-based Program Synthesis with Local Inference Rules to Improve Black-box Deobfuscation**，CCS 2025；[论文 §5、算法 3](https://binsec.github.io/assets/publications/papers/2025-ccs.pdf) | 在表达式 grammar 和 I/O 规格下搜索，局部推导规则实际计算新表达式并影响搜索 | 不使用 LLM。可借“规则具有可执行输入输出”，不能把位向量表达式恢复的性能结论迁移到 QL |
| **SIGMERGE: From Texts to Rules: Generating Sigma Rules with Large Language Models from Cyber Threat Reports**，USENIX Security 2026；[论文 §4.3–4.4](https://www.usenix.org/system/files/usenixsecurity26-cai.pdf) | 报告先转为统一行为描述，再结合知识和检索生成 Sigma 规则 | 存在语义中间层，但该层主要是结构化文本；它说明中间描述有用，不证明有确定的代码构造机制 |
| **PromeFuzz: A Knowledge-Driven Approach to Fuzzing Harness Generation with Large Language Models**，CCS 2025；[论文 §3.1–3.2](https://pvz122.github.io/pdf/25-promefuzz.pdf) | 提取类型依赖、调用关系与 API 知识，调度相关 API，组织提示生成 harness，再利用反馈修复 | 可借 API 知识准备和依赖收集；有图、有 JSON 产物，并不意味着生成代码被图的语义强制约束 |

**范围外补充，只用于防止遗漏最直接的 IR 近邻。** [RulePilot: An LLM-Powered Agent for Security Rule Generation](https://arxiv.org/html/2511.12224v1) 是 **ICSE 2026**，不是上述四个会议。其 §3.1–3.2 将规则步骤表示为 `KEYWORD / PARAMS / MODULES`，用于 SIEM 规则生成与转换，值得后续阅读。论文中的构造函数记号本身不足以证明存在与 BINREX 相同的确定编译器；不能仅凭“使用 IR”就归为同一种约束机制。

**四、回看 MoCQ：缺口应怎样准确描述**

MoCQ 已在 [CCS 2026 官方日程](https://www.sigsac.org/ccs/CCS2026/program/schedule.html) 以 *Automatically Learning Vulnerability Patterns for Scalable Static Analysis of Web Applications* 列出，[作者仓库](https://github.com/columbia/mocq) 提供相应引用。公开 [预印本 v5](https://arxiv.org/html/2504.16057v5) 仍使用 *Neuro-symbolic Static Analysis with LLM-generated Vulnerability Patterns* 的标题，本文不混用两版评估数字。

v5 §3.2 明确使用 **grammar prompting**，提供 BNF、API 签名、类型与功能；§3.2.1 还有将检测任务拆为子任务的计划。因此，准确说法不是“没有说明怎样引导生成”，而是：**已说明提示与计划层面的引导；本次核查的章节没有给出保持 Spec 语义图、逐步执行受限构造操作的确定生成器。** 其样例和执行反馈参与语义修正，也超出当前暂缓语义验收的范围。

可以把目前的差异放在三个独立维度上，而非按“是否用了状态机”判断：

| 维度 | 需要问的问题 | 当前目标 |
|---|---|---|
| 表示 | 表示工具语法、分析操作、程序事实，还是 Spec 的触发关系？ | 明确保存触发关系，并有分析操作来实现它 |
| 执行约束 | 模型只是读到规则，还是非法操作会被程序拒绝？ | 检查类型、角色绑定、关系完整性和允许的组合 |
| 正确性证据 | 证明格式、编译、实际执行、样例表现，还是与 Spec 等价？ | 当前重点构造与编译；其余证据明确区分 |

**五、对当前 IR 设计的具体启发**

以下为结合文献与已有 Spec 的设计建议，尚未实施，也不是某篇论文已经验证的 CISB 方案。

**1. 在“触发语义”和“查询实现”之间建立可检查的对应。**

建议先使用一个小型结构文件，而不是开发完整 DSL。内容可以限于以下几类；实现编号放在映射记录里，避免把具体 QL API 写进手工 Spec。

| 内容 | 用途 | b-8 示例 |
|---|---|---|
| 角色与种类 | 区分对象、值、表达式、事件，保证引用一致 | `p: pointer_value`，`d: memory_access`，`c: null_check` |
| 事件与属性 | 规定节点具体代表什么 | `d` 实际访问内存；`c` 判断空值 |
| 关系与条件 | 规定角色怎样连接及适用前提 | 同一指针值、`d` 支配 `c` |
| 组合与范围 | 明确合取、必要分支、否定及适用区间 | 必须同时满足 C1、C2、C3；过程内范围 |
| 条件来源 | 让展开可回查，避免凭空新增或丢失要求 | 对应 Spec 的 C1、C2、C3 |
| 实现映射 | 记录选中的受支持操作、参数及未完成事项 | 某关系由哪个已核对的实现负责 |

不是每个案例都需要每种构造。第一版可先支持已有案例实际需要的子集；遇到无法表示或无法实现的关系时，明确记录不支持，不自动删掉条件。`source`、`sink` 可以是起止事件角色，不必强制解释为污点源和危险汇。

**2. 触发图表达程序事实；生成器状态记录实现进度。**

依据 [b-8 Spec](../specs/manual/b-8_spec.md)，可以做如下示意：

```mermaid
flowchart LR
    A["指针值 p"] -->|"实际求值并访问内存"| D["解引用事件 d"]
    D -->|"CFG 支配关系"| C["后续空检查 c"]
    A -->|"检查仍针对同一值"| C
```

这张图表示一个需要同时成立的关系模式；边不全是运行时状态转移。用状态表达时，“S1 已存在对 p 的实际解引用”可以是累积事实，不能把它解释成“编译器已经执行了某项优化”。QL 最终匹配这些关系，图的画法也不规定 QL 的物理求值顺序。

相比之下，生成器状态可以很小：已声明角色、已落实关系、待落实关系。模型提出一次关系实现，程序检查其参数类型、绑定和适用条件，通过才更新状态。状态转移的确定性是“同一状态和同一操作得到同一检查结果与构造结果”，不意味着模型每次选择相同，也不意味着最终查询语义必然正确。

**3. “存在一条触发路径”不够覆盖全部 Spec。**

对于 b-8，仅有 `d → c` 的可达路径不足以表达支配关系和同一值要求。对于 [b-21/l-9](../specs/manual/b-21_l-9_spec.md)，清除之后到生命周期结束的“无后续可观察用途”涉及区域、别名、路径范围与否定条件；“存在一条没有读取的路径”不能替代它。

因此，IR 应允许在关系图上附加条件或独立关系子句，而不是要求所有语义都画成正向边。尚不能判断的观察或别名关系也不能直接按“不存在”处理。具体分析范围继续由公共范围说明，避免在 IR 中悄悄扩大查询承诺。

**4. 让固定机制承担结构，模型承担受限选择。**

```mermaid
flowchart TD
    S["手写 Spec<br/>原理、触发和公共范围"] --> I["模型辅助整理触发 IR<br/>角色、事件、关系、条件来源"]
    I --> R["首轮人工核对少量案例<br/>冻结核心关系与支持范围"]
    R --> G["程序读取待实现关系"]
    G --> L["LLM 选择受支持的实现<br/>绑定角色、参数和必要分支"]
    K["固定版本库／MCP<br/>API 定义与用法依据"] --> L
    L --> V{"程序检查<br/>操作、类型、绑定、前提和必需关系"}
    V -->|"不通过：预算内局部修正"| L
    V -->|"无法实现或预算用尽"| U["记录未完成关系与失败原因"]
    V -->|"通过：登记映射"| P{"还有待实现关系？"}
    P -->|"有"| G
    P -->|"无"| Q["固定翻译规则<br/>组合谓词、共享角色与输出实体"]
    Q --> C{"CodeQL 编译检查"}
    C -->|"失败：定位对应实现，有限修复"| L
    C -->|"通过"| O["可编译查询候选"]
    O -.-> F["实际执行与最终语义验收<br/>后续单独设计"]
```

这里必须固定的不只是文件格式，还包括关系实现的接口、角色连接、组合方式和核心条件。**如果模型仍能为每条边任意生成谓词体，约束只缩小了代码位置，并没有解决关系实现错误。** 第一版可让模型从少量已核对实现中选择；新 API 或新实现先作为待审查扩展，不在失败时自动放宽支持范围。

Spec 到 IR 仍有语义解释成分，人工核对只是让初始试验可审查，并不证明翻译正确。固定实现与翻译规则也构成需要检查的基础。MCP 提供库信息，编译检查名称、类型和语法，均不能替代上述语义对应关系。

**六、与原始动机对应：现有文献支持哪些判断**

| 原始问题 | 本次调研提供的依据 | 对我们能得出的结论 |
|---|---|---|
| 从简短 Spec 到详细代码的信息展开过于自由 | GPTAid 的有限模式、BINREX 的操作 IR、RGFuzz 的可执行产生式 | 值得把展开步骤变成有前提和输出的操作；仅增加提示步骤还不够 |
| 状态机是否应建模程序语义 | Ta’veren 的状态／guard，VulGenie 的行为关系，SynapseFlow 的结构流图 | 程序关系应成为生成任务的依据；调度阶段不能替代语义建模 |
| 怎样知道自己有哪些分析能力 | BINREX 的 API 规格、GPTAid 的有限模板，MoCQ 的工具语言子集 | 先列出当前后端能够实现的关系及适用边界，再让模型选择 |
| 为什么 BNF 仍不足以保证正确查询 | MoCQ 的 grammar prompting，与固定翻译方案形成对照 | 文法合法、角色连接合法、关系符合 Spec 是不同问题，需要分别检查 |
| 能否只靠结构就保证语义正确 | 多项工作仍需要执行反馈、验证器或人工判断 | 构造机制可以减少特定错误；不能把可编译或结构完整当成完整语义正确 |
| 能否预期继续减少 token 和时间 | 现有六例成本主要省在修复；文献使用的任务和循环不同 | 减少无效构造有合理动机，但新增 IR 阶段也有成本，净收益必须另测 |

“LLM + IR”本身已有明确先例，不能直接作为新颖性结论。较具体、值得检验的问题是：**能否用一组小而可复用的关系，表示 CISB 的触发条件，并在模型逐步选择实现时保持对象／值身份、控制关系及否定条件，最后稳定生成 QL？** 本次选读工作没有完整覆盖这条链；这只是本次核查范围内的差异，不代表已证明全领域没有类似方案。

**七、适合当前阶段的最小继续方向**

1. **先建一例，再检查复用。** 用 b-8 表达实际解引用、同一值和支配关系，随后用 b-6 检查对象属性与初始化关系的扩展；b-21/l-9 用来检查表示是否能容纳否定和区间条件。无须同时实现所有复杂分析。
2. **先复用现有实现。** 从已冻结模板与经核对的谓词整理少量关系接口、类型和适用前提，建立固定组合器；不先开发通用 DSL、栈或庞大的 API 自动抽取系统。
3. **先比较一项整体流程改动。** 在同一 Spec、公共范围、工具权限、模型和预算下，比较自由生成与“IR 操作选择＋固定组合”。两组都提供相同关系知识，避免再次将额外知识与强制机制的效果混在一起。该比较检验组合方案，不能单独归因于 IR 表示或状态机；细分消融以后按需进行。
4. **分别记账。** 记录 IR 构造是否完整、非法选择是否被拒绝、首次编译、修复次数、调用与 token／耗时，并单列关系库准备成本。可以检查绑定和组合是否被保留；最终召回与语义修正仍是后续独立设计，不用编译指标代替。

阅读顺序建议：先看 **BINREX §3.4 → GPTAid §III-E → SynapseFlow §3.2–3.3**，解决“表示怎样落到代码”；再看 **Ta’veren §V → VulGenie §3.1–3.2 → RGFuzz §4.2–4.3**，完善状态、关系和展开规则的定义。
