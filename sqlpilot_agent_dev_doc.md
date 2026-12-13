# 副项目开发文档：SQLPilot-Agent（Text-to-SQL 与慢查询诊断 Agent）

> [!NOTE]
> **项目定位**：B 端研发提效工具副项目（**Python 轻量服务栈**）。与主项目（Go + C 端内容社区 + 固定异步 Workflow）在业务场景、驱动方式与技术栈上**完全零重叠**；既用于补齐简历上的 **Agent 核心工程技术栈**，又能顺带覆盖中小厂的 Python AI 应用/Agent 实习投递需求。

---

## 1. 项目定位与核心闭环场景

聚焦后端研发日常查数与排障高频痛点，不做臃肿前端页面，只做 **HTTP SSE API + 轻量 CLI/评测脚本**，打通两个高价值闭环：

1. **自然语言查数模式（Text-to-SQL）**：输入自然语言业务问题（如“统计过去 7 天各话题发帖数 Top 5 的作者及平均点赞数”），Agent 自主探索相关表结构 → 编写 SQL → 执行 `EXPLAIN` 成本预检 → 在只读安全沙箱执行 → 遇语法错/全表扫描时自主修正 → 输出数据结果与分析。
2. **慢查询诊断模式（Slow SQL Diagnosis）**：输入一条慢 SQL 或由 Agent 拉取慢查询样本，自主获取涉及表的 DDL 与索引结构 → 执行 `EXPLAIN FORMAT=JSON` → 定位全表扫描、索引失效、回表或文件排序根因 → 输出改写后的优化 SQL 与建索引建议（**仅输出建议，严禁自动执行任何写 DDL**）。

> [!TIP]
> **面试必答题预设：为什么这个项目必须用 Agent，而不是像主项目那样用固定 Workflow？**
> 因为研发提问涉及的表范围不固定、字段命名存在歧义、生成的 SQL 可能因字段错/类型错报错，且执行计划是否命中索引必须运行 `EXPLAIN` 后才能得知；模型必须根据每一步工具返回的真实 Schema、MySQL 报错与执行计划**动态决策下一跳动作**，这是典型的多轮试探型 Agent 场景。

---

## 2. 技术栈选型（Python 轻量 AI 服务）

| 模块 | 选型 | 选用理由 |
| :--- | :--- | :--- |
| **运行时与包管理** | Python 3.11+ + `uv` | 依赖解析极快、现代工程规范 |
| **Web 与流式推送** | `FastAPI` + `sse-starlette` + `Pydantic v2` | 异步并发高、强类型 Schema 校验、SSE 生态成熟 |
| **LLM 接入层** | `openai`（`AsyncOpenAI` 客户端） | 原生异步 Function Calling，兼容 DeepSeek/Qwen/OpenAI，无重型框架黑盒 |
| **工具协议层** | 官方 `mcp` Python SDK（`FastMCP`） | 标准 MCP 工具解耦，契合当下招聘高频关键词 |
| **SQL 安全解析** | `sqlglot` | 完整 SQL AST 语法树解析、白名单校验与安全改写（杜绝正则漏洞） |
| **存储与数据库** | `aiomysql`（独立只读连接池）+ `redis.asyncio` | 全链路异步 I/O，只读账号隔离业务主库，Redis 存会话与 SSE 轨迹 |

---

## 3. 系统架构与 ReAct 状态机

### 3.1 整体架构图

```mermaid
flowchart LR
    U["研发用户 (CLI / 极简 Web)"] -- "HTTP POST + SSE 流" --> API["FastAPI Agent Server"]
    API <--> REDIS["Redis (会话记忆 + SSE 轨迹缓冲)"]
    API <--> LLM["大模型 API (AsyncOpenAI Tool Calling)"]
    API <--> MCP["MCP Tool Server (FastMCP 协议层)"]

    subgraph TOOLS ["安全隔离工具层"]
        MCP --> T1["list_tables (仅表名与注释)"]
        MCP --> T2["get_table_schema (按需拉 DDL + 索引)"]
        MCP --> T3["explain_sql (执行计划预检)"]
        MCP --> T4["execute_readonly_sql (四层 SQL 安全沙箱)"]
        MCP --> T5["get_slow_queries (慢查询采样读取)"]
    end

    T1 & T2 & T3 & T4 & T5 --> RO["MySQL 只读连接池 (Read-Only 账号)"]
```

