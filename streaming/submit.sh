#!/bin/sh
# Start the job, from its newest finished checkpoint if there is one.
#   submit.sh           once
#   submit.sh keep      look every 15 seconds: a restarted JobManager forgets its jobs
#   submit.sh from DIR  once, from this checkpoint ("none": from the oldest message)
set -eu

job=tenerife-raw-to-results
url=http://jobmanager:8081

submit() {
    if ! jobs=$(curl -sf "$url/jobs/overview"); then
        echo "no answer from the JobManager"
        return 1
    fi
    # Anything but a final state means that Flink itself takes care of it.
    if echo "$jobs" | tr '{' '\n' | grep "\"$job\"" |
        grep -qvE '"state":"(FAILED|CANCELED|FINISHED)"'; then
        return 0
    fi
    from=${1:-$(ls -t /checkpoints/*/chk-*/_metadata 2>/dev/null | head -1 | xargs -r dirname)}
    echo "starting from: ${from:-none}"
    sql=$(mktemp)
    if [ -n "$from" ] && [ "$from" != none ]; then
        echo "SET 'execution.state-recovery.path' = 'file://$from';" >"$sql"
    fi
    cat /opt/tenerife/job.sql >>"$sql"
    # The client exits with 0 even after an error.
    /opt/flink/bin/sql-client.sh -f "$sql" >"$sql.log" 2>&1 || true
    if grep -q "Job ID:" "$sql.log" && ! grep -q "ERROR" "$sql.log"; then
        grep "Job ID:" "$sql.log"
        rm -f "$sql" "$sql.log"
        return 0
    fi
    tail -30 "$sql.log"
    rm -f "$sql" "$sql.log"
    return 1
}

case ${1:-} in
keep)
    while true; do
        submit || true
        sleep 15
    done
    ;;
from) submit "$2" ;;
*) submit ;;
esac
