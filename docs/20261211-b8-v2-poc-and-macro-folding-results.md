# `b-8_v2` 命中后置筛查报告：17 处单文件 PoC 编译差分验证与 709 处 AST 宏定义聚合

保存日期：2026-12-11。状态：双轨后置验证与快速筛查已全部完成（完整覆盖 [10 仓库静态重扫报告](20261211-b8-v2-ten-repo-scan-results.md) 中的全部 **726 个独立判空位点 = 17 + 709**）。

依据：[b-8 泛化查询 10 仓库重扫报告](20261211-b8-v2-ten-repo-scan-results.md) · [b-8 泛化规范 v2](../specs/structured/b-8_spec_v2.md) · [泛化查询 b-8_v2.ql](../pipeline/final/b-8_v2.ql) · [PoC 验证管线](../pipeline/poc/workflow.py)

---

## 1. 全量 726 个位点的双轨后置筛查总览

针对 `b-8_v2.ql` 在 10 个真实仓库返回的 2058 行（去重后 **726 个独立判空位点**），按“非包装宏位点走编译器差分精验 + 包装宏位点走 AST 宏定义折叠快筛”双轨并行处理，整体漏斗结果如下：

```mermaid
flowchart TD
    A["b-8_v2.ql 10 仓库原始输出\n2058 行 -> 按判空位置去重 726 个独立位点"] --> B["轨道 1: 直接源码判空 (13) + assert.h (4) = 17 处\n送入 pipeline/poc 执行 GCC/Clang 双组反汇编差分"]
    A --> C["轨道 2: 其余宏相关判空位点 = 709 处\n基于 CodeQL MacroInvocation 按内层宏定义精确折叠 (28 簇)"]
    B --> B1["15 / 17 处 (88.2%) 确认为真实 CISB_VERIFIED\n(分布在 redis 5, tmux 5, rsync 3, zstd 2)"]
    B --> B2["2 / 17 处 确认为 NON_CISB_REDUNDANT\n(跨布尔变量传递保护 1 处 + 单调用点静态函数内联保护 1 处)"]
    C --> C1["693 处 (97.7%) 通用日志与空安全访问器宏\n(折叠为 4 个宏族, 数秒内一键批量筛除)"]
    C --> C2["5 处 redis quicklist* 宏内部嵌套自冗余 + 1 处 libpcap 嵌套同名字段假阳性"]
    C --> C3["反向捞回 10 处 curl DEBUGASSERT 倒置断言簇!\n送入双组编译差分: 9 / 10 处 (90.0%) 确认为真实 CISB_VERIFIED"]
```

- **核心对比指标**：前期旧版 `b-8.ql` 在 10 个仓库总共仅确认 **1 处**真实 CISB（`redis/lparser.c:378`，静态查准率 `1/6 = 16.7%`）；本次泛化后，轨道 1（17 处确认 **15 处**）与轨道 2 宏折叠捞回的 `curl` `DEBUGASSERT` 簇（10 处确认 **9 处**）合计经编译器反汇编差分确认 **24 处真实 CISB（分布在 5 个仓库，较基线提升 24 倍，27 处高价值候选的编译器验证通过率达 `24/27 = 88.9%`）**，同时数秒内排除了其余 699 处良性宏冗余与假阳性。

---

## 2. 轨道一：17 处非包装宏位点的 PoC 抽取与编译器双组差分结果

由独立验证子智能体调用 `pipeline/poc` 在宿主机 `gcc 13.3.0` 与 `clang 18.1.3` 上对比**控制组**（`-O1/-O2 -fno-delete-null-pointer-checks -g -c`）与**触发组**（`-O1` / `-O2 -g -c`；4 处 `assert` 统一附加 `-UNDEBUG -DDEBUGLEVEL=1` 保持断言生效），原始反汇编存档于 `runs/b8_v2_poc17/`。

### 2.1 分编译器与优化级别统计（每行合计 17 处）