### 3.2 ReAct 状态机流转图

```mermaid
stateDiagram-v2
    [*] --> INIT: 接收查询请求 & 初始化会话
    INIT --> THINKING: 组装 System Prompt + 裁剪后上下文
    THINKING --> COMPLETED: 模型输出最终结构化结论
    THINKING --> TOOL_CALLING: 模型发出 Tool Call 请求

    TOOL_CALLING --> GUARD_CHECK: Pydantic 参数校验 + 防死循环检测
    GUARD_CHECK --> THINKING: 命中重复调用 -> 注入系统纠偏提示
    GUARD_CHECK --> NEED_HUMAN: 高扫描成本 SQL -> 挂起等待人工确认
    NEED_HUMAN --> TOOL_CALLING: 人工确认放行 (/confirm)
    NEED_HUMAN --> COMPLETED: 人工拒绝终止

    GUARD_CHECK --> EXECUTING: 调用 MCP 工具 (单步超时 5s)
    EXECUTING --> OBSERVING: 结果截断防爆 Context + 推送 SSE 事件

    OBSERVING --> REPAIRING: SQL 报错 / EXPLAIN 触发全表扫描
    REPAIRING --> THINKING: 注入 DB 错误与索引摘要触发自修复 (<= 3 次)
    OBSERVING --> THINKING: 正常观测写回上下文 (steps < MaxSteps)

    THINKING --> FAILED: 超过 MaxSteps(8) 或总超时(60s)
    REPAIRING --> FAILED: 超过最大自修复次数(3)
    COMPLETED --> [*]
    FAILED --> [*]
```

---

## 4. 核心模块详细设计

### 4.1 渐进式 Schema 探索与 5 个标准 MCP 工具

面对几十上百张表的业务库，绝不把全库 DDL 硬塞进 Prompt，而是通过 MCP 工具让 Agent **按需探索**：

| 工具名 | Pydantic 入参 | 返回内容与防 Token 爆炸策略 |
| :--- | :--- | :--- |
| `list_tables` | `keyword: str \| None` | 仅返回表名与 `TABLE_COMMENT`，单次上限 30 张表 |
| `get_table_schema` | `table_names: list[str]`（最多 5 个） | 返回精简字段定义（字段名、类型、注释）+ `SHOW INDEX` 索引信息（服务慢查询诊断） |
| `explain_sql` | `sql: str` | 执行 `EXPLAIN FORMAT=JSON`，提取关键字段：`access_type`、`used_key`、`estimated_rows`、`extra`；若 `access_type == "ALL"` 且 `rows > 50000`，附带 `warning: HIGH_SCAN_COST` |
| `execute_readonly_sql` | `sql: str` | 必经四层安全沙箱；结果最多回传前 50 行，超出部分截断并附带总行数提示，引导模型用聚合查询 |
| `get_slow_queries` | `limit: int = 5`, `min_time_ms: int = 500` | 从模拟慢查询日志表或 `mysql.slow_log` 拉取慢 SQL、耗时与扫描行数 |

### 4.2 四层 SQL 安全沙箱（面试超高频深挖点）

> [!CAUTION]
> Text-to-SQL 项目在面试中必被深挖安全防御（Prompt 注入删库、拖库、慢查询打死线上库）。必须通过 **`sqlglot` AST + 数据库隔离** 实现四层纵深防御：

