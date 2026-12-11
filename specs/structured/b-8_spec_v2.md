# `b-8` 泛化规范 v2（经编译器双组差分验证定稿）：非空前提后的空指针检查消除

保存日期：2026-12-11。状态：**已拍板冻结（v2）**；由初版手写骨架 [b-8_spec.md](../manual/b-8_spec.md) 经 [24 组成对见证程序双组编译差分实验](../../docs/20261211-b8-spec-relaxation-validation-results.md) 标定泛化边界后定稿。裁决原则：**以减少漏报（FN）为优先，GCC 或 Clang 任一主流编译器实测触发空检查消除的语义放松项均按并集纳入**。

---

## 1. 原理与触发边界

- **安全意图**：开发者对指针执行显式空检查以拦截空指针异常或错误状态。
- **编译器依据**：C 标准规定对空指针执行实际内存解引用（含下标与成员访存）或将其传入标注 `nonnull` 契约的标准库/内建函数属于未定义行为（UB）。开启 `-fdelete-null-pointer-checks`（`-O1`/`-O2` 默认启用）时，编译器沿全路径推断该指针值非空。
- **变换与影响**：编译器将受该非空前提覆盖的后续同一指针值判空折叠为恒真/恒假（删除判零分支指令），导致防御性检查静默失效。
- **经实测确立的覆盖与排除边界**：
  - **已纳入（并集）**：直接解引用读写 `*p`、常量/动态偏移下标访存 `p[i]`（动态偏移由 Clang `-O2` 触发）、成员访存 `p->f`、`nonnull` 契约库函数/内建调用（如 `strlen`/`memcpy` 等，动态长度亦由 GCC `-O2` 触发）；区间外任意赋值的局部指针、跨变量 SSA 拷贝与指针类型强转、区间内零外部调用干扰的结构体字段载体；双分支汇合全路径非空覆盖；短路逻辑与三目表达式中的判空子项。
  - **已排除（实测不触发或非 CISB）**：纯指针算术不访存（`p + k`）、`sizeof(*p)` 等未求值上下文、`&(*p)` / `&p[0]` 直接取址抵消、仅单分支存在路径解引用（May-path）、中间含可能别名篡改调用的内存字段载体，以及**解引用前已被显式判空合法保护的常规冗余检查**。

---

## 2. 行为槽与形式化源码模式

**角色声明**：
- `pre_op: Operation` —— 建立指针非空假设的源操作
- `chk_op: NullCheckExpr` —— 检查指针是否为空的目标表达式
- `v_pre: PointerValue` —— `pre_op` 作用的指针值
- `v_chk: PointerValue` —— `chk_op` 检查的指针值

```text
match(pre_op, chk_op, v_pre, v_chk) :=
    C1_all_paths_nonnull(chk_op, v_chk)
    AND (V1_deref(pre_op, v_pre)
         OR V2_subscript(pre_op, v_pre)
         OR V3_member(pre_op, v_pre)
         OR V4_nonnull_call(pre_op, v_pre))
    AND C2_same_ptr_value(pre_op, v_pre, chk_op, v_chk)
    AND C3_null_check(chk_op, v_chk)
    AND NOT (E1_unevaluated_or_addrof(pre_op)
             OR E2_prior_explicit_null_guard(pre_op, v_pre)
             OR E3_intervening_redef_or_clobber(pre_op, chk_op, v_chk))
```

### 谓词真值定义

1. **行为槽 1：非空前提分支（`V1–V4`）**
   - `V1_deref(pre_op, v_pre)`：`pre_op` 对 `v_pre` 执行一元 `*` 解引用读取或左值写入。
   - `V2_subscript(pre_op, v_pre)`：`pre_op` 以 `v_pre` 为数组/指针基址执行 `v_pre[i]` 下标读写（含常量与变量偏移）。
   - `V3_member(pre_op, v_pre)`：`pre_op` 通过 `v_pre->field` 访问结构体或联合体成员（读或写）。
   - `V4_nonnull_call(pre_op, v_pre)`：`pre_op` 调用具 `nonnull` 参数契约的标准库或编译器内建函数（如 `memcpy`、`memmove`、`memset`、`memcmp`、`strlen`、`strcmp`、`strncmp`、`strcpy`、`strncpy`），且 `v_pre` 位于其声明的非空指针实参位置。
2. **行为槽 2：全路径覆盖与同值保持（`C1`、`C2`）**
   - `C1_all_paths_nonnull(chk_op, v_chk)`：从函数入口到达 `chk_op` 的**每一条控制流路径**上，均经过至少一个针对同一指针值的合法 `NonnullPremise` 操作（单点 `dominates(pre_op, chk_op)` 为其最常见特例，同时涵盖多分支各自解引用后汇合的全路径情形）。
   - `C2_same_ptr_value(pre_op, v_pre, chk_op, v_chk)`：`v_pre` 与 `v_chk` 在运行期求值为同一指针地址——涵盖同一局部/形参变量（不限制区间外赋值）、跨局部变量 SSA 赋值拷贝链（`q = p`）、指针类型转换中转（`(T *)a`），或同一内存字段重读（`h->p`）。
3. **行为槽 3：目标判空动作（`C3`）**
   - `C3_null_check(chk_op, v_chk)`：`chk_op` 在 `if`/`while`/`for` 条件、逻辑与/或（`&&`/`||`）短路操作数、逻辑非（`!v_chk`）、三目运算符（`?:`）或相等性比较（`==`/`!=` 整数字面量 `0`、`NULL`、`(void *)0`）中测试 `v_chk` 是否为空。
4. **排除与保护槽（`E1–E3`）**
   - `E1_unevaluated_or_addrof(pre_op)`：`pre_op` 处于 `sizeof` / `_Alignof` / `typeof` 等未求值上下文，或直接作为取址运算符 `&` 的操作数（如 `&(*p)`、`&p[i]`、`&p->field`）。
   - `E2_prior_explicit_null_guard(pre_op, v_pre)`：`pre_op` 已被前序针对同一指针值的显式非空检查守卫合法支配（STACK 双语义排除项，防止混入非 UB 驱动的常规冗余判空折叠）。
   - `E3_intervening_redef_or_clobber(pre_op, chk_op, v_chk)`：在 `pre_op → chk_op` 路径上被检查变量本身发生重定义/自增自减；或当载体为逃逸地址/结构体字段/全局内存时，区间内存在可能修改该内存位置的写入或未知外部函数调用。

---

## 3. 配套编译器地面真值见证集

本规范由 [b-8.json](b-8.json) 确定性渲染的 24 个成对最小 C 见证程序锁定语义边界：
- **必须匹配的正例（16 例）**：`base_deref_if`、`premise_subscript_const`、`premise_subscript_var`、`premise_member_access`、`premise_deref_write`、`premise_nonnull_strlen`、`premise_nonnull_memcpy_const`、`premise_nonnull_memcpy_var`、`check_short_circuit_and`、`check_ternary_void_zero`、`val_mutated_outside`、`val_local_copy_check_orig`、`val_local_copy_check_alias`、`val_void_cast_relay`、`val_struct_field_clean`、`cfg_two_branch_converge`、`guard_local_with_clobber`（共 17 例，含基线 1 例 + 有效放松 16 例）。
- **必须拒绝的边界/双语义反例（7 例）**：`premise_ptr_arith`、`premise_neg_sizeof`、`premise_neg_addrof_deref`、`cfg_neg_single_branch_may`、`guard_neg_field_with_clobber`、`guard_neg_reassigned_between`、`guard_dual_prior_null_check`。
