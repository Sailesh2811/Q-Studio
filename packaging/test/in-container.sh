#!/usr/bin/env bash
# Runs inside the test container (no network): install, start, check the API and the window, remove.
set -euo pipefail
DEB="$1"; OUT="$2"
step() { echo "== $*"; }
step "install"
dpkg -i "$DEB" >/dev/null
test -x /opt/Qaulium\ Studio/qaulium-studio
step "start under a virtual display (as a normal user)"
Xvfb :99 -screen 0 1440x900x24 >/dev/null 2>&1 &
sleep 1
start=$(date +%s%3N)
su tester -c 'DISPLAY=:99 /opt/Qaulium\ Studio/qaulium-studio --no-sandbox >/tmp/app.log 2>&1 &'
sleep 1.5
xwd -root -display :99 -silent | convert xwd:- "$OUT/splash.png" || true
port=""
for i in $(seq 1 120); do
  port=$(ps -eo args | grep -oE 'qstudio_api\.desktop --port [0-9]+' | head -1 | awk '{print $3}' || true)
  if [ -n "$port" ] && curl -sf "http://127.0.0.1:$port/api/health" >/dev/null; then break; fi
  sleep 1
done
[ -n "$port" ] || { echo "the server never listened"; cat /tmp/app.log; exit 1; }
ready=$(( $(date +%s%3N) - start ))
echo "server ready on port $port after ${ready} ms"
step "API: local user, no sign-in, no AI, no deploy"
curl -sf "http://127.0.0.1:$port/api/auth/config" | tee "$OUT/auth-config.json"; echo
curl -sf "http://127.0.0.1:$port/api/me" | grep -q '"id":"local"'
for p in /api/v1/assistant/chat /api/v1/aiden/settings /api/v1/instances /api/cli/device; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST "http://127.0.0.1:$port$p"); echo "$p -> $code"
  [ "$code" = 404 ] || [ "$code" = 405 ] || { echo "unexpected $code"; exit 1; }
done
step "a simulation through the installed app (Bell state on MENOS)"
PY="/opt/Qaulium Studio/resources/studio/python/bin/python3"
"$PY" -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(json.dumps({"graph": d["graph"]}))' "/opt/Qaulium Studio/resources/studio/templates/workflows/ghz-state.qstudio.json" > /tmp/run.json
run=$(curl -sf -X POST "http://127.0.0.1:$port/api/runs" -H 'content-type: application/json' --data @/tmp/run.json)
id=$("$PY" -I -c 'import json,sys; print(json.load(sys.stdin)["run_id"])' <<<"$run")
for i in $(seq 1 90); do
  st=$(curl -sf "http://127.0.0.1:$port/api/runs/$id" | "$PY" -I -c 'import json,sys; print(json.load(sys.stdin).get("status"))')
  case "$st" in succeeded|failed|cancelled) break;; esac; sleep 1
done
echo "GHZ run $id: $st"; [ "$st" = succeeded ]
curl -sf "http://127.0.0.1:$port/api/runs/$id" > "$OUT/ghz-run.json"
step "extension data model: MENOS target, an observed compile with pass records, the server log"
curl -sf "http://127.0.0.1:$port/api/v1/targets/backend:menos" | "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); assert d["qtd"]=="qaulium-qtd/v1" and d["source"]["kind"]=="menos", d; print("QTD", d["id"], len(d["instructions"]), "instructions")'
"$PY" -I -c 'import json,sys; d=json.load(open(sys.argv[1])); print(json.dumps({"graph": d["graph"], "target": "backend:menos"}))' "/opt/Qaulium Studio/resources/studio/templates/workflows/ghz-state.qstudio.json" > /tmp/observe.json
curl -sf -X POST "http://127.0.0.1:$port/api/v1/qeg/observe" -H 'content-type: application/json' --data @/tmp/observe.json | "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); st=d["stages"][0]; p=st["compile"]["passes"]; assert d["qeg"]=="qaulium-qeg/v1" and p and st["source_spans"], d; print("QEG", len(p), "passes", [s["node"] for s in st["source_spans"]])'
curl -sf "http://127.0.0.1:$port/api/v1/log" | "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); assert any("ready on" in l["text"] for l in d["lines"]), d; print("server log", len(d["lines"]), "lines")'
step "extensions: an unsigned package is refused outside developer mode; nothing is active"
curl -sf -X POST --data-binary @/hello.qext "http://127.0.0.1:$port/api/v1/extensions/packages" > /tmp/received.json
"$PY" -I -c 'import json,sys; d=json.load(open("/tmp/received.json")); b=d["plan"]["blockers"]; assert any("unsigned" in x for x in b), d["plan"]; print("plan:", b[0])'
handle=$("$PY" -I -c 'import json; print(json.load(open("/tmp/received.json"))["handle"])')
code=$(curl -s -o /tmp/install.json -w '%{http_code}' -X POST -H 'content-type: application/json' -d '{"granted":["workflow.read","compiler.compile"]}' "http://127.0.0.1:$port/api/v1/extensions/packages/$handle/install")
echo "install unsigned -> $code"; [ "$code" = 409 ]
curl -sf "http://127.0.0.1:$port/api/v1/extensions/contributions" | "$PY" -I -c 'import json,sys; d=json.load(sys.stdin); assert d["items"]==[] and d["active"]==[], d; print("contributions: none active")'
step "bundled extensions: listed, installed without a download, and each one answers"
cat > /tmp/bundled.py <<'PYEOF'
import json, sys, time, urllib.request
base = f"http://127.0.0.1:{sys.argv[1]}/api"
def call(path, body=None):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(), headers={"content-type": "application/json"}, method="GET" if body is None else "POST")
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)
doc = call("/v1/extensions/bundled")
rows = doc["extensions"]
assert len(rows) == 7 and all(r["present"] for r in rows), doc
assert [r["id"] for r in rows if r["preselected"]] == ["qaulium.quantum-architect"]
print("bundled:", ", ".join(f"{r['id']} {r['size']:,} B" for r in rows))
graph = json.load(open(sys.argv[2]))["graph"]
wf = {"workflow": {"id": "w1", "name": "GHZ state", "graph": graph}, "target": "sdk:fake_manila"}
first = {"qaulium.quantum-architect": "verdict", "qaulium.compiler-observatory": "pipeline", "qaulium.quantum-profiler": "measure", "qaulium.quantum-debugger": "state",
         "qaulium.reliability-analyzer": "noise", "qaulium.openqasm": "export", "qaulium.tket": "optimise"}
