# 自动化 PoC 构造与 CISB Oracle 验证：实施状态与实验结果

保存日期：2026-12-02。状态：`pipeline/poc/` 全链路模块、45 例 CISB Oracle 配置库与单元测试（`8/8`）已落地；已完成首批 24 行真实仓库查询命中中的 **17 行（11 个独立检查位点，覆盖 4 个仓库与全部 3 类模式）** 端到端单文件可运行 PoC 构造与微调 Checker 验证，确认 **1 个真实 CISB 位点（2 行）**、排除 **10 个非 CISB 位点（15 行）**。

依据：[自动化 PoC 构造与验证实验方案](20261127-poc-workflow-plan.md) · [CISB oracle 自动验证方案](20261126-cisb-validation.md) · [首批真实仓库查询结果](20261126-first-repo-batch.md) · [Oracle 配置库](../data/oracle-configs.json) · [CLI 入口](../pipeline/__main__.py)

---

## 1. 方案实施状态总览

对照 [20261127-poc-workflow-plan.md](20261127-poc-workflow-plan.md) 第 3～4 节规划的四步管线，当前不仅完成了全部原定模块，还在实施过程中完成了两项架构升级：**（1）将纯目标文件静态片段升级为“单一 `poc.c` 双模式自包含可执行 PoC”**；**（2）归档全部 45 例 CISB Oracle 判据，并引入基于 `-O0` 基线反汇编与控制组对照的 LLM 微调独立 `checker.py` 生成器**。

### 1.1 模块落地清单

| 阶段 / 职责 | 对应实现文件 | 状态与能力说明 |
|---|---|---|
| Step 1：查询命中与静态上下文定位 | [context.ql](../pipeline/poc/ql/context.ql) · [locator.py](../pipeline/poc/locator.py) | **已完成**。读取 `rows.json` + `locations.json` 绑定案例实体角色（`b-8` / `l-8` / `b-21_l-9`），自动配置 `.cache/codeql-common` 沙箱包缓存，批量提取外围函数、TU 编译参数、包含边、宏展开与函数内依赖切片 |
| Step 2：跨文件 AST 声明闭包抽取 | [extractor.py](../pipeline/poc/extractor.py) | **已完成**。解压 `src.zip`，兼容 `traced`（含相对 `-I` 工作目录反推）与 `buildMode: none`（含源码树头文件推断及系统同名头防遮蔽），通过 `libclang` 抽取最小类型/宏/内联辅助函数闭包，并支持复杂 X-Macro 的 `cc -E` 行映射声明兜底 |
| Step 2+：单文件双模式可执行合成 | [synthesizer.py](../pipeline/poc/synthesizer.py) | **新增落地**。原样保留目标函数签名与函数体（`static` 附加 `__attribute__((used))`），由 LLM（支持 `.env` 主备端点自动降级）合成 `POC_NOIPA` 外部桩函数与 `main()` 驱动，经最多 3 轮编译+链接+运行自修复闭环输出单一 `poc.c` |
| Step 4：45 例 CISB Oracle 配置库 | [oracle-configs.json](../data/oracle-configs.json) · [oracle_registry.py](../pipeline/poc/oracle_registry.py) | **新增落地**。整合 [reproduction-info.csv](../data/reproduction-info.csv) 与 `data/oracles/*/dataset.c`，完整建档 45 个 x86-64 CISB 案例的 `check_type`（`1..7`）、编译器适用版本区间、控制编译选项与触发编译选项 |
| Step 4：校准、保真门禁与微调 Checker | [checker.py](../pipeline/poc/checker.py) · [checker_gen.py](../pipeline/poc/checker_gen.py) · [workflow.py](../pipeline/poc/workflow.py) | **已完成**。提供 `calibrate-oracles`、`poc`、`gen-checker` 三个 CLI 子命令；对照 `tu_baseline` / `poc_object` / `poc_exec` 三层产物保真度，并为每个位点生成零外部依赖的独立可执行 `checker.py` 与 `check_result.json` |
| 回归与单元测试 | [test_poc.py](../pipeline/tests/test_poc.py) | **已完成**。覆盖 Oracle 校准、配置归档、合成器拼接与独立 Checker 执行，连同原有回放测试共 `8/8` 全部通过 |

