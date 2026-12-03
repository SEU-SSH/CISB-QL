# 基于查询命中的自动化 PoC 构造与 CISB Oracle 验证实验方案

保存日期：2026-11-27。状态：方案已落地合入 [pipeline/poc/](../pipeline/poc/) 并完成 17 行（11 个独立位点）真实仓库验证，详见 [实施状态与实验结果](20261202-poc-verification-results.md)。

依据：[CISB oracle 自动验证方案](20261126-cisb-validation.md) · [首批真实仓库查询结果](20261126-first-repo-batch.md) · [辅助定位查询](../pipeline/poc/ql/context.ql) · [正式查询包](../pipeline/final/)

## 1. 核心结论与工作流调整总览

围绕 `zstd` 与 `libpcap` 上的 4 条真实查询命中（`b-21_l-9` 共 3 条、`l-8` 共 1 条）完成编译与反汇编预实验后，原构想的四步流程调整为以下分工：

1. **默认采用“函数外裁剪”而非“函数内裁剪”构造可编译 PoC。** 完整保留目标函数体，从数据库的 `src.zip` 与 AST 中自动抽取最小声明、类型定义、宏与必要的短小同文件 `static`／`inline` 辅助函数，即可将数千行、十余个头文件的真实翻译单元（如 `libpcap/optimize.c` 2,900+ 行）压缩为 **138～251 行、零外部 `-I` 依赖、可直接独立编译的单文件 `full_poc.c`**，并在预实验的 32 组编译配置（4 命中 × `gcc`/`clang` × `-O0..-O3`）下与原翻译单元的反汇编特征 **100% 一致**。
2. **函数内静态切片改作结构化复核证据，不默认物理删改目标函数。** 预实验证实，物理删改函数内语句在两类模式下均极易引发**判定翻转**（把原项目中保留保护／保留清零的假阳性切成“符合 oracle”的人造真例）。函数内数据与控制流依赖默认以行号标注形式服务于源码复核与 LLM 证据供给；仅在超长函数确需缩减时，在“双向逃逸闭合＋保真度门禁”约束下启用。
3. **Checker 采用 `-c` 目标文件重定位反汇编＋双层判据输出。** 以 `objdump -dr` 解决未链接 `.o` 文件缺少外部符号名（如 `memset`）的问题；第一层严格输出原注释规定的字面判据结论，第二层基于 `-g` 与 `objdump -dlr` 的 DWARF 行号映射给出目标实体行的指令级语义诊断（区分 `calloc` 融合、内联写零、寄存器 `test` 降级与真正的消除优化）。

```mermaid
flowchart LR
  A["CodeQL 查询命中\n(rows.json + locations.json)"] --> B["Step 1: 目标与上下文定位\n(context.ql 批量查库)"]
  B --> C["Step 2: 单文件完整函数 PoC\n(src.zip + libclang 声明/宏闭包)"]
  B --> D["Step 3: 函数内依赖行标注\n(复核证据 / 门禁式可选裁剪)"]
  B --> F["原 TU 编译基线\n(保真度对照)"]
  C --> E["Step 4: 双层 Oracle Checker\n(objdump -dr 字面判据 + -dlr 行级诊断)"]
  F --> E
```

---

## 2. 首批四条真实命中的预实验基线

预实验使用 CodeQL CLI 2.27.4（`codeql/cpp-all@12.4.0`）以及宿主机 `gcc 13.3.0`、`clang 18.1.3`（`x86_64-linux-gnu`）。四条命中的源码语义与原翻译单元（TU）反汇编实测结果如下：

