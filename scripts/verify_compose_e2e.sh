#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
project="alphamind-verify-$(date +%s)-$$-$(python3 -c 'import secrets;print(secrets.token_hex(5))')"
unset COMPOSE_PROFILES
ALPHAMIND_BUILD_COMMIT=$(git rev-parse HEAD)
export ALPHAMIND_BUILD_COMMIT
export ALPHAMIND_BIND_HOST=127.0.0.1
export ALPHAMIND_PORT=0
ALPHAMIND_DB_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
export ALPHAMIND_DB_PASSWORD
export ALPHAMIND_HTTP_TARGETS="" ALPHAMIND_CLI_ENGINE=fixture ALPHAMIND_CLI_MODELS=""
for name in ALPHAMIND_ADMIN_TOKEN ALPHAMIND_MODEL_KEY ALPHAMIND_RUNNER_TOKEN; do
    printf -v "$name" '%s' "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
    export "$name"
done
compose() {
    docker compose --env-file /dev/null -f docker-compose.yml -p "$project" "$@"
}
resources() {
    local filter="label=com.docker.compose.project=$project"
    docker ps -aq --filter "$filter" || return 1
    docker volume ls -q --filter "$filter" || return 1
    docker network ls -q --filter "$filter" || return 1
}
cleanup() {
    compose --profile cli down -v --remove-orphans --rmi local
    local remaining
    remaining=$(resources)
    [[ -z "$remaining" ]] || { echo "临时资源未清理" >&2; exit 1; }
    echo "$project 清理完成，容器、网络与卷均无残留"
}
check_ready() {
    local address
    address=$(compose port app 8000)
    [[ "$address" == 127.0.0.1:* ]]
    echo "检查 $address"
    python3 - "$address" <<'PY'
import json,sys,urllib.request
client=urllib.request.build_opener(urllib.request.ProxyHandler({}))
for path,field in [("/healthz","alive"),("/readyz","ready"),("/","synthetic_only")]:
    with client.open("http://"+sys.argv[1]+path, timeout=6) as response:
        body=json.load(response)
        print(path,response.status,body)
        if response.status!=200 or body[field] is not True:
            raise SystemExit("探针异常")
PY
}
cli() { compose exec -T app alphamind "$@"; }
echo "隔离项目 $project"
existing=$(resources)
[[ -z "$existing" ]]
for volume in pgdata cli-auth; do
    if docker volume inspect "${project}_${volume}" >/dev/null 2>&1; then exit 1; fi
done
trap cleanup EXIT
trap 'exit 130' INT TERM
compose config -q
[[ $(compose config --services | sort | xargs) == "app postgres" ]]
compose up --build -d --wait --wait-timeout 120
check_ready
compose exec -T app python -c 'import os; assert os.getuid()==os.getgid()==10001'
first=$(cli seed-synthetic)
second=$(cli seed-synthetic)
echo "$first -> $second"
python3 - "$first" "$second" <<'PY'
import json,sys
first,second=map(json.loads,sys.argv[1:])
if first["rows_inserted"]<=0 or second!={"rows_inserted":0,"rows_skipped_duplicate":first["rows_inserted"]}:
    raise SystemExit("重复导入检查失败")
PY
# 在已有数据、尚无新模型元数据的卷上完成无损往返。
compose stop app
compose run --rm --no-deps app alembic downgrade 0001
compose run --rm --no-deps app alembic upgrade head
compose run --rm --no-deps app alembic check
compose up -d --wait --wait-timeout 120
cli verify-models
cli verify-pit
before=$(cli status)
echo "重建前 $before"
python3 - "$before" <<'PY'
import json,sys
tables=json.loads(sys.argv[1])
for table,count in {"decision_snapshots":2,"fundamental_facts":4,"model_invocation_logs":8,
                    "market_bars":3,"corporate_actions":3,"baseline_runs":2}.items():
    if tables[table]["count"]!=count:
        raise SystemExit("记录数异常 "+table)
PY
compose down
compose up -d --wait --wait-timeout 120
check_ready
after=$(cli status)
[[ "$before" == "$after" ]] || { echo "重建前后内容不一致" >&2; exit 1; }
echo "重建后全部表的行数和内容摘要一致"

compose --profile cli up -d --build --wait --wait-timeout 120
compose exec -T cli-runner python -c 'import os,socket
assert os.getuid()==10001 and not any(os.getenv("ALPHAMIND_"+k) for k in ("DB_PASSWORD","MODEL_KEY","ADMIN_TOKEN"))
try:
    socket.gethostbyname("postgres")
except socket.gaierror:
    pass
else:
    raise SystemExit("执行器不应能解析数据库")'
