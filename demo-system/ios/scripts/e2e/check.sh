#!/usr/bin/env bash
# Checks what the collector of demo-system/android/scripts/e2e/stack.sh wrote after `mac-simulator.sh scenario`
# against the iOS app's telemetry (demo-system/ios/README.md, FakeCo/Telemetry/Telemetry.swift). Prints the evidence
# and one PASS/FAIL line per check; the exit status is the number of failed checks.
#
#   check.sh            read $E2E_DIR/out (default ~/fakeco-e2e/out)
#   check.sh --json     also write the flattened spans and logs to $E2E_DIR/out/{spans,logs}.flat.json
#
# FAKECO_E2E_PERSONAS (default "CUS-0001 OPS-kai") are the people the scenario signs in as, in order.
set -uo pipefail
E2E_DIR=${E2E_DIR:-$HOME/fakeco-e2e}
OUT=$E2E_DIR/out
APP=concierge-ios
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
# One object per log record: service, resource, event name, body, trace and span, time, attributes.
logs=$( { [ -s "$OUT/logs.json" ] && cat "$OUT/logs.json"; } | jq -n "$ATTRS"'[inputs | .resourceLogs[]? | (.resource.attributes | attrs) as $r | .scopeLogs[]?.logRecords[]?
   | {svc: $r["service.name"], res: $r, event: (.eventName // ""), body: (.body.stringValue // ""), severity: (.severityText // ""),
      traceId: (.traceId // ""), spanId: (.spanId // ""), time: ((.timeUnixNano // .observedTimeUnixNano // "0") | tonumber), a: (.attributes | attrs)}] | sort_by(.time)')
if [ "${1:-}" = --json ]; then
  echo "$spans" > "$OUT/spans.flat.json"; echo "$logs" > "$OUT/logs.flat.json"; echo "flattened: $OUT/spans.flat.json $OUT/logs.flat.json"
fi
q() { jq -r "$@" <<<"$spans"; }
ql() { jq -r "$@" <<<"$logs"; }
APPSPANS="map(select(.svc == \"$APP\"))"
APPLOGS="map(select(.svc == \"$APP\"))"

echo "== spans by service"
q 'group_by(.svc) | map("\(length)\t\(.[0].svc)") | .[]'

echo; echo "== $APP resource"
q "$APPSPANS"' | .[0].res // {} | to_entries | map("  \(.key) = \(.value)") | .[]'
n_app=$(q "$APPSPANS | length"); n_logs=$(ql "$APPLOGS | length")
[ "$n_app" -gt 0 ] && pass "resource service.name $APP: $n_app spans, $n_logs log records" || fail "no span with resource service.name $APP"
for kv in service.namespace=fakeco-securities os.name=iOS; do
  k=${kv%%=*}; want=${kv#*=}
  got=$(q --arg k "$k" "$APPSPANS"' | .[0].res[$k] // ""')
  [ "$got" = "$want" ] && pass "$k $want" || fail "$k is '$got', want $want"
done
for k in service.version os.version device.model.identifier device.id; do
  got=$(q --arg k "$k" "$APPSPANS"' | .[0].res[$k] // ""')
  [ -n "$got" ] && pass "$k $got" || fail "no resource attribute $k"
done
lres=$(ql "$APPLOGS"' | map(.res["service.name"] + "/" + (.res["service.version"] // "")) | unique | join(", ")')
[ "$n_logs" -gt 0 ] && pass "log records carry the same resource ($lres)" || fail "no log records from $APP"

echo; echo "== $APP span names (count, name, app.screen.name or start.type, scope)"
q "$APPSPANS"' | group_by([.name, (.a["start.type"] // .a["app.screen.name"] // "")])
  | map("  \(length)\t\(.[0].name)\t\(.[0].a["start.type"] // .[0].a["app.screen.name"] // "")\t\(.[0].scope)") | .[]'
for t in cold warm; do
  n=$(q --arg t $t "$APPSPANS"' | map(select(.name == "AppStart" and .a["start.type"] == $t)) | length')
  d=$(q --arg t $t "$APPSPANS"' | map(select(.name == "AppStart" and .a["start.type"] == $t) | "\((.end - .start) / 1e6 | floor) ms") | join(", ")')
  [ "$n" -gt 0 ] && pass "AppStart start.type $t: $n ($d)" || fail "no AppStart span with start.type $t"
done
for s in SignInScreen CustomerHomeScreen ChatScreen StaffHomeScreen; do
  n=$(q --arg s $s "$APPSPANS"' | map(select(.name == "Appeared" and .kind == 1 and .a["app.screen.name"] == $s)) | length')
  [ "$n" -gt 0 ] && pass "Appeared span with app.screen.name $s: $n" || fail "no Appeared span with app.screen.name $s"
done

echo; echo "== $APP log records (count, event or body, ios.app.state)"
ql "$APPLOGS"' | group_by(.event + "|" + .body + "|" + (.a["ios.app.state"] // "")) | map("  \(length)\t\(.[0].event)\t\(.[0].body[0:60])\t\(.[0].a["ios.app.state"] // "")") | .[]'
n=$(ql "$APPLOGS"' | map(select(.event == "session.start" and (.a["session.id"] // "") != "")) | length')
[ "$n" -gt 0 ] && pass "session.start event with session.id: $n" || fail "no session.start event with session.id"
for st in active inactive background foreground; do
  n=$(ql --arg s $st "$APPLOGS"' | map(select(.event == "device.app.lifecycle" and .a["ios.app.state"] == $s)) | length')
  [ "$n" -gt 0 ] && pass "device.app.lifecycle ios.app.state $st: $n" || fail "no device.app.lifecycle event with ios.app.state $st"
done
order=$(ql "$APPLOGS"' | map(select(.event == "device.app.lifecycle") | .a["ios.app.state"]) | join(" ")')
echo "  lifecycle order: $order"
[[ " $order " == *" background foreground active "* ]] && pass "background, foreground, active in order" \
  || fail "no background -> foreground -> active sequence in the lifecycle events"
sids=$(jq -rn --argjson s "$(q "$APPSPANS")" --argjson l "$(ql "$APPLOGS")" '$s + $l | map(.a["session.id"] // "-") | unique | join(", ")')
nos=$(jq -rn --argjson s "$(q "$APPSPANS")" --argjson l "$(ql "$APPLOGS")" '[$s[] | select((.a["session.id"] // "") == "") | .name] + [$l[] | select((.a["session.id"] // "") == "") | (.event + .body)] | join(", ")')
echo "  session.id values on $APP spans and log records: $sids"
[ -z "$nos" ] && pass "every $APP span and log record has session.id" || fail "without session.id: $nos"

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

echo; echo "== persona attributes on the spans and log records of each signed-in period"
# A period starts when POST /api/login (and a GET /api/me right after it, if any) has ended and ends at the next sign-in.
# Every span and log record from its start up to the last one that carries the person must carry the person, role and
# session.id; the ones after that are the sign-out (Switch person) and are listed but not checked.
count=$(jq length <<<"$logins")
for i in $(seq 0 $((count - 1))); do
  l=$(jq -c ".[$i]" <<<"$logins"); next=$(jq -r "(.[$((i + 1))].start // 1e30)" <<<"$logins")
  who=$(jq -r .who <<<"$l"); role=$(jq -r .role <<<"$l"); key=$(jq -r .key <<<"$l")
  ref=$(q --argjson l "$l" "$APPSPANS"' | [$l.end] + map(select(.kind == 3 and ((.a["url.full"] // "") | endswith("/api/me")) and .start >= $l.end and .start < $l.end + 5e9) | .end) | max')
  ok='(.a["session.id"] // "") != "" and .a["app.persona.role"] == $role and .a[$key] == $who'
  echo "  $who ($role, $key):"
  for kind in spans logs; do
    if [ $kind = spans ]; then
      period=$(q --argjson r "$ref" --argjson n "$next" "$APPSPANS | map(select(.start > \$r and .start < \$n) | . + {t: .start, what: .name})")
    else
      period=$(ql --argjson r "$ref" --argjson n "$next" "$APPLOGS | map(select(.time > \$r and .time < \$n)) | map(. + {t: .time, what: (if .event != \"\" then .event else .body[0:40] end)})")
    fi
    last=$(jq --arg who "$who" --arg role "$role" --arg key "$key" "[.[] | select($ok) | .t] | max // 0" <<<"$period")
    inside=$(jq --argjson last "$last" 'map(select(.t <= $last))' <<<"$period")
    jq -r --arg k $kind 'group_by(.what) | map("    \($k)\t\(length)\t\(.[0].what)\tsession.id=\(map(.a["session.id"] // "-") | unique | join("|"))\trole=\(map(.a["app.persona.role"] // "-") | unique | join("|"))\tid=\(map(.a["app.customer.id"] // .a["app.staff.id"] // "-") | unique | join("|"))") | .[]' <<<"$inside"
    tail=$(jq -r --argjson last "$last" 'map(select(.t > $last) | "\(.what) \(.a["app.screen.name"] // .a["url.full"] // "")") | join("; ")' <<<"$period")
    [ -n "$tail" ] && echo "    (after the last $kind with $who, not checked: $tail)"
    n_in=$(jq length <<<"$inside")
    bad=$(jq -r --arg who "$who" --arg role "$role" --arg key "$key" "[.[] | select(($ok) | not) | .what] | group_by(.) | map(\"\(.[0]) x\(length)\") | join(\", \")" <<<"$inside")
    if [ "$n_in" -eq 0 ]; then fail "no $APP $kind carry $key $who after sign-in"
    elif [ -z "$bad" ]; then pass "all $n_in $kind signed in as $who have session.id, app.persona.role $role, $key $who"
    else fail "$kind signed in as $who without session.id or persona: $bad"; fi
  done
done
for who in "${PERSONAS[@]}"; do
  n=$(ql --arg w "$who" "$APPLOGS"' | map(select(.event == "app.sign_in" and (.a["app.customer.id"] == $w or .a["app.staff.id"] == $w))) | length')
  r=$(ql --arg w "$who" "$APPLOGS"' | map(select(.event == "app.sign_in" and (.a["app.customer.id"] == $w or .a["app.staff.id"] == $w)) | .a["app.persona.role"] // "-") | unique | join(",")')
  [ "$n" -gt 0 ] && pass "app.sign_in event with $who (app.persona.role $r): $n" || fail "no app.sign_in event carrying $who"
done

echo; echo "== Concierge chat: chip send, backend agent, log records, thumbs up"
chat=$(q "$APPSPANS"' | map(select(.kind == 3 and .name == "POST" and ((.a["url.full"] // "") | endswith("/api/chat")) and .a["app.chat.chip"] == true)) | last // empty')
if [ -z "$chat" ]; then
  fail "no CLIENT span POST .../api/chat with app.chat.chip=true"
else
  t=$(jq -r .traceId <<<"$chat"); c=$(jq -r .spanId <<<"$chat")
  jq -r '"  client: POST trace=\(.traceId) span=\(.spanId) status=\(.a["http.response.status_code"]) app.chat.chip=\(.a["app.chat.chip"]) customer=\(.a["app.customer.id"] // "-") screen=\(.a["app.screen.name"] // "-") \((.end - .start) / 1e6 | floor) ms"' <<<"$chat"
  pass "POST /api/chat with app.chat.chip=true (trace $t)"
  bysvc=$(q --arg t "$t" 'map(select(.traceId == $t)) | group_by(.svc) | map("\(.[0].svc) \(length)") | join(", ")')
  echo "  spans in the trace by service: $bysvc"
  s=$(q --arg t "$t" --arg c "$c" 'map(select(.svc == "concierge-api" and .kind == 2 and .traceId == $t and .parent == $c)) | first | .name // empty')
  [ -n "$s" ] && pass "concierge-api SERVER span \"$s\" is a child of the chat POST span" || fail "no concierge-api SERVER span under the chat POST span"
  a=$(q --arg t "$t" 'map(select(.traceId == $t and .name == "invoke_agent Concierge")) | map("\(.svc)") | join(",")')
  [ -n "$a" ] && pass "trace $t contains invoke_agent Concierge ($a)" || fail "no invoke_agent Concierge span in trace $t"
  for body in "chat message sent" "chat reply complete"; do
    n=$(ql --arg t "$t" --arg b "$body" "$APPLOGS"' | map(select(.traceId == $t and .body == $b)) | length')
    [ "$n" -gt 0 ] && pass "log record \"$body\" in trace $t" || fail "no log record \"$body\" in trace $t"
  done
  fb=$(ql --arg t "$t" "$APPLOGS"' | map(select(.event == "gen_ai.evaluation.result" and .a["gen_ai.evaluation.name"] == "user_feedback" and .traceId == $t)) | last // empty')
  if [ -n "$fb" ]; then
    d=$(jq -r '"label \(.a["gen_ai.evaluation.score.label"]), value \(.a["gen_ai.evaluation.score.value"]), span \(.spanId)"' <<<"$fb")
    pass "gen_ai.evaluation.result user_feedback in trace $t ($d)"
    lab=$(jq -r '.a["gen_ai.evaluation.score.label"] // ""' <<<"$fb")
    [ "$lab" = up ] && pass "the evaluation record is a thumbs up" || fail "the evaluation record's label is '$lab', want up"
  else
    fail "no gen_ai.evaluation.result with gen_ai.evaluation.name user_feedback in trace $t"
    ql 'map(select(.event == "gen_ai.evaluation.result")) | .[] | "  (seen: trace=\(.traceId) name=\(.a["gen_ai.evaluation.name"]))"'
  fi
fi
ops=$(ql "$APPLOGS"' | map(select(.event == "gen_ai.evaluation.result" and .a["gen_ai.operation.name"] != null) | .a["gen_ai.operation.name"]) | join(",")')
nev=$(ql "$APPLOGS"' | map(select(.event == "gen_ai.evaluation.result")) | length')
if [ "$nev" -eq 0 ]; then fail "no gen_ai.evaluation.result records to check for gen_ai.operation.name"
elif [ -z "$ops" ]; then pass "no gen_ai.evaluation.result record sets gen_ai.operation.name ($nev records)"
else fail "gen_ai.evaluation.result records set gen_ai.operation.name: $ops"; fi

echo; echo "== the app's own OTLP exports"
selfspans=$(q "$APPSPANS"' | map(select((.a["url.full"] // "") | test("/otlp/|/v1/(traces|logs|metrics)"))) | length')
[ "$selfspans" -eq 0 ] && pass "no spans for the app's OTLP export requests" || fail "$selfspans spans for OTLP export requests"
if [ -s "$OUT/nginx-access.log" ]; then
  echo "  proxy /otlp/ requests (count, path, status):"
  awk '$7 ~ /^\/otlp\// {print "    " $7, $9}' "$OUT/nginx-access.log" | sort | uniq -c
fi

echo; [ $fails -eq 0 ] && echo "ALL CHECKS PASSED" || echo "$fails CHECK(S) FAILED"
exit $fails