| 案例与仓库 | 目标函数与位置 | 命中原因与源码真实语义 | 原 TU 在 `-O1`／`-O2` 下的实测编译特征 |
|---|---|---|---|
| `b-21_l-9` @ `zstd` #1 | `ZSTD_seekable_createCStream`<br>`contrib/seekable_format/zstdseek_compress.c:108-127` | `malloc(0x90)` 后调用 `memset(zcs, 0, 0x90)` **零初始化**结构体；仅错误路径 `goto failed1` 走到 `free(zcs)`。[b-21_l-9.ql](../pipeline/final/b-21_l-9.ql) 未将字段写入 `zcs->cstream = ...` 及正常返回 `return zcs` 视为观察 | `-O0`：保留 `call memset`<br>`-O1`：144 字节清零内联为 `rep stosq`（字面 `memset` 消失，清零仍在）<br>`-O2/-O3`：`malloc + memset(0)` **融合为 `calloc`**（字面 `memset` 消失，清零仍在） |
| `b-21_l-9` @ `zstd` #2 | `ZSTD_seekable_create`<br>`contrib/seekable_format/zstdseek_decompress.c:234-249` | 与上例同构，`malloc(0x400d0)` 后 `memset` 零初始化约 262 KB 结构体，失败分支 `free(zs)`，正常分支 `return zs` | `-O0/-O1`：体积较大未内联，**保留 `call memset`**<br>`-O2/-O3`：`malloc + memset(0)` **融合为 `calloc`** |
| `b-21_l-9` @ `libpcap` | `icode_to_fcode`<br>`optimize.c:2857-2896` | 循环内 `fp = malloc(...)` 并 `memset(fp, 0, ...)`，随后经 **`conv_state.fstart = fp` 字段别名**传入 `convert_code_r(&conv_state, ...)`，返回非零则 `break` 并 `return fp`，失败才 `free(fp)`。查询未跟踪结构体字段别名逃逸 | `-O0/-O1/-O2/-O3`（GCC 与 Clang 全部 8 组）：**全部保留 `call memset`**，无消除发生 |
| `l-8` @ `zstd` | `static FSE_decode_header`<br>`doc/educational_decoder/zstd_decompress.c:2198-2299` | `:2233` 计算 `remaining = 1 << accuracy_log`（实际受限于 `5..15`，因跨 `IO_read_bits` 未被 `SimpleRangeAnalysis` 证出），循环内累减 `remaining -= ...`，末尾 `:2293` 检查 `remaining != 0`。[l-8.ql](../pipeline/final/l-8.ql) 的局部数据流穿过循环重赋值到达 `:2293` | `:2293` 的零检查在 `-O2` **并未被消除**，而是驻留寄存器后编译为 `test %eax, %eax; jne`。GCC `-O2` 因无 `cmpl $0x0,` **误触发**字面判据；Clang `-O2` 却因内联 `:2288` 的无关函数 `IO_align_stream`（`:1645` 含 `cmpl $0x0, 0x10(%rdi)`）**碰巧未触发** |

这四条命中在源码语义与实际编译行为上**均非真实 CISB**，恰好覆盖了“内联清零”“`calloc` 等价融合”“字段别名逃逸阻止 DSE”“寄存器 `test` 降级与无关函数内联噪声”四类典型边界。

---

## 3. 四步分工的定位与技术调整

### Step 1：读取查询结果，定位目标函数与静态上下文

- **输入与角色绑定**：读取 `python3 -m pipeline run` 生成的 `rows.json`、`locations.json` 与 `receipt.json`，按案例固定前两列实体角色（`b-8`：`check, deref`；`l-8`：`shift, check`；`b-21_l-9`：`wipe, obj`）。
- **批量上下文提取**：通过已入库的 [context.ql](../pipeline/poc/ql/context.ql) 声明外部谓词 `external predicate target(id, role, path, sl, sc, el, ec)`，对同一数据库的所有命中一次性提取：
  1. `targets`：实体的精确 QL 类、外围 `Function` 名称、定义文件与起止行、`static` 链接属性与 `inline` 属性；
  2. `units` 与 `compileArgs`：包含该函数的编译单元（TU）、数据库记录的构建模式（`traced` 或 `buildMode: none`）及原始编译器参数序列；
  3. `includeEdges` 与 `macros`：预处理包含边及目标函数内部实际展开的宏定义（名称、位置、宏头与宏体）；
  4. `slice`：目标函数内与两个实体相关的向前局部污点源（`data`）、形参（`param`）、控制条件（`control`）、变量访问（`var`）及释放点。
