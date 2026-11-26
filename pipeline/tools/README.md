# CodeQL MCP 部署

项目使用 CodeQL Development MCP Server **2.27.4**、CodeQL CLI **2.27.4** 和 `codeql/cpp-all@12.4.0`。服务以上游发布提交 `e9a523c6678404c8a3445b9fa28174db18118c8e` 为基础，包含 CLI 参数、工具 schema 和子进程退出修复。本机的 VS Code 配置通过 stdio 启动 `~/codeql-development-mcp-server-2.27.4/server/dist/codeql-development-mcp-server.js`，CLI 入口为 `/usr/local/codeql/codeql`。[客户端配置](../../.vscode/mcp.json) · [上游发布版本](https://github.com/advanced-security/codeql-development-mcp-server/tree/v2.27.4) · [本地源码补丁](codeql-development-mcp.patch)

本次验收使用带依赖锁的 C++ 查询包。MCP 握手返回 2.27.4，列出 65 个工具。源码搜索和 LSP 定义跳转均指向 `cpp-all/12.4.0/semmle/code/cpp/exprs/Expr.qll` 第 861 行的 `PointerDereferenceExpr`。会话结束后，CLI 和语言服务器进程均正常退出。六组相关单测共 103 项通过。

## 重建

在上游 `v2.27.4` 的干净检出目录里运行以下命令，将补丁路径替换为本项目的实际路径。本次构建使用 Node.js 26.11.1 和 npm 12.2.0。

```bash
git apply /path/to/qlcoder-cpp-lite/pipeline/tools/codeql-development-mcp.patch
npm ci --ignore-scripts --no-audit --no-fund --workspace server --include-workspace-root --allow-remote=all
npm run lint --workspace server
codeql pack ci server/ql/cpp/tools/src
cd server
node esbuild.config.js
```

跨机器部署时，将 `MCP_SERVER_ENTRY` 指向生成的 `server/dist/codeql-development-mcp-server.js`，用 `CODEQL_PATH` 指定 CLI，用 `MCP_NODE` 指定 Node。本次构建的服务入口 SHA-256 为 `b14a8ff00e8a5e3b26cb572d2ce5ba0c725065a138fa5108e0386f1bd3354b8e`。

## 备份与历史环境

本机保留 `~/codeql-development-mcp-server-2.27.3` 作为上一个版本的备份。它使用上游提交 `b0fae2809de0a5ff4fb984677354b7015b6ad57f` 和 C++ 库 12.3.0。其他编辑器保存的无版本入口 `~/codeql-development-mcp-server` 通过符号链接指向 2.27.4。

六例原始实验使用 `codeql/cpp-all@7.0.0`。b-8 冻结时的补丁版 MCP 2.27.2 基于上游提交 `fc315437c6f178f7038a634af20460412213c3cb`，入口 SHA-256 为 `6efc4f7950dbe5459ed6a6d2cc84437ebc75630596f7ef7d5938618cd2c196a2`。移除旧部署前，使用本项目提交 `9577bab` 的补丁重建了全部 16 个本地修改文件，生成的入口和 source map 均与旧部署逐字节一致。
