# `b-8` 泛化查询（`b-8_v2.ql`）双重门禁验收与首批 10 仓库静态重扫对比报告

保存日期：2026-12-11。状态：静态查询重扫与维度归因已完成（按约定本轮仅统计静态查询对比，暂未启动下游单文件 PoC 批量合成）。

依据：[b-8 泛化规范 v2](../specs/structured/b-8_spec_v2.md) · [泛化查询 b-8_v2.ql](../pipeline/final/b-8_v2.ql) · [基线查询 b-8.ql](../pipeline/final/b-8.ql) · [首批 10 仓库清单](../data/repos-batch-1.txt) · [前期 v1 扫库记录](20261126-first-repo-batch.md) · [编译器验证结果](20261211-b8-spec-relaxation-validation-results.md)

---

## 1. 扫库前双重确定性门禁验收结果

在投入真实仓库前，[b-8_v2.ql](../pipeline/final/b-8_v2.ql) 依次通过两道确定性回归门禁：

| 验收门禁 | 数据集规模 | 旧版 `b-8.ql`（v1）表现 | 新版 `b-8_v2.ql`（v2）表现 | 结论 |
|---|---:|---|---|---|
| **门禁 1：历史标准回归集**（[pipeline/regression/b-8/](../pipeline/regression/b-8)） | 10 例（5 正 / 5 负） | `10/10` 通过 | **`10/10` 通过**（起始行列配对完全兼容） | 历史基线零退化 |
| **门禁 2：编译器地面真值见证集**（[b-8.json](../specs/structured/b-8.json) 生成的 24 个 `.c`） | 24 例（17 正 / 7 负） | 正例仅命中 **`6/17`**（漏报 11 例），负例误报 **`1/7`**（误中前序已显式判空） | 正例命中 **`17/17`**（100% 召回），负例误报 **`0/7`**（零误报） | 与 GCC/Clang 实测真值 **24/24 完全一致** |

---

## 2. 首批 10 个真实仓库静态重扫总表（v1 vs v2）

在全部 10 个真实 C/C++ 仓库数据库上以相同 CLI 参数对照运行 [b-8.ql](../pipeline/final/b-8.ql) 与 [b-8_v2.ql](../pipeline/final/b-8_v2.ql)，并按**独立判空位点数（Unique Check Sites）**与**直接源码判空 vs 宏展开内部判空**分层统计如下：

| 仓库 | `v1` 命中行数 | `v1` 独立判空位点 | `v2` 命中行数 | `v2` 独立判空位点 | 其中：`v2` **直接源码判空位点** | 其中：`v2` **宏展开判空位点** | `v2` 查询耗时 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `zlib` | 0 | 0 | 0 | 0 | 0 | 0 | 4.64s |
| `libfuse` | 0 | 0 | 0 | 0 | 0 | 0 | 6.24s |
| `libpng` | 0 | 0 | 0 | 0 | 0 | 0 | 5.33s |
| `nginx` | 0 | 0 | 0 | 0 | 0 | 0 | 9.88s |
| **`libpcap`** | 0 | 0 | **1** | **1** | 0 | 1（`JT` 宏） | 5.07s |
| **`zstd`** | 0 | 0 | **2** | **2** | 0 | 2（`strlen` 后置 `assert`） | 17.94s |
| **`rsync`** | 0 | 0 | **17** | **5** | **1** | 4（2 处后置 `assert` + 2 处 `TEXT_FROM_FILE` 宏） | 6.75s |
| **`tmux`** | 0 | 0 | **11** | **6** | **6** | 0 | 7.44s |
| **`redis`** | 12 | 6（5 处为 `ctl.c` 假阳性，仅 1 处真） | **75** | **12** | **6**（保留 `lparser.c` 唯一真例 + 新增 5 处；**旧 `ctl.c` 5 处假阳性全被清除**） | 6（`quicklist*` 压缩宏） | 43.37s |
| **`curl`** | 0 | 0 | **1952** | **700** | **0** | 700（全数为 `CURL_TRC_*` / `infof` / `CF_DATA_CURRENT` 日志与访问器宏） | 30.97s |
| **合计** | **12** | **6（仅 1 处非误报）** | **2058** | **726** | **13（增长 13 倍）** | **713** | **137.63s** |

---

## 3. 核心实验发现与泛化维度归因

### 3.1 旧版误报精准归零，已知唯一真阳性 100% 保留
在 `redis` 中，旧版 `b-8.ql` 命中的 6 个独立位点里有 5 个（共 10 行）位于 Jemalloc `ctl.c`（2472、3108、3133、4183、4280 行），此前经单文件编译验证确认属于“前序已被 `VERIFY_READ` 宏显式判空保护”的非 CISB 常规冗余折叠。
- 引入经编译器控制组验证的 **`NOT E2_prior_explicit_null_guard`（`GuardCondition.controls`）** 后，这 **5 处假阳性（10 行）在静态阶段被 100% 自动滤除**；
- 同时，前期确认的唯一真实 CISB 位点 **`redis` `lparser.c:378`**（`FuncState *fs = ls->fs; Proto *f = fs->f; ... if (fs) anchor_token(ls);`）被完整保留。

