# dev-debian 单机 Compose 准备清单

**真实模型接入、正式发版、dev-debian 实际部署均尚未获授权，尚待 Cosmo 分别确认。** 当前仅在一次性隔离环境做合成与模拟验证，不接入真实模型、不启动常驻采集、不连接实盘账户或下单。以下操作供获准后按范围执行。

## 启动前

- [ ] 核对批准的提交、镜像摘要、回退版本、维护窗口和备份保留范围。记录干净工作树的提交与依赖锁摘要。发布、部署及模型授权分别留证，避免将研发验收当成授权。
- [ ] 一台 Linux 主机、一套 Compose。常驻 `app` 与 `postgres`，数据库只在内部网络访问，持久化到命名卷 `pgdata`。只有获准的 CLI 任务才启用 `cli` profile。隔离的 `cli-runner` 不映射端口，不连接数据库，不继承宿主登录目录，只读使用专属 `cli-auth` 卷。无需其他节点。
- [ ] 仅在受保护的本机环境或密钥管理器保存配置。分别独立生成随机值，可用 `secrets.token_hex(32)`。数据库口令 `ALPHAMIND_DB_PASSWORD` 必填，已有卷沿用原口令。工作台必需 `ALPHAMIND_ADMIN_TOKEN`（至少 32 字符）。保存模型密钥还需 `ALPHAMIND_MODEL_KEY`（32 字节的 64 位十六进制值），备份原密钥并与数据库备份分开保管，重建时不能随机替换。执行器使用独立的 `ALPHAMIND_RUNNER_TOKEN`，仅与应用共享。禁止打印配置、提交环境文件或将凭据打入镜像。
- [ ] 默认禁用 `ALPHAMIND_HTTP_TARGETS`、`ALPHAMIND_CLI_ENGINE` 与 `ALPHAMIND_CLI_MODELS`。仅在临时验证项目使用 fixture。授权文件与 `ALPHAMIND_BACKTEST_INPUTS` 默认不挂载或注入，实源准入见[工作台](backtest-workbench.md)。
- [ ] 固定 `ALPHAMIND_BIND_HOST=127.0.0.1`，核对 `ALPHAMIND_PORT`（默认 8000）。不得将管理页、接口、探针、数据库或执行器开放到公网。反代需另核授权、TLS、访问控制、源地址限制和日志脱敏，保留管理员鉴权与禁止缓存响应头。只运行 `docker compose config -q` 检查配置，避免展开敏感值。
- [ ] 确认证据、索引、事务日志与备份可用空间。全窗合成报告约 50 MiB，数据库实际占用还包括索引和存储开销。实验只追加，需要预留重复试验空间。

## 升级与保卷

以下命令使用已核准项目的固定 Compose 项目名及配置。迁移前停止写入，不与在线业务并行操作。空库从初始化直接升至唯一头，升级已有库时先用旧版本留存基线。

```bash
umask 077
docker compose exec -T app alphamind status > "$BACKUP_DIR/before.json"
docker compose stop app
docker compose exec -T postgres pg_dump -U alphamind -Fc alphamind > "$BACKUP_DIR/before.dump"
docker compose exec -T postgres pg_restore --list < "$BACKUP_DIR/before.dump" > "$BACKUP_DIR/contents.txt"
```

使用仓库外专属、受限且非空路径的 `BACKUP_DIR`，每次新建备份目录。先校验文件、摘要及隔离恢复能力，再切到批准版本。另需卷级副本时，停库后按原权限一致复制该项目的命名卷，切勿复制运行中的数据库目录。执行器卷独立备份，不将凭据写入工单。

```bash
export ALPHAMIND_BUILD_COMMIT="$(git rev-parse HEAD)"
docker compose config -q
docker compose build app
docker compose up -d --wait postgres
docker compose run --rm --no-deps app alembic heads
docker compose run --rm --no-deps app alembic upgrade head
docker compose run --rm --no-deps app alembic check
docker compose up -d --wait --wait-timeout 120
docker compose ps
docker compose port app 8000
docker compose exec -T app alphamind status
```

