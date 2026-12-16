#!/usr/bin/env bash
# Exits (and so wakes Claude) when a runner needs attention. Prints the reason.
# Two Actions shards (actions-a, pc) chain themselves, so two runs should always be active.
# Wakes when fewer than EXPECT are active for 2 checks (a shard finished, or its chain broke)
# or when a run started after the watchdog ends in anything but success.
REPO=alimraanDawood/uae-law-archive
EXPECT=${EXPECT:-2}
since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
low=0
while true; do
  sleep 300
  runs=$(gh run list -R $REPO -L 15 --json databaseId,status,conclusion,createdAt \
    --jq '.[] | "\(.databaseId) \(.status) \(.conclusion) \(.createdAt)"' 2>/dev/null)
  [ -z "$runs" ] && continue  # gh hiccup: try next round
  bad=$(echo "$runs" | awk -v s="$since" '$2=="completed" && $3!="success" && $4>s')
  if [ -n "$bad" ]; then echo "ACTIONS: a run ended badly: $bad ($(date))"; exit 0; fi
  active=$(echo "$runs" | grep -cE " (in_progress|queued|waiting|pending|requested) ")
  if [ "$active" -lt "$EXPECT" ]; then
    low=$((low + 1))
    if [ $low -ge 2 ]; then echo "ACTIONS: only $active of $EXPECT runs active (a shard finished, or its chain broke) ($(date))"; exit 0; fi
  else
    low=0
  fi
done
