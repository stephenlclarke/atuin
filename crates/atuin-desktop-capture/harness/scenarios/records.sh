# Query and remove only the synthetic records of this private X11 session.
printf 'A lighthouse beside the bay.\n' > "$W/fixture.txt"
capture_start 'apps = ["gedit"]' || return
gedit "$W/fixture.txt" > /dev/null 2>&1 &
for _ in $(seq 60); do
    segment=$(find_segment --app gedit lighthouse)
    [ -n "$segment" ] && break
    sleep 0.5
done
"$ATUIN" desktop-capture stop || return
if [ -z "$segment" ]; then
    echo "FAIL  the editor text was not indexed"
    capture_stop
    return 1
fi
"$PY" "$HARNESS/../tests/check_records.py" "$ATUIN" "$segment" || echo "FAIL  record checks"
capture_stop
