# Todo Service

一个给自己用的本地待办服务：**网页给人看，REST 给程序用，MCP 给 AI 用**。

- 一个 Python 文件，只用标准库，没有第三方依赖。
- 数据存在本机 SQLite，网页和 MCP 看到的是同一份清单。
- MCP 同时支持 **stdio**（Claude Desktop、Cursor、OpenCode 等）和 **Streamable HTTP**（`http://127.0.0.1:8787/mcp`）。
- 网页支持添加、编辑、完成、删除、搜索、筛选、深色模式和手机布局。

![Todo 页面](docs/screenshot.jpeg)

*（截图里是示例数据；第一次启动时清单是空的。）*

## 快速开始

需要 Python 3.10 或更新版本（开发和测试用的是 3.10）。不需要 `pip install`。macOS / Linux 上如果 `python` 指向 Python 2，请改用 `python3`。

```sh
cd todo-service
python todo_server.py
```

然后打开 <http://127.0.0.1:8787/>。也可以让它自动打开：

```sh
python todo_server.py --open
```

Windows 下可以直接双击 `run.cmd`，或运行：

```powershell
.\run.cmd
```

常用参数：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--port` | `8787` | 网页、REST 和 MCP HTTP 共用的端口 |
| `--host` | `127.0.0.1` | 监听地址；默认只有本机能访问 |
| `--db` | `data/todo.db` | SQLite 文件位置 |
| `--open` | 关闭 | 启动后自动打开浏览器 |
| `--stdio` | 关闭 | 以 MCP stdio 服务运行，不启动网页 |
| `--quiet` | 关闭 | 不打印 HTTP 请求日志 |

数据默认在 `todo-service/data/todo.db`（以及 SQLite 的 `-wal`、`-shm` 文件）。想备份就复制这个文件；服务停止时复制最稳妥。

## 接到 AI 客户端

### Claude Desktop

编辑配置文件：

- Windows：`%APPDATA%\Claude\claude_desktop_config.json`
- macOS：`~/Library/Application Support/Claude/claude_desktop_config.json`

把路径换成你电脑上 `todo_server.py` 的绝对路径：

```json
{
  "mcpServers": {
    "todo": {
      "command": "python",
      "args": [
        "C:/Users/you/Documents/GitHub/Strata/todo-service/todo_server.py",
        "--stdio"
      ]
    }
  }
}
```

重启 Claude Desktop。之后可以说「列出我的待办」「加一个明天截止、高优先级的任务：交电费」。如果客户端提示找不到 `python`，把 `command` 改成 Python 的绝对路径（Windows 用 `where python` 查看）。

### Cursor

`~/.cursor/mcp.json` 使用同样的 `mcpServers` 结构：

```json
{
  "mcpServers": {
    "todo": {
      "command": "python",
      "args": [
        "C:/Users/you/Documents/GitHub/Strata/todo-service/todo_server.py",
        "--stdio"
      ]
    }
  }
}
```

### OpenCode

在项目或全局的 `opencode.jsonc` 里加：

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "todo": {
        "type": "local",
        "command": [
          "python",
          "C:/Users/you/Documents/GitHub/Strata/todo-service/todo_server.py",
          "--stdio"
        ],
        "protocol": "legacy"
      }
    }
  }
}
```

`protocol: "legacy"` 让 OpenCode 直接走标准的 `initialize` 握手，不去探测更新的协议版本。这个服务实现的是 MCP `2025-11-25` 及更早版本的核心工具与资源能力。

也可以连接已经在运行的 HTTP 端点（先把 `python todo_server.py` 跑起来）：

```jsonc
{
  "mcp": {
    "servers": {
      "todo": {
        "type": "remote",
        "url": "http://127.0.0.1:8787/mcp",
        "protocol": "legacy",
        "oauth": false
      }
    }
  }
}
```

stdio 模式不需要网页服务在跑；它自己打开同一个 SQLite 文件。两种方式可以同时使用。

### Lum（lite-strata-agent）

Lum 通过 MCP 网关加载本地 stdio 服务。把下面这段加进 `~/lumWorkspace/mcp.json` 的 `mcpServers`：

```json
{
  "todo": {
    "command": "C:/Users/you/anaconda3/python.exe",
    "args": [
      "C:/Users/you/Documents/GitHub/Strata/todo-service/todo_server.py",
      "--stdio",
      "--quiet"
    ]
  }
}
```

网关会在约 2 秒内热加载它，工具名变成 `mcp__todo__list_tasks`、`mcp__todo__add_task` 等，共 7 个；`list_tasks` 和 `get_task` 带有 `readOnlyHint`，写操作默认走 Lum 的审批策略。网页服务和这个 stdio 进程共用 `todo-service/data/todo.db`，所以 Lum 里加的任务会出现在网页上，反之亦然。

配置后可以在 Lum 的 **Settings → Plugins → MCP servers** 里看到 `todo` 和它的工具数，也可以直接问 Lum「列出我的待办」。

### 其他支持 Streamable HTTP 的客户端

