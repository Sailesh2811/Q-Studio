#!/usr/bin/env bash
# Inside the container (no network): install N, update to N+1 through the running app, restart, check.
set -euo pipefail
N="$1"; N1="$2"
step() { echo "== $*"; }
APP="/opt/Qaulium Studio/qaulium-studio"
PY="/opt/Qaulium Studio/resources/studio/python/bin/python3"
step "install $N"
dpkg -i /n.deb >/dev/null
step "a registry on this computer (the only address the app may use besides https and file)"
(cd /registry && "$PY" -m http.server 8765 --bind 127.0.0.1 >/tmp/registry.log 2>&1 &)
mkdir -p /root/.config/qaulium-studio
printf '[network]\nupdate_url = "http://127.0.0.1:8765/"\n' > /root/.config/qaulium-studio/settings.toml
Xvfb :99 -screen 0 1440x900x24 >/dev/null 2>&1 &
start_app() {
  DISPLAY=:99 "$APP" --no-sandbox >/tmp/app-$1.log 2>&1 &
  for i in $(seq 1 120); do
    port=$(ps -eo args | grep -oE 'qstudio_api\.desktop --port [0-9]+' | head -1 | awk '{print $3}' || true)
    if [ -n "$port" ] && curl -sf "http://127.0.0.1:$port/api/health" >/dev/null; then echo "$port"; return; fi
    sleep 1
  done
  echo "the app did not start"; cat /tmp/app-$1.log; exit 1
}
j() { "$PY" -I -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
port=$(start_app n)
step "data made with $N"
curl -sf "http://127.0.0.1:$port/api/v1/about" | j 'd["version"]'
"$PY" -I -c 'import json; d=json.load(open("/opt/Qaulium Studio/resources/studio/templates/workflows/ghz-state.qstudio.json")); print(json.dumps({"graph": d["graph"]}))' > /tmp/run.json
run=$(curl -sf -X POST "http://127.0.0.1:$port/api/runs" -H 'content-type: application/json' --data @/tmp/run.json | j 'd["run_id"]')
for i in $(seq 1 90); do st=$(curl -sf "http://127.0.0.1:$port/api/runs/$run" | j 'd["status"]'); [ "$st" = succeeded ] && break; sleep 1; done
echo "run $run: $st"; [ "$st" = succeeded ]
step "an extension from the registry (signed by the key this build trusts)"
h=$(curl -sf -X POST -H 'content-type: application/json' -d '{"id":"qaulium.profiler"}' "http://127.0.0.1:$port/api/v1/registry/fetch" | j 'd["handle"]')
curl -sf -X POST -H 'content-type: application/json' -d '{"granted":["workflow.read","compiler.compile","runs.read","engine.run"]}' "http://127.0.0.1:$port/api/v1/extensions/packages/$h/install" | j '"installed", d["id"], d["state"]["version"], "signed" if d["state"]["signed_by"] else "UNSIGNED"'
step "the running app finds $N1"
curl -sf -X POST "http://127.0.0.1:$port/api/v1/updates/check" | j '"studio", d["studio"]["version"], "newer" if d["studio"]["newer"] else "NOT NEWER", d["errors"]'
step "download (verified against the signed manifest), then install through the app"
curl -sf -X POST "http://127.0.0.1:$port/api/v1/updates/download" >/dev/null
for i in $(seq 1 120); do s=$(curl -sf "http://127.0.0.1:$port/api/v1/updates" | j 'd["progress"].get("state")'); [ "$s" = verified ] || [ "$s" = failed ] && break; sleep 1; done
echo "download: $s"; [ "$s" = verified ]
curl -sf -X POST "http://127.0.0.1:$port/api/v1/updates/install" | j '"install:", d["installed"], d["reason"]'
dpkg-query -W -f='package now ${Version}\n' qaulium-studio
step "restart"
pkill -f "qaulium-studio" || true; sleep 3
port=$(start_app n1)
v=$(curl -sf "http://127.0.0.1:$port/api/v1/about" | j 'd["version"]'); echo "running $v"; [ "$v" = "$N1" ]
step "the data survived"
curl -sf "http://127.0.0.1:$port/api/runs/$run" | j '"run", d["id"], d["status"]'
curl -sf "http://127.0.0.1:$port/api/v1/extensions" | j '"extensions", [(e["id"], e["version"]) for e in d["extensions"]]'
curl -sf "http://127.0.0.1:$port/api/v1/extensions/contributions" | j '"active", d["active"]'
curl -sf "http://127.0.0.1:$port/api/v1/updates/check" -X POST | j '"after update: newer available?", d["studio"]["newer"]'
cp /tmp/app-n1.log /out/app.log
echo PASSED