for r in rows:
    call(f"/v1/extensions/bundled/{r['id']}/install", {"granted": [p["name"] for p in r["permissions"]]})
    t = time.time()
    out = call(f"/v1/extensions/{r['id']}/commands/{r['id']}.{first[r['id']]}", {"payload": wf})
    v = out["value"]
    assert v["title"] and v["sections"], out
    print(f"{r['id']}.{first[r['id']]}: {v['title']!r} in {int((time.time() - t) * 1000)} ms")
c = call("/v1/extensions/contributions")
assert len(c["active"]) == 7 and c["unsigned"] == [], c["unsigned"]
print("active:", len(c["active"]), "unsigned:", c["unsigned"])
PYEOF
"$PY" -I /tmp/bundled.py "$port" "/opt/Qaulium Studio/resources/studio/templates/workflows/ghz-state.qstudio.json"
step "window screenshot"
sleep 12
xwd -root -display :99 -silent | convert xwd:- "$OUT/window.png"
step "desktop bridge: present, and no Node in the page"
grep -F "desktop bridge: object undefined undefined" /tmp/app.log || { echo "the bridge check did not pass"; cat /tmp/app.log; exit 1; }
grep -iE "error|traceback" /tmp/app.log | head -5 || true
cp /tmp/app.log "$OUT/app.log"
step "start-up screen: painted, then replaced by the window; the log names both times"
grep -E "start-up screen painted|window shown" /tmp/app.log
grep -q "start-up screen painted" /tmp/app.log && grep -q "window shown" /tmp/app.log
paint=$(grep -oE "start-up screen painted [0-9]+" /tmp/app.log | awk '{print $4}')
echo "first paint: ${paint} ms (budget 1000 ms)"; [ "$paint" -le 1000 ]
grep -c "QAULIUM_STUDIO_STAGE" /home/tester/.config/Qaulium\ Studio/logs/server.log
step "start-up failure: a broken settings file shows the reason, the log and Safe Mode"
pkill -f qaulium-studio || true; sleep 2
cp /home/tester/.config/qaulium-studio/settings.toml /tmp/settings.bak 2>/dev/null || true
mkdir -p /home/tester/.config/qaulium-studio && printf 'QSTUDIO_X = \n' > /home/tester/.config/qaulium-studio/settings.toml && chown -R tester /home/tester/.config
su tester -c 'DISPLAY=:99 /opt/Qaulium\ Studio/qaulium-studio --no-sandbox >/tmp/app-fail.log 2>&1 &'
for i in $(seq 1 60); do grep -q "start-up failed" /tmp/app-fail.log && break; sleep 1; done
grep "start-up failed" /tmp/app-fail.log
sleep 2
xwd -root -display :99 -silent | convert xwd:- "$OUT/splash-failed.png" || true
pkill -f qaulium-studio || true; sleep 2
rm -f /home/tester/.config/qaulium-studio/settings.toml
step "remove and purge"
pkill -f qaulium-studio || true; sleep 2
dpkg --purge qaulium-studio >/dev/null
test ! -e /opt/Qaulium\ Studio
echo PASSED
