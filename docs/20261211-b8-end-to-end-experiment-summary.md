# `b-8` 语义放松与编译器验证全过程实验总结（端到端闭环标准范式）

保存日期：2026-12-11。状态：**全流程闭环已完成**（覆盖“问题诊断 → DBLP 文献调研与轻量建模 → 上游挖槽转 C 与编译器边界标定 → 泛化 Spec 冻结 → 双门禁 CodeQL 查询构建 → 10 仓库静态重扫 → AST 宏定义折叠与编译器反汇编差分精验”完整链路，作为后续扩展至 `b-6`/`l-2`、`l-8`、`b-21_l-9` 的标准参考范本）。

配套过程文档与产物索引：
- **方向与文献依据**：[12-04 讨论纪要](discussion-12-04.md) · [12-09 路线总纲](20261209-semantic-relaxation-and-compiler-validation-roadmap.md) · [轻量试点方案](20261209-b8-semantic-relaxation-pilot-plan.md) · [种子变异自动化演进记录](20261210-automated-spec-relaxation-via-seed-mutation.md)（[配套 BibTeX](20261210-automated-spec-relaxation-via-seed-mutation.bib)）
- **上游规范与工具产物**：[三段式约束表 b-8.json](../specs/structured/b-8.json) · [冻结泛化规范 b-8_spec_v2.md](../specs/structured/b-8_spec_v2.md) · [百行填槽验证器 spec_validation.py](../pipeline/spec_validation.py) · [阶段一/二实测报告](20261211-b8-spec-relaxation-validation-results.md)
- **下游查询与验证产物**：[泛化查询 b-8_v2.ql](../pipeline/final/b-8_v2.ql) · [10 仓库静态重扫报告](20261211-b8-v2-ten-repo-scan-results.md) · [后置 PoC 验证与宏折叠报告](20261211-b8-v2-poc-and-macro-folding-results.md)

---

## 1. 核心结果一页总览（Before vs After）

| 评估维度 | 纠偏前基线（`b-8.ql` v1） | 本轮全闭环（`b-8_v2.ql` + 双轨后置筛查） | 核心突破原因 |
|---|---|---|---|
| **Spec 形态与范围机制** | 自然语言 `b-8_spec.md` + 独立补丁式 `scope.md`；将单一 Oracle 偶然写法（`stable(v)` 全函数零赋值、仅 `*p`/`p[i]`）硬编码为必要条件 | **三段式行为链建模**（[b-8.json](../specs/structured/b-8.json) → [b-8_spec_v2.md](../specs/structured/b-8_spec_v2.md)），自然吸收 `scope`，由编译器双组差分实测标定必要边界 | 打破“充分条件误作必要条件”的思维定式 |
| **编译器见证集吻合度**（24 例：17 正 / 7 负） | 正例仅命中 **`6 / 17`**（漏报 11 类合法变体），负例误报 **`1 / 7`** | **正例 `17 / 17`（100%），负例 `0 / 7`（0%），与编译器真值 24/24 完全一致** | 上游生成的成对最小 C 见证集直接转化为下游 QL 硬回归门禁 |
| **10 个真实仓库命中覆盖面** | **仅 1 / 10 个仓库有命中**（`redis` 12 行 / 6 位点，其余 9 库全 0） | **6 / 10 个仓库有命中**（2058 行 / **726 个独立判空位点**），总耗时 137.6 秒 | 放开 `p->field`、`nonnull` 库函数契约、SSA 同值流、双分支汇合与短路条件 |
| **已知静态误报根除能力** | `redis` Jemalloc `ctl.c` 误报 **5 个位点（10 行）** | **`ctl.c` 5 个误报位点 100% 在静态阶段自动归零**，同时保留 `lparser.c:378` 真例 | STACK 双语义探针实证并引入 `NOT E2_prior_explicit_null_guard` |
| **海量宏展开噪音处理效率** | 无系统方案（若一刀切禁宏会漏检宏断言与宏解引用） | **CodeQL `MacroInvocation` 按内层宏定义自动折叠（709 处 → 28 簇，压缩 25.3 倍）**，数秒筛除 699 处良性宏，并**反向救回 `curl` 10 处 `DEBUGASSERT` 倒置断言** | 利用宏定义结构一致性做簇级快筛，零手工正则 |
| **最终经编译器实证的真实 CISB 数** | **1 个仓库共 `1` 处**（初筛查准率 `1/6 = 16.7%`） | **5 个仓库共 `24` 处 `CISB_VERIFIED`**（27 处高价值候选经双组反汇编确认 **24 处，验证真阳率 `88.9%`**，真实样本量 **扩大 24 倍**） | 上游精准放开召回 + 下游“宏折叠 + 编译差分”高吞吐去伪存真 |

