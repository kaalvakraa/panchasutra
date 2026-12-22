#!/bin/bash
# browser_run.sh NAME "ENGINE FLAGS" PATH... : engine in market hours with live ticks, then each page in headless Chrome
set -u
NAME=$1; EFLAGS=$2; shift 2
B=/home/claude/work/cpu/bench; OUT=/home/claude/work/cpu/results
DATA=/home/claude/work/cpu/run-$NAME; rm -rf $DATA; cp -r /home/claude/work/cpu/seed520 $DATA
OFF=$(python3 -c "import time,calendar; print(calendar.timegm((2026,12,22,5,30,0)) - time.time())")
PORT=$((18000 + RANDOM % 1000)); WSP=$((PORT + 1000))
python3 $B/tickserver.py $WSP 520 1.0 $OFF > /dev/null 2>&1 &
TS=$!
sleep 1
rm -f $OUT/$NAME.json.ready
N=$#
python3 $B/engine_run.py $DATA $PORT $WSP $((N * 45 + 20)) $OUT/$NAME.json --offset $OFF --patch p_chart $EFLAGS > $OUT/$NAME.engine.log 2>&1 &
EP=$!
for i in $(seq 1 120); do [ -f $OUT/$NAME.json.ready ] && break; sleep 0.5; done
TOKEN=$(cat $OUT/$NAME.json.ready)
sleep 3
: > $OUT/$NAME.browser.txt
for P in "$@"; do
  python3 $B/browser_cpu.py $PORT "$TOKEN" "$P" 30 10 >> $OUT/$NAME.browser.txt 2>&1
done
kill $EP $TS 2>/dev/null
wait 2>/dev/null
cat $OUT/$NAME.browser.txt