### 1.2 分阶段验收指标完成情况

| 原方案里程碑 | 目标指标 | 当前完成度与实测结果 |
|---|---|---|
| **工具链与判据校准** | `b-8`、`l-8`、`b-21_l-9` 在宿主机 `gcc`/`clang` 上完成正例、负例、缺失段共 18 项校准 | **18/18 全部通过**（`runs/poc-exp/calibration/calibration.json`，`gcc 13.3.0` + `clang 18.1.3`） |
| **阶段一：`zstd` + `libpcap` 首批 4 行闭环** | 零外部 `-I` 100% 编译通过；相对原 TU 在 32 组配置下 0 翻转；准确识别等价优化 | **已完成**。4/4 单文件 `poc.c` 同时满足 `-DPOC_OBJECT_ONLY -c`（`0/32` 翻转）与独立链接运行退出码 `0`；准确区分 `calloc` 融合、`rep stosq` 内联清零、别名逃逸保留 `memset` 与寄存器 `test` 保留 |
| **阶段三：扩展至多仓库复杂命中** | 推进 `zlib`、`redis` 等大型 C 工程命中并按独立位点统计保真度与检出率 | **已完成 17/24 行（11 个独立位点）**，覆盖 `zstd`（3 行）、`libpcap`（1 行）、`zlib`（1 行）、`redis`（12 行 = 6 个独立位点），检出 1 个真实 CISB 位点；剩余 7 行（`curl` 2、`redis` 3、`libfuse` 1、`rsync` 1）待批量收尾 |
| **阶段二：`cisb_docker:latest` 历史编译器矩阵** | 覆盖注释指定的早期版本区间（如 `l-8` 的 GCC `4.1.2–10.1`、`clang-14`） | **已完成单点机理验证，待批量接入**。已完成 `zlib` `l-8` 在 `clang-14 -O2` 下的无分支条件传送（`cmp + cmovb`）人工与汇编级验证；容器化全量扫描留作下一步 |

---

## 2. 实际落地管线与关键工程机制

```mermaid
flowchart LR
  A["CodeQL 命中\n(rows.json + locations.json)"] --> B["Step 1: context.ql\n定位目标函数/TU/宏/切片"]
  B --> C["Step 2: extractor.py\nsrc.zip + libclang 声明闭包\n(+ X-Macro cc -E 兜底)"]
  C --> D["Step 2+: synthesizer.py\nLLM 合成 POC_NOIPA 桩 + main()\n编译/链接/运行自修复"]
  D --> E["单一双模式 poc.c\n(-DPOC_OBJECT_ONLY -c | 可执行 ./poc)"]
  B --> F["原 TU 编译基线\n(tu_baseline)"]
  E --> G["保真度对照\n(tu_baseline vs poc_object vs poc_exec)"]
  F --> G
  E --> H["Step 4: checker_gen.py\nOracle 档案 + -O0 DWARF 微调\n生成独立 checker.py"]
  H --> I["check_result.json\n(控制组 vs 优化组行级差分判定)"]
```

在将方案推向 `redis`（含 Jemalloc）与 `zlib` 等复杂代码库的过程中，解决了五项关键工程问题：

