# Reads a page in Chromium whose blanks between words are text nodes between comments, as on
# chatgpt.com. Chromium leaves those blanks out of the text that it reports, and capture puts
# back the ones that the page shows. Spans that touch stay one word.
capture_start 'apps = "all"' || return
if [ -n "${TEST_CHROME:-}" ]; then
    # Use the browser supplied by the Linux runner in this private session.
    gsettings set org.gnome.desktop.interface toolkit-accessibility true || return
    GTK_MODULES=atk-bridge GNOME_ACCESSIBILITY=1 "$TEST_CHROME" \
        --force-renderer-accessibility=complete --disable-gpu --disable-dev-shm-usage \
        --no-first-run --no-sandbox --password-store=basic --user-data-dir="$HOME/browser" \
        "file://$P/blanks.html" > "$W/chrome.log" 2>&1 &
    # Chromium and Google Chrome use different application names on the bus.
    app=
    for _ in $(seq 60); do
        app=$("$ATUIN" desktop-capture log --style json | "$PY" -c '
import json, sys
print(next((row["app"] for row in json.load(sys.stdin)
            if "Blanks between words" in row["title"] and row["snapshots"]), ""))')
        [ -z "$app" ] || break
        sleep 1
    done
else
    chromium_ "file://$P/blanks.html"
    sleep 8
    can_focus && focus chromium
    sleep 3
    app=chromium
fi
segment=$(find_segment --app "$app" Touching spans)
text=$("$ATUIN" desktop-capture show "${segment:-00000000-0000-0000-0000-000000000000}" 2> /dev/null)
capture_stop
records
echo "$text"
echo
shows() {
    local description=$1 expected=$2
    if grep -qxF "$expected" <<< "$text"; then echo "ok    $description"; else echo "FAIL  $description"; fi
}
[ -n "$segment" ] && echo "ok    the page gets a segment" || echo "FAIL  the page gets a segment"
shows "blanks between words and beside a link are read" "Yes! Atuin is an excellent tool."
shows "words that wrap keep their blanks" "Words that wrap across several narrow lines."
shows "the column headings are read" "Feature | Atuin"
shows "a table cell keeps its blank" "Directory filtering | Yes"
shows "touching spans stay one word" \
    "Touching spans stay one word: 0b prefixes, a Bold first letter, and xy."