- 地址：`http://127.0.0.1:8787/mcp`
- 方法：`POST`
- `Content-Type: application/json`
- 先发 `initialize`，再发 `notifications/initialized`，然后调用 `tools/list`、`tools/call`、`resources/list`、`resources/read`。
- 通知只返回 `202 Accepted`；普通请求返回 JSON-RPC 响应。会话 ID 会在 `initialize` 的响应头 `Mcp-Session-Id` 里返回，客户端可选回传。

可以先用 `curl` 检查端点（服务要先跑起来）：

```sh
curl -s http://127.0.0.1:8787/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'
```

返回里应该能看到 `"serverInfo":{"name":"todo-service",...}`。

## MCP 提供的能力

### 工具

| 工具 | 参数 | 作用 |
| --- | --- | --- |
| `list_tasks` | `status`（`open`/`done`/`all`，默认 `open`）、`query`、`limit` | 列出任务；默认只看未完成 |
| `get_task` | `task_id` | 读取单个任务 |
| `add_task` | `title`（必填）、`notes`、`due`、`priority` | 新建任务；`priority` 1 高、2 中、3 低 |
| `update_task` | `task_id` 加任意要改的字段 | 修改标题、备注、截止日期、优先级或状态 |
| `complete_task` | `task_id`、`done`（默认 `true`） | 完成或重新打开任务 |
| `delete_task` | `task_id` | 永久删除一个任务 |
| `clear_completed` | 无 | 删除全部已完成任务 |

任务 ID 形如 `t_1a2b3c4d5e`。日期一律使用 `YYYY-MM-DD`。工具同时返回人类可读的文本和 `structuredContent`，方便不同客户端展示。

### 资源

| URI | 内容 |
| --- | --- |
| `todo://tasks/open` | 未完成任务，JSON |
| `todo://tasks/done` | 已完成任务，JSON |
| `todo://tasks/all` | 全部任务和统计，JSON |
| `todo://stats` | 总数、未完成、已完成、逾期数量 |
| `todo://task/{task_id}` | 单个任务，JSON |

### 可以直接对 AI 说的话

- 「看看我还有哪些待办，按截止日期排一下。」
- 「添加一个高优先级任务：周五前把 README 写完。」
- 「把『买咖啡豆』标记完成。」
- 「这周有什么已经逾期了？」

## REST API

网页用的就是这套 API，可以单独调用。

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/tasks?status=all&q=&limit=` | 任务列表和统计 |
| `POST` | `/api/tasks` | 新建任务 |
| `GET` | `/api/tasks/{id}` | 单个任务 |
| `PATCH` | `/api/tasks/{id}` | 局部更新 |
| `DELETE` | `/api/tasks/{id}` | 删除 |
| `POST` | `/api/tasks/{id}/toggle` | 切换完成状态，可带 `{"done": true}` |
| `POST` | `/api/clear-completed` | 删除全部已完成 |
| `GET` | `/api/stats` | 统计 |
| `GET` | `/api/health` | 健康检查 |

新建和更新都接受 `title`、`notes`、`due`、`priority`，更新还可以带 `status`。例如：

```sh
curl -X POST http://127.0.0.1:8787/api/tasks \
  -H "Content-Type: application/json" \
  -d '{"title":"交电费","due":"2026-12-05","priority":1}'
```

```sh
curl "http://127.0.0.1:8787/api/tasks?status=open"
```

```sh
curl -X PATCH http://127.0.0.1:8787/api/tasks/t_1a2b3c4d5e \
  -H "Content-Type: application/json" \
  -d '{"notes":"记得拍照","priority":2}'
```

错误统一返回 `{"error":{"status":400,"message":"..."}}`。

## 测试

```sh
cd todo-service
python -m unittest discover -s tests -v
```

测试覆盖网页静态资源、REST 生命周期、筛选与校验、MCP HTTP 的初始化/工具/资源/错误/批量消息，以及 MCP stdio 的中文往返。全部使用临时数据库，不会碰 `data/todo.db`。

## 说明

- **只监听本机**：默认绑定 `127.0.0.1`，没有登录，也没有鉴权。不要把 `--host 0.0.0.0` 的服务直接暴露到公网或不可信局域网；确实需要时，请放在带认证的反向代理后面。
- **浏览器保护**：API 要求 `Content-Type: application/json`，并拒绝非本机来源的写请求；网页带 CSP、禁止被 iframe 嵌入。这些只是本地防护，不是用户系统。
- **并发**：HTTP 和 stdio 进程各自使用短连接，SQLite 开了 WAL 和 busy timeout，可以同时读写。
- **代码结构**：`todo_server.py` 里依次是 SQLite store、MCP 协议处理、HTTP 路由和命令行；`web/` 是无构建步骤的原生 HTML/CSS/JS。

## 目录

```text
todo-service/
├─ todo_server.py       # 服务、REST、MCP、CLI
├─ web/
│  ├─ index.html        # 页面结构
│  ├─ app.css           # 样式（浅色/深色/手机）
│  ├─ app.js            # 交互
│  └─ favicon.svg
├─ tests/test_todo.py   # REST + MCP HTTP + MCP stdio 测试
├─ docs/screenshot.jpeg # 页面截图
├─ run.cmd              # Windows 启动
├─ run.sh               # macOS / Linux 启动
└─ data/                # SQLite 数据（自动创建，已忽略）
```