1. **单一 `poc.c` 双模式收敛与防跨过程干扰（`POC_OBJECT_ONLY` + `POC_NOIPA`）**
   - 早期分设静态 `.o` 文件与可执行驱动两个文件易造成维护分裂；若直接将目标函数与返回常量的简单桩函数同文件编译，`-O2/-O3` 的跨过程常量传播（IPA-CP）与内联又会扭曲目标函数自身的优化行为。
   - 最终收敛为每个命中仅产出一份统一的 `poc.c`：**目标函数签名与函数体逐字符原样保留**（`static` 函数仅前置 `__attribute__((used))` 防止无外部引用时被整段删除）；LLM 合成的外部依赖桩函数统一标注 `__attribute__((noinline, noipa))`（Clang 下回退为 `noinline, optnone`）并包裹在 `#ifndef POC_OBJECT_ONLY ... #endif` 中。
   - 由此同一份 `poc.c` 既可通过 `cc -DPOC_OBJECT_ONLY -g -O2 -c poc.c` 获得零 IPA 污染的纯净目标文件用于反汇编对照，又可通过 `cc -O2 poc.c -o poc && ./poc` 直接编译链接并稳定运行返回 `0`。

2. **编译配置自适应恢复与复杂 X-Macro 展开兜底**
   - **`traced` 库工作目录反推**：如 `redis` 编译数据库记录相对路径 `-I../deps/linenoise` 且源文件参数为 `redis-cli.c`（实际位于 `src/redis-cli.c`），`extractor.py` 通过匹配源文件相对后缀自动反推编译器工作目录 `src/`，将相对 `-I` 精确映射至 `src.zip` 解压目录。
   - **`buildMode: none` 库头文件推断与系统头保护**：`zstd` 无构建数据库误含 `contrib/linux-kernel` 路径，且项目内存在与系统同名的头文件；恢复器在推断项目 `-I` 时自动跳过 `/usr/include` 已存在的尖括号系统头（如 `<limits.h>`）及内核桩目录。
   - **X-Macro 预处理声明兜底**：`redis` 内置的 Jemalloc（`deps/jemalloc/src/ctl.c`，4,414 行）大量使用 `#define COUNTER_ENUM ...` 定义枚举后立即 `#undef` 的多轮 X-Macro 模式，直接拼接原始头文件 AST 区间会因宏已取消定义而语法报错。当原始 AST 声明切片未通过 `cc -fsyntax-only` 时，`extractor.py` 自动退回 `cc -E` 行号映射展开，仅提取非系统文件声明并剥离与 glibc 冲突的内置属性，再无缝拼回未展开的原样目标函数体。

3. **跨文件裁剪的函数签名与 ABI 结构体布局一致性**
   - 抽取器不修改目标函数头与函数体，且递归完整保留参数及局部变量引用的 `struct`/`union`/`enum`/`typedef` 定义。
   - 使用 `libclang` 对 `redis`（`clusterManagerAddSlots`、`experimental_batch_alloc_ctl`）、`zlib`（`inflate_table`）、`libpcap`（`icode_to_fcode`）四个代表性位点做跨 TU 与 `poc.c` 的 AST 实测核验：**规范函数类型（Canonical Type）、链接存储类（`extern`/`static`）及全部指针参数指向结构体的 `sizeof` 字节数 100% 一致**（例如 `struct clusterManagerNode` 均为 `16,528 B`、`struct tsd_s` 均为 `2,720 B`、`struct block` 均为 `288 B`、`code` 均为 `4 B`）。

4. **控制组编译标志校准（区分“UB 消除”与“合法路径折叠”）**
   - 校准阶段发现：[b-8/dataset.c](../data/oracles/b-8/dataset.c) 在 `-O0` 下将指针存于栈帧并生成 `cmpq $0x0, -0x8(%rbp)`，原本就不含 `test` 指令；同时真实代码中的空指针检查也可能因前序显式判空（合法控制流支配）而在 `-O1` 下被正常折叠。
   - 因此在 [oracle-configs.json](../data/oracle-configs.json) 中将 `b-8` 的控制组固定为 **`-O1 -fno-delete-null-pointer-checks`**，并将行级保留判据收紧为 `\btest[blwq]?\b|\bcmp[blwq]?\s+\$0x0,`（避免将 `cmp $0x4` 等结构体大小检查误认作空指针判空）。只有**在 `-O1 -fno-delete-null-pointer-checks` 控制组中明确保留判空指令、而在开启标准 `-O1/-O2/-O3` 后该行判空指令消失**的位点，才会被判定为由前序解引用 UB 触发的真实 `b-8` CISB。

