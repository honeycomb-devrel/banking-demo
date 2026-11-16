#!/usr/bin/env bash
# Checks what the collector of stack.sh wrote after `mac-emulator.sh scenario` against the telemetry contract in
# demo-system/android/README.md. Prints the evidence and one PASS/FAIL line per check; the exit status is the
# number of failed checks.
#
#   check.sh            read $E2E_DIR/out (default ~/fakeco-e2e/out)
#   check.sh --json     also write the flattened spans and logs to $E2E_DIR/out/{spans,logs}.flat.json
#
# FAKECO_E2E_PERSONAS (default "CUS-0001 OPS-kai") are the people the scenario signs in as, in order.
set -uo pipefail
E2E_DIR=${E2E_DIR:-$HOME/fakeco-e2e}
OUT=$E2E_DIR/out
APP=concierge-android
read -ra PERSONAS <<<"${FAKECO_E2E_PERSONAS:-CUS-0001 OPS-kai}"
fails=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }

[ -s "$OUT/traces.json" ] || { echo "FAIL  no traces in $OUT/traces.json"; exit 1; }

ATTRS='def attrs: (. // []) | map({(.key): (.value | to_entries[0].value)}) | add // {};'
# One object per span: service, resource, scope, name, kind (1 internal, 2 server, 3 client), ids, times (ns), attributes.
spans=$(jq -n "$ATTRS"'[inputs | .resourceSpans[]? | (.resource.attributes | attrs) as $r | .scopeSpans[]? | .scope.name as $sc | .spans[]?
   | {svc: $r["service.name"], res: $r, scope: $sc, name, kind, traceId, spanId, parent: (.parentSpanId // ""),
      start: (.startTimeUnixNano | tonumber), end: (.endTimeUnixNano | tonumber), a: (.attributes | attrs)}] | sort_by(.start)' "$OUT/traces.json")
# One object per log record: service, event name, body, trace and span, time, attributes.
logs=$( { [ -s "$OUT/logs.json" ] && cat "$OUT/logs.json"; } | jq -n "$ATTRS"'[inputs | .resourceLogs[]? | (.resource.attributes | attrs) as $r | .scopeLogs[]?.logRecords[]?
   | {svc: $r["service.name"], event: (.eventName // ""), body: (.body.stringValue // ""), severity: (.severityText // ""),
      traceId: (.traceId // ""), spanId: (.spanId // ""), time: ((.timeUnixNano // .observedTimeUnixNano // "0") | tonumber), a: (.attributes | attrs)}] | sort_by(.time)')
if [ "${1:-}" = --json ]; then
  echo "$spans" > "$OUT/spans.flat.json"; echo "$logs" > "$OUT/logs.flat.json"; echo "flattened: $OUT/spans.flat.json $OUT/logs.flat.json"
fi
q() { jq -r "$@" <<<"$spans"; }
ql() { jq -r "$@" <<<"$logs"; }
APPSPANS='map(select(.svc == "concierge-android"))'

echo "== spans by service"
q 'group_by(.svc) | map("\(length)\t\(.[0].svc)") | .[]'

echo; echo "== $APP resource"
q "$APPSPANS"' | .[0].res // {} | to_entries | map("  \(.key) = \(.value)") | .[]'
n_app=$(q "$APPSPANS | length")
[ "$n_app" -gt 0 ] && pass "resource service.name $APP: $n_app spans" || fail "no span with resource service.name $APP"
ns=$(q "$APPSPANS"' | .[0].res["service.namespace"] // ""')
[ "$ns" = fakeco-securities ] && pass "service.namespace fakeco-securities" || fail "service.namespace is '$ns'"

echo; echo "== $APP span names (count, name, activity/fragment, scope)"
q "$APPSPANS"' | group_by([.name, (.a.activityName // .a.fragmentName // "")])
  | map("  \(length)\t\(.[0].name)\t\(.[0].a.activityName // .[0].a.fragmentName // "")\t\(.[0].scope)") | .[]'

n=$(q "$APPSPANS"' | map(select(.name == "AppStart")) | length')
st=$(q "$APPSPANS"' | map(select(.name == "AppStart") | .a["start.type"] // "?") | join(",")')
[ "$n" -gt 0 ] && pass "AppStart: $n (start.type $st)" || fail "no AppStart span"
na=$(q "$APPSPANS"' | map(select(.a.activityName == "MainActivity")) | length')
names=$(q "$APPSPANS"' | map(select(.a.activityName == "MainActivity") | .name) | unique | join(", ")')
[ "$na" -gt 0 ] && pass "MainActivity lifecycle spans: $na ($names)" || fail "no activity lifecycle spans (activityName MainActivity)"
for f in SignInFragment CustomerHomeFragment ChatFragment StaffHomeFragment; do
  nf=$(q --arg f $f "$APPSPANS"' | map(select(.a.fragmentName == $f)) | length')
  names=$(q --arg f $f "$APPSPANS"' | map(select(.a.fragmentName == $f) | .name) | unique | join(", ")')
  [ "$nf" -gt 0 ] && pass "$f lifecycle spans: $nf ($names)" || fail "no fragment lifecycle spans for $f"
done

echo; echo "== sign-ins: POST /api/login client spans and their concierge-api server spans"
# Each sign-in, with the person concierge-api put on its server span.
logins=$(q "$APPSPANS"' as $app | . as $all | $app | map(select(.kind == 3 and .name == "POST" and ((.a["url.full"] // "") | endswith("/api/login")))) | map(. as $c
  | ($all | map(select(.svc == "concierge-api" and .kind == 2 and .traceId == $c.traceId and .parent == $c.spanId)) | first) as $s
  | $c + {server: $s, who: ($s.a["app.customer.id"] // $s.a["app.staff.id"] // "?"), role: ($s.a["app.persona.role"] // "?"),
          key: (if $s.a["app.customer.id"] then "app.customer.id" else "app.staff.id" end)})')
jq -r '.[] | "  \(.who) (\(.role)): client \(.name) trace=\(.traceId) span=\(.spanId) status=\(.a["http.response.status_code"]) \((.end - .start) / 1e6 | floor) ms -> server: \(.server.svc // "none") \"\(.server.name // "")\" span=\(.server.spanId // "-") parent=\(.server.parent // "-")"' <<<"$logins"
for who in "${PERSONAS[@]}"; do
  l=$(jq -c --arg w "$who" 'map(select(.who == $w)) | first // empty' <<<"$logins")
  if [ -z "$l" ]; then fail "no POST /api/login from $APP whose concierge-api server span is $who"; continue; fi
  pass "$who: concierge-api SERVER span \"$(jq -r .server.name <<<"$l")\" is a child of the app's POST span (trace $(jq -r .traceId <<<"$l"), parent $(jq -r .spanId <<<"$l"))"
done

echo; echo "== persona attributes on the spans of each signed-in period"
# A period starts when POST /api/login (and a GET /api/me right after it, if any) has ended and ends at the next sign-in.
# Every span from its start up to the last span that carries the person must carry the person, role and session.id;
# spans after that are the sign-out (Switch person) and are listed but not checked.
count=$(jq length <<<"$logins")
for i in $(seq 0 $((count - 1))); do
  l=$(jq -c ".[$i]" <<<"$logins"); next=$(jq -r "(.[$((i + 1))].start // 1e30)" <<<"$logins")
  who=$(jq -r .who <<<"$l"); role=$(jq -r .role <<<"$l"); key=$(jq -r .key <<<"$l")
  ref=$(q --argjson l "$l" "$APPSPANS"' | [$l.end] + map(select(.kind == 3 and ((.a["url.full"] // "") | endswith("/api/me")) and .start >= $l.end and .start < $l.end + 5e9) | .end) | max')
  period=$(q --argjson r "$ref" --argjson n "$next" "$APPSPANS | map(select(.start > \$r and .start < \$n))")
  ok='(.a["session.id"] // "") != "" and .a["app.persona.role"] == $role and .a[$key] == $who'
  last=$(jq --arg who "$who" --arg role "$role" --arg key "$key" "[.[] | select($ok) | .start] | max // 0" <<<"$period")
  inside=$(jq --argjson last "$last" 'map(select(.start <= $last))' <<<"$period")
  echo "  $who ($role, $key):"
  jq -r 'group_by(.name) | map("    \(length)\t\(.[0].name)\tsession.id=\(map(.a["session.id"] // "-") | unique | join("|"))\trole=\(map(.a["app.persona.role"] // "-") | unique | join("|"))\tid=\(map(.a["app.customer.id"] // .a["app.staff.id"] // "-") | unique | join("|"))") | .[]' <<<"$inside"
  tail=$(jq -r --argjson last "$last" 'map(select(.start > $last) | "\(.name) \(.a.activityName // .a.fragmentName // .a["url.full"] // "")") | join("; ")' <<<"$period")
  [ -n "$tail" ] && echo "    (after the last span with $who, not checked: $tail)"
  n_in=$(jq length <<<"$inside")
  bad=$(jq -r --arg who "$who" --arg role "$role" --arg key "$key" "[.[] | select(($ok) | not) | .name] | group_by(.) | map(\"\(.[0]) x\(length)\") | join(\", \")" <<<"$inside")
  if [ "$n_in" -eq 0 ]; then fail "no $APP span carries $key $who after sign-in"
  elif [ -z "$bad" ]; then pass "all $n_in spans signed in as $who have session.id, app.persona.role $role, $key $who"
  else fail "spans signed in as $who without session.id or persona: $bad"; fi
done
sids=$(q "$APPSPANS"' | map(.a["session.id"] // "-") | unique | join(", ")')
echo "  session.id values on $APP spans: $sids"

echo; echo "== $APP log records (count, event or body)"
ql 'map(select(.svc == "concierge-android")) | group_by(.event + "|" + .body) | map("  \(length)\t\(.[0].event // "")\t\(.[0].body[0:60])") | .[]'
for who in "${PERSONAS[@]}"; do
  n=$(ql --arg w "$who" 'map(select(.svc == "concierge-android" and .event == "app.sign_in" and (.a["app.customer.id"] == $w or .a["app.staff.id"] == $w))) | length')
  r=$(ql --arg w "$who" 'map(select(.svc == "concierge-android" and .event == "app.sign_in" and (.a["app.customer.id"] == $w or .a["app.staff.id"] == $w)) | .a["app.persona.role"] // "-") | unique | join(",")')
  [ "$n" -gt 0 ] && pass "app.sign_in event with $who (app.persona.role $r): $n" || fail "no app.sign_in event carrying $who"
done

echo; echo "== Concierge chat: chip send, backend agent, log records, thumbs up"
chat=$(q "$APPSPANS"' | map(select(.kind == 3 and .name == "POST" and ((.a["url.full"] // "") | endswith("/api/chat")) and .a["app.chat.chip"] == true)) | last // empty')
if [ -z "$chat" ]; then
  fail "no CLIENT span POST .../api/chat with app.chat.chip=true"
else
  t=$(jq -r .traceId <<<"$chat"); c=$(jq -r .spanId <<<"$chat")
  jq -r '"  client: POST trace=\(.traceId) span=\(.spanId) status=\(.a["http.response.status_code"]) app.chat.chip=\(.a["app.chat.chip"]) customer=\(.a["app.customer.id"] // "-") \((.end - .start) / 1e6 | floor) ms"' <<<"$chat"
  pass "POST /api/chat with app.chat.chip=true (trace $t)"
  bysvc=$(q --arg t "$t" 'map(select(.traceId == $t)) | group_by(.svc) | map("\(.[0].svc) \(length)") | join(", ")')
  echo "  spans in the trace by service: $bysvc"
  s=$(q --arg t "$t" --arg c "$c" 'map(select(.svc == "concierge-api" and .kind == 2 and .traceId == $t and .parent == $c)) | first | .name // empty')
  [ -n "$s" ] && pass "concierge-api SERVER span \"$s\" is a child of the chat POST span" || fail "no concierge-api SERVER span under the chat POST span"
  a=$(q --arg t "$t" 'map(select(.traceId == $t and .name == "invoke_agent Concierge")) | map("\(.svc)") | join(",")')
  [ -n "$a" ] && pass "trace $t contains invoke_agent Concierge ($a)" || fail "no invoke_agent Concierge span in trace $t"
  for body in "chat message sent" "chat reply complete"; do
    n=$(ql --arg t "$t" --arg b "$body" 'map(select(.svc == "concierge-android" and .traceId == $t and .body == $b)) | length')
    [ "$n" -gt 0 ] && pass "log record \"$body\" in trace $t" || fail "no log record \"$body\" in trace $t"
  done
  fb=$(ql --arg t "$t" 'map(select(.svc == "concierge-android" and .event == "gen_ai.evaluation.result" and .a["gen_ai.evaluation.name"] == "user_feedback" and .traceId == $t)) | last // empty')
  if [ -n "$fb" ]; then
    d=$(jq -r '"label \(.a["gen_ai.evaluation.score.label"]), value \(.a["gen_ai.evaluation.score.value"]), span \(.spanId)"' <<<"$fb")
    pass "gen_ai.evaluation.result user_feedback in trace $t ($d)"
    op=$(jq -r '.a["gen_ai.operation.name"] // ""' <<<"$fb")
    [ -z "$op" ] && pass "the evaluation record sets no gen_ai.operation.name" || fail "the evaluation record sets gen_ai.operation.name $op"
  else
    fail "no gen_ai.evaluation.result with gen_ai.evaluation.name user_feedback in trace $t"
    ql 'map(select(.event == "gen_ai.evaluation.result")) | .[] | "  (seen: trace=\(.traceId) name=\(.a["gen_ai.evaluation.name"]))"'
  fi
fi

echo; echo "== the app's own OTLP exports"
selfspans=$(q "$APPSPANS"' | map(select((.a["url.full"] // "") | test("/otlp/|/v1/(traces|logs|metrics)"))) | length')
[ "$selfspans" -eq 0 ] && pass "no spans for the app's OTLP export requests" || fail "$selfspans spans for OTLP export requests"
if [ -s "$OUT/nginx-access.log" ]; then
  echo "  proxy /otlp/ requests (count, path, status):"
  awk '$7 ~ /^\/otlp\// {print "    " $7, $9}' "$OUT/nginx-access.log" | sort | uniq -c
fi

echo; [ $fails -eq 0 ] && echo "ALL CHECKS PASSED" || echo "$fails CHECK(S) FAILED"
exit $fails