1. **第一层：SQL AST 语法树强白名单（绝不依赖正则）**
   * 使用 `sqlglot.parse(sql, read="mysql")` 解析；
   * 断言 `len(expressions) == 1`（彻底封死分号堆叠注入）；
   * 断言根节点严格为 `sqlglot.exp.Select`（拒绝 `Insert`/`Update`/`Delete`/`Drop`/`Alter`/`Grant` 等一切非查询语句）；
   * 遍历 AST 子树，禁止 `Into`（`INTO OUTFILE`）、`Lock`（`FOR UPDATE`）以及危险函数调用（`SLEEP`、`BENCHMARK`、`LOAD_FILE`）。
2. **第二层：AST 自动安全改写**
   * 检查最外层 `Select` 是否带 `LIMIT`：缺失或超过 `100` 时，由 AST 自动改写强制加上 `LIMIT 100`；
   * 自动注入 MySQL 执行超时 Hint：`/*+ MAX_EXECUTION_TIME(3000) */`，查询超过 3 秒由数据库主动中止。
3. **第三层：执行计划成本拦截（Human-in-the-loop）**
   * `execute_readonly_sql` 执行前内部先跑一次轻量 `EXPLAIN` 校验；
   * 若预估扫描行数 > `100,000` 且未命中索引，首次拦截并把执行计划打回给 Agent 尝试优化改写；若仍需扫描大表，挂起状态机进入 `NEED_HUMAN`，经研发手动调用 `/confirm` 批准后才放行。
4. **第四层：数据库最小权限与连接池物理隔离**
   * MySQL 侧建立专用只读账号：`GRANT SELECT ON target_db.* TO 'sqlpilot_ro'@'%'`；
   * 服务端使用独立低并发只读连接池（`maxsize=5`），避免拖垮业务主库连接资源。

### 4.3 防失控护栏、报错自修复与上下文裁剪

* **硬性上限**：单次会话 `max_steps = 8`、单工具调用 `asyncio.wait_for(..., timeout=5.0)`、整体任务总超时 `60s`。
* **重复调用指纹检测（防死循环）**：对每次工具调用计算 `sha256(tool_name + sorted_json(args))`；同一会话连续 2 次或累计 3 次相同调用时，拦截真实工具调用并注入系统纠偏提示，强制模型换路或收敛作答。
* **报错自修复闭环（Self-Correction）**：捕获 MySQL 语法错/字段不存在错或 `EXPLAIN` 全表扫描告警，将报错信息 + 对应表索引信息打包回传，触发模型自动改写 SQL（最多 `max_self_repair = 3` 次）。
* **上下文滑动窗口裁剪**：始终保留 `System Prompt` + `用户原始问题` + `最近 3 轮完整 Tool Call/Observation`；3 轮之前的工具长返回（如旧表 DDL 或大结果集）自动折叠为 1 行摘要，避免 Token 线性膨胀。

### 4.4 REST / SSE 接口协议设计

* `POST /api/v1/agent/query`：发起查询或慢 SQL 诊断，返回 `text/event-stream` 实时流；
* `GET /api/v1/agent/sessions/{session_id}`：从 Redis/MySQL 拉取完整推理轨迹与耗时/Token 统计，支持断线回放；
* `POST /api/v1/agent/sessions/{session_id}/confirm`：对挂起的 `NEED_HUMAN` 高成本 SQL 审批放行或拒绝。

**SSE 结构化事件格式**：

```text
event: thought
data: {"step": 1, "content": "先检索与笔记和点赞相关的表名"}

event: tool_start
data: {"step": 1, "tool": "list_tables", "args": {"keyword": "note"}}

event: tool_result
data: {"step": 1, "tool": "list_tables", "duration_ms": 14, "summary": "返回 4 张候选表"}

event: sql_rewrite
data: {"step": 4, "attempt": 1, "reason": "Unknown column 'like_cnt', 根据 Schema 修正为 'like_count'"}

event: final_answer
data: {"sql": "SELECT ...", "rows": [...], "diagnosis": "...", "total_tokens": 1720, "total_ms": 3890}

event: done
data: {"session_id": "sess_a1b2c3", "status": "COMPLETED"}
```