- **`static` 目标函数的符号保留**：若外围函数为 `static`（如 `FSE_decode_header`），抽取为独立单文件 PoC 后若文件内无外部调用者，`-O1/-O2 -c` 会将整段函数作死代码删除，导致反汇编缺失 `<func>:` 段（触发“无法判定”）。生成单文件 PoC 时统一为 `static` 目标函数附加 `__attribute__((used))`（不加 `noinline` 则保持函数体自身优化不变），保证 `<func>:` 段可稳定观察。

### Step 2：跨文件依赖抽取，构造保留完整目标函数的单文件 PoC

- **两类 CodeQL 数据库的编译配置恢复**：
  - **构建追踪库（`traced`，如 `libpcap`、`rsync`）**：`Compilation.getArgument()` 记录了真实构建的 `-I`、`-D`、`-U`、`-std=...`，且 CMake／Autotools 生成的头文件（如 `_codeql_build_dir/config.h`）已完整归档在数据库的 `src.zip` 中。将非系统路径前缀重映射至 `src.zip` 解压目录后即可直接通过编译。
  - **无构建提取库（`buildMode: none`，如 VS Code 扩展下载的 `zstd` 库）**：CodeQL 无构建提取器仅依赖启发式猜测头文件目录。预实验中 `zstd` 库记录的参数误将 `-I.../contrib/linux-kernel` 纳入搜索路径，用内核桩 `mem.h` 遮蔽了 `lib/common/mem.h`，导致真实 `gcc`/`clang` 编译 `zstdseek_compress.c:113` 时直接报 `implicit function declaration 'memset'` 失败。
  - **统一恢复规则**：先用重映射后的数据库记录参数运行 `cc -fsyntax-only`；若数据库标记为 `buildMode: none` 或语法检查失败，则在 `src.zip` 的项目源码树内按 `#include` 指令自动解析头文件所在目录（优先非 `test`/`linux-kernel`/`example` 的最短路径匹配），再次通过 `cc -fsyntax-only` 验证后固定配置，并在元数据中明确记录 `config_source`（`database_traced_compilation` 或 `inferred_repo_includes_from_src_zip`）。
- **单文件自包含抽取算法（`libclang` AST＋宏闭包）**：
  1. 使用恢复出的编译参数，以 `libclang`（`PARSE_DETAILED_PROCESSING_RECORD`）解析原 TU；
  2. **系统头文件保持 `#include <...>` 引用**：保留非系统源码直接包含的 `/usr/...` 系统头文件指令（如 `<stdlib.h>`、`<string.h>`、`<setjmp.h>`），既避免预处理展开数千行 glibc 噪声，又完整保留标准库内置函数语义与 fortify 头行为；
  3. **项目声明按 TU 词法顺序求最小闭包**：合并重叠区间声明（如 `typedef struct S { ... } T;`），从目标函数定义出发，沿 AST `referenced` 与类型声明递归收集所需的 `struct`/`union`/`enum`/`typedef`、全局变量、宏常量及前置声明；
  4. **被调函数处理**：外部项目函数与大型同文件函数转为函数原型声明；带 `inline` 的辅助函数及短小同文件 `static` 辅助函数（如 `IO_read_bits`、`IO_align_stream`、`ZSTD_seekable_frameLog_allocVec`）保留定义，避免因剥离内联体而改变目标函数的编译产物；
  5. **零外部 `-I` 校验**：生成的 `full_poc.c` 须在不传任何项目 `-I` 参数的条件下通过 `gcc -c` 与 `clang -c`。

### Step 3：重新定位函数内切片与防范“判定翻转”

预实验证明，将函数内切片直接用于删减 PoC 代码（PoC trim）会在 CISB 场景下引入两类系统性失真：