5. **重复行位点归并与缓存复用**
   - 同一函数在同一仓库中常因多构建目标（如 Jemalloc 同时编译 `ctl.o` 与 `ctl.sym.o`）或同一 `check` 配对多处 `deref`（如 `clusterManagerAddSlots` 的 `argv[0]` 与 `argv[1]`）产生多行结果。`workflow.py` 按 `(源码路径, 函数起止行)` 复用已验证的 `poc.c`，按 `(源码路径, 函数起止行, 角色行号)` 复用微调后的 `checker.py`，避免冗余 LLM 调用与重复编译。

---

## 3. 17 行真实命中（11 个独立位点）实验总览

实验环境：Ubuntu `x86_64-linux-gnu`，CodeQL CLI `2.27.4`（`codeql/cpp-all@12.4.0`），宿主机编译器 `gcc 13.3.0` 与 `clang 18.1.3`（另对 `zlib` `l-8` 补充 `clang-14` 验证）；合成与微调模型使用 `.env` 配置的 `DS_MODEL`（主端点 `deepseek-flash`，备端点 `deepseek-chat`）。所有产物保存在本地 `runs/poc-exp/` 下。

### 3.1 核心聚合指标

| 统计维度 | 数值（按查询行：共 17 行） | 数值（按独立检查位点：共 11 个） | 说明 |
|---|---|---|---|
| 单文件 `poc.c` 独立编译成功率（零外部 `-I`） | **17 / 17（100%）** | **11 / 11（100%）** | `gcc` 与 `clang` 在 `-DPOC_OBJECT_ONLY -c` 下全部零错误通过 |
| 单文件 `./poc` 链接并运行成功率（退出码 `0`） | **17 / 17（100%）** | **11 / 11（100%）** | 首次合成即通过 12 行（8 位点）；经 1 轮自动修复通过 5 行（3 位点）；`>1` 轮修复为 0 |
| `poc_object` 相对原 TU 可观察段翻转数 | **0 / 122 组（0%）** | **0 / 82 组（0%）** | 原 TU 函数段存在的全部配置上 100% 一致；另有 2 行（1 位点）原 TU 在 `-O1..-O3` 因 `static` 内联消失，由 `poc.c` 成功恢复观察 |
| 原注释字面判据（`literal_oracle_v1`）表现 | 触发 4 行，未触发 13 行 | **误报 4 位点，漏报 1 位点** | 把 `calloc` 融合、内联清零与寄存器 `test` 误判为触发；却漏掉了同函数含其他 `if` 的真实 `b-8` 消除 |
| 微调独立 `checker.py` 最终判定准确率 | **17 / 17（100%）** | **11 / 11（100%）** | **确认真实 CISB：1 位点（2 行）**；**确认非 CISB：10 位点（15 行）**；`undetermined` 为 **0** |

### 3.2 逐位点完整实验结果表

下表列出全部 5 个批次、17 行（11 个独立位点）的裁剪压缩比、保真度、字面判据与微调 `checker.py` 结论对照：