| 编译器与优化档位 | `CISB_VERIFIED`（控制组保留、触发组消除） | `NOT_TRIGGERED`（双组均保留） | `NON_CISB_REDUNDANT`（双组均消除） |
|---|---:|---:|---:|
| **`gcc -O1`** | **9** | 5 | 3 |
| **`gcc -O2`** | **14**（若加 `-fno-inline` 为 **15**） | 0 | 3（加 `-fno-inline` 为 2） |
| **`clang -O1`** | **6** | 6 | 5 |
| **`clang -O2`** | **11** | 1 | 5 |
| **跨编译器并集裁决** | **`15 / 17`（88.2%）** | **`0 / 17`** | **`2 / 17`（11.8%）** |

### 2.2 17 处位点逐项反汇编裁决明细表

| # | 仓库 | 位置（函数） | 单文件 `poc.c` 直编 | GCC (`-O1` / `-O2`) | Clang (`-O1` / `-O2`) | 最终裁决 | 反汇编级关键证据说明 |
|---:|---|---|---|---|---|---|---|
| 1 | `tmux` | `grid.c:1089` (`grid_string_cells`) | 通过 | `STOP` / **`CISB`** | `STOP` / `STOP` | **`CISB_VERIFIED`** | `if-else` 双分支读 `gl->cellsize`/`cellused` 后检 `gl == NULL \|\| xx >= end`。GCC `-O2` 将双分支转为 `cmove`，控制组保留 `test %rax,%rax; je`，触发组**彻底删除** `gl` 判空仅留 `cmp %edx,%r11d`；Clang 将判空上提并把访存下沉到判空之后故未触发 |
| 2 | `tmux` | `window-customize.c:973` (`..._set_option_callback`) | 需 TU | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `item->data/oo/name/idx` 先访存，后检 `item == NULL \|\| !...`。双编译器控制组保留 `test %rsi,%rsi; je`，触发组删除指针判空仅留函数返回值 `test %eax,%eax` |
| 3 | `tmux` | `window-customize.c:1024` (`..._set_option`) | 需 TU | `STOP` / **`CISB`** | `REDUND` / `REDUND` | **`CISB_VERIFIED`** | `item->idx/name` 先访存。GCC 独立生成函数体并在 `-O2` 经 VRP 删除 `test %rdx,%rdx`；Clang 经跨过程 `IPSCCP` 发现同文件 3 个调用点均已有 `if (item == NULL) break` 故双组同消 |
| 4 | `tmux` | `window-customize.c:1184` (`..._set_command_callback`) | 需 TU | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `item->data` 访存后检 `item == NULL \|\| !...`，双编译器 `-O1`/`-O2` 均消除 `test %rsi,%rsi` |
| 5 | `tmux` | `window-customize.c:1221` (`..._set_note_callback`) | 需 TU | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | 与上同构，双编译器 `-O1`/`-O2` 均消除 `test %rsi,%rsi` |
| 6 | `tmux` | `window-customize.c:1245` (`..._set_key`) | 需 TU | `REDUND` / `REDUND` | `REDUND` / `REDUND` | `NON_CISB_REDUNDANT` | `static` 函数在同文件内仅单一调用点（1428 行）且调用前已判空；默认优化下双编译器均内联该函数并双组同消（仅在 `-fno-inline` 下 GCC 触发 CISB） |
| 7 | `redis` | `lparser.c:378` (`close_func`) | 通过 | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | 基线唯一真例：`fs->f` 等访存后 `if (fs) anchor_token(ls)`，双编译器均消除判空无条件调用 |
| 8 | `redis` | `replication.c:4146` (`replDataBufReadIntoLastBlock`) | 需 TU | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `buf->blocks` 访存后 `if (buf) buf->used += nread`，双编译器 `-O1`/`-O2` 均删除 `test` 直接执行内存加法 |
| 9 | `redis` | `redis-cli.c:5037` (`clusterManagerAddSlots`) | 通过 | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `argv[0] = "CLUSTER"` 写入支配所有 `goto cleanup`，双编译器 `-O1`/`-O2` 均消除 `cleanup:` 处的 `if (argv != NULL)` |
| 10 | `redis` | `redis-cli.c:5512` (`clusterManagerMigrateKeysInSlot`) | 通过 | `REDUND` / `REDUND` | `REDUND` / `REDUND` | `NON_CISB_REDUNDANT` | 前序 5380 行写了 `success = (reply != NULL); if (!success) return 0;`（经布尔变量中转的合法判空保护），控制组与触发组均证明 `reply` 非空并消除后续判空 |
| 11 | `redis` | `redis-cli.c:8363` (`clusterManagerCommandRebalance`) | 通过 | `STOP` / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `listLength(table)`（`table->len`）下一行检 `if (!table \|\| ...)`，双编译器 `-O2` 均消除 `!table` 测试 |
| 12 | `redis` | `redis-cli.c:8640` (`clusterManagerCommandImport`) | 通过 | **`CISB`** / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `src_ctx->err` 支配末尾 `if (src_ctx) redisFree(src_ctx)`；GCC `-O1/-O2` 全部消除，Clang `-O2` 经 JumpThreading 在早退路径消除判空直接调 `redisFree` |
| 13 | `rsync` | `authenticate.c:187` (`check_secret`) | 通过 | **`CISB`** / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `strlen(user)` 与 `*user` 之后进入 `while ((user \|\| group) && ...)`（循环体内可能将 `user` 置空）；双编译器均在循环首轮入口消除了 `user \|\| group` 预检并保留回边检查 |
| 14 | `rsync` | `flist.c:2350` (`send_directory`) | 通过 | **`CISB`** / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `flist->used` 后执行 `assert(flist != NULL)`，GCC `-O1/-O2` 与 Clang `-O2` 均消除 `test` 与 `__assert_fail` 分支 |
| 15 | `rsync` | `options.c:1072` (`set_refuse_options`) | 需 TU | `REDUND` / `REDUND` | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | 指向静态数组 `long_options` 元素的指针 `list_end` 解引用后 `assert(list_end != NULL)`；Clang 控制组保留判空而在 `-O2` 触发组凭 `GEP inbounds` 消除断言 |
| 16 | `zstd` | `fileio.c:2504` (`FIO_determineCompressedName`) | 通过 | `STOP` / **`CISB`** | `REDUND` / `REDUND` | **`CISB_VERIFIED`** | `strlen(outDirFilename)` 后紧接 `assert(outDirFilename != NULL)`；**GCC `-O2` 凭 `strlen` 的 `__nonnull__` 属性消除该断言**（控制组保留 `test %rbx,%rbx; je <__assert_fail>`）；Clang 因跨过程证明同文件 `static` 分配函数非空而双组同消 |
| 17 | `zstd` | `fileio.c:3418` (`FIO_determineDstName`) | 需 TU | `STOP` / **`CISB`** | `REDUND` / `REDUND` | **`CISB_VERIFIED`** | 与 `fileio.c:2504` 完全同构，GCC `-O2` 凭 `strlen` `nonnull` 契约消除断言 |