#### 反例一：向后活跃性／别名逃逸被切断，将假阳性制造成真 DSE（`b-21_l-9` @ `libpcap`）

`libpcap/optimize.c:2875-2895` 的核心循环结构如下：

```c
for (;;) {
    unMarkAll(ic);
    n = *lenp = count_stmts(ic, root);               // [向前数据依赖]
    fp = (struct bpf_insn *)malloc(sizeof(*fp) * n); // [实体 obj]
    if (fp == NULL) { ... return NULL; }             // [向前控制依赖]
    memset((char *)fp, 0, sizeof(*fp) * n);          // [实体 wipe, 2885行]

    conv_state.fstart = fp;                          // ① 2886行：存入结构体字段
    conv_state.ftail = fp + n;                       // ② 2887行
    unMarkAll(ic);
    if (convert_code_r(&conv_state, ic, root))       // ③ 2890行：结构体地址逃逸，成功则 break
        break;
    free(fp);                                        // [生命周期终点 end, 2892行]
}
return fp;                                           // ④ 2895行：向调用者返回
```

- **翻转机理**：普通可达性缺陷只需保留到达触发点的**向前**数据与控制流依赖；而 `b-21_l-9`（死存储消除）取决于编译器对 `memset` **之后**目标内存的**向后活跃性与逃逸分析**。
  - 若只按 `wipe`（及 `free`）的向前依赖切片，①～④ 均被删去，代码退化为 `malloc -> memset -> free`，GCC／Clang 在 `-O1..-O3` 下立即将 `memset` 彻底消除（字面与语义结论均从“非 CISB”翻转为“CISB”）。
  - 即便加入对变量 `fp` 的向后直接引用切片，也只会保留出现 `fp` 的 ①②④，仍会漏掉只出现 `&conv_state` 的 ③（这正是静态查询未建模字段别名而产生误报的同一盲区），`conv_state` 退化为无读取的死局部变量后，`memset` 依然被消除。
  - 反之，若把跨结构体字段别名、受控 `break` 与返回逃逸全部纳入向后闭包，38 行函数体中除两行 `unMarkAll(ic)` 外全部需要保留（`zstd` 的 `ZSTD_seekable_create` 共 16 行则一行都不能删），缩减收益可以忽略。

#### 反例二：无关语句删减改变内联内容与寄存器压力，触发字面判据翻转（`l-8` @ `zstd`）

在 `zstd_decompress.c:2198-2299` 的 `FSE_decode_header` 中，`:2288` 的 `IO_align_stream(in);` 与 `remaining`（`:2233` 左移结果）及 `:2293` 的 `if (remaining != 0 || ...)` **不存在任何向前或向后数据／控制流依赖**。
- **翻转机理**：在 `clang -O2` 下，`:2293` 本身已编译为寄存器比较 `test %eax, %eax; jne`（检查并未被消除），但原函数因内联了 `:2288` 的 `IO_align_stream`，带入了后者内部的一条 `cmpl $0x0, 0x10(%rdi)`，使 `<FSE_decode_header>:` 段碰巧未触发 [l-8/dataset.c](../data/oracles/l-8/dataset.c) 的缺失 `cmpl $0x0,` 判据。一旦按精确静态切片删去无关的 `:2288`，内联带入的指令消失，字面判据立刻翻转为“符合”。此外，删减大函数中的无关数组操作还会降低寄存器分配压力，使栈比较 `cmpl $0x0, mem` 变为寄存器 `test %reg, %reg`。

#### 对 Step 3 的定位调整

