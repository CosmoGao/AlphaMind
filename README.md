# AlphaMind · 智策

面向港股、美股和 A 股的量化研究与模拟交易项目。核心问题是，在相同股票池、交易成本和风控约束下，加入行业和基本面信息能否改善纯价格选股结果。

**本地验证默认离线。** 使用合成数据和模拟模型服务。支持在[模型管理页](http://127.0.0.1:8000/admin/)配置多个 Runtime 并按任务切换。管理接口需要独立令牌，HTTP 外发和原生 CLI 默认关闭。其他 API 仅限本机验证，请保持回环绑定。首次构建需要下载镜像和依赖。

[历史数据中心](docs/history.md)支持三地合成演示、授权文件导入、时点查询与按编号回读快照。入口在模型管理页顶部，使用同一管理员令牌，查询无需模型配置。

[研究卡工作台](docs/research.md)从冻结快照生成行业、基本面和个股研究卡，可展开公式与证据、对照不同版本。模型选读默认关闭。

[回测对照工作台](docs/backtest-workbench.md)提供四组双成本回测、净值和回撤、逐日持仓与委托、归因与决策证据。仅合成验证，非真实历史业绩。另见[单机部署与回退清单](docs/deployment-checklist.md)。

## 一次性验收

需要 Git、Bash、Python 3.12+、Docker 和支持 `up --wait` 的 Compose v2 或更新版。在仓库根目录执行，无需准备配置。

```bash
bash scripts/verify_compose_e2e.sh
```

脚本同时验证迁移回退与升级、可选隔离执行器替身和加密配置回读。浏览器验证见[模型管理与离线验证](docs/model-runtime-design.md)。脚本使用唯一项目、独立卷、随机回环端口与临时口令。预期两次探针均成功，重复导入新增 0 行，双模型切换、故障重试和历史快照校验通过；保留卷重建后所有表内容一致，退出时清理测试容器、网络、卷及本次应用镜像。

## 保留本机演示数据

在全新目录生成本机专用口令。已有卷请沿用初始化时的口令，不要覆盖配置。`.env.example` 只示范字段。

```bash
umask 077
test -f .env || python3 -c 'import secrets; print("ALPHAMIND_DB_PASSWORD=" + secrets.token_hex(32))' > .env
docker compose config -q
docker compose up -d --build --wait
docker compose exec app alphamind seed-synthetic
docker compose exec app alphamind verify-models
docker compose exec app alphamind verify-pit
docker compose exec app alphamind status
```

如需管理模型，另在本机私有环境为应用配置独立的 `ALPHAMIND_ADMIN_TOKEN` 和 `ALPHAMIND_MODEL_KEY` 后重建应用。两者分别用 `secrets.token_hex(32)` 生成，按[接入说明](docs/model-runtime-design.md)保管。管理页修改服务与路由时无需重建。

打开[本地概览](http://127.0.0.1:8000/)或[交互文档](http://127.0.0.1:8000/docs)。`/healthz` 检查进程；`/readyz` 同时检查配置、数据库及迁移头。应用启动时自动迁移，数据库不映射宿主端口。验证命令会写入合成记录与演示路由，建议使用专用空库。

```bash
docker compose down
# 仅在确认可丢弃本项目演示数据时，才执行下行删除本项目卷
docker compose down -v --remove-orphans
```

## 用 uv 运行与测试

使用 uv 0.12.7，测试默认自行创建一次性 PostgreSQL 16 容器和随机数据库模式，不使用演示卷。运行测试需要 Docker；CI 使用专属 PostgreSQL 服务。

```bash
uv sync --locked --python 3.12
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -v
python3 scripts/verify_public_diff.py --base origin/main
```

本地直接启动应用时，另备专用 PostgreSQL 16 空库，库和用户均为 `alphamind`，用户可建表，口令与上述本地变量一致。可在本地配置中指定 `ALPHAMIND_DB_HOST`、`ALPHAMIND_DB_PORT`（默认回环端口 5432）。从仓库根目录运行下列命令，停止时按 Ctrl+C。

```bash
uv run alembic upgrade head
uv run alphamind seed-synthetic
uv run uvicorn alphamind.api.app:app --host 127.0.0.1 --port 8000 --no-access-log
```

## 常见问题

- 端口占用时，在本地配置修改 `ALPHAMIND_PORT` 后重建应用，或使用随机端口的一次性验收脚本。
- 占位口令不可用。使用至少 16 位独立随机口令。已有数据库卷不会随环境变量修改而自动换密。模型演示无需提供任何凭据。
- 迁移或就绪失败时先运行 `docker compose ps` 和 `docker compose logs --tail 50 app postgres`，核对数据库健康、口令和版本。修正后可用 `docker compose run --rm app alembic upgrade head`，再重新启动。保留有用数据，不要用清卷或强行标记版本解决迁移问题。分享日志前先脱敏。
- 运行时配置冲突时保留原库，改用一次性验收脚本。合成快照应按[时点顺序](docs/architecture-m0.md)冻结。

## 设计与贡献

[架构与 PIT](docs/architecture-m0.md) · [模型契约](docs/model-runtime-design.md) · [数据覆盖](docs/data-coverage.md) · [实验草案](docs/experiment-m0.md) · [贡献指南](CONTRIBUTING.md) · [开发约束](AGENTS.md)

## 许可与数据使用

AlphaMind 自有代码和文档采用 [Apache-2.0 许可证](LICENSE)。第三方依赖仍适用各自的许可证和权利声明。

本项目的许可证不授予外部行情、财报等数据的使用或再分发权。采集、存储或分享数据前，请核对相应数据源的授权范围。
