# MCP 源码热重载

开发 GX Works2 和 GX Works3 工具时，可以让 MCP 客户端持续连接同一个 stdio 服务。保存源码后，服务在空闲时替换运行工程逻辑的 Python 子进程。客户端保留连接，已经完成的操作不会因切换而重放。

## 配置客户端

在仓库根目录创建 Python 环境。已有[开发环境](../CONTRIBUTING.md#development-environment)时可直接使用其中的解释器。

```powershell
py -3.13 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements/mcp.txt
```

下面是使用 `mcpServers` 的客户端配置示例。将 `D:/src/gxworks-agent` 换成本机仓库路径。其他客户端可按相同的命令、参数和环境变量配置 stdio 服务。

```json
{
  "mcpServers": {
    "gxworks-dev": {
      "command": "D:/src/gxworks-agent/.venv-mcp/Scripts/python.exe",
      "args": [
        "D:/src/gxworks-agent/scripts/mcp_entry.py",
        "--local", "--dev",
        "--workspace", "D:/src/gxworks-agent/.tmp/dev-projects",
        "--state-dir", "D:/src/gxworks-agent/.tmp/dev-state"
      ],
      "env": {
        "GXW2_KNOWLEDGE_MODE": "references_only"
      }
    }
  }
}
```

- 用可信的源码检出目录和开发用工程。新进程会以当前用户的权限执行修改过的 Python 代码。工作区和状态目录应彼此独立。多个客户端同时写入工程时，各自使用单独的工作区和状态目录。
- `--dev` 默认关闭，适用于源码版 `local` stdio 服务。指定 `--workspace` 时同时写明 `--local`，否则启动器会按快照模式解析。与 `--service`、`--standalone`、`--check`、`--install-codex` 合用或从打包的可执行文件启用时，启动器会拒绝该组合。
- 保留原有的 `--project`、`--version`、`--read-budget-tokens` 及启动授权选项。可追加 `--tool-mode compact` 使用[精简模式](mcp-discovery.md)。更改启动参数或知识模式后重连。

## 验证一次修改

1. 连接服务，在直接模式调用 `list_projects`。精简模式先用 `gxworks_discover` 查询 `{"name":"list_projects"}`，再用 `gxworks_read` 传入 `{"name":"list_projects","arguments":{}}`。
2. 在[工程会话](../src/application/engineering_session.py)的工具注册处临时修改 `list_projects` 的说明并保存。服务每秒检查一次 `src/` 下的 `.py`、`.json` 和 `.mjs`，连续两次看到相同的变更后尝试切换。
3. 看到 stderr 中的 `Reloaded local MCP runtime` 后，直接模式重新列举工具，精简模式重新查询操作。确认说明已更新、所选工程未变，再恢复临时修改。若仅改了实现，直接调用受影响工具检查结果，工具列表可能没有变化。

支持列表变更通知的客户端可自动刷新。精简模式始终展示 `gxworks_discover`、`gxworks_read` 和 `gxworks_apply`，每次更换子进程也会重建内部搜索和读写路由。客户端缓存了旧定义时，先刷新工具列表，必要时重连。

## 切换时保留哪些状态

| 情况 | 行为 |
| --- | --- |
| 正在处理工程调用，或 Simulator2 实时采样尚未结束 | 等待空闲后再尝试切换。旧进程关闭时等待后台任务完成并释放工作区写入权 |
| 选中了 GX2 项目或固定版本 | 保留工作区、状态目录、所选项目及固定版本。未固定版本时继续跟随当前版本 |
| 正在使用同一连接的读取上下文 | 保留已交付的上下文单元、手册读取记录、调用标识映射和启动授权的初始化状态 |
| 使用 GXW/GX3 检查引用、原生窗口或仿真会话 | 进程内的临时对象可能已失效。重新检查原文件、枚举窗口或重新连接仿真目标 |
| 工程写入的结果不明确 | 先按[原请求标识查询回执](engineering-requests.md)。GX2 用 `get_operation_status`，GX3 用 `get_gx3_compile_status` |

例如，选中 GX2 的 `v0001` 后，即使当前版本是 `v0002`，重载后 `list_projects` 仍会返回 `pinned_version_id="v0001"`。GX3 的 `gx3_ref` 则由创建它的进程管理。若 `trace_gx3_device` 返回 `STALE_GX3_REF`，用原文件的绝对路径再次调用 `inspect_gx3_project`，拿到新的 `gx3_ref` 后再查询设备。

## 排错和开发测试

- **修改后仍是旧行为**　查看 stderr。若新进程导入模块、恢复会话或读取工具目录失败，旧进程继续服务。修复后再次保存触发重试。首次启动失败时没有旧进程可保留。
- **修改了启动逻辑**　[启动入口](../scripts/mcp_entry.py)、[常驻进程](../src/integrations/mcp/runtime_manager.py)、[stdio 协议处理及初始化说明](../src/integrations/mcp/server.py)的修改需要重新连接。安装新依赖或重新编译 C# 适配器后，也应重启服务并确认使用新产物。
- **准备退出开发模式**　从客户端参数中移除 `--dev` 并重连。原来的开发工程和状态目录仍然保留。

在安装了仓库开发依赖的 Python 环境中运行专项测试。测试在临时目录复制源码并启动独立客户端，不改动正在编辑的文件。

```powershell
$env:GXW2_KNOWLEDGE_MODE = "references_only"
.\.venv\Scripts\python.exe -m pytest -q tests/test_mcp_dev_reload.py
```