---

## 2. 实验全过程分步复盘

```mermaid
flowchart LR
    P0["0. 起点诊断与文献调研\n摒弃黑盒 AI 变异与重型编译器设计\n确立行为槽挖槽 + 成对最小见证方案"] --> P1["1. 上游语义放松与编译验证\n24 组成对 C 见证程序\nGCC 13.3 / Clang 18.1 双组行级差分\n冻结 b-8_spec_v2.md (17 正 / 7 负)"]
    P1 --> P2["2. 泛化查询构建与双门禁\n模块化编写 b-8_v2.ql\n原回归 10/10 + 编译器见证 24/24"]
    P2 --> P3["3. 10 真实仓库静态重扫\n12 行 (1 库) -> 2058 行 / 726 位点 (6 库)\n旧 ctl.c 5 处假阳性静态清零"]
    P3 --> P4A["4A. AST 宏定义聚合快筛\n709 处折叠为 28 簇: 秒筛 699 处\n反向捞回 curl 10 处 DEBUGASSERT"]
    P3 --> P4B["4B. 编译器双组反汇编精验\n17 处直接/assert + 10 处 DEBUGASSERT\n24 / 27 (88.9%) 确认为真实 CISB"]
    P4A --> P4B
```

### 第一阶段：问题纠偏与 DBLP 文献引导的轻量方案收敛

1. **痛点定位（[12-04 讨论](discussion-12-04.md)）**：前期 10 个真实仓库扫描中 `b-8.ql` 仅返回 12 行（其中 10 行为 Jemalloc 假阳性，仅 1 处真 CISB）。根源不在于 QL 语法细节，而在于上游 Spec 将原案例 [b-8/dataset.c](../data/oracles/b-8/dataset.c) 的偶然充分条件（同一局部变量全函数无赋值、单一 `*p` 解引用、顶层独立 `if (p)`）误作了必要条件，且缺少不依赖黑盒 AI 的规范级评估标尺。
2. **文献调研消解过度设计（[轻量方案](20261209-b8-semantic-relaxation-pilot-plan.md)）**：在方案设计初期曾一度出现“自建四阶段类型合一 C 合成编译器 + 多维笛卡尔格搜索”的过度工程倾向。经检索 DBLP 代表工作后及时收敛：
   - 借鉴 **Deviant Behavior**（SOSP'01）、**Chucky/CPG**（CCS'13, S&P'14/15），将 Spec 视为**“非空前提动作 → 同值无干扰传递 → 目标判空动作（含缺失前序保护）”**三段式行为链建模，从而自然把原先分离的 `scope.md` 吸收进 Spec 行为槽内部；
   - 借鉴 **SmPL/Coccinelle**（EuroSys'08）、**Getafix/SPINFER/MVP**（OOPSLA'19, ATC'20, USENIX Sec'20）的挖槽反合一思想，直接以剥离演示外壳后的单条 Oracle 为零号种子挖出 5 个局部槽位做**单槽拓宽（One-At-A-Time）**；
   - 借鉴 **STACK**（SOSP'13）双语义准则与 **ARQ**（2026）成对最小见证程序方法，用 **119 行纯确定性 Python 脚本**（[spec_validation.py](../pipeline/spec_validation.py)）和升级了 DWARF 目标行判零归属的 [checker.py](../pipeline/poc/checker.py#L129-L143) 打通上游验证标尺。

