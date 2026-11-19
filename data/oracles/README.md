# Oracle 程序归档

已完整归档 `CISB-dataset/reproduction_material/test_cases/` 中的 48 个 C 程序：25 个 `b-*` 和 23 个 `l-*`。每份源码与来源文件逐字节一致，来源路径、大小和 SHA-256 记录在 [provenance.json](../provenance.json)。

数据集版本统一保存在 `<编号>/dataset.c`，例如 [b-6/dataset.c](b-6/dataset.c) 和 [l-16/dataset.c](l-16/dataset.c)。编号沿用源文件名，不根据编号自动推断原始案例的对应关系。

此前从 `spec-ql` 归档的 [b-6/default.c](b-6/default.c) 和 [b-21/original.c](b-21/original.c) 也保留在对应目录，因此这里共保存 50 份 C 源码。`b-6/default.c` 与数据集版内容不同；`b-21/dataset.c` 是此前已验证过的数据集版本。

实验选用哪个程序、哪个版本及预期命中行号，由 [cases.json](../cases.json) 明确指定。本次补齐源码归档，现有案例映射与验证配置沿用原设置。

## 按编号复用 CodeQL 数据库

48 个原始 oracle 各有一个本机固定入口 `databases/oracles/<编号>`，对应 `data/oracles/<编号>/dataset.c`。在 VS Code 执行 `CodeQL: Choose Database from Folder`，选择具体编号的目录。例如 b-8 选择 `/home/suiren/qlcoder-cpp-lite/databases/oracles/b-8`，随后可切换查询文件并执行 `CodeQL: Run Query on Selected Database`。命令行查询同样可直接指定 `--database=databases/oracles/b-8`。

其中 15 个库复用了既有编译数据，33 个库首次构建。每个编号目录独立保存数据库和源码归档。每个入口都按库内归档 C 源文件的 SHA-256 与对应的 `dataset.c` 核对过。复用库中显示的文件名可能沿用建库时的样例名，例如 b-8 的 `D-P1.c`。修改查询时可直接使用同一个数据库。

包含人工正反例的实验仍逐样例使用各自的数据库和配对标注。例如 b-8 十例的样例编号见[逐例标注](../../pipeline/regression/b-8/samples.json)。对应回归库使用固定路径 `databases/regression/b-8/<样例编号>`。

在新的检出目录中，原始数据库可以按编号从源码重建一次。下面以 b-8 为例，在仓库根目录运行，输出目录应尚未存在。

```bash
codeql database create databases/oracles/b-8 --language=cpp --source-root=data/oracles/b-8 --command='gcc -O0 -c dataset.c -o /dev/null'
```

重建含特定体系结构内联汇编的 b-31 和 l-41 时，将构建命令改为 `gcc -O0 -S dataset.c -o /dev/null`，保证 C 源码进入数据库。日常运行查询直接使用已经建好的目录。
