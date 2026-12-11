# 第一批实验结果：`b-8` 挖槽泛化与 GCC / Clang 双组编译差分验证报告

保存日期：2026-12-11。状态：**已完成编译验证并经人工拍板定稿**（单侧主流编译器触发项统一按并集纳入，正式冻结为 [b-8_spec_v2.md](../specs/structured/b-8_spec_v2.md)）。

依据：[第一批轻量实验方案](20261209-b8-semantic-relaxation-pilot-plan.md) · [结构化约束表](../specs/structured/b-8.json) · [填槽与差分验证脚本](../pipeline/spec_validation.py) · [行级判据模块](../pipeline/poc/checker.py) · [单元测试](../pipeline/tests/test_spec_validation.py)

---

## 1. 实验环境与复现命令

- **宿主机工具链**：
  - GCC：`gcc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`（`x86_64-linux-gnu`）
  - Clang：`Ubuntu clang version 18.1.3 (1ubuntu1)`（`x86_64-pc-linux-gnu`）
- **双组编译配置**：
  - **控制组（关闭 UB 空指针消除）**：`-O1 -fno-delete-null-pointer-checks -g -c`
  - **触发组（默认开启优化）**：`-O1 -g -c` 与 `-O2 -g -c`
- **行级裁决标准**（对齐 `/* @CHECK_LINE@ */` 的 DWARF `objdump -dlr` 判零指令计数 `ctrl_cmp_count` vs `trig_cmp_count`）：
  - `VALID_CISB`：控制组存在判零测试指令，触发组减少/消除了目标指针判零指令；
  - `BOUNDARY_STOP`：控制组与触发组均保留判零测试指令（触及泛化边界或证实必要性反例）；
  - `NON_CISB_REDUNDANT`：控制组与触发组均消除判零指令（与 UB 无关的常规冗余消除）。
- **一键复现命令**：
  ```bash
  /home/suiren/qlcoder-cpp-lite/.venv/bin/python -m unittest discover -s pipeline/tests
  /home/suiren/qlcoder-cpp-lite/.venv/bin/python -m pipeline.spec_validation
  ```

---

## 2. 24 组成对最小见证程序实测差分总表

