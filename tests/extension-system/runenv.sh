S=$(mktemp -d "${TMPDIR:-/tmp}/qext-XXXXXX"); mkdir -p "$S/AppData/Roaming" "$S/AppData/Local" "$S/home"
export QSTUDIO_HOME="$S/home" QSTUDIO_DB="$S/home/runs.db" HOME="$S/home" USERPROFILE="$S/home" APPDATA="$S/AppData/Roaming" LOCALAPPDATA="$S/AppData/Local"