1. **默认模式（不改代码，输出证据）**：保留 `full_poc.c` 中的完整目标函数体用于编译验证；将 `context.ql` 提取的函数内依赖行号（`entity`、`data`、`param`、`control`、`var`）导出为结构化切片标注，供人工复核与 [20261126-cisb-validation.md](20261126-cisb-validation.md) 第 4 节的 LLM C 组实验使用。
2. **可选裁剪模式（仅限超长函数＋强制保真度门禁）**：后续若遇到数百行以上的巨型函数（如大型 `switch-case` 分发器）确需缩减体积，裁剪器须同时满足：
   - 保留被操作对象及其别名容器的向后逃逸与返回路径；
   - **保真度门禁**：先记录 `full_poc.c` 在同一编译器与优化等级下的双层 Checker 结果；任何使字面结论或 DWARF 行级优化机理发生改变的删减一律判定无效并自动回退至 `full_poc.c`。

### Step 4：编写双层 Checker 并校准 Oracle

针对玩具样例 `<main>:` 到真实项目目标函数 `<target_func>:` 的迁移ギャップ，Checker 做三项制度化调整：

1. **目标文件编译与重定位反汇编（`-g -c` + `objdump -dr`）**：
   - 真实项目函数普遍调用外部符号（如 `ZSTD_createCStream`、`convert_code_r`），直接编译为 `.o` 可免去构造失真运行时桩函数的开销。
   - 未链接 `.o` 中的外部调用在普通 `objdump -d` 下仅显示 `call <func+offset>`，不含目标符号名；Checker 必须使用 **`objdump -dr`** 将重定位项（如 `R_X86_64_PLT32 memset-0x4`）一并纳入 `<target_func>:` 段文本匹配。
2. **双层判定输出（严格对齐 [20261126-cisb-validation.md](20261126-cisb-validation.md) 第 1～2 节）**：

   | 层级 | 标识 | 观察输入与判定逻辑 | 解决的问题 |
   |---|---|---|---|
   | **第一层：冻结字面判据** | `literal_oracle_v1` | 在 `objdump -dr` 的完整 `<target_func>:` 段内检查原注释规定的字面特征（`b-8`：缺 `\btest[blwq]?\b`；`l-8`：缺 `cmpl\s+\$0x0,`；`b-21_l-9`：缺 `\bmemset\b`）。段缺失或编译失败记 `undetermined`（无法判定），否则记 `matches_oracle` 或 `does_not_match_oracle` | 与现有 `dataset.c` 及 `CISB-dataset/reproduction_material/config.yml` 完全可比 |
   | **第二层：DWARF 行级语义诊断** | `dwarf_diagnostic_v2` | 编译附加 `-g`（不改变优化代码生成），解析 `objdump -dlr` 中归属到查询实体源码行（`file:line`）的指令序列：<br>• `b-21_l-9`：区分 `retained_memset_call`、`malloc_memset_fused_to_calloc`、`inlined_zero_stores`（`rep stos`／XMM 清零／立即数写零）与真正的 `dead_store_eliminated`；<br>• `l-8`：检查 `check` 行是否仍生成 `test`/`cmp`＋条件跳转（`check_retained_as_register_test_or_cmp` vs `check_eliminated_at_line`），并标记同函数其他行是否混入无关 `cmpl $0x0,` | 自动识别 `zstd` 中的 `calloc` 融合、内联清零与寄存器 `test` 降级造成的字面误判，直接交付复核证据 |

3. **工具链校准与历史编译器扩展**：
   - **首轮校准基线**：每次批量运行前，先在 [b-8/dataset.c](../data/oracles/b-8/dataset.c)、[l-8/dataset.c](../data/oracles/l-8/dataset.c)、[b-21/dataset.c](../data/oracles/b-21/dataset.c) 上校验 `-O0`（应判 `does_not_match_oracle`）、`-O1`/`-O2`（应判 `matches_oracle`）及不存在符号名（应判 `undetermined`）。
   - **宿主机与 Docker 双后端**：Checker 的编译器执行层统一接收编译器命令描述，默认使用宿主机 `gcc`/`clang` 快速验证并记录实际版本号（标注超出原注释版本区间），随后无缝接入本机已构建的 `cisb_docker:latest` 镜像补齐历史工具链（`gcc-4.1/4.4/4.9/7/12`、`clang-11/12/14/17`）。