---

### 第二阶段：上游 `Spec → 最小 C 见证程序 → 编译器双组差分` 边界标定

围绕 `actions.premise`、`actions.check`、`links.value_flow`、`links.control_flow`、`guards` 构造 **24 组成对最小 C 程序**（[b-8.json](../specs/structured/b-8.json)），在 `gcc 13.3.0` 与 `clang 18.1.3` 上对比控制组（`-O1 -fno-delete-null-pointer-checks`）与触发组（`-O1` / `-O2`），实测揭示了五项关键事实（详见 [上游验证报告](20261211-b8-spec-relaxation-validation-results.md)）：

1. **非空前提的真实上下界**：
   - `p->f` 成员访问、`*p = 1` 解引用写、常量长度 `memcpy(p, src, 4)` 在双编译器下稳定消除后续判空；
   - **纯指针算术 `p + 1`（不解引用）在双编译器下均保留判空（`BOUNDARY_STOP`）**，明确标定了不可越过的语义外沿；
   - **跨编译器分歧**：动态下标 `p[idx]` 仅在 Clang `-O2` 下消除（GCC 因动态偏移保留 `test`）；而标准库 `nonnull` 属性调用（`strlen(p)`、动态长度 `memcpy(p, src, n)`）在 **GCC `-O2` 下直接消除后续判空**（Clang 保留）。经人工拍板，按**跨主流编译器并集原则**统一纳入 [b-8_spec_v2.md](../specs/structured/b-8_spec_v2.md)。
2. **值传递与载体的分叉边界（废除 `stable(v)`）**：
   - 对**未取址局部/形参 SSA 指针**：区间外任意重赋值、跨变量拷贝（`q = p`）、跨 `void *` 强转、乃至**中间调用未知外部函数 `clobber()`**，双编译器均照常消除判空；
   - 对**结构体指针字段（`h->p`）等内存载体**：无中间外部调用时双编译器均经载荷消除删掉判空（`val_struct_field_clean` = `VALID_CISB`），但**一旦中间穿插未知外部调用，双编译器均假定内存可能被别名修改而重读并保留判空**（`guard_neg_field_with_clobber` = `BOUNDARY_STOP`）。这一实测对比直接指导了下游 QL 对两类载体的差异化建模。
3. **控制流与复合判空拓宽**：`if-else` 双分支全路径各执行一次非空操作后汇合（无单点 `dominates`）在双编译器 `-O2` 下均消除判空；短路条件 `if (p && extra)` 与三目 `(void *)0` 比较均消除指针判零。
4. **STACK 双语义排除实证**：`if (!p) return; *p; if (p)` 在关闭 `-fdelete-null-pointer-checks` 的控制组下同样被消除（`NON_CISB_REDUNDANT`），确立了 `NOT PriorExplicitNullGuard` 为必选排除项。

---

### 第三阶段：泛化查询 `b-8_v2.ql` 双门禁验收与 10 仓库静态重扫

基于冻结的 [b-8_spec_v2.md](../specs/structured/b-8_spec_v2.md)，利用 CodeQL 标准库 `SSA`、`Dominance` 与边支配 `Guards`（`GuardCondition.controls`）实现模块化查询 [b-8_v2.ql](../pipeline/final/b-8_v2.ql)：
- **两道硬门禁一次性全过**：原 10 例回归集 **`10/10`** 通过；在阶段二生成的 24 例编译器见证程序库上达到 **`24/24`（`17/17` 正例全中、`0/7` 负例零误报）**。
- **10 个真实仓库全量扫描结果**（详见 [10 仓库重扫报告](20261211-b8-v2-ten-repo-scan-results.md)）：
  - 命中仓库从 **1 个（`redis`）扩至 6 个（`redis`、`tmux`、`rsync`、`zstd`、`curl`、`libpcap`）**，总行数 `12 → 2058`，按判空坐标去重后共 **726 个独立判空位点**（其中直接源码手写判空 **13 处**、`<assert.h>` 断言 **4 处**、其余项目宏相关位点 **709 处**）；
  - `redis` 中旧版 5 处 Jemalloc `ctl.c` 假阳性（10 行）在静态查询阶段即被 `GuardCondition.controls` **100% 清除**。

