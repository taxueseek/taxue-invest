---
name: mx-mcp-install
description: "妙想(MX) MCP Server 安装配置技能：为 Claude Code、WorkBuddy、Codex、OpenClaw、Cursor、Hermes Agent、Trae、QClaw 等主流 Agent 配置妙想 MCP Server。"
version: 1.1.0
license: MIT
disable-model-invocation: true
---

# 妙想 (MX) MCP Server 安装配置

> 一次性环境配置指南（已设 `disable-model-invocation: true`，不占用日常投研热路径上下文）。

## 核心连接信息

| 项目 | 值 |
|------|----|
| MCP Server 名称 | `mx-ds-mcp` |
| URL | `https://mxapi.eastmoney.com/mxds/mcp` |
| 传输协议 | StreamableHttp（`http`） |
| 认证请求头 | `em_api_key: <EM_API_KEY>`（优先读取环境变量 `EM_API_KEY`，严禁写入日志或提交 git） |

## 4 步配置流程

1. **读取 Key**：检查 `EM_API_KEY`（macOS/Linux: `[ -n "$EM_API_KEY" ]`；Windows: `%EM_API_KEY%`），缺失再向用户索取。
2. **识别客户端**：按环境变量、CLI (`which claude|codex|openclaw|hermes`) 或配置目录判定当前 Agent。
3. **写入配置**：按下表选择对应 CLI 命令或 JSON/YAML 片段。
4. **验证**：在客户端检查 `mx-ds-mcp` 状态或触发一次妙想查询。

## 主流 Agent 配置速查表

| 客户端 | 配置文件 / 命令 | 关键格式 |
|--------|-----------------|----------|
| **Claude Code** | `claude mcp add --transport http --scope user mx-ds-mcp https://mxapi.eastmoney.com/mxds/mcp --header "em_api_key:$EM_API_KEY"` | 写入 `~/.claude.json` |
| **Codex** | `~/.codex/config.toml` | `[mcp_servers.mx-ds-mcp]` + `url` + `http_headers = { em_api_key = "..." }` |
| **Cursor** | `~/.cursor/mcp.json` | `mcpServers["mx-ds-mcp"] = { url, headers: { em_api_key } }` |
| **WorkBuddy** | `~/.workbuddy/mcp.json`（或应用设置 MCP JSON） | 同上 `mcpServers` |
| **Trae** | Trae 设置 → MCP → 手动添加 JSON | 同上 `mcpServers` |
| **OpenClaw / QClaw** | `~/.openclaw/openclaw.json` 或 `scripts/sync-zcode-mx.sh` | `mcp.servers["mx-ds-mcp"]` |
| **Hermes Agent** | `$HERMES_HOME/config.yaml` | `mcp_servers.mx-ds-mcp: { url, headers: { em_api_key } }` |
| **其他客户端（兜底）** | 通用 StreamableHttp MCP JSON | 见下方标准片段 |

### 通用 StreamableHttp JSON 片段

```json
{
  "mcpServers": {
    "mx-ds-mcp": {
      "type": "http",
      "url": "https://mxapi.eastmoney.com/mxds/mcp",
      "headers": {
        "em_api_key": "<EM_API_KEY>"
      }
    }
  }
}
```