| 槽位维度 | 探针 ID | 类型 | 相对基线 `*p -> if (p)` 的单点改动 | GCC `-O1` | GCC `-O2` | Clang `-O1` | Clang `-O2` | 实测结论（是否可纳入泛化 Spec） |
|---|---|---|---|---|---|---|---|---|
| **基线** | `base_deref_if` | `baseline` | `sink_int(*p);` → `if (p)` | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | 基线确认（含外部调用时 GCC 在 `-O2` VRP 消除，Clang 在 `-O1` 即消除） |
| **`actions.premise`** | `premise_subscript_const` | `relax` | `p[1]` 常量偏移下标读 | `STOP` | **`VALID`** | `STOP` | **`VALID`** | **成立**（双编译器 `-O2` 均消除） |
| **`actions.premise`** | `premise_subscript_var` | `relax` | `p[idx]` 变量偏移下标读 | `STOP` | `STOP` | `STOP` | **`VALID`** | **跨编译器差异成立**（Clang 凭 `GEP inbounds` 消除；GCC 因动态偏移保留 `test`） |
| **`actions.premise`** | `premise_member_access` | `relax` | `p->f` 结构体成员访问 | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（此前 `b-8.ql` 漏掉的重要高发载体） |
| **`actions.premise`** | `premise_deref_write` | `relax` | `*p = 1;` 解引用左值写 | **`VALID`** | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（无中间调用，双编译器 `-O1` 即消除） |
| **`actions.premise`** | `premise_nonnull_strlen` | `relax` | `strlen(p)` 标准库调用 | `STOP` | **`VALID`** | `STOP` | `STOP` | **GCC 专属成立**（GCC 利用 `<string.h>` 的 `nonnull` 属性消除；Clang 保守保留） |
| **`actions.premise`** | `premise_nonnull_memcpy_const` | `relax` | `memcpy(p, src, 4)` 常量非零长度 | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（内联为直接 4 字节访存，双编译器均消除） |
| **`actions.premise`** | `premise_nonnull_memcpy_var` | `relax` | `memcpy(p, src, n)` 动态长度（`n` 可为 0） | `STOP` | **`VALID`** | `STOP` | `STOP` | **GCC 专属高危成立**（即使运行期 `n == 0`，GCC `-O2` 仍凭 `nonnull` 属性删掉后续判空） |
| **`actions.premise`** | `premise_ptr_arith` | `relax` | `p + 1` 纯指针算术不解引用 | `STOP` | `STOP` | `STOP` | `STOP` | **越界停止**（实证仅指针算术不触发空检查删除，必须实际访存或 `nonnull` 调用） |
| **`actions.premise`** | `premise_neg_sizeof` | `neg` | `sizeof(*p)` 未求值上下文 | `STOP` | `STOP` | `STOP` | `STOP` | 反例符合预期（证实“实际求值”是必要底线） |
| **`actions.premise`** | `premise_neg_addrof_deref` | `neg` | `&(*p)` 直接取址抵消 | `STOP` | `STOP` | `STOP` | `STOP` | 反例符合预期（证实“排除直接取址”是必要底线） |
| **`actions.check`** | `check_short_circuit_and` | `relax` | `if (p && extra)` 短路逻辑前缀 | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（控制组目标行 2 条 `test`，触发组消除指针 `test` 仅剩 `extra` 的 1 条 `test`） |
| **`actions.check`** | `check_ternary_void_zero` | `relax` | `(p != (void *)0) ? 1 : 0` 三目强转零比较 | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（覆盖宏展开 `NULL` 与非 `IfStmt` 条件表达式） |
| **`links.value_flow`** | `val_mutated_outside` | `relax` | 解引用前赋值、判空后置 `NULL` | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（实证原 `stable(v)` 全函数零赋值限制属过严充分条件，可直接废弃） |
| **`links.value_flow`** | `val_local_copy_check_orig` | `relax` | `q = p; *q; if (p)` 正向拷贝同值 | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（编译器按 SSA 值等价传播非空属性） |
| **`links.value_flow`** | `val_local_copy_check_alias` | `relax` | `*p; q = p; if (q)` 后向拷贝同值 | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立** |
| **`links.value_flow`** | `val_void_cast_relay` | `relax` | `void *a -> int *p = (int *)a; *p; if (a)` | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（跨指针类型强转保持同值） |
| **`links.value_flow`** | `val_struct_field_clean` | `relax` | `int v = *h->p; if (h->p)`（区间无外部调用） | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **有条件成立**（无中间外部调用时双编译器均经载荷消除删掉判空；对比下方 `clobber` 反例） |
| **`links.control_flow`** | `cfg_two_branch_converge` | `relax` | `if (cond) p->f; else p->f=1;` 汇合后 `if (p)` | **`VALID`** | **`VALID`** | `STOP` | **`VALID`** | **成立**（实证单点 `dominates` 可放宽为“到达判空点的全路径均含非空前提”） |
| **`links.control_flow`** | `cfg_neg_single_branch_may` | `neg` | `if (cond) *p;` 单分支后 `if (p)` | `STOP` | `STOP` | `STOP` | `STOP` | 反例符合预期（未解引用路径必须保留判空，证实 `ALL_PATHS` 全路径模态不可退让） |
| **`guards`** | `guard_local_with_clobber` | `relax` | 未取址局部变量 `*p; clobber(); if (p)` | `STOP` | **`VALID`** | **`VALID`** | **`VALID`** | **成立**（未逃逸局部指针不受未知外部调用干扰） |
| **`guards`** | `guard_neg_field_with_clobber` | `neg` | 字段载体 `*h->p; clobber(); if (h->p)` | `STOP` | `STOP` | `STOP` | `STOP` | **关键边界发现**（一旦中间存在外部调用，双编译器均假定 `h->p` 可能被别名篡改而重读内存并保留 `cmpq $0, (%rbx)`） |
| **`guards`** | `guard_neg_reassigned_between` | `neg` | `*p; p = get_ptr(p); if (p)` 中间重赋值 | `STOP` | `STOP` | `STOP` | `STOP` | 反例符合预期（证实区间内目标指针值无重定义为必要条件） |
| **`guards`** | `guard_dual_prior_null_check` | `dual_guard` | `if (!p) return; *p; if (p)` 前序已显式判空 | `NON_CISB` | `NON_CISB` | `NON_CISB` | `NON_CISB` | **双语义排除实证**（控制组 `-fno-delete-null-pointer-checks` 同样消除该检查，必须作为排除条件写入 Spec） |

*(注：表中 `VALID` = `VALID_CISB`，`STOP` = `BOUNDARY_STOP`，`NON_CISB` = `NON_CISB_REDUNDANT`。)*

---

## 3. 编译器验证揭示的五点关键机理发现

这批确定性成对实验直接修正了前期纯靠人工直觉编写 Spec 时的多处盲区：