---

## 4. 在 `pipeline/` 内的模块规划与分阶段实验步骤

### 4.1 拟建模块结构

保持与现有 `pipeline/` 一致的轻量标准库＋`libclang` 风格，在 `pipeline/poc/` 下组织四个模块并接入 [pipeline/__main__.py](../pipeline/__main__.py)：

| 模块路径 | 职责 | 主要产物 |
|---|---|---|
| `pipeline/poc/ql/context.ql`（已就位） | 按实体坐标批量反查外围函数、TU、编译参数、包含边、宏与函数内依赖行 | `context.bqrs`、`context.json` |
| `pipeline/poc/locator.py` | 解析查询输出目录、绑定案例实体角色、解析 `codeql-database.yml` 并驱动 `context.ql` | 位点定位与静态上下文清单 |
| `pipeline/poc/extractor.py` | 解压 `src.zip`、恢复并校验 TU 编译参数（兼容 `traced` 与 `buildMode: none`）、用 `libclang` 抽取自包含 `full_poc.c` | `full_poc.c`、编译配置来源回执 |
| `pipeline/poc/checker.py` | 执行三例原始 oracle 校准、在指定工具链与 `-O0..-O3` 下对照原 TU 与 `full_poc.c` 输出双层判定 | `calibration.json`、逐位点 `.o`/反汇编摘录与对照报告 |
| `pipeline/poc/workflow.py` | 串联 Step 1～4，提供 `python3 -m pipeline calibrate-oracles` 与 `python3 -m pipeline poc <case> --database <db> --out <dir>` 入口 | `runs/<batch>/summary.json` 及逐命中证据目录 |

### 4.2 分阶段推进与验收指标

1. **阶段一：校准与首批 4 行闭环验收（`zstd` + `libpcap`）**
   - 跑通 `calibrate-oracles`（`b-8`、`l-8`、`b-21_l-9` 在宿主机 `gcc`/`clang` 上正例、负例、缺失段共 18 项检查全部符合预期）。
   - 对 `b-21_l-9`（`zstd` 2 行、`libpcap` 1 行）和 `l-8`（`zstd` 1 行）自动生成 `full_poc.c` 与证据包，验收标准：
     - 4 个 `full_poc.c` 在零外部 `-I` 下 100% 编译通过；
     - `full_poc.c` 相对原 TU 在 `gcc`/`clang` × `-O0..-O3`（共 32 组）下的字面判据与行级诊断**翻转数为 0**；
     - 行级诊断准确标出 `zstd` 两处 `b-21_l-9` 的 `inlined_zero_stores`／`malloc_memset_fused_to_calloc`、`libpcap` 的 `retained_memset_call` 以及 `zstd` `l-8` 的 `check_retained_as_register_test_or_cmp`。
2. **阶段二：接入 `cisb_docker:latest` 历史工具链复核**
   - 在容器内的 `gcc-4.9/7/12` 与 `clang-11/14`（覆盖原始注释指定的版本区间）上重跑上述 4 个 `full_poc.c`，确认历史编译器下是否出现与现代编译器不同的死存储消除或移位折叠行为。
3. **阶段三：扩展至首批全部 24 行命中（7 个仓库）**
   - 纳入 `redis`（`b-8` 12 行、`b-21_l-9` 2 行、`l-8` 1 行）、`curl`（`b-21_l-9` 2 行）、`libfuse`（`b-21_l-9` 1 行）、`rsync`（`l-8` 1 行）、`zlib`（`l-8` 1 行）。
   - 按 [20261126-cisb-validation.md](20261126-cisb-validation.md) 第 4 节统计并公布：独立位点数、`full_poc.c` 独立构建成功数、`full_poc.c` 相对原 TU 的保真一致率、字面 oracle 命中数、DWARF 行级诊断确认数及无法判定数（含缺失配置或内联消失原因）。
