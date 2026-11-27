#!/usr/bin/env bash
# Install the ALM collector on the server you want to watch. It keeps the record there, so your screen is
# only a viewer and a sleeping laptop loses nothing.
#
#   deploy/install-collector.sh HOST                  detect the logs on HOST and install
#   deploy/install-collector.sh HOST --file PATH:PARSER[:sudo] ...   choose the log files yourself
#   deploy/install-collector.sh HOST --dry-run        show what would be installed, change nothing
#   deploy/install-collector.sh HOST --remove         stop and remove the service (keeps the stored data)
#
# HOST is an ssh alias with key authentication. Parsers: caddy, fail2ban, plain. `:sudo` reads a file through
# `sudo -n tail`, for logs your user cannot read. Options: --no-detect (only the --file ones), --no-journal.
# Touches only ~/alm-collector, ~/.config/systemd/user/alm-collector.service and that user's systemd on HOST.
# Needs Python 3.10+ on HOST and `loginctl enable-linger` for the user there (it tells you if missing).
set -euo pipefail

here=$(cd "$(dirname "$0")/.." && pwd)
host=${1:-}
case $host in ""|-h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
shift
files=() detect=1 journal=1 dry=0 remove=0
while [ $# -gt 0 ]; do
  case $1 in
    --file) files+=("${2:?--file needs PATH:PARSER[:sudo]}"); shift ;;
    --no-detect) detect=0 ;;
    --no-journal) journal=0 ;;
    --dry-run) dry=1 ;;
    --remove) remove=1 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
# One shared connection for every step: servers commonly rate-limit new ssh logins (ufw LIMIT, MaxStartups),
# and a script that logs in a dozen times in a few seconds gets refused ("Connection closed").
ctl=$(mktemp -d "${TMPDIR:-/tmp}/alm-ssh.XXXXXX")
sshopts=(-o BatchMode=yes -o ConnectTimeout=10 -o ControlMaster=auto -o "ControlPath=$ctl/c" -o ControlPersist=60)
trap 'ssh -O exit "${sshopts[@]}" "$host" 2>/dev/null || true; rm -rf "$ctl"' EXIT
rssh() { ssh -T "${sshopts[@]}" "$host" "$@"; }

if [ $remove = 1 ]; then
  rssh 'systemctl --user disable --now alm-collector 2>/dev/null; rm -f ~/.config/systemd/user/alm-collector.service; systemctl --user daemon-reload; echo "removed. Kept ~/alm-collector and ~/.local/share/alm-collector (the stored record); delete by hand if unwanted"'
  exit 0
fi

python=/usr/bin/python3
if [ $dry = 0 ]; then
  rssh true 2>/dev/null || die "cannot ssh to $host with a key (BatchMode). Try: ssh-copy-id $host"
  python=$(rssh 'command -v python3' || true)
  [ -n "$python" ] || die "python3 not found on $host"
  rssh "$python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'" \
    || die "$host needs Python 3.10 or newer ($(rssh "$python -V" 2>&1))"
fi

# Pattern feeds (feeds/*.toml here, and your own ~/.config/alm/feeds/*.toml) are checked and compiled on this
# machine, never on the host: the collector reads the result as JSON and needs neither TOML nor Python 3.11.
# A feed that fails its check stops the deploy (docs/spec/P2b-pattern-feeds.md).
py="$here/.venv/bin/python"; [ -x "$py" ] || py=python3
compiled="$ctl/feeds.json"
(cd "$here" && "$py" -m alm feed compile --out "$compiled") \
  || die "a pattern feed failed its check; run: (cd $here && $py -m alm feed check NAME)"
