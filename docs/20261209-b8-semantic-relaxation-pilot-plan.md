# 第一批实验轻量方案：基于挖槽泛化与成对编译验证的 `b-8` Spec 放松试点

保存日期：2026-12-10。状态：**已执行完毕并完成泛化 Spec 拍板**（实测报告见 [20261211-b8-spec-relaxation-validation-results.md](20261211-b8-spec-relaxation-validation-results.md)，冻结规范见 [b-8_spec_v2.md](../specs/structured/b-8_spec_v2.md)）。

依据：[12 月 4 日讨论纪要](discussion-12-04.md) · [12-09 后续路线总纲](20261209-semantic-relaxation-and-compiler-validation-roadmap.md) · [b-8 手写 Spec](../specs/manual/b-8_spec.md) · [b-8 原始 Oracle](../data/oracles/b-8/dataset.c) · [checker.py](../pipeline/poc/checker.py)

---

## 1. DBLP 相关工作调研：已有研究如何低成本拆分与泛化漏洞 Spec

通过检索 DBLP 中漏洞模式抽象、补丁泛化与编译器不稳定代码相关文献，可以看到成熟工作在**“拆分 Spec → 结构化约束 → 泛化与验证”**上普遍采用非常轻量的做法，**不自建复杂的类型合一器或通用 C 代码编译器**：

| 代表工作（DBLP Key） | 如何拆分漏洞 Spec（结构化表示） | 如何做约束泛化与验证 | 对简化本方案的直接启发 |
|---|---|---|---|
| **Deviant Behavior**，Engler 等，SOSP 2001（`conf/sosp/EnglerCC01`）；**Chucky**，Yamaguchi 等，CCS 2013（`conf/ccs/YamaguchiWGR13`）；**CPG**，IEEE S&P 2014/2015（`conf/sp/YamaguchiGAR14`、`conf/sp/YamaguchiMGR15`） | 固定拆为极简**三要素**：① 关键动作对（触发源操作 + 敏感/检查操作）；② 连接关系（同一数据对象 + 控制流先后）；③ 缺失的保护条件（Missing Check / Sanitizer） | 将具体变量名、具体 API 抽象为统一节点类别，只沿 AST/CFG/DFG 放宽局部节点匹配条件 | 不用设计五元组元模型；每条 CISB Spec 只需拆成**“源动作 + 目标动作 + 连接/排除约束”**即可跨案例复用 |
| **SmPL / Coccinelle**，EuroSys 2008（`conf/eurosys/PadioleauLHM08`）；**Getafix**，OOPSLA 2019（`journals/pacmpl/BaderSP019`）；**SPINFER**，USENIX ATC 2020（`conf/usenix/SerranoNTJ0LM20`）；**MVP**，USENIX Security 2020（`conf/uss/Xiao0YXYLL0HZS20`） | 从已知漏洞实例切片出最小语句骨架，将具体标识符与局部表达式挖成**带约束的元变量槽位（Metavariable Holes）** | 基于**反合一（Anti-unification）**做两类最朴素的泛化：① **删减**非本质上下文限制（Drop）；② **单槽拓宽**局部表达式写法（Widen） | `Spec → C` 无需从零合成 AST：直接基于现成的 15 行 [b-8/dataset.c](../data/oracles/b-8/dataset.c) **挖出几个语义槽位做单槽片段替换**即可 |
| **STACK**，Wang 等，SOSP 2013（`conf/sosp/WangZKS13`）；**Silent Bugs Matter**，USENIX Security 2023（`conf/uss/XuLDDLWPM23`）；**ARQ**，CoRR 2026（`journals/corr/abs-2608-20637`） | STACK 用**双语义差分**定义 CISB（无 UB 假设下检查非平凡，开启 UB 假设后被编译器消除） | ARQ 通过构造**每次仅改动一处边界条件的成对最小 C 见证程序（Paired Minimal Witness）**，用真实编译/执行结果做客观裁决 | 暂不做多维笛卡尔积爆炸组合；**每次只单独放宽（或破坏）一条约束**生成成对最小 C 程序，交给编译器双组开关直接裁决 |

---

## 2. 极简技术方案（砍掉重型工程，三步闭环）

借鉴上述文献，第一批实验去掉“多阶段类型合一器”和“跨维格空间搜索”，只保留最直接的三件套：

### 2.1 第一件：三段式结构化 Spec 表（JSON）
将 [b-8_spec.md](../specs/manual/b-8_spec.md) 从自然语言整理成一份扁平可读的 JSON（`specs/structured/b-8.json`），固定拆为三块：
1. **`actions`（核心动作槽）**：`premise`（非空推导前提，基线为 `*p`）与 `check`（判空操作，基线为 `if (p)`）。
2. **`links`（连接约束槽）**：`value_flow`（前提与检查针对同一指针值，基线为同一未重赋值变量）与 `control_flow`（前提支配检查，基线为单点顺序支配）。
3. **`guards`（排除/环境槽）**：`no_redef_between`（中间无重赋值/内存篡改）与 `no_prior_null_guard`（前序无显式合法判空保护）。

每个槽位下只挂：**1 个基线写法** + **若干个人工想测试的泛化候选（Relax）** + **1 个破坏该条件的反例（Neg）**。