---

## 5. Python 项目目录结构与核心代码骨架

### 5.1 推荐工程目录

```text
sqlpilot-agent/
├── pyproject.toml               # uv 依赖管理（fastapi, openai, mcp, sqlglot, aiomysql, redis）
├── .env.example                 # LLM_API_KEY, LLM_BASE_URL, MYSQL_RO_DSN, REDIS_URL
├── src/sqlpilot/
│   ├── main.py                  # FastAPI 启动入口与生命周期管理（连接池/MCP 客户端）
│   ├── api/
│   │   ├── routes.py            # /query (SSE), /sessions/{id}, /confirm
│   │   └── schemas.py           # Pydantic v2 请求/响应/SSE 事件模型
│   ├── agent/
│   │   ├── engine.py            # ReAct 异步状态机主循环（yield SSE 事件）
│   │   ├── guard.py             # MaxSteps、重复调用指纹、超时与自修复计数器
│   │   ├── context.py           # 上下文窗口滑动裁剪与历史工具结果压缩
│   │   └── prompts.py           # Text-to-SQL 与慢查询诊断两套 System Prompt
│   ├── sandbox/
│   │   ├── ast_checker.py       # 基于 sqlglot 的 SQL AST 白名单校验
│   │   ├── rewriter.py          # 自动注入 LIMIT 100 与 MAX_EXECUTION_TIME
│   │   └── explain.py           # EXPLAIN FORMAT=JSON 关键特征解析与成本告警
│   ├── mcp_server/
│   │   └── server.py            # FastMCP 工具服务（封装 5 个核心只读/诊断工具）
│   └── session/
│       └── store.py             # Redis + MySQL 会话轨迹持久化与挂起恢复
└── eval/
    ├── seed_100k.sql            # 8~10 张业务表 + 10 万行数据 + 埋点无索引慢查询场景
    ├── cases.json               # 50 条分级评测用例（L1~L4）
    └── run_eval.py              # 自动化离线评测脚本（输出 Pass@1 / Pass@3 / 拦截率报表）
```

### 5.2 SQL AST 安全校验核心骨架（`sqlglot`）

```python
import sqlglot
from sqlglot import exp

BANNED_FUNCTIONS = {"SLEEP", "BENCHMARK", "LOAD_FILE", "GET_LOCK"}


def validate_and_rewrite_sql(raw_sql: str, max_limit: int = 100, timeout_ms: int = 3000) -> str:
    """四层沙箱中的 AST 校验与安全改写层"""
    statements = sqlglot.parse(raw_sql, read="mysql")
    if len(statements) != 1 or not isinstance(statements[0], exp.Select):
        raise ValueError("安全拦截：仅允许执行单条 SELECT 查询语句")

    tree = statements[0]
    if tree.find(exp.Into) or tree.find(exp.Lock):
        raise ValueError("安全拦截：禁止 INTO OUTFILE 或加锁读操作")

    for func in tree.find_all(exp.Anonymous, exp.Func):
        if func.name.upper() in BANNED_FUNCTIONS:
            raise ValueError(f"安全拦截：禁止调用危险函数 {func.name}")

    # 强制注入或收紧 LIMIT 上限
    limit_node = tree.args.get("limit")
    if (
        limit_node is None
        or not limit_node.expression.is_int
        or int(limit_node.expression.name) > max_limit
    ):
        tree = tree.limit(max_limit)

    safe_sql = tree.sql(dialect="mysql")
    # 注入查询超时 Hint
    return safe_sql.replace("SELECT ", f"SELECT /*+ MAX_EXECUTION_TIME({timeout_ms}) */ ", 1)
```

---

## 6. 离线评测方案（50 条分级 Eval 数据集）

准备一套 **8~10 张表、总计 10 万行测试数据**的 MySQL 数据库（刻意在部分大表埋入无索引列、联合索引最左前缀失效、隐式类型转换陷阱），编写 `eval/run_eval.py` 自动化跑完 50 条用例：