pattern_files=$("$py" -c 'import json, sys
for f in json.load(open(sys.argv[1]))["feeds"]:
    if f.get("file"):
        print(f["file"] + ":" + f["name"])' "$compiled")

# Which logs? Detect the common ones the user can read (or read with passwordless sudo), and the files the
# pattern feeds name.
if [ $detect = 1 ] && [ $dry = 0 ] && [ -n "$pattern_files" ]; then
  found=$(printf '%s\n' "$pattern_files" | rssh 'while IFS= read -r spec; do f=${spec%%:*}; [ -e "$f" ] && { [ -r "$f" ] && echo "$spec" || { sudo -n true 2>/dev/null && echo "$spec:sudo"; }; }; done; true')
  while IFS= read -r line; do [ -n "$line" ] && files+=("$line"); done <<< "$found"
fi
if [ $detect = 1 ] && [ $dry = 0 ]; then
  found=$(rssh 'for f in /var/log/fail2ban.log; do [ -e "$f" ] && { [ -r "$f" ] && echo "$f:fail2ban" || { sudo -n true 2>/dev/null && echo "$f:fail2ban:sudo"; }; }; done
                for f in /var/log/caddy/*.log; do [ -e "$f" ] && { [ -r "$f" ] && echo "$f:caddy" || { sudo -n true 2>/dev/null && echo "$f:caddy:sudo"; }; }; done; true')
  while IFS= read -r line; do [ -n "$line" ] && files+=("$line"); done <<< "$found"
fi
args=""
[ $journal = 1 ] || args="--no-journal"
for f in ${files[@]+"${files[@]}"}; do args="$args --file $f"; done
args=${args# }
echo "host:    $host ($python)"
echo "sources: journal$([ $journal = 1 ] || echo ' (off)')${files[*]:+, ${files[*]}}"
[ ${#files[@]} -gt 0 ] || echo "         (no log files found; add some with --file PATH:PARSER[:sudo])"

unit=$(sed -e "s|@PYTHON@|$python|" -e "s|@ARGS@|$args|" "$here/deploy/alm-collector.service")
if [ $dry = 1 ]; then
  echo "--- would install on $host: ~/alm-collector/alm_collector.py (entry point), ~/alm-collector/alm/ (the package), ~/alm-collector/feeds.json ($("$py" -c 'import json, sys; print(len(json.load(open(sys.argv[1]))["feeds"]))' "$compiled") pattern feed(s)) and ~/.config/systemd/user/alm-collector.service"
  [ -z "$pattern_files" ] || echo "    pattern feed files, followed when present on $host: $(echo $pattern_files)"
  echo "$unit"
  exit 0
fi

rssh 'mkdir -p ~/alm-collector ~/.config/systemd/user'
# The whole package, not a file list: a module the collector needs and the list forgot would fail only on the
# server. Order matters while screens keep calling `alm_collector.py stream`: the new package lands first
# (unpacked aside, then swapped in), then the new entry point replaces the old one in one rename, and only
# then are the old loose modules (from before the package, docs/spec/P1-package.md) removed.
tar -C "$here" -cf - --exclude=__pycache__ alm \
  | rssh 'cd ~/alm-collector && rm -rf alm.new && mkdir alm.new && tar -xf - -C alm.new \
          && rm -rf alm.old && { [ ! -d alm ] || mv alm alm.old; } && mv alm.new/alm alm && rm -rf alm.new alm.old'
rssh 'cat > ~/alm-collector/alm_collector.py.new && mv ~/alm-collector/alm_collector.py.new ~/alm-collector/alm_collector.py' \
  < "$here/alm_collector.py"
rssh 'rm -f ~/alm-collector/tail.py ~/alm-collector/burst.py; rm -rf ~/alm-collector/__pycache__'
rssh 'cat > ~/alm-collector/feeds.json.new && mv ~/alm-collector/feeds.json.new ~/alm-collector/feeds.json' < "$compiled"
printf '%s\n' "$unit" | rssh 'cat > ~/.config/systemd/user/alm-collector.service'
rssh 'systemctl --user daemon-reload && systemctl --user enable alm-collector >/dev/null 2>&1 && systemctl --user restart alm-collector' \
  || die "could not start the service (is there a user systemd session? try: loginctl enable-linger \$USER on $host)"
sleep 3
rssh 'systemctl --user is-active alm-collector' >/dev/null || die "the service is not active: ssh $host journalctl --user -u alm-collector -n 30"
rssh "$python ~/alm-collector/alm_collector.py status"
if [ "$(rssh 'loginctl show-user "$USER" -p Linger --value 2>/dev/null' || true)" = no ]; then
  echo "note: run 'loginctl enable-linger \$USER' on $host so the collector survives your logging out"
fi
echo "done. Point ALM at it: ./install.sh --service --collector $host"