---

### 第四阶段：双轨后置筛查（709 处 AST 宏定义折叠 + 27 处编译器反汇编精验）

针对泛化后放大的 726 个静态位点，实验验证了“不靠上游绑死 Spec、靠下游结构化快筛 + 编译差分精验”的高吞吐去伪存真路线（详见 [后置验证与宏折叠报告](20261211-b8-v2-poc-and-macro-folding-results.md)）：

1. **轨道 A —— 709 处宏位点按 CodeQL `MacroInvocation` 内层宏定义自动折叠**：
   - 无需任何手工正则，709 处自动聚为 **28 个宏定义簇（压缩 25.3 倍）**：
     - **693 处（97.7%）**归入 4 类通用调试日志与空安全上下文访问器宏（`curl` `CURL_TRC_*`/`infof` 658 处、`CF_DATA_CURRENT` 等 32 处、`rsync` `TEXT_FROM_FILE` 2 处、`redis` `quicklistDecompressNodeForUse` 1 处），审查宏定义即可数秒内整批排除；
     - **5 处**为 `redis` `quicklistCompress*` 宏定义内部首行解引用、次行子宏判空的自冗余死代码；**1 处**为 `libpcap` `JT(ep->succ) == 0` 嵌套同类型 `struct edge::succ` 字段静态假阳性；
     - **关键增益**：宏聚合从 `curl` 的 700 处中**自动分离出 10 处独立的 `DEBUGASSERT(x)`（`#define DEBUGASSERT(x) assert(x)`）倒置断言簇**，转送轨道 B 精验。
2. **轨道 B —— 全部 `17 + 10 = 27` 处高价值候选位点的 GCC / Clang 双组反汇编差分精验**：
   - **最终确认 `24 / 27` 处（`88.9%`）为真实 `CISB_VERIFIED`**（控制组 `-fno-delete-null-pointer-checks` 保留目标指针判零分支或断言，触发组 `-O1`/`-O2` 将其消除）：
     - **`curl`（9 / 10 处）**：`strparse.c:89, 112, 298`、`tool_cb_wrt.c:79`、`cf-recvbuf.c:145`、`dynbuf.c:248`、`http2.c:1330`、`smtp.c:1884`、`vtls.c:955`；
     - **`tmux`（5 / 6 处）**：`grid.c:1089`（双分支汇合 + `gl->cell*` + 短路 `||`）及 `window-customize.c:973, 1024, 1184, 1221`；
     - **`redis`（5 / 6 处）**：`lparser.c:378`、`replication.c:4146`、`redis-cli.c:5037, 8363, 8640`；
     - **`rsync`（3 / 3 处）**：`authenticate.c:187`（`strlen(user)` 消除循环首轮 `user || group` 预检）、`flist.c:2350`、`options.c:1072`；
     - **`zstd`（2 / 2 处）**：`fileio.c:2504, 3418`（GCC `-O2` 凭 `strlen` 的 `__nonnull__` 属性消除紧随其后的 `assert(outDirFilename != NULL)`）。
   - **仅有的 `3 / 27` 处 `NON_CISB_REDUNDANT` 全部被双组编译自动滤除**：1 处为跨布尔变量传递的前序判空（`redis-cli.c:5512` `success = (reply != NULL)`），2 处为同编译单元内单一调用点已判空的 `static` 辅助函数内联（`tmux/window-customize.c:1245` 与 `curl/urlapi.c:1354`，若加 `-fno-inline` 独立编译则 GCC 同样触发消除）。

---

## 3. 人、传统确定性程序与模型分工的实操复盘

本轮全流程严格执行了 [12-04 讨论](discussion-12-04.md) 确立的三方边界，未在任何评估或变异环节引入无闭环的黑盒 AI：

