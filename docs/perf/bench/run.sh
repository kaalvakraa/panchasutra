#!/bin/bash
# run.sh NAME SECONDS START_UTC(HH:MM:SS) "ENGINE FLAGS" "CLIENT FLAGS" [PROFILE=1]
set -u
NAME=$1; SECS=$2; START=$3; EFLAGS=$4; CFLAGS=$5; PROF=${6:-0}
B=/home/claude/work/cpu/bench; OUT=/home/claude/work/cpu/results; mkdir -p $OUT
DATA=/home/claude/work/cpu/run-$NAME; rm -rf $DATA; cp -r /home/claude/work/cpu/seed520 $DATA
OFF=$(python3 -c "import time,calendar; h,m,s=map(int,'$START'.split(':')); print(calendar.timegm((2026,12,22,h,m,s)) - time.time() - 1.5)")
PORT=$((18000 + RANDOM % 1000)); WSP=$((PORT + 1000))
python3 $B/tickserver.py $WSP 520 1.0 $OFF > $OUT/$NAME.tick.log 2>&1 &
TS=$!
sleep 1
rm -f $OUT/$NAME.json.ready
python3 $B/engine_run.py $DATA $PORT $WSP $SECS $OUT/$NAME.json --offset $OFF $EFLAGS > $OUT/$NAME.engine.log 2>&1 &
EP=$!
for i in $(seq 1 120); do [ -f $OUT/$NAME.json.ready ] && break; sleep 0.5; done
TOKEN=$(cat $OUT/$NAME.json.ready)
python3 $B/clients.py $PORT "$TOKEN" $((SECS-2)) $CFLAGS > $OUT/$NAME.clients.json 2>&1 &
CP=$!
if [ "$PROF" = "1" ]; then
  sleep 5
  py-spy record --pid $EP --duration $((SECS-10)) --rate 100 --nonblocking --threads --format raw --output $OUT/$NAME.pyspy.txt > $OUT/$NAME.pyspy.log 2>&1 &
fi
wait $EP
kill $TS 2>/dev/null
wait $CP 2>/dev/null
sleep 1
echo "finished $NAME"