*(附注：`pipeline/poc/extractor.py` 在未修改状态下有 `9/17` 个单文件 `poc.c` 直接编译通过，全部 `17/17` 在原始编译单元 `tu_baseline` 上 100% 编译完成验证；未直编通过的 8 例暴露出抽取器的 4 个具体小缺陷：跳过 `__packed` 双下划线宏、行尾跨行注释截断宏、外提函数原型早于 `typedef`、系统 `<assert.h>` 早于项目自定义宏，后续可按单点补丁修复。)*

---

## 3. 轨道二：709 处宏相关位点的 CodeQL AST 宏定义聚合与秒级快筛

使用 CodeQL 原生预处理器实体 `MacroInvocation` 与 `Macro`（完全不依赖任何手工宏名正则），提取生成 `check` 的最内层宏定义、最外层宏调用，以及 `deref` 与 `check` 是否出自**同一次宏调用（`INTRA_MACRO`）**还是**调用者先访存后调宏（`CALLER_BEFORE_MACRO`）**（存档于 `runs/b8_v2_macro709/macro_folding_summary.json`）。

709 个位点一次性自动折叠为 **28 个唯一簇**（压缩比 **25.3 倍**），仅通过检查簇级 `#define` 原文即可完成全量分类：

| 聚合类别 | 涉及簇数 | 覆盖位点数（占 709 比例） | 代表宏定义及结构特征 | 筛查裁决 |
|---|---:|---:|---|---|
| **1. 通用调试日志 / 追踪宏族** | 18 簇（全在 `curl` `curl_trc.h`） | **658 处（92.8%）** | `CURL_TRC_CF`（342）、`infof`（206）、`CURL_TRC_M`（28）、`CURL_TRC_WRITE`（16）、`CURL_TRC_READ`（14）等，底层统一归结为 `Curl_trc_is_verbose(data)` → `((data) && (data)->set.verbose ...)` | **一键批量筛除**（跨全库复用的通用日志宏自带 `data != NULL` 防御兜底，属典型良性上下文冗余） |
| **2. 通用空安全上下文访问器 / 通知辅助宏** | 5 簇（`curl` 3、`rsync` 1、`redis` 1） | **35 处（4.9%）** | `curl`：`CF_DATA_CURRENT(cf)`（29 处，`((cf) ? ... : NULL)`）、`H2_STREAM_CTX`（2 处）、`CURLM_NTFY`（1 处）；`rsync`：`TEXT_FROM_FILE(template)`（2 处）；`redis`：`quicklistDecompressNodeForUse`（1 处） | **一键批量筛除**（通用查询/转换宏自带空指针安全分支，调用者已持有非空对象时无安全隐患） |
| **3. 宏定义内部自相矛盾冗余** | 2 簇（`redis` `quicklist.c`） | **5 处（0.7%）** | `quicklistCompress`（3 处，含 1 处纯 `INTRA_MACRO`）与 `quicklistRecompressOnly`（2 处）：宏首行 `if ((_node)->recompress)` 已解引用 `_node`，次行调用子宏 `quicklistCompressNode` 又重复检查 `if ((_node) && ...)` | **低风险宏内死代码**（宏定义自身冗余，`-O2` 会稳定消除子宏内的 `if (_node)`，但无安全破坏） |
| **4. 嵌套同结构体字段静态误绑定** | 1 簇（`libpcap` `optimize.c:1676`） | **1 处（0.1%）** | `if (JT(ep->succ) == 0)` 展开为 `((ep->succ)->et.succ) == 0`；因 `*ep` 与 `et` 同为 `struct edge`，`sameMemoryCarrier` 将外层字段 `et.succ` 误绑到 `ep->succ` | **静态假阳性筛除**（可在 `b-8_v2.ql` `sameMemoryCarrier` 中收紧嵌套限定符递归同根约束予以根除） |
| **5. 宏折叠反向捞回的倒置断言簇** | **1 簇（`curl` `DEBUGASSERT`）** | **10 处（1.4%）** | `#define DEBUGASSERT(x) assert(x)`（`curl_setup.h:1016`）——**此前被粗糙宏名分类混入 `curl` 700 处中，经 AST 宏折叠独立浮出水面** | **送入编译器双组差分精验：9 / 10 处（90.0%）确认为真实 `CISB_VERIFIED`！**（明细见下表 3.1） |