- [ ] 唯一输出 `0005 (head)`，`alembic check` 无变更。比较升级前各已有表行数与摘要。新增回测表初始为空。应用启动也会执行升级，迁移失败先查明原因。
- [ ] 通过实际回环端口检查 `GET /healthz` 返回 200 且 `alive=true`，`GET /readyz` 返回 200、`ready=true`、`expected="0005"`、`actual=["0005"]`。检查无凭据获取回测目录返回 403。授权后只读回读既有摘要，不在实际实例生成演示数据。
- [ ] 保卷重建前冻结写入并留存 `alphamind status`、已知实验编号及结果摘要。使用相同项目名执行 `docker compose down` 再 `docker compose up -d --wait`，核对原卷、探针、全部表行数和摘要。复核 `alphamind backtest-status --id` 指定编号与 API 回读一致。启用了执行器时沿用相同 profile。禁止在已有实例删除卷、清空数据或重设迁移版本。

## 故障回退

1. 就绪异常、摘要不一致或迁移失败时停止应用及写入，保留现场和原卷，记录脱敏错误与实际迁移版本。先判断版本、配置、密钥与卷是否对应。
2. 仅在回测表为空且确认目标兼容时，可使用新版迁移工具执行 `alembic downgrade 0004` 后切换旧版。降级先取得独占表锁。有实验时会报“拒绝有损降级”，不得删行或绕过触发器。
3. 需要备份恢复时，使用独立恢复项目名、独立空卷和未占用的回环端口，核对未复用原卷。用对应旧版和原密钥，先只启数据库。以下 `RESTORE_PROJECT` 必须明确指向独立恢复项目。恢复失败保留原卷，停止切换。

```bash
docker compose -p "$RESTORE_PROJECT" up -d --wait postgres
docker compose -p "$RESTORE_PROJECT" exec -T postgres pg_restore -U alphamind --exit-on-error --single-transaction -d alphamind < "$BACKUP_DIR/before.dump"
docker compose -p "$RESTORE_PROJECT" run --rm --no-deps app alembic check
docker compose -p "$RESTORE_PROJECT" run --rm --no-deps app alphamind status
```

4. 用与备份相同的旧版代码比对原有表行数和摘要，再复核对应旧版探针、冻结快照、研究卡与权限。备份之后写入的数据仍保留在原卷，单独核对差异和补录方案，确认恢复范围后再切换。不得自动覆盖原卷。

## 隔离复验记录

按[模型验证说明](model-runtime-design.md)准备本地 Chromium 和 playwright-core，在干净仓库运行。仅限独立测试项目。

```bash
NODE_PATH="$PWD/build/browser/node_modules" CHROME_BIN="$(command -v chromium)" \
  ALPHAMIND_BROWSER_TEST=1 bash scripts/verify_compose_e2e.sh
```

- 空库升头、带快照与研究卡的 `0004` 升级、空表降级再升级与结构核对均通过。全窗实验入库后拒绝有损降级，保卷重建后表摘要、实验摘要及接口回读一致。
- 两套本地模拟 Runtime 分别运行行业、个股任务。切换行业任务后，个股调用的运行时、模型及两个配置版本不变。停用全部运行时重算，八组结果摘要一致，新增模型调用为零。实源未满足准入时 HTTP 409、CLI 退出 1。
- 浏览器验证宽窄屏、浅深色、400% 等效视口、键盘、加载与失败状态、对照和证据。退出时按唯一项目标签核对零残留。此验证覆盖临时卷重建，实际备份恢复与现场验证待单独安排。

**真实模型接入、正式发版、dev-debian 实际部署均尚未获授权，尚待 Cosmo 分别确认。** 当前不接入真实模型、不启动常驻采集、不连接实盘账户或下单。
