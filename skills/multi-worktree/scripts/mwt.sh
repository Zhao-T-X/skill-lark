#!/bin/sh
# mwt.sh — multi-worktree CLI. POSIX sh + git + sqlite3, no Python.
set -u

DB_NAME=".multi-worktree.db"
CONFIG_KEY="multi-worktree.root"
SEP=$(printf '\037')

SCHEMA="CREATE TABLE IF NOT EXISTS services(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  path TEXT UNIQUE NOT NULL, default_branch TEXT,
  registered_at TEXT);
CREATE TABLE IF NOT EXISTS requests(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  created_at TEXT, archived_at TEXT);
CREATE TABLE IF NOT EXISTS relations(
  request_id INTEGER NOT NULL, service_id INTEGER NOT NULL,
  branch TEXT NOT NULL, worktree_path TEXT NOT NULL,
  created_at TEXT, removed_at TEXT,
  PRIMARY KEY(request_id, service_id));
CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);"

die() { printf 'error: %s\n' "$*" >&2; exit 1; }
warn() { printf 'warning: %s\n' "$*" >&2; }
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }
expand() {
  case "$1" in
    "~") printf '%s\n' "$HOME" ;;
    "~/"*) printf '%s\n' "$HOME/${1#\~/}" ;;
    *) printf '%s\n' "$1" ;;
  esac
}
canon() { (cd "$1" 2>/dev/null && pwd -P) || printf '%s\n' "$1"; }
sqlq() { printf '%s' "$1" | sed "s/'/''/g"; }
dbq() { sqlite3 -cmd ".timeout 5000" -noheader -separator "$SEP" "$1" "$2"; }
dbe() { sqlite3 -cmd ".timeout 5000" "$1" "$2"; }

valid_name() {
  case "$1" in
    [A-Za-z0-9]*) ;;
    *) return 1 ;;
  esac
  case "$1" in
    *[!A-Za-z0-9._-]*) return 1 ;;
    *..*) return 1 ;;
  esac
  return 0
}

render_branch() {
  printf '%s' "$1" | sed "s/{req}/$2/g"
}

valid_template() {
  case "$1" in
    *"{req}"*) ;;
    *) return 1 ;;
  esac
  git check-ref-format --branch "$(render_branch "$1" x)" >/dev/null 2>&1
}

probe_default_branch() {
  repo=$1
  out=$(git -C "$repo" symbolic-ref refs/remotes/origin/HEAD 2>/dev/null || true)
  if [ -n "$out" ]; then
    printf '%s\n' "$out" | sed 's#^refs/remotes/origin/##; s#^origin/##'
    return 0
  fi
  out=$(git -C "$repo" symbolic-ref --short HEAD 2>/dev/null || true)
  if [ -n "$out" ]; then
    printf '%s\n' "$out"
    return 0
  fi
  printf 'main\n'
}

repo_ok() { [ -d "$1" ] && [ -e "$1/.git" ]; }

load_root() {
  ROOT=$(git config --global --get "$CONFIG_KEY" 2>/dev/null || true)
  [ -n "$ROOT" ] || die "workspace root not configured; run init first (or set git config $CONFIG_KEY)"
  [ -d "$ROOT" ] || die "workspace root not found: $ROOT; recreate it or re-run init"
}

require_db() {
  [ -f "$ROOT/$DB_NAME" ] || die "workspace not initialized or database missing: $ROOT/$DB_NAME; run init"
}

insert_service() {
  db=$1; name=$2; repo=$3
  branch=$(probe_default_branch "$repo")
  dbe "$db" "INSERT OR IGNORE INTO services(name,path,default_branch,registered_at)
    VALUES('$(sqlq "$name")','$(sqlq "$repo")','$(sqlq "$branch")','$(now)');"
}

