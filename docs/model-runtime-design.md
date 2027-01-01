# 模型服务管理与离线验证

本机运行方式见 [README](../README.md)。应用与 PostgreSQL 默认常驻，管理页入口为 [模型管理](http://127.0.0.1:8000/admin/)。未配置管理员令牌时管理 API 拒绝访问。HTTP 出站许可、Runner 令牌与引擎均默认留空。快照、基线和合成命令独立运行。

## 使用管理页

1. 在应用进程设置独立随机的 `ALPHAMIND_ADMIN_TOKEN`（至少 32 字符），需要保存 HTTP 密钥时另配 `ALPHAMIND_MODEL_KEY`（随机 32 字节的 64 位十六进制表示）。使用 Compose 时由本地环境注入，直接运行时须导出变量。平台级权限和出口策略变化需要更新进程环境，页面内的配置提交后即生效。
2. 在管理页输入管理员令牌。令牌只放在页面内存，退出或刷新即清除。仅供受信任的本机使用，保留回环绑定。模型管理与[历史数据中心](history.md)均需管理员认证，合成快照等其他 API 未提供公网认证。
3. 新增两个本地模拟服务 A、B，分别指定轻量和推理 ID，设 A 为默认。服务标识使用不含账户信息的小写字母、数字和短横线。测试连接后可从目录选择模型或手填。用「编辑」修改启停和默认项。停用后保留任务映射，调用标记不可用，不会回退到另一个服务。
4. 在任务路由分别验证行业分析和个股分析，然后仅将行业改为 B，指定模型 ID 后再验证两项。在调用记录核对行业的服务、模型和路由版本，个股仍按 A 解析。可在停用 B 后验证行业失败，再切换至 A，从失败记录重试。
5. 不需要外部服务即可执行 `bash scripts/verify_compose_e2e.sh`。脚本创建一次性项目，用独立随机凭据和回环端口，从空库升级，运行模拟、快照、保卷重建、无损回退再升级、有损回退拒绝、可选 Runner 替身的凭据双向拒读、调用与取消、密文回读，最后清理该项目资源。

可选浏览器验收需要本地 Chromium 和 Node.js 22。以下命令在独立工具目录安装 Playwright 驱动，浏览器只访问本轮随机回环端口。浏览器检查还覆盖 400% 缩放对应的 320×180 和 360×225 两种 CSS 视口，验证键盘提交空表单后首个错误字段、错误提示和操作按钮可见，Esc 回焦。截图保留在已忽略的构建目录，均为合成示例。

```bash
npm install --prefix build/browser --no-save playwright-core@1.66.1
NODE_PATH="$PWD/build/browser/node_modules" CHROME_BIN="$(command -v chromium)" \
  ALPHAMIND_BROWSER_TEST=1 ALPHAMIND_SCREENSHOTS=build/screens \
  bash scripts/verify_compose_e2e.sh
```

## 服务端契约

所有 `/api/v1/models` 端点使用 `Authorization` 的 Bearer 认证。拒绝未设置、过短和不匹配的令牌。校验错误、管理页面和调用记录不含请求原文、供应商异常或密钥。禁止将账户、凭据、受限内容写入公共名称、URL 和模型 ID。

| 相对路径 | 行为 |
|---|---|
| `GET /runtimes`、`PUT /runtimes` | 读取摘要、保存配置。按 `runtime_key` 唯一，全局默认至多一个。提交完整的非敏感配置。传 `expected_version` 检查并发修改，新增传 0。变更才增加版本 |
| `POST /runtimes/{key}/probe` | 检查连接、刷新目录和检测时间。目录可能为空，支持手填。禁用时不出站。探测不改版本，不覆盖期间更新的配置 |
| `GET /routes`、`PUT /routes/{task}` | 返回显式路由、保存单项配置。可传 `expected_version`。运行时为空时继承全局，`model_id_override` 优先，否则按 `model_tier` 选择 |
| `POST /invoke/{task}` | 接受空对象或可选 `snapshot_id`。发送合成验证文本，模拟服务另支持 `fault` 与 `delay_ms` |
| `GET /logs` | 最近 100 条。可查实际请求服务、档位、模型、引擎、配置和路由版本、研究引用、快照、耗时、错误类别和重试来源。数据库保留全部追加记录 |
| `POST /retry/{task}/{invocation_id}` | 仅对同任务且具有请求编号的限额、超时或不可用记录人工重试。一个父记录仅可追加一次直接重试，失败后从最新记录重试。沿用研究引用和快照，重新解析路由 |
| `POST /cancel/{request_id}` | 通知隔离 Runner 取消对应的活动调用，记录错误类别 `cancelled`，不可重试。HTTP 依靠超时终止 |
| `POST /verify` | 仅接受空配置或同一组合成演示配置，运行 M0 双服务验证并追加八条记录 |

财报提取 `filing_extraction` 默认轻量，行业分析 `industry_analysis`、个股分析 `stock_analysis`、复盘 `post_mortem_review` 默认推理。未设路由时版本为 0，显式配置省略档位时采用轻量。可用的模型 ID 为 1–96 位，以字母数字开头，可含下划线、点、冒号、斜杠和短横线。

每次调用或重试用新的 UUID 填入 `X-Request-ID`，重复提交同一操作应沿用该值。事务咨询锁与唯一约束拒绝并发和已提交的重复请求，返回 409。兼容旧客户端，未传时逐次生成。外部服务与数据库无法原子提交，进程中断且本地记录未提交时，应先人工核查。调用日志记录实际发出的目标模型 ID，供应商内部别名解析和计费量未核验，令牌计数保留为 0。失败、空白、截断或工具调用都不生成研究结果。所有返回均为 `signal=null`、`signal_emitted=false`。

## 传输与隔离

### OpenAI 兼容 HTTP

运维端以 `ALPHAMIND_HTTP_TARGETS` 逐项授权完整前缀，格式示例为 `alpha=https://models.example/v1,beta=https://other.example/v1`。示例域名无真实服务。仅允许 HTTPS 默认端口和简单路径，禁用户信息、查询、片段、IP 字面量和内网后缀。每次校验全部解析地址，用核验过的数字地址建立连接，原主机名用于证书、SNI 与 Host。禁止环境代理和跳转。并发上限 4，每次 30 秒，响应上限 256 KiB。

`GET /models` 作为连接探测和目录来源，目录不受支持时仍可手填 ID 后独立验证 `POST /chat/completions`。请求单轮非流式，不注册工具。HTTP 429、408/504 分别标记限额、超时，其他非成功响应视为不可用。无自动重试或其他供应商回退。

`api_key` 只写，采用 AES-256-GCM，随机 nonce，绑定服务标识和完整地址。未传则保留，`clear_key=true` 清除，更换地址须重填或清除。兼容原有的专属环境引用 `env:MODEL_ALPHA`（仅运行时 alpha 可用，需要向应用单独注入对应变量）。引用存在不保证值可用。主密钥与数据库分开备份，丢失时需重填。不要把主密钥或明文导出到工单、日志、URL 或镜像。

### 可选原生 CLI

- 离线替身需为应用和 Runner 注入同一个独立随机的 `ALPHAMIND_RUNNER_TOKEN`（至少 32 字符），设 `ALPHAMIND_CLI_ENGINE=fixture`，通过 `docker compose --profile cli up -d --build --wait` 启动。管理页选择隔离 CLI 的本地替身引擎，使用 `fixture-light` 和 `fixture-deep`。手填 `fixture-slow` 可验证取消或 60 秒超时。
- Runner 只接受固定结构的任务和取消请求，固定内部地址、独立内网、不发布端口、不接数据库网络，非 root、只读根、无额外能力。单进程单槽，探针占同一槽。每次以独立空工作目录、独立临时 HOME 和最小环境启动进程，标准输入传文本。标准错误丢弃，标准输出限 64 KiB。完成、取消、超时或异常均回收进程组并清理目录。
- 可信 Runner 挂载只读凭据卷。每次启动子进程前由 [setpriv](https://man7.org/linux/man-pages/man1/setpriv.1.html) 应用 [Linux Landlock](https://docs.kernel.org/userspace-api/landlock.html) 规则。子进程及其后代只能读取系统运行文件、虚拟环境与本次临时目录，不能打开凭据文件或列出凭据目录，不继承父进程的其他文件描述符。规则限制实际打开操作，不隐藏文件元数据，不能仅用 `stat` 或 `access` 判断。只读挂载继续阻止对凭据卷的写入。
- 运行该可选服务需要内核启用 Landlock，并由镜像提供支持 `--landlock-access` 和 `--landlock-rule` 的 `setpriv`。隔离器缺失或规则加载失败时调用不可用，不回退到直接执行。隔离验收仅在本轮专属空卷中写入两份权限为 `0400` 的随机标记。验证每个离线子进程只得到对应的环境值，实际打开两份文件都被拒绝。
- 原生路径仅支持固定 `claude` 引擎。按 [CLI 参数说明](https://code.claude.com/docs/en/cli-reference) 使用最小模式、空工具集、额外禁用所有工具、严格空 MCP 配置、单轮和禁会话持久化。只取专属只读 `cli-auth` 卷内以服务标识命名的密钥文件，独立传给该次进程，不继承宿主登录目录、后台令牌或数据库设置。CLI 测试连接会调用轻量模型，目录取 `ALPHAMIND_CLI_MODELS` 逗号分隔清单。
- 默认镜像不附带供应商程序，内部网络无公网出口。实际使用需要另行审核提供固定版本可执行文件 `/usr/local/bin/claude`、专属只读凭据和仅允许供应商的受控出口，并确认费用和数据外发权限。未联测真实供应商、账号、模型权限、真实限额或计费。离线验收不登录、不安装或执行供应商程序。

## 下游接入与迁移

Web 壳层在 `src/alphamind/api/static/index.html`，可在导航区增加数据中心和研究卡入口，在 `main` 共用主题、焦点和滚动布局。模型管理区的鉴权与数据页分离，数据查询不依赖服务列表。主题使用 [Frontend Standard 语义令牌](https://github.com/CosmoGao/frontend-standard/blob/eea572d23dd1a9494dfbaaaf90e36431d22b0b69/tokens.css)。随包的 CSS 文件保留上游版权声明和来源，令牌定义不变。执行 `uv build --offline` 后用 `python3 scripts/verify_attribution.py` 核对源码、源码包和 wheel。

研究卡先在独立事务完成快照读取和数值计算，再用可选解释补充该版本。只发送已经获准且在截止点可见的脱敏证据。示意代码中的 `request_id` 由任务层分配，同次提交复用。携带证据的重试需在服务端重建相同输入并传入 `retry_of`，校验摘要，管理页不直接重放。

```python
from sqlalchemy.orm import Session
from alphamind.config import engine
from alphamind.llm.service import invoke


def explain(snapshot_id, request_id, approved_facts):
    with Session(engine()) as db, db.begin():
        result = invoke(
            db,
            "industry_analysis",
            snapshot_id=snapshot_id,
            request_id=request_id,
            evidence=approved_facts,
        )
        return result.invocation_id, result.output, result.status
```

缺少默认配置、无效快照或重复提交会在传输前拒绝。调用方应保留数值和证据，按缺失或已存在的记录展示解释状态，禁止用推测补齐。研究卡需单独保存解释与生成时间并关联调用 ID，审计表不存提示或输出。

### 升级与回退

迁移 `0002` 仅扩展模型表。升级前停止应用和 Runner，分别备份数据库与独立密钥，先在隔离副本验证恢复。执行 `alembic upgrade head` 和 `alembic check`。旧日志的新字段为空，保留原记录用于审计。无法校验旧请求身份和输入时，页面不提供重试，接口返回 409。需要重新研究时请建立新的研究引用和请求编号。

- 回退前停止写入，另行保留当前完整备份。在隔离副本执行 `alembic downgrade 0001`。迁移先锁定配置及日志表，无新增元数据时允许回退。可再次执行 `alembic upgrade head` 和 `alembic check`，核对旧配置版本与历史记录。
- 任意记录含请求编号、证据摘要、引擎快照、加密凭据或 CLI 引擎时拒绝回退，版本与数据保持不变。继续使用当前版本时检查迁移和健康探针。必须使用旧版时，将**升级前**备份恢复到独立卷，核对旧版和对应时点的数据，再使用匹配的旧版应用。升级后的写入仍仅保存在新卷中。不要清空元数据、强行标记版本或覆盖新卷。