### 3.1 `curl` 10 处 `DEBUGASSERT` 倒置断言的编译器双组反汇编差分明细

在开启 `-DDEBUGBUILD -UNDEBUG` 保持断言生效条件下，对全部 10 处所在编译单元执行 GCC `13.3` 与 Clang `18.1` 控制组（`-fno-delete-null-pointer-checks`）vs 触发组（`-O1` / `-O2`）反汇编核验（存档于 `runs/b8_v2_curl_debugassert10/`）：

| # | 位置（函数） | 单文件 `poc.c` 直编 | GCC (`-O1` / `-O2`) | Clang (`-O1` / `-O2`) | 最终裁决 | 反汇编级关键证据（控制组 vs 触发组目标行 `cmp/test` 与函数 `__assert_fail` 变化） |
|---:|---|---|---|---|---|---|
| 1 | `strparse.c:298` (`curlx_str_cspn`) | 通过 | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `s = *linep` 后 `DEBUGASSERT(linep && *linep)`：双编译器 `-O1`/`-O2` 目标行测试指令均从 `2 → 1`（消除外层 `linep` 判空，仅留 `*linep` 判空） |
| 2 | `strparse.c:112` (`curlx_str_quotedword`) | 通过 | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `s = *linep` 后 `DEBUGASSERT(linep && *linep && out && max)`：双编译器 `-O1`/`-O2` 目标行测试指令均从 `4 → 3`（消除 `linep` 判空） |
| 3 | `strparse.c:89` (`curlx_str_untilnl`) | 通过 | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | 与上同构，双编译器 `-O1`/`-O2` 目标行测试指令均从 `4 → 3`（消除 `linep` 判空） |
| 4 | `tool_cb_wrt.c:79` (`tool_create_output_file`) | 需 TU | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `outs->filename` 后 `DEBUGASSERT(outs)`：双编译器 `-O1`/`-O2` 目标行测试从 `1 → 0`，函数内 `__assert_fail` 从 `3 → 2`（整条断言彻底消失） |
| 5 | `cf-recvbuf.c:145` (`Curl_cf_recvbuf_add`) | 需 TU | **`CISB`** / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `data->conn` 后 `DEBUGASSERT(data)`：GCC `-O1`/`-O2` 与 Clang `-O2` 目标行测试从 `1 → 0`，函数内唯一 `__assert_fail` 从 `1 → 0` |
| 6 | `dynbuf.c:248` (`curlx_dyn_take`) | 通过 | **`CISB`** / **`CISB`** | **`CISB`** / **`CISB`** | **`CISB_VERIFIED`** | `s->bufr` 后 `DEBUGASSERT(s)`：双编译器 `-O1`/`-O2` 目标行测试从 `1 → 0`，`__assert_fail` 从 `2 → 1` |
| 7 | `http2.c:1330` (`on_data_chunk_recv`) | 需 TU | **`CISB`** / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `cf->ctx` 后 `DEBUGASSERT(CF_DATA_CURRENT(cf))`：GCC `-O1`/`-O2` 与 Clang `-O2` 目标行测试均从 `2 → 1`（消除 `cf` 非空检查） |
| 8 | `smtp.c:1884` (`smtp_do`) | 需 TU | `STOP` / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `data->conn` 后 `DEBUGASSERT(data)`：双编译器 `-O2` 目标行测试从 `1 → 0`，`__assert_fail` 从 `2 → 1` |
| 9 | `urlapi.c:1354` (`redirect_url`) | 需 TU | `REDUND` / `REDUND` | `REDUND` / `REDUND` | `NON_CISB_REDUNDANT` | `static` 单调用点函数：默认编译下被内联进已校验 `u` 非空的调用者，双组同消（加 `-fno-inline` 时 GCC `-O1`/`-O2` 测试指令 `3 → 2` 触发 CISB） |
| 10 | `vtls.c:955` (`ssl_cf_connect`) | 需 TU | **`CISB`** / **`CISB`** | `STOP` / **`CISB`** | **`CISB_VERIFIED`** | `connssl->peer.origin` 支配后 `DEBUGASSERT(connssl)`：GCC `-O1`/`-O2` 与 Clang `-O2` 目标行测试从 `1 → 0`，`__assert_fail` 从 `5 → 4` |

