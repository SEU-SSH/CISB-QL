# CodeQL MCP 部署

当前生成器通过 stdio 访问本机的 CodeQL Development MCP 服务。上游仓库为 `advanced-security/codeql-development-mcp-server`，使用 `v2.27.2` 对应的提交 `fc315437c6f178f7038a634af20460412213c3cb`，叠加 2026-10-09 修复。补丁修复可写临时目录的传递、CLI 工具参数 schema 注册和子进程退出。[现用源码补丁](codeql-development-mcp.patch)

## 从上游源码重建

在上述提交的干净检出目录执行。将第一条命令中的补丁路径设置为本项目的实际路径。

```bash
git apply /path/to/qlcoder-cpp-lite/pipeline/tools/codeql-development-mcp.patch
npm ci --ignore-scripts --no-audit --no-fund --workspace server --include-workspace-root --allow-remote=all
npm rebuild esbuild --ignore-scripts=false
npm run lint --workspace server
cd server
node esbuild.config.js
```

依赖版本由上游 npm 锁文件固定。本机使用 Node.js 26.11.1、npm 12.2.0 和 CodeQL CLI 2.27.2。构建完成后，将 `MCP_SERVER_ENTRY` 指向 `server/dist/codeql-development-mcp-server.js`，用 `CODEQL_PATH` 指定 CLI。如需指定 Node 二进制，设置 `MCP_NODE`。本项目的 VS Code 配置也可作为本机启动模板。[客户端配置](../../.vscode/mcp.json)

本机冻结 b-8 时记录的入口文件 SHA-256 为 `6efc4f7950dbe5459ed6a6d2cc84437ebc75630596f7ef7d5938618cd2c196a2`。MCP 启动时报告的版本仍为 2.27.2。已保存的正式 QL 可直接用 CLI 运行。