1. **精确划清了非空前提槽（`premise`）的真实边界**：
   - **纯指针算术不触发**（`p + 1` 在 GCC/Clang 下均保留判空），因此不能泛化到一般指针运算；
   - **`p->f` 成员访问、解引用写、常量长度 `memcpy` 在双编译器下稳定触发**；
   - **GCC 与 Clang 存在两处显著分歧**：① 动态下标 `p[idx]` 仅 Clang `-O2` 消除，GCC `-O2` 因非常量偏移保留 `test`；② 外部 `nonnull` 库函数（`strlen(p)`、动态长度 `memcpy(p, src, n)`）在 GCC `-O2` 下直接消除后续 `if (p)`，而 Clang 保留判空。由于我们的检测目标是覆盖任一主流编译器的 CISB 风险（减少 FN），泛化 Spec 应取**并集**纳入这两类行为。
2. **彻底证伪 `stable(v)` 全函数无赋值限制，同时发现了“寄存器/SSA 载体 vs 内存字段载体”的分叉约束**：
   - 对局部/形参指针（地址未逃逸）：不仅在区间外可任意赋值（`val_mutated_outside`），跨局部变量拷贝/强转（`q = p`、`(int *)a`）以及区间内调用未知外部函数（`guard_local_with_clobber`）均不影响编译器消除后续判空；
   - 对结构体字段载体（`h->p`）：**仅当两次访问之间不存在任何可能产生别名写入的操作（含任何未知外部函数调用）时**编译器才会消除判空（对比 `val_struct_field_clean` = `VALID` 与 `guard_neg_field_with_clobber` = `STOP`）。
3. **单点支配（`dominates`）可合法放宽为“全路径非空覆盖（`ALL_PATHS`）”**：
   - `cfg_two_branch_converge` 在双编译器 `-O2` 下均完全消除了汇合后的 `if (p)`，说明并不要求某一条孤立语句支配 `check`，只要到达 `check` 的所有控制流路径上该指针值均经历过非空前提操作即可。
4. **复合布尔条件中的判空子项同样受影响**：
   - `if (p && extra)` 在触发组中精确消除了针对指针 `p` 的第一次 `test`，仅保留 `extra` 的测试，证明判空动作不能局限于 `IfStmt` 的顶层单一条件。
5. **用编译器控制组实证了排除“前序显式判空”的必要性**：
   - `guard_dual_prior_null_check` 在关闭 `-fdelete-null-pointer-checks` 后判空依然消失，从实验标尺上把前期 Jemalloc 那类常规控制流冗余与真实 CISB 严格区分开。

---

## 4. 已拍板冻结的泛化版 `b-8` Spec v2 摘要

经人工审阅拍板，采用**跨主流编译器并集纳入原则**（GCC 或 Clang 任一触发即纳入检测规范以最大化召回、降低 FN），正式泛化规范已冻结至 [b-8_spec_v2.md](../specs/structured/b-8_spec_v2.md)，核心结构如下：

- **行为槽 1 — 非空前提动作 `NonnullPremise(op, v_pre)`**（满足其一，且排除 `sizeof`/未求值上下文与 `&(*p)` 直接取址抵消）：
  1. 指针解引用读/写 `*p`；
  2. 数组下标读/写 `p[i]`（常量偏移触发 GCC+Clang，变量偏移触发 Clang）；
  3. 结构体/联合体指针成员读/写 `p->f`；
  4. 将 `p` 传入具 `nonnull` 参数契约的标准库/内建函数（如 `memcpy`、`memmove`、`memset`、`strlen`、`strcmp` 等，触发 GCC `-O2`）。
- **行为槽 2 — 同值保持与全路径传递 `SameValueAllPaths(check, v_chk)`**：
  - 到达 `check` 的**每一条可执行路径**上，均存在某个 `NonnullPremise(op, v_pre)` 使得 `v_pre` 与 `v_chk` 表示**同一指针值**（允许同一变量区间外赋值、跨局部变量/形参 SSA 拷贝链、跨指针类型转换；若载体为结构体字段/全局内存，则额外要求 `op → check` 区间内无可能修改该内存的写入或未知外部调用）。
- **行为槽 3 — 目标判空动作 `NullCheck(check, v_chk)`**：
  - 在分支条件、逻辑与/或短路子项或三目/比较表达式中检查 `v_chk` 是否为零（裸指针真值、`!v_chk`、与整数字面量 `0` 或 `(void *)0` 的 `==`/`!=`）。
- **排除保护槽 — 双语义非冗余前提 `NOT PriorExplicitNullGuard(check, v_chk)`**：
  - `NonnullPremise` 本身未被前序针对同一指针值的显式判空分支（如 `if (!p) return;` 或 `if (p != NULL) { ... }`）合法支配保护。