| 批次与模式 | 行号 (`hit`) | 仓库修订与函数位置 | TU 行数 → `poc.c` 行数 | 合成轮次 (修复数) | `poc_obj` 翻转数 | 字面判据 (`literal_oracle_v1`) | 微调 `checker.py` 结论 | 实测底层编译机理 |
|---|---|---|---|---|---|---|---|---|
| `zstd`<br>`b-21_l-9` | `#0` | `zstd` `1658a42d`<br>`ZSTD_seekable_createCStream`<br>`zstdseek_compress.c:113,110` | 365 → **223** | 2 (1) | `0/8` | `matches_oracle`<br>*(字面误报)* | **`not_cisb`** | 正常路径返回 `zcs`，并非死存储：`-O1` 内联展开为 `rep stosq`；`-O2/-O3` 将 `malloc+memset(0)` **融合为 `calloc`** |
| `zstd`<br>`b-21_l-9` | `#1` | `zstd` `1658a42d`<br>`ZSTD_seekable_create`<br>`zstdseek_decompress.c:240,236` | 645 → **180** | 2 (1) | `0/8` | `matches_oracle`<br>*(字面误报)* | **`not_cisb`** | 262 KB 结构体零初始化后返回：`-O1` 保留 `call memset`；`-O2/-O3` **融合为 `calloc`** |
| `libpcap`<br>`b-21_l-9` | `#0` | `libpcap` `10808d11`<br>`icode_to_fcode`<br>`optimize.c:2885,2879` | 3,080 → **295** | 2 (1) | `0/8` | `does_not_match` | **`not_cisb`** | `fp` 经字段别名 `conv_state.fstart = fp` 逃逸至 `convert_code_r` 并返回；8 组配置**全部保留 `memset`/`__memset_chk`** |
| `zstd`<br>`l-8` | `#0` | `zstd` `1658a42d`<br>`static FSE_decode_header`<br>`zstd_decompress.c:2233,2293` | 2,324 → **312** | 1 (0) | `0/8` | GCC `-O2/-O3`: `matches` *(误报)*<br>Clang: `does_not_match` | **`not_cisb`** | 左移后经 `while` 循环累减 `remaining`；DWARF 行 `poc.c:284` 证实 GCC/Clang `-O1..-O3` **均保留 `test %reg,%reg` + `jne`**（GCC 13 亦超出 `4.1.2–10.1` 适用区间） |
| `zlib`<br>`l-8` | `#0` | `zlib` `99623ef7`<br>`inflate_table`<br>`inftrees.c:247,250` | 424 → **355** | 1 (0) | `0/8` | GCC `-O2/-O3` & Clang `-O1`: `matches` *(误报)* | **`not_cisb`** | `incr = 1U << ...` 后经 `while (huff & incr) incr >>= 1;` 右移可变为 `0`；`-O1..-O3` 均保留 `test`（`clang-14 -O2` 则转为等价 `cmp ecx,1` + `cmovb`） |
| `redis`<br>`b-8` | `#0, #2` | `redis` `d92afbeb`<br>`static experimental_batch_alloc_ctl`<br>`deps/jemalloc/src/ctl.c:4280,4273` | 4,414 → **1,844** | 1 (0) | `0/8` | `does_not_match` | **`not_cisb`** | 前序 `VERIFY_READ` 宏已拦截 `oldp == NULL \|\| oldlenp == NULL` 并 `goto label_return`；控制组 `-O1 -fno-delete-null-pointer-checks` 下后序 `READ` 判空同样已折叠（合法路径支配） |
| `redis`<br>`b-8` | `#1, #3` | `redis` `d92afbeb`<br>`static experimental_arenas_i_pactivep_ctl`<br>`deps/jemalloc/src/ctl.c:4183,4165` | 4,414 → **2,239** | 1 (0) | `0/8` | `does_not_match` | **`not_cisb`** | 同上（`ctl.o` 与 `ctl.sym.o` 双目标重复行），控制组与优化组行为一致，属宏展开布尔支配折叠 |
| `redis`<br>`b-8` | `#4, #5` | `redis` `d92afbeb`<br>`static experimental_arenas_create_ext_ctl`<br>`deps/jemalloc/src/ctl.c:3133,3126` | 4,414 → **2,428** | 2 (1) | `0/8` | `does_not_match` | **`not_cisb`** | 同上，控制组 `-fno-delete-null-pointer-checks` 已折叠 `READ` 内冗余判空 |
| `redis`<br>`b-8` | `#6, #7` | `redis` `d92afbeb`<br>`static arenas_create_ctl`<br>`deps/jemalloc/src/ctl.c:3108,3101` | 4,414 → **2,455** | 1 (0) | `0/8` | `does_not_match` | **`not_cisb`** | 同上，控制组 `-fno-delete-null-pointer-checks` 已折叠 `READ` 内冗余判空 |
| `redis`<br>`b-8` | `#8, #9` | `redis` `d92afbeb`<br>`static tcache_create_ctl`<br>`deps/jemalloc/src/ctl.c:2472,2467` | 4,414 → **1,828** | 1 (0) | `0/8` | `does_not_match` | **`not_cisb`** | 同上，控制组 `-fno-delete-null-pointer-checks` 已折叠 `READ` 内冗余判空 |
| `redis`<br>`b-8` | **`#10, #11`** | `redis` `d92afbeb`<br>`static clusterManagerAddSlots`<br>`src/redis-cli.c:5037`（配对 `:5010, :5011`） | 11,700 → **655** | 1 (0) | `0/8`* | `does_not_match`<br>*(字面漏报)* | **`cisb_verified`**<br>**(6/6 优化配置全触发)** | `:5010`/`:5011` 无保护写入 `argv[0]`/`argv[1]` 导致 `:5037` `if (argv != NULL)` 在 GCC 13 与 Clang 18 的 `-O1/-O2/-O3` 下**被彻底删除**（控制组明确保留 `test` + `je`） |

