#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
project="alphamind-m0-verify-$(date +%s)-$$-$(python3 -c 'import secrets;print(secrets.token_hex(5))')"
export ALPHAMIND_BIND_HOST=127.0.0.1
export ALPHAMIND_PORT=0
ALPHAMIND_DB_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
export ALPHAMIND_DB_PASSWORD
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
    compose down -v --remove-orphans --rmi local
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
if docker volume inspect "${project}_pgdata" >/dev/null 2>&1; then exit 1; fi
trap cleanup EXIT
trap 'exit 130' INT TERM
compose config -q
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
