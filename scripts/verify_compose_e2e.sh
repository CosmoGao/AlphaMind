#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
project="alphamind-verify-$(date +%s)-$$-$(python3 -c 'import secrets;print(secrets.token_hex(5))')"
unset COMPOSE_PROFILES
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

# 在已有配置和只追加日志的卷上验证回退与再次升级。
compose stop app
compose run --rm --no-deps app alembic downgrade 0001
compose run --rm --no-deps app alembic upgrade head
compose run --rm --no-deps app alembic check
compose exec -T postgres psql -U alphamind -v ON_ERROR_STOP=1 -Atc \
  "SELECT count(*) FROM model_invocation_logs WHERE request_id IS NULL" | grep -qx 8
compose --profile cli up -d --build --wait --wait-timeout 120
compose exec -T cli-runner python -c 'import os,socket
assert os.getuid()==10001 and not any(os.getenv("ALPHAMIND_"+k) for k in ("DB_PASSWORD","MODEL_KEY","ADMIN_TOKEN"))
try:
    socket.gethostbyname("postgres")
except socket.gaierror:
    pass
else:
    raise SystemExit("执行器不应能解析数据库")'
compose exec -T app python - write < scripts/verify_runtime.py
before=$(cli status)
compose --profile cli down
compose --profile cli up -d --wait --wait-timeout 120
compose exec -T app python - read < scripts/verify_runtime.py
[[ "$before" == "$(cli status)" ]]
if [[ ${ALPHAMIND_BROWSER_TEST:-} == 1 ]]; then
    # 新的临时空库，避免浏览器演示修改前面的验收数据。
    compose --profile cli down -v
    compose --profile cli up -d --wait --wait-timeout 120
    node scripts/verify_admin_browser.cjs "$(compose port app 8000)"
fi