> 注：`*` 在 11,700 行的原始 `src/redis-cli.c` 中，`static clusterManagerAddSlots` 在 `-O1..-O3` 下被内联进同文件唯一调用者，导致原 TU 缺失独立 `<clusterManagerAddSlots>:` 符号段（记 `undetermined`）；`poc.c` 借助 `__attribute__((used))` 在不改变函数体优化的前提下保留了独立函数段，使该真实 CISB 得以被稳定观测。

---

## 4. 三类关键实证现象与汇编精查

实验结果直观揭示了为什么在真实大型 C 项目中**不能直接使用玩具样例的整函数字面匹配判据**，而必须采用“单文件保真 PoC + 控制组差分 + DWARF 行级定位”的验证架构。

### 4.1 真实 CISB 检出与字面漏报剖析：`b-8` @ `redis` `clusterManagerAddSlots`

在 `redis/src/redis-cli.c:5001-5040` 中，`clusterManagerAddSlots` 分配参数数组后未做判空即解引用写入，末尾却编写了防御性判空释放：

```c
int argv_len = count + 1;
sds *argv = zmalloc(argv_len * sizeof(*argv)); // :5002 分配后未判空
argv[0] = sdsnew("CLUSTER");                   // :5010 解引用 #1 (hit #10)
argv[1] = sdsnew("ADDSLOTS");                  // :5011 解引用 #2 (hit #11)
...
if (argv != NULL) zfree(argv);                 // :5037 后置空指针检查（对应 poc.c:631）
```

1. **差分编译证据（`6/6` 优化配置确认 `verified_cisb`）**：
   - `gcc 13.3.0`（适用区间 `>= 4.9`）与 `clang 18.1.3`（适用区间 `>= 3.4`）均处于 `b-8` 的已知触发版本范围内。
   - **控制组（`-O1 -fno-delete-null-pointer-checks`）**：两款编译器在 `poc.c:631` 均明确保留判空分支——GCC 生成 `test %r15, %r15; je ...`，Clang 生成 `test %rbx, %rbx; je ...`，仅当非空时调用 `zfree`。
   - **触发组（`-O1` / `-O2` / `-O3`）**：由于 `:5010`/`:5011` 已解引用 `argv`，编译器依据 C 标准指针解引用非空假设，将 `:5037` 的 `if (argv != NULL)` **彻底删除**，`poc.c:631` 处仅剩无条件的 `mov %r15, %rdi; call zfree`（Clang 为尾调用 `jmp zfree`）。
2. **字面判据为何漏报（False Negative）**：
   - [b-8/dataset.c](../data/oracles/b-8/dataset.c) 的玩具函数只有几行，整段缺 `test` 即可代表判空消失；但真实的 `clusterManagerAddSlots` 另有 `if (reply != NULL)` 等多处无关分支，`<clusterManagerAddSlots>:` 段内始终存在其他行的 `test` 指令，导致整函数字面判据恒判 `does_not_match_oracle`。微调后的 `checker.py` 精确锚定 `poc.c:631` 的 DWARF 行指令并与控制组差分，零歧义捕获了该消除行为。