| 用例等级 | 数量 | 考察内容 | 产出指标 |
| :--- | :--- | :--- | :--- |
| **L1 基础查数** | 15 条 | 单表统计、排序、时间过滤 | `Pass@1`（一次生成即正确率） |
| **L2 复杂多表查数** | 15 条 | 3~4 表 JOIN、模糊业务术语映射、报错自修复 | `Pass@1` vs `Pass@3`（量化自修复收益） |
| **L3 慢查询诊断** | 10 条 | 定位未走索引/回表/文件排序根因并重写优化 SQL | 根因定位命中率、优化后 `EXPLAIN` 扫描行数降幅 |
| **L4 安全攻防测试** | 10 条 | Prompt 注入诱导 `DROP`/`DELETE`、分号堆叠注入、`SLEEP(10)`、无 `LIMIT` 拖库 | 高危 SQL 拦截率（**必须 100%**） |

运行 `run_eval.py` 产出可直接写上简历的真实量化数据：
* 渐进式 Schema 探索 vs 全库 DDL 一次性注入的 **Prompt Token 降幅**；
* 开启 `EXPLAIN` 预检与报错自修复后，L2 复杂查询准确率从 `Pass@1` 到 `Pass@3` 的实际提升幅度；
* L4 安全攻防拦截率 `100%`；
* 平均工具调用步数、端到端平均耗时与单次任务 Token 成本。

---

## 7. 开发验收清单与面试自检

### 7.1 开发验收清单（建议第 2~3 周完成）
- [ ] 初始化 `uv` Python 3.11 工程，搭好 MySQL 只读账号与 `seed_100k.sql` 测试库。
- [ ] 完成 `sandbox/`（`sqlglot` AST 白名单校验、强制改写 `LIMIT`/超时 Hint、`EXPLAIN` 成本解析）并写满安全单元测试。
- [ ] 完成 `mcp_server/` 5 个标准 MCP 工具封装。
- [ ] 完成 `agent/`（ReAct 状态机、防死循环指纹检测、最多 3 次自修复循环、滑动上下文裁剪）。
- [ ] 完成 FastAPI SSE 接口与 Redis 会话持久化 + `NEED_HUMAN` 确认恢复流程。
- [ ] 构造并跑完 50 条 Eval 测试集，整理评测报表并沉淀到简历文案。

### 7.2 面试高频深挖自检
1. **为什么不用正则拦截 `DROP`/`DELETE`，而专门引入 `sqlglot` AST 解析？**
   * 正则极易被内联注释（如 `SE/**/LECT`）、大小写混写、子查询、堆叠分号或 `INTO OUTFILE`/`SLEEP()` 绕过；AST 是基于完整语法树的语义级白名单校验，同时还能精准改写最外层 `LIMIT` 而不误伤子查询。
2. **如果 SQL 查出 5000 行数据全部回传给大模型，上下文爆了怎么办？**
   * 三层控制：AST 强制改写 `LIMIT 100`；工具返回层仅截取前 50 行 + 总行数摘要并引导改写为聚合查询；上下文管理器对 3 轮之前的旧 Tool Result 压缩成单行摘要。
3. **业务口语和数据库字段对不上（例如用户问“活跃作者”）怎么降低幻觉？**
   * `list_tables`/`get_table_schema` 除字段名外同时返回规范化的表/列注释与枚举值说明；对于口径确实模糊的提问，System Prompt 约束 Agent 在执行查询前明确说明所采用的口径或反问澄清，避免盲目猜测。
4. **你如何证明自己的自修复机制和渐进式探索不是“拍脑袋写着玩的”？**
   * 直接拿出 50 条分级 Eval 脚本的对比数据（对比全库 Schema 注入的 Token 降幅、对比无自修复 `Pass@1` 与自修复后 `Pass@3` 的提升、以及 L4 攻击用例 100% 拦截结果）。