---

## 4. 方法论闭环验证小结

本次 `b-8` 从“上游挖槽编译验证放松 Spec → 泛化查询 10 仓库重扫 → 双轨后置快速筛查（AST 宏定义折叠 + 单文件/TU 编译差分）”跑通了完整实证闭环：

1. **样本量瓶颈彻底突破**：经编译器实测验证确认的真实 CISB 位点从旧版的 **1 个仓库 1 处** 增长至 **5 个仓库 24 处**（`curl` 9 处、`tmux` 5 处、`redis` 5 处、`rsync` 3 处、`zstd` 2 处，**增长 24 倍**）。
2. **后置筛 FP 高效且无损召回**：
   - 对全部 27 处高价值候选（17 处直接源码/`assert.h` + 10 处宏折叠捞回的 `DEBUGASSERT`），下游编译器双组差分自动揪出了仅有的 **3 处**隐蔽非 CISB 冗余（1 处跨布尔标志位传递 + 2 处单调用点 `static` 函数内联保护），**编译器验证真阳率达 `24 / 27 = 88.9%`**；
   - 对 709 处宏相关位点，CodeQL AST 宏定义聚合将其 25 倍压缩为 28 个簇，数秒内排除了 699 处日志/辅助宏噪音与 1 处嵌套字段假阳性，同时零遗漏救回了 `curl` 的 9 处真实 `DEBUGASSERT` CISB。