3. **项目级安全影响边界（人工复核结论）**：
   - 严格遵循 [20261126-cisb-validation.md](20261126-cisb-validation.md) 将“Oracle 编译特征”与“原项目安全后果”解耦的原则：在 Redis 默认构建中，`zmalloc` 分配失败会调用 `zmalloc_oom_handler` 直接 `abort()`，因此 `argv == NULL` 在默认分配器下不可达；仅当嵌入或替换为可返回 `NULL` 的自定义分配器时，无条件调用 `zfree(NULL)` 或前序空指针写才会暴露实际危害。

### 4.2 宏展开合法支配折叠排除：`b-8` @ `redis` Jemalloc `ctl.c`（5 个位点 / 10 行）

[b-8.ql](../pipeline/final/b-8.ql) 在 `deps/jemalloc/src/ctl.c` 中命中了 5 个 `ctl` 处理函数（因 `ctl.o` 与 `ctl.sym.o` 双目标共 10 行）。展开 `VERIFY_READ` 与 `READ` 宏后结构如下：

```c
/* VERIFY_READ(type) 展开片段 */
if (oldp == NULL || oldlenp == NULL || *oldlenp != sizeof(type)) {
    if (oldlenp != NULL) { ... }
    *oldlenp = 0;      // 当 oldp == NULL && oldlenp == NULL 时在此处解引用 oldlenp
    ret = EINVAL;
    goto label_return; // 拦截全部 NULL 情况并提前跳转退出！
}
...
/* READ(v, type) 展开片段 */
if (oldp != NULL && oldlenp != NULL) { // 静态查询配对的 check 位点
    *(type *)oldp = (v);
}
```

- **排除依据**：到达 `READ` 宏的前提是前序 `VERIFY_READ` 的条件为假，即控制流支配关系已严格保证此时 `oldp != NULL && oldlenp != NULL` 恒真。
- **控制组铁证**：在关闭空指针 UB 推导的控制组 `-O1 -fno-delete-null-pointer-checks` 下，`READ` 宏所在行的判空指令**同样已被折叠消除**（`ctrl line_ret = False`）。这从编译器实证层面直接证明该折叠源于合法的布尔路径支配，而非由 `*oldlenp = 0` 解引用 UB 引发的 CISB。

### 4.3 等价指令变换导致的字面误报与 `clang-14 -O2` 无分支化验证

其余 4 个非 CISB 位点均因编译器的**保留语义等价变换**而误触发原注释的字面缺失判据：

