#!/bin/sh
# Restore a backup on a small Linux machine, simulated by two limited containers.
#
#     sh tools/restore/linux.sh backups/FILE.dump
#
# Uses the committed code (git archive), so no .env and no local file gets in. Never touches
# the live containers. Removes only what it made. Says nothing about Kafka, Flink or another
# processor type: the kernel is Docker Desktop's.
set -eu
export MSYS_NO_PATHCONV=1
dump=$1
net=tenerife-linux db=tenerife-linux-db app=tenerife-linux-app
docker network create $net >/dev/null
trap 'docker rm -fv $db $app >/dev/null 2>&1; docker network rm $net >/dev/null' EXIT

docker create --name $db --network $net --cpus 1 -m 512m -e POSTGRES_PASSWORD=test-only \
  -e TENERIFE_OWNER_PASSWORD=test-only -e TENERIFE_APP_PASSWORD=test-only postgres:17.12 >/dev/null
docker cp -q infra/postgres/. $db:/docker-entrypoint-initdb.d/
docker start $db >/dev/null
docker run -d --name $app --network $net --cpus 1 -m 512m python:3.12-slim sleep 14400 >/dev/null
git archive HEAD backend contracts infra | docker exec -i $app tar x -C /srv
until docker exec $db pg_isready -q -h 127.0.0.1 -d tenerife; do sleep 1; done

on() {
  docker exec -i -w /srv/backend \
    -e TENERIFE_MIGRATION_URL=postgresql://tenerife_owner:test-only@$db/tenerife \
    -e TENERIFE_DATABASE_URL=postgresql://tenerife_app:test-only@$db/tenerife $app "$@"
}
step() { name=$1; shift; t=$(date +%s); "$@"; echo "== $name: $(($(date +%s) - t)) s"; }
peak() {  # with the file cache, which the kernel gives back
  for c in $db $app; do
    echo "   $c peak $(docker exec $c cat /sys/fs/cgroup/memory.peak) bytes," \
      "$(docker exec $c grep oom_kill\  /sys/fs/cgroup/memory.events)"
  done
}

on sh -c 'uname -srm; python -V'
step "locked packages" on sh -c 'pip install -q --root-user-action=ignore uv && uv sync -q --frozen'
step "tests without a database" on uv run --no-sync pytest -q -p no:cacheprovider </dev/null
docker cp -q "$dump" $db:/tmp/restore.dump
step "restore" docker exec $db pg_restore -U postgres --exit-on-error -d tenerife /tmp/restore.dump
docker exec $db rm /tmp/restore.dump
step "new epoch" on uv run --no-sync python -m tenerife.storage.epoch "linux trial"
docker exec -d -w /srv/backend -e TENERIFE_DATABASE_URL=postgresql://tenerife_app:test-only@$db/tenerife \
  $app uv run --no-sync uvicorn --factory tenerife.api:create_app --host 127.0.0.1 --port 8000
on python - <<'P'
import pathlib, time, urllib.error, urllib.request
for path in ("map/snapshot", "valleys/orotava", "stations"):
    took = []
    for n in range(30):
        for wait in range(60):
            t = time.monotonic()
            try:
                size = len(urllib.request.urlopen(f"http://127.0.0.1:8000/api/v1/{path}").read())
                break
            except urllib.error.HTTPError:
                raise
            except OSError:
                time.sleep(0.5)
        took.append(time.monotonic() - t)
    took.sort()
    print(f"   {path}: {size} bytes, median {took[15] * 1000:.0f} ms, worst {took[-1] * 1000:.0f} ms")
for p in pathlib.Path("/proc").glob("[0-9]*"):
    if b"uvicorn" in (p / "cmdline").read_bytes():
        peak = [x.split()[1] for x in (p / "status").read_text().splitlines() if "VmHWM" in x]
        print(f"   {(p / 'comm').read_text().strip()}: at most {peak} kB")
P
peak
step "rebuild of the view" on uv run --no-sync python -m tenerife.storage.rebuild rebuild_linux
step "verify" on uv run --no-sync python -m tenerife.storage.verify
peak
docker exec $db psql -U postgres -d tenerife -Atc "SELECT pg_size_pretty(pg_database_size('tenerife')), (SELECT count(*) FROM ledger.source_row)"