# 仅在本次新建的专属卷中准备随机标记。运行中的 Runner 始终以只读方式挂载。
docker run --rm -i --network none -v "${project}_cli-auth:/auth" python:3.12-slim python - <<'PY'
import os, secrets
from pathlib import Path
for name in ("demo-a", "demo-b"):
    path = Path("/auth", name)
    with path.open("x") as f:
        f.write(secrets.token_hex(24))
    path.chmod(0o400)
    os.chown(path, 10001, 10001)
PY
compose exec -T cli-runner python - < scripts/verify_cli_isolation.py
compose exec -T app python - write < scripts/verify_runtime.py
before=$(cli status)
# 有调用和受保护的配置时必须明确拒绝，不能因其他命令失败而误报通过。
compose --profile cli stop app cli-runner
if refusal=$(compose run --rm --no-deps app alembic downgrade 0001 2>&1); then
    echo "未阻止有损回退" >&2
    exit 1
fi
[[ "$refusal" == *"拒绝有损降级"* ]]
compose exec -T postgres psql -U alphamind -v ON_ERROR_STOP=1 -Atc \
  "SELECT version_num FROM alembic_version" | grep -qx 0005
compose run --rm --no-deps app alembic upgrade head
compose run --rm --no-deps app alembic check
echo "有损降级已拒绝，迁移版本及结构均未变化"
[[ "$before" == "$(compose run --rm --no-deps -T app alphamind status)" ]]
compose run --rm --no-deps -T app python - write < scripts/verify_history.py
before=$(compose run --rm --no-deps -T app alphamind status)
if refusal=$(compose run --rm --no-deps app alembic downgrade 0002 2>&1); then
    echo "未阻止丢失历史数据" >&2
    exit 1
fi
[[ "$refusal" == *"拒绝有损降级"* ]]
# 0003 已有修订及快照。先往返再生成研究卡，验证不会误删已有数据。
compose run --rm --no-deps app alembic downgrade 0003
compose run --rm --no-deps app alembic upgrade head
compose run --rm --no-deps app alembic check
[[ "$before" == "$(compose run --rm --no-deps -T app alphamind status)" ]]
# 在真实的 0004 结构写入研究卡，然后验证带数据升级与空回测表往返。
compose run --rm --no-deps app alembic downgrade 0004
compose run --rm --no-deps -T app python - write < scripts/verify_research.py
compose run --rm --no-deps app alembic upgrade head
compose run --rm --no-deps app alembic check
before=$(compose run --rm --no-deps -T app alphamind status)
if refusal=$(compose run --rm --no-deps app alembic downgrade 0003 2>&1); then
    echo "未阻止丢失研究卡" >&2
    exit 1
fi
[[ "$refusal" == *"拒绝有损降级"* ]]
compose run --rm --no-deps app alembic downgrade 0004
compose run --rm --no-deps app alembic upgrade head
compose run --rm --no-deps app alembic check
[[ "$before" == "$(compose run --rm --no-deps -T app alphamind status)" ]]
compose --profile cli down
compose --profile cli up -d --wait --wait-timeout 120
compose exec -T app python - read < scripts/verify_runtime.py
compose exec -T app python - read < scripts/verify_history.py
compose exec -T app python - read < scripts/verify_research.py
[[ "$before" == "$(cli status)" ]]
compose exec -T app python - write < scripts/verify_backtest.py
before=$(cli status)
experiment=$(cli backtest-status --id 1)
compose --profile cli stop app cli-runner
if refusal=$(compose run --rm --no-deps app alembic downgrade 0004 2>&1); then
    echo "未阻止丢失回测账本" >&2
    exit 1
fi
[[ "$refusal" == *"拒绝有损降级"* ]]
compose exec -T postgres psql -U alphamind -v ON_ERROR_STOP=1 -Atc \
  "SELECT version_num FROM alembic_version" | grep -qx 0005
compose run --rm --no-deps app alembic check
compose --profile cli down
compose up -d --wait --wait-timeout 120
check_ready
[[ "$before" == "$(cli status)" && "$experiment" == "$(cli backtest-status --id 1)" ]]
compose exec -T app python - read < scripts/verify_backtest.py
echo "回测有损降级被拒，保卷重建全表行数、摘要及实验完全一致"
if [[ ${ALPHAMIND_BROWSER_TEST:-} == 1 ]]; then
    # 新的临时空库，避免浏览器演示修改前面的验收数据。
    compose --profile cli down -v
    compose --profile cli up -d --wait --wait-timeout 120
    node scripts/verify_history_browser.cjs "$(compose port app 8000)"
    node scripts/verify_admin_browser.cjs "$(compose port app 8000)"
    compose --profile cli down -v
    compose up -d --wait --wait-timeout 120
    node scripts/verify_research_browser.cjs "$(compose port app 8000)"
    node scripts/verify_backtest_browser.cjs "$(compose port app 8000)"
fi