| 参与主体 | 在 `b-8` 闭环中实际承担的工作 | 关键经验 |
|---|---|---|
| **人类研究者** | ① 拍板路线收敛（砍掉重型类型合一编译器，采用挖槽单点放松）；② 审定待测放松维度与“跨主流编译器并集纳入”策略，签字冻结 `b-8_spec_v2.md`；③ 审查后置策略（确认宏折叠 + PoC 差分双轨筛查） | 人类只需把控**语义假设设计**与**编译器实测表拍板**两个高杠杆决策点，不被海量日志宏人工审计淹没 |
| **传统确定性程序**（运行期零 LLM） | ① `spec_validation.py` 确定性填槽生成 24 个最小 C 见证程序；② `gcc`/`clang` 双组编译与 `objdump -dlr` DWARF 行级判零差分；③ CodeQL `MacroInvocation` 确定性簇聚合与真实 TU/PoC 反汇编差分裁决 | **编译器的控制开关差分（`-fno-*` vs `-O2`）是最硬的科研标尺**，无论是上游标定 Spec 边界还是下游识别跨函数内联冗余均做到了零主观争议 |
| **受控模型 / Agent** | ① 调用 `dblp-mcp` 完成前置文献调研；② 在人工规格下编写百行验证脚本与模块化 `b-8_v2.ql`（受 `10/10` + `24/24` 硬门禁约束）；③ 并行批量调度 10 仓库扫描、单文件抽取与反汇编证据归档 | 模型仅在**有确定性编译/回归门禁兜底的工程编码与批处理编排**环节接管，效率极高且完全可复现 |

---

## 4. 顺带沉淀的工程小补丁清单与下一步横向推广标准步骤

### 4.1 已识别的小幅工程优化点（按需修补，不阻塞主线）
1. **`b-8_v2.ql` `sameMemoryCarrier` 收紧 1 处嵌套同名字段绑定**：对 `PointerFieldAccess` / `DotFieldAccess` 限定结构体基址类型或禁止内外层嵌套自指，即可静态消除 `libpcap` `JT(ep->succ) == 0` 的 1 处假阳性。
2. **`pipeline/poc/extractor.py` 单文件抽取器的 4 个边界小缺陷**：① 保留 `__packed` 等双下划线属性宏；② 修复宏行尾跨行块注释 `/* ... */` 截断；③ 外提函数原型置于项目 `typedef` 之后；④ 系统 `<assert.h>` 置于项目自定义宏之后或显式受 `-UNDEBUG` 控制（修复后单文件 `poc.c` 免 TU 直编率可从 ~50% 提升至接近 100%）。

### 4.2 向其余三个活跃机制（`b-6`/`l-2`、`l-8`、`b-21_l-9`）复制的标准四步模板
`b-8` 验证成功的这套轻量闭环可直接按完全相同的四步复制到其余活跃机制（建议首优先攻坚此前 10 仓库 **0 命中**的 **`b-6` / `l-2`：`const` 对象非初始化写入**）：
1. **挖槽建表**：从该机制现成 `dataset.c` 剥离演示外壳，提取 15 行最小函数骨架并建立 `specs/structured/<case>.json` 三段式行为槽表；
2. **双组编译标定 Spec v2**：在 `spec_validation.py` / `checker.py` 中接入该机制的控制组 vs 优化组判据（如 `b-6`/`l-2` 的 `-O0` 写后读新值 vs `-O1`/`-O2` 常量折叠读旧值/写消除），跑出 GCC/Clang 边界表并人工拍板 `<case>_spec_v2.md`；
3. **双门禁构建 `<case>_v2.ql` 并扫 10 库**：以原回归集 + 上游编译器见证集 100% 通过为硬门禁，重扫全部 10 个真实仓库数据库；
4. **双轨后置快筛**：统一运行 CodeQL `MacroInvocation` 宏定义折叠 + 非日志宏候选的编译器双组反汇编差分确认真阳性。
