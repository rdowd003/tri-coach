# Sourced by sync.sh and notion-poll.sh. Not executable on its own.
#
#   trim_log FILE   once FILE passes 1 MB, keep its last 2000 lines
#
# Run before the script starts appending, so the trim never races its own writes. Limits are
# overridable for tests: TRI_LOG_MAX_BYTES, TRI_LOG_KEEP_LINES.

trim_log() {
    local file="$1"
    local max_bytes="${TRI_LOG_MAX_BYTES:-1048576}"
    local keep_lines="${TRI_LOG_KEEP_LINES:-2000}"
    [[ -f "$file" ]] || return 0
    local size
    size=$(wc -c < "$file" | tr -d ' ')
    (( size > max_bytes )) || return 0
    tail -n "$keep_lines" "$file" > "$file.trim.$$" && mv -f "$file.trim.$$" "$file"
}