### 3.2 直接源码判空位点从 1 处增至 13 处（跨 3 个仓库），每项语义放松均有真实命中对应

除宏展开外的 **13 处直接源码判空位点**（加上 **4 处解引用/`strlen` 之后才写 `assert(p != NULL)` 的倒置断言位点**，共 **17 处高价值非日志宏位点**）全部是旧版 `b-8.ql` 漏报的真实高危代码模式，且精确对应上游放松的各个行为槽：

1. **多分支全路径覆盖 + 赋值局部变量 + `p->field` + 短路判空四项叠加命中**：
   - **`tmux` `grid.c:1083–1089`**：
     `gl = grid_peek_line(gd, py);`（可能返回 `NULL`，且属赋值变量，旧 `stable(v)` 直接封杀）→ `if (flags & ...) end = gl->cellsize; else end = gl->cellused;`（`if-else` 双分支各自访问 `gl->...`，无单点支配！）→ `for (...) { if (gl == NULL || xx >= end) break; }`（短路 `||` 中的判空）。这处真实代码同时用到了 `b-8_spec_v2` 放开的 **4 项泛化能力**。
2. **`V4` 标准库 `nonnull` 契约（`strlen`）+ 短路条件/后置断言命中**：
   - **`rsync` `authenticate.c:139 & 187`**：第 139 行直接调用 `int user_len = strlen(user);`（而紧接着第 140 行写了 `group ? strlen(group) : 0`，说明作者在 187 行 `while ((user || group) && ...)` 预期 `user` 也可能为 `NULL`，却在第 139 行漏掉了判空保护；GCC `-O2` 下 `strlen(user)` 会导致后续 `user || group` 被折叠为恒真）。
   - **`zstd` `fileio.c:2503–2504 & 3417–3418`**：先执行 `sfnSize = strlen(outDirFilename);`，紧接着下一行才写 `assert(outDirFilename != NULL);`，倒置导致断言保护失效。
3. **`V3` 结构体成员访问 `p->field` + 废除 `stable(v)` 全函数零赋值限制命中**：
   - **`tmux` `window-customize.c:973, 1024, 1184, 1221, 1245`（5 个函数）**：函数开头赋值 `item = itemdata; data = item->data;`（或 `item->key` / `item->idx`）先解引用了 `item`，随后才执行防御检查 `if (item == NULL || ...)`。
   - **`redis` `replication.c:4134 & 4146`**：第 4134 行先读取 `buf->blocks`，第 4146 行又写 `if (buf) buf->used += nread;`。
   - **`redis` `redis-cli.c:8525 & 8640`、`8362 & 8363`、`5392 & 5512`、`5010 & 5037`（4 处）**：例如 `src_ctx = redisConnectWrapper(...); if (src_ctx->err)` 先解引用，末尾清理时才检查 `if (src_ctx) redisFree(src_ctx)`；`listLength(table)`（展开为 `(table)->len`）后紧接下一行检查 `if (!table || ...)`；`zmalloc` 赋值的 `argv` 先写 `argv[0] = "CLUSTER"`，在 `cleanup:` 标签处又检查 `if (argv != NULL)`。
   - **`rsync` `flist.c:2347 & 2350`、`options.c:1050 & 1072`**：先访问 `flist->used` / `op->longName`，后执行 `assert(flist != NULL)` / `assert(list_end != NULL)`。

### 3.3 `curl` 700 处宏展开命中的结构特征（验证“上游放开召回 + 下游快速分层筛查”策略）
`curl` 从 0 跃升至 700 个位点，经逐位点分类确认：**700 处（100%）均来自 `curl` 全局统一的调试日志与上下文访问器宏**（`CURL_TRC_*`、`infof`、`CF_DATA_CURRENT`、`H2_STREAM_CTX` 等，宏内部统一带有防御性 `if (data && ...)`，而所在函数此前已通过 `data->...` 访问过上下文）。

这一现象直接印证了 [12-04 讨论](discussion-12-04.md) 的判断：
- 若为了躲避日志宏而在上游 Spec 中一刀切禁止宏展开，会连带漏掉 `redis-cli.c:8362`（宏内解引用 `listLength(table)` + 宏外直接判空 `if (!table)`）与 `zstd`/`rsync` 的 4 处倒置 `assert`；
- 保持上游 Spec 纯粹刻画编译器行为语义，在查询返回后仅需按**“判空节点本身是否位于防御性日志宏展开内（`check.isInMacroExpansion()`）”**做一次快速后置分层，即可在毫秒级将 700 处日志宏批量归类隔离，同时零损失保留全部 17 处直接源码与倒置断言高危样本。