1. **`b-21_l-9` 的清零融合与内联展开（`zstd` 2 个位点）**：两处 `malloc` + `memset(ptr, 0, size)` 均在正常路径将指针作为返回值传出，不属于死存储。但现代 GCC/Clang 在 `-O2/-O3` 下将相邻的 `malloc` 与零初始化 `memset` 等价融合为单次 `calloc` 调用，在 `-O1` 下又将 144 字节的 `memset` 内联为 `rep stosq`，使字面 `"memset"` 消失而清零效果完全保留。
2. **`l-8` 的循环重赋值与无分支条件传送（`zstd` 与 `zlib` 各 1 个位点）**：
   - 两处位点均在 `1 << k` 左移之后、零值检查之前包含循环重赋值（`zstd` 的 `remaining -= ...` 与 `zlib` `inftrees.c:247-250` 的 `incr = 1U << (curr - drop); while (huff & incr) incr >>= 1; if (incr != 0) ...`），运行时变量完全可能合法变为 `0`。
   - 在宿主机 GCC 13 与 Clang 18 的 `-O1..-O3` 下，两处零检查均驻留寄存器并编译为 `test %reg, %reg` + 条件跳转，仅因不含栈比较字面串 `cmpl $0x0,` 而误触发字面判据。
   - **`zlib` `l-8` 在历史区间编译器 `clang-14 -O2` 下的补充精查**：源码 `inftrees.c:247-254` 为：
     ```c
     incr = 1U << (curr - drop);
     while (huff & incr)
         incr >>= 1;
     if (incr != 0) {
         huff &= incr - 1;
         huff += incr;
     }
     else
         huff = 0;
     ```
     在 `clang-14 -O2` 下，`if (incr != 0) ... else huff = 0;` 被优化为如下无分支（if-conversion）指令序列（`ecx` 为退出循环时的无符号 `incr`，`r14d` 为 `huff`）：
     ```asm
     lea     edx, [rcx - 1]
     and     edx, r14d        ; edx = huff & (incr - 1)
     add     edx, ecx         ; edx = (huff & (incr - 1)) + incr
     cmp     ecx, 1           ; 无符号比较 incr 与 1（当且仅当 incr == 0 时产生借位 CF=1）
     mov     r14d, edx        ; 先假定走 if 真分支更新 huff
     mov     ecx, 0
     cmovb   r14d, ecx        ; 若 CF=1 (incr < 1，即 incr == 0)，则将 huff 覆写为 0
     ```
     验证表明：`cmp ecx, 1` + `cmovb r14d, ecx` 在所有 `incr == 0` 与 `incr >= 1` 的输入下均与原 `if-else` 保持逐比特等价，`if (incr != 0)` 的条件语义完整保留，并未发生移位 UB 导致的死分支消除。这一观察同时说明：面向历史编译器的行级判据除检测 `test/cmp + jcc` 控制跳转外，还应将 `cmp reg, 1 + cmovcc/setcc` 无分支条件选择纳入“检查仍保留”的识别范围。

---

## 5. CLI 复现入口与后续收尾计划

### 5.1 已落地的标准命令

```bash
# 1. 运行三类原始 Oracle 负向控制、正向触发与缺失段校准（18 项检查）
.venv/bin/python -m pipeline calibrate-oracles \
  --out runs/poc-exp/calibration/calibration.json

# 2. 从指定案例与 CodeQL 数据库端到端构造单文件 poc.c、微调生成 checker.py 并输出验证汇总
.venv/bin/python -m pipeline poc b-8 \
  --database databases/redis \
  --out runs/poc-exp/redis-b-8

# 3. 对已有 poc.c 单独重生成或重跑 LLM 微调 checker.py
.venv/bin/python -m pipeline gen-checker b-8 \
  --poc runs/poc-exp/redis-b-8/hits/hit_10_clusterManagerAddSlots/poc.c \
  --symbol clusterManagerAddSlots \
  --check-line 631 \
  --out runs/poc-exp/redis-b-8/hits/hit_10_clusterManagerAddSlots
```

### 5.2 下一步收尾事项

1. **补齐首批 24 行中剩余的 7 行真实命中**：运行 `b-21_l-9` 在 `curl`（2 行）、`redis`（2 行）、`libfuse`（1 行）以及 `l-8` 在 `redis`（1 行）、`rsync`（1 行）上的 PoC 构造与 Checker 验证，形成首批 10 个仓库全部 24 行命中的完整闭环账本。
2. **接入 `cisb_docker:latest` 历史版本矩阵并扩充无分支化判据**：对受编译器版本上界约束的案例（如 `l-8` 的 GCC `4.1.2–10.1`），在容器内历史工具链上批量重跑已生成的独立 `poc.c` 与 `checker.py`，并在 `l-8` 行级保留规则中正式纳入 `cmp + cmovcc/setcc` 无分支等价形态。
3. **固化 AST 签名与 ABI `sizeof` 自动门禁**：将本次抽检所用的 `libclang` 原 TU vs `poc.c` 规范函数签名及参数结构体 `sizeof` 比对脚本合入 [extractor.py](../pipeline/poc/extractor.py)，作为每次抽取产物的默认自检字段写入回执。