scan_repos() {
  root=$1
  find "$root" \( -name node_modules -o -name .git \) -prune -o -type d -print 2>/dev/null > "$WORK_TMP/all"
  : > "$WORK_TMP/repos"
  while IFS= read -r d; do
    [ -e "$d/.git" ] && printf '%s\n' "$d" >> "$WORK_TMP/repos"
  done < "$WORK_TMP/all"
  sort "$WORK_TMP/repos" > "$WORK_TMP/repos.sorted"
  last=""
  while IFS= read -r r; do
    if [ -n "$last" ]; then
      case "$r" in
        "$last"/*) continue ;;
      esac
    fi
    last=$r
    printf '%s\n' "$r"
  done < "$WORK_TMP/repos.sorted"
}

usage() {
  cat <<'EOF'
mwt.sh — multi-worktree CLI (git + sqlite3)

  init --workspace-root DIR --code-root DIR [--code-root DIR ...] \
       --branch-template TMPL [--force]
  register --name NAME --path REPO
  list
  start REQ --services a,b,c
  archive REQ [--force]
  restore REQ
  status [REQ]
EOF
}

cmd_init() {
  ws=""; template=""; force=0
  : > "$WORK_TMP/roots"
  while [ $# -gt 0 ]; do
    case "$1" in
      --workspace-root) [ $# -ge 2 ] || die "missing value for $1"; ws=$(expand "$2"); shift 2 ;;
      --code-root) [ $# -ge 2 ] || die "missing value for $1"; expand "$2" >> "$WORK_TMP/roots"; shift 2 ;;
      --branch-template) [ $# -ge 2 ] || die "missing value for $1"; template=$2; shift 2 ;;
      --force) force=1; shift ;;
      *) die "unknown init option: $1" ;;
    esac
  done
  [ -n "$ws" ] || die "init requires --workspace-root"
  [ -n "$template" ] || die "init requires --branch-template"
  [ -s "$WORK_TMP/roots" ] || die "init requires at least one --code-root"
  valid_template "$template" || die "invalid branch template '$template' (must contain {req} and be a valid git ref)"
  while IFS= read -r cr; do
    [ -d "$cr" ] || die "code root is not an existing directory: $cr"
  done < "$WORK_TMP/roots"

  mkdir -p "$ws" || die "cannot create workspace root: $ws"
  ws=$(canon "$ws")
  old=$(git config --global --get "$CONFIG_KEY" 2>/dev/null || true)
  if [ -n "$old" ] && [ "$force" -eq 0 ] && [ "$(canon "$old")" != "$ws" ] && [ -f "$old/$DB_NAME" ]; then
    n=$(dbq "$old/$DB_NAME" "SELECT (SELECT count(*) FROM services)+(SELECT count(*) FROM requests);")
    if [ "${n:-0}" -gt 0 ]; then
      die "git config $CONFIG_KEY already points at a populated database in $old; use --force to re-point (the old database is kept but abandoned)"
    fi
  fi
  git config --global "$CONFIG_KEY" "$ws" || die "cannot write git config $CONFIG_KEY"

  db="$ws/$DB_NAME"
  dbe "$db" "$SCHEMA"
  dbe "$db" "INSERT INTO config(key,value) VALUES('branch_template','$(sqlq "$template")')
    ON CONFLICT(key) DO UPDATE SET value=excluded.value;"

  : > "$WORK_TMP/found"
  while IFS= read -r cr; do
    scan_repos "$cr" >> "$WORK_TMP/found"
  done < "$WORK_TMP/roots"
  sort -u "$WORK_TMP/found" > "$WORK_TMP/found.sorted"

  : > "$WORK_TMP/map"
  invalid=""
  collisions=""
  while IFS= read -r repo; do
    name=$(basename "$repo")
    if ! valid_name "$name"; then
      invalid="$invalid
  $name: $repo"
      continue
    fi
    prev=$(awk -F "$SEP" -v n="$name" '$1==n {print $2}' "$WORK_TMP/map")
    if [ -n "$prev" ] && [ "$prev" != "$repo" ]; then
      collisions="$collisions
  $name: $prev and $repo"
      continue
    fi
    printf '%s%s%s\n' "$name" "$SEP" "$repo" >> "$WORK_TMP/map"
  done < "$WORK_TMP/found.sorted"

  if [ -n "$invalid" ]; then
    printf 'error: invalid service name(s):%s\n' "$invalid" >&2
    printf 'init wrote git config and database; register them manually:\n  mwt.sh register --name <english-name> --path <repo>\n' >&2
    exit 1
  fi
  if [ -n "$collisions" ]; then
    printf 'error: duplicate service name(s):%s\n' "$collisions" >&2
    printf 'register colliding repos manually with unique names, then re-run init excluding them\n' >&2
    exit 1
  fi

  count=0
  while IFS="$SEP" read -r name repo; do
    insert_service "$db" "$name" "$repo"
    count=$((count + 1))
  done < "$WORK_TMP/map"
  if [ "$count" -eq 0 ]; then
    warn "no git repos found under the given code roots; register repos with 'mwt.sh register --name <n> --path <p>'"
  fi
  return 0
}

cmd_register() {
  name=""; repo=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --name) [ $# -ge 2 ] || die "missing value for $1"; name=$2; shift 2 ;;
      --path) [ $# -ge 2 ] || die "missing value for $1"; repo=$(expand "$2"); shift 2 ;;
      *) die "unknown register option: $1" ;;
    esac
  done
  [ -n "$name" ] && [ -n "$repo" ] || die "register requires --name and --path"
  valid_name "$name" || die "invalid service name '$name' (use english/digits, no path separators)"
  repo_ok "$repo" || die "not a git repo: $repo"
  load_root
  db="$ROOT/$DB_NAME"
  [ -f "$db" ] || dbe "$db" "$SCHEMA"
  [ -n "$(dbq "$db" "SELECT 1 FROM services WHERE name='$(sqlq "$name")';")" ] && die "service name already registered: $name"
  owner=$(dbq "$db" "SELECT name FROM services WHERE path='$(sqlq "$repo")';")
  [ -n "$owner" ] && die "path already registered as $owner: $repo"
  insert_service "$db" "$name" "$repo"
  printf 'registered: %s\t%s\n' "$name" "$repo"
}

cmd_list() {
  load_root
  require_db
  db="$ROOT/$DB_NAME"
  dbq "$db" "SELECT name,path,default_branch FROM services ORDER BY name;" > "$WORK_TMP/list"
  while IFS="$SEP" read -r name path branch; do
    if repo_ok "$path"; then exists=yes; else exists=missing; fi
    printf '%s\t%s\t%s\t%s\n' "$name" "$path" "$branch" "$exists"
  done < "$WORK_TMP/list"
}

cmd_start() {
  req=""; services=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --services) [ $# -ge 2 ] || die "missing value for $1"; services=$2; shift 2 ;;
      -*) die "unknown start option: $1" ;;
      *) [ -z "$req" ] || die "start takes exactly one requirement name"; req=$1; shift ;;
    esac
  done
  [ -n "$req" ] || die "start requires a requirement name"
  valid_name "$req" || die "invalid requirement name '$req' (use english/digits, no path separators)"
  load_root
  require_db
  db="$ROOT/$DB_NAME"

  status=$(dbq "$db" "SELECT status FROM requests WHERE name='$(sqlq "$req")';")
  [ "$status" = "archived" ] && die "request '$req' is archived; use 'mwt.sh restore $req'"
  [ -n "$services" ] || die "--services must name at least one service"

  : > "$WORK_TMP/wanted"
  oldIFS=$IFS
  IFS=','
  for s in $services; do
    IFS=$oldIFS
    s=$(printf '%s' "$s" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
    [ -n "$s" ] || continue
    grep -qxF "$s" "$WORK_TMP/wanted" || printf '%s\n' "$s" >> "$WORK_TMP/wanted"
  done
  IFS=$oldIFS
  [ -s "$WORK_TMP/wanted" ] || die "--services must name at least one service"

  unknown=""
  while IFS= read -r s; do
    [ -n "$(dbq "$db" "SELECT 1 FROM services WHERE name='$(sqlq "$s")';")" ] || unknown="$unknown $s"
  done < "$WORK_TMP/wanted"
  if [ -n "$unknown" ]; then
    known=$(dbq "$db" "SELECT name FROM services ORDER BY name;" | tr '\n' ' ')
    die "unknown service(s):$unknown
known: ${known:- (none)}
register with: mwt.sh register --name <name> --path <repo>"
  fi

  template=$(dbq "$db" "SELECT value FROM config WHERE key='branch_template';")
  [ -n "$template" ] || die "branch template not configured; run init first"
  branch=$(render_branch "$template" "$req")

  dbe "$db" "INSERT OR IGNORE INTO requests(name,status,created_at) VALUES('$(sqlq "$req")','active','$(now)');"
  rid=$(dbq "$db" "SELECT id FROM requests WHERE name='$(sqlq "$req")';")

  reqdir="$ROOT/$req"
  if [ -e "$reqdir" ] && [ ! -d "$reqdir" ]; then
    die "request path exists but is not a directory: $reqdir"
  fi
  mkdir -p "$reqdir" || die "cannot create request directory: $reqdir"

  failures=0
  while IFS= read -r s; do
    row=$(dbq "$db" "SELECT id,path FROM services WHERE name='$(sqlq "$s")';")
    sid=${row%%"$SEP"*}
    repo=${row#*"$SEP"}
    wt="$reqdir/$s"
    rel=$(dbq "$db" "SELECT branch,worktree_path FROM relations WHERE request_id=$rid AND service_id=$sid;")
    if [ -z "$rel" ]; then
      if [ -e "$wt" ]; then
        printf 'error: worktree path exists but is not registered for this request: %s\n' "$wt" >&2
        failures=$((failures + 1)); continue
      fi
      if git -C "$repo" rev-parse --verify --quiet "refs/heads/$branch" >/dev/null 2>&1; then
        printf 'error: branch %s already exists in %s but is not registered to this request; refusing to reuse it\n' "$branch" "$repo" >&2
        failures=$((failures + 1)); continue
      fi
      base=$(probe_default_branch "$repo")
      if git -C "$repo" worktree add -b "$branch" "$wt" "$base" >/dev/null 2>"$WORK_TMP/err"; then
        dbe "$db" "INSERT OR IGNORE INTO relations(request_id,service_id,branch,worktree_path,created_at)
          VALUES($rid,$sid,'$(sqlq "$branch")','$(sqlq "$wt")','$(now)');"
      else
        # A concurrent run may have created the same request/service already.
        rel_now=$(dbq "$db" "SELECT branch,worktree_path FROM relations WHERE request_id=$rid AND service_id=$sid;")
        if [ -n "$rel_now" ]; then
          branch=${rel_now%%"$SEP"*}
          wt=${rel_now#*"$SEP"}
        elif [ -d "$wt" ] && [ "$(git -C "$wt" symbolic-ref --short HEAD 2>/dev/null)" = "$branch" ]; then
          # A concurrent run created the same worktree first; adopt it.
          dbe "$db" "INSERT OR IGNORE INTO relations(request_id,service_id,branch,worktree_path,created_at)
            VALUES($rid,$sid,'$(sqlq "$branch")','$(sqlq "$wt")','$(now)');"
        elif git -C "$repo" rev-parse --verify --quiet "refs/heads/$branch" >/dev/null 2>&1 \
             && git -C "$repo" worktree add "$wt" "$branch" >/dev/null 2>"$WORK_TMP/err"; then
          dbe "$db" "INSERT OR IGNORE INTO relations(request_id,service_id,branch,worktree_path,created_at)
            VALUES($rid,$sid,'$(sqlq "$branch")','$(sqlq "$wt")','$(now)');"
        else
          printf 'error: worktree add failed for %s: %s\n' "$s" "$(cat "$WORK_TMP/err")" >&2
          failures=$((failures + 1)); continue
        fi
      fi
    else
      branch=${rel%%"$SEP"*}
      wt=${rel#*"$SEP"}
      if [ ! -d "$wt" ]; then
        if ! git -C "$repo" worktree add "$wt" "$branch" >/dev/null 2>"$WORK_TMP/err"; then
          printf 'error: worktree add failed for %s: %s\n' "$s" "$(cat "$WORK_TMP/err")" >&2
          failures=$((failures + 1)); continue
        fi
      fi
    fi
    printf '%s\t%s\t%s\n' "$s" "$branch" "$wt"
  done < "$WORK_TMP/wanted"

  printf 'request dir: %s\n' "$reqdir"
  [ "$failures" -eq 0 ]
}

cmd_archive() {
  req=""; force=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --force) force=1; shift ;;
      -*) die "unknown archive option: $1" ;;
      *) [ -z "$req" ] || die "archive takes exactly one requirement name"; req=$1; shift ;;
    esac
  done
  [ -n "$req" ] || die "archive requires a requirement name"
  load_root
  require_db
  db="$ROOT/$DB_NAME"
  rid=$(dbq "$db" "SELECT id FROM requests WHERE name='$(sqlq "$req")';")
  [ -n "$rid" ] || die "unknown request: $req"
  dbq "$db" "SELECT r.service_id,r.branch,r.worktree_path,s.name,s.path
    FROM relations r JOIN services s ON s.id=r.service_id
    WHERE r.request_id=$rid AND r.removed_at IS NULL;" > "$WORK_TMP/rows"
  [ -s "$WORK_TMP/rows" ] || die "request '$req' has no active relations"

  failures=0
  ts=$(now)
  while IFS="$SEP" read -r sid rbranch rwt svc srepo; do
    if [ ! -e "$rwt" ]; then
      printf '%s\tmissing\tnothing to remove\n' "$svc"
    elif [ ! -d "$rwt" ]; then
      printf 'error: %s: path is not a directory: %s\n' "$svc" "$rwt" >&2
      failures=$((failures + 1)); continue
    elif [ -n "$(git -C "$rwt" status --porcelain 2>/dev/null)" ] && [ "$force" -eq 0 ]; then
      printf "error: worktree for '%s' has uncommitted changes; use --force to archive anyway\n" "$svc" >&2
      failures=$((failures + 1)); continue
    else
      if [ -n "$(git -C "$rwt" status --porcelain 2>/dev/null)" ]; then
        quarantine="$ROOT/$req/untracked-$svc"
        git -C "$rwt" ls-files --others --exclude-standard > "$WORK_TMP/untracked"
        while IFS= read -r relp; do
          [ -n "$relp" ] || continue
          src="$rwt/$relp"
          dst="$quarantine/$relp"
          if [ -e "$dst" ]; then
            dir=$(dirname "$dst"); base=$(basename "$dst")
            stem=$base; suffix=""
            case "$base" in
              *.*) stem=${base%.*}; suffix=".${base##*.}" ;;
            esac
            i=1
            while [ -e "$dir/$stem.$i$suffix" ]; do i=$((i + 1)); done
            dst="$dir/$stem.$i$suffix"
          fi
          mkdir -p "$(dirname "$dst")"
          if mv "$src" "$dst"; then
            printf 'quarantined: %s\t%s -> %s\n' "$svc" "$relp" "$dst"
          else
            printf 'error: cannot quarantine %s\n' "$src" >&2
            failures=$((failures + 1))
          fi
        done < "$WORK_TMP/untracked"
        if ! git -C "$srepo" worktree remove --force "$rwt" >/dev/null 2>"$WORK_TMP/err"; then
          printf 'error: worktree remove failed for %s: %s\n' "$svc" "$(cat "$WORK_TMP/err")" >&2
          failures=$((failures + 1)); continue
        fi
        printf '%s\tarchived\t%s\n' "$svc" "$rwt"
      else
        if ! git -C "$srepo" worktree remove "$rwt" >/dev/null 2>"$WORK_TMP/err"; then
          printf 'error: worktree remove failed for %s: %s\n' "$svc" "$(cat "$WORK_TMP/err")" >&2
          failures=$((failures + 1)); continue
        fi
        printf '%s\tarchived\t%s\n' "$svc" "$rwt"
      fi
    fi
    dbe "$db" "UPDATE relations SET removed_at='$ts' WHERE request_id=$rid AND service_id=$sid;"
  done < "$WORK_TMP/rows"

  [ "$failures" -eq 0 ] || return 1
  dbe "$db" "UPDATE requests SET status='archived',archived_at='$ts' WHERE id=$rid;"
  printf 'archived: %s (branches kept; restore to re-create worktrees)\n' "$req"
}

cmd_restore() {
  req=""
  while [ $# -gt 0 ]; do
    case "$1" in
      -*) die "unknown restore option: $1" ;;
      *) [ -z "$req" ] || die "restore takes exactly one requirement name"; req=$1; shift ;;
    esac
  done
  [ -n "$req" ] || die "restore requires a requirement name"
  load_root
  require_db
  db="$ROOT/$DB_NAME"
  rid=$(dbq "$db" "SELECT id FROM requests WHERE name='$(sqlq "$req")';")
  [ -n "$rid" ] || die "unknown request: $req"
  status=$(dbq "$db" "SELECT status FROM requests WHERE id=$rid;")
  [ "$status" = "archived" ] || die "request '$req' is not archived (nothing to restore)"
  dbq "$db" "SELECT r.service_id,r.branch,r.worktree_path,s.name,s.path
    FROM relations r JOIN services s ON s.id=r.service_id
    WHERE r.request_id=$rid AND r.removed_at IS NOT NULL;" > "$WORK_TMP/rows"
  [ -s "$WORK_TMP/rows" ] || die "nothing to restore for '$req': no archived relations"

  failures=0
  restored=0
  while IFS="$SEP" read -r sid rbranch rwt svc srepo; do
    if [ -e "$rwt" ]; then
      printf 'error: %s: target path exists, not clobbering: %s\n' "$svc" "$rwt" >&2
      failures=$((failures + 1)); continue
    fi
    if ! git -C "$srepo" worktree add "$rwt" "$rbranch" >/dev/null 2>"$WORK_TMP/err"; then
      printf 'error: %s: worktree add failed: %s\n' "$svc" "$(cat "$WORK_TMP/err")" >&2
      failures=$((failures + 1)); continue
    fi
    dbe "$db" "UPDATE relations SET removed_at=NULL WHERE request_id=$rid AND service_id=$sid;"
    restored=$((restored + 1))
    printf 'restored: %s\t%s\t%s\n' "$svc" "$rbranch" "$rwt"
  done < "$WORK_TMP/rows"

  [ "$failures" -eq 0 ] || return 1
  dbe "$db" "UPDATE requests SET status='active',archived_at=NULL WHERE id=$rid;"
  printf 'restored: %s (%s service(s) back to active)\n' "$req" "$restored"
}

cmd_status() {
  req=""
  while [ $# -gt 0 ]; do
    case "$1" in
      -*) die "unknown status option: $1" ;;
      *) [ -z "$req" ] || die "status takes at most one requirement name"; req=$1; shift ;;
    esac
  done
  load_root
  require_db
  db="$ROOT/$DB_NAME"
  if [ -n "$req" ]; then
    row=$(dbq "$db" "SELECT id,name,status,created_at FROM requests WHERE name='$(sqlq "$req")';")
    [ -n "$row" ] || die "unknown request: $req"
    rid=${row%%"$SEP"*}; rest=${row#*"$SEP"}
    name=${rest%%"$SEP"*}; rest=${rest#*"$SEP"}
    status=${rest%%"$SEP"*}; created=${rest#*"$SEP"}
    printf 'request: %s\t%s\tcreated %s\n' "$name" "$status" "$created"
    dbq "$db" "SELECT r.branch,r.worktree_path,r.removed_at,s.name
      FROM relations r JOIN services s ON s.id=r.service_id
      WHERE r.request_id=$rid;" > "$WORK_TMP/rows"
    while IFS="$SEP" read -r rbranch rwt removed svc; do
      if [ -d "$rwt" ]; then
        state=present
        if [ -n "$(git -C "$rwt" status --porcelain 2>/dev/null)" ]; then dirty=yes; else dirty=no; fi
      else
        state=removed; dirty=no
      fi
      if [ -n "$removed" ]; then dropped="	(dropped)"; else dropped=""; fi
      printf '%s\t%s\t%s\t%s\tdirty: %s%s\n' "$svc" "$rbranch" "$rwt" "$state" "$dirty" "$dropped"
    done < "$WORK_TMP/rows"
    return 0
  fi
  dbq "$db" "SELECT r.name,r.status,r.created_at,
      (SELECT count(*) FROM relations x WHERE x.request_id=r.id)
    FROM requests r ORDER BY r.created_at;" > "$WORK_TMP/rows"
  while IFS="$SEP" read -r name status created count; do
    printf '%s\t%s\tservices(%s)\tcreated %s\n' "$name" "$status" "$count" "$created"
  done < "$WORK_TMP/rows"
}

main() {
  command -v git >/dev/null 2>&1 || die "git not found"
  command -v sqlite3 >/dev/null 2>&1 || die "sqlite3 not found; install sqlite3 or use the manual steps in SKILL.md"
  command -v awk >/dev/null 2>&1 || die "awk not found"
  WORK_TMP=$(mktemp -d "${TMPDIR:-/tmp}/mwt.XXXXXX") || die "cannot create temp directory"
  trap 'rm -rf "$WORK_TMP"' EXIT INT TERM

  cmd=${1:-}
  if [ $# -gt 0 ]; then shift; fi
  case "$cmd" in
    init) cmd_init "$@" ;;
    register) cmd_register "$@" ;;
    list) cmd_list "$@" ;;
    start) cmd_start "$@" ;;
    archive) cmd_archive "$@" ;;
    restore) cmd_restore "$@" ;;
    status) cmd_status "$@" ;;
    ""|help|-h|--help) usage; [ -z "$cmd" ] && exit 1 || exit 0 ;;
    *) die "unknown command: $cmd" ;;
  esac
}

main "$@"