### 2.2 第二件：基于原 Oracle 挖槽的确定性 `Spec → C` 填槽脚本（< 100 行 Python）
直接以 [b-8/dataset.c](../data/oracles/b-8/dataset.c) 为蓝本，固定一个最小防内联 C 函数骨架，仅留 4 个文本替换槽位：

```c
#include <stddef.h>
#include <string.h>
struct Payload { int f; };
struct Holder  { struct Payload *p; };
extern void sink_int(int);
extern void sink_ptr(const void *);
extern void hit_then(void);
extern void clobber(void);

__attribute__((noinline))
void bad_code({{PARAM_DECL}}) {
    {{PRE_SLOT}}          /* 前置拷贝、区间前赋值或前序显式判空 */
    {{PREMISE_SLOT}}      /* 非空前提动作（或分支结构） */
    {{BETWEEN_SLOT}}      /* 区间内无操作 / 外部 clobber / 重赋新值反例 */
    {{CHECK_SLOT}}        /* 目标判空语句（标记目标行号供 DWARF 对齐） */
    {{POST_SLOT}}         /* 区间后赋值（如 p = NULL） */
}
```

- **单变量成对生成（One-At-A-Time）**：转换脚本读取 `b-8.json`，每次**只把一个槽位换成某条放松候选（或反例）对应的 1～2 行标准 C 片段**，其余槽位全部保持基线。无需任何复杂类型推导，不到 100 行纯 Python 即可 100% 确定性地生成所有最小 C 验证文件。
- **跨案例可迁移性**：后续做 `b-6`/`l-2`、`l-8`、`b-21_l-9` 时，同样只需从各自的 `dataset.c` 挖一个 15 行骨架填表即可。

### 2.3 第三件：编译器双组输出自动验证
对生成的每个最小 `.c` 文件，脚本调用本地 `gcc` 与 `clang` 执行 `-c -g` 双组编译并通过 `objdump -dlr` 检查 `{{CHECK_SLOT}}` 所在源码行的判零指令（`test` / `cmp`）：
- **控制组**：`-O1 -fno-delete-null-pointer-checks`
- **触发组**：`-O1` 与 `-O2`
- **三态判定**：
  - **控制组保留 + 触发组消除** ⇒ **泛化有效**（该放松条件仍属真实 CISB 范畴）；
  - **控制组保留 + 触发组保留** ⇒ **触及边界**（不能这样放宽，或证实了反例对应的条件是必要底线）；
  - **控制组消除 + 触发组消除** ⇒ **非 CISB 常规冗余**（如前序已显式判空，必须作为排除条件写进 Spec）。

---

## 3. `b-8` 第一批待测放松项清单（人工设定）

围绕第 2.1 节的槽位，首轮仅测试以下最核心的语义放松假设与边界反例：

| 所属槽位 | 待测项（相对基线 `*p -> if (p)` 的单点改动） | 测试目的 |
|---|---|---|
| **`premise`** | ① `p->f` 成员访问；② `*p = 1` 解引用写；③ `strlen(p)` / `memcpy(p, src, 4)` 非空库函数调用；④ `p + 1` 纯指针算术（探索边界）；⑤ `sizeof(*p)` 与 `&(*p)`（反例） | 明确除了 `*p` / `p[i]` 外，哪些操作会被 GCC / Clang 当作非空推导源 |
| **`value_flow`** | ① `premise` 前或 `check` 后对 `p` 赋值（打破全函数零赋值限制）；② 局部拷贝 `q = p; *q; if (p)`；③ 结构体成员载体 `*h->p; if (h->p)`（分别配无干扰与有 `clobber()` 调用）；④ 中间重赋新值（反例） | 验证能否把过严的 `stable(v)` 放宽为“同一指针值（含局部拷贝与无干扰字段重读）” |
| **`control_flow`** | ① `if (cond) *p; else p->f = 1;` 双分支全路径汇合后 `if (p)`；② `if (cond) *p;` 单分支后 `if (p)`（反例） | 验证单点支配能否放宽为“全到达路径覆盖”，以及单分支是否确实不触发完全消除 |
| **`check` & `guards`** | ① 短路条件 `if (p && extra)`；② 前序已有 `if (p != 0)` 保护下再解引用与判空（双语义反例） | 验证复合条件中的判空同样会被消除，并用控制组同消实证“排除前序显式判空”的必要性 |

---

## 4. 明确的人机分工与交付物

| 步骤 | 谁来做 | 具体产出 |
|---|---|---|
| **1. 审定放松表** | **人工手动解决** | 确认第 3 节表格中要测的放松项与反例，定稿 `specs/structured/b-8.json`（不让模型拍脑袋编造泛化规则） |
| **2. 写轻量填槽与验证脚本** | **模型受控接管（写完由人工过目冻结）** | 编写约 100 行纯 Python 脚本（含模板填槽、`gcc`/`clang` 双组编译及 [checker.py](../pipeline/poc/checker.py) 目标行 `test`/`cmp` 检查），代码简单透明、运行期零 LLM |
| **3. 跑编译结果并拍板泛化 Spec** | **传统脚本自动跑 → 人工看表拍板** | 脚本一键输出 Markdown 实测对比表（每项在 GCC / Clang 下的控制组 vs 触发组结果）；**人工**据此写出经编译器验证的泛化版 `b-8` Spec，完成本批试点 |
