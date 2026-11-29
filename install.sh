#!/usr/bin/env bash
set -Eeuo pipefail

DEFAULT_REPO="PlaySkam/WillPnUi"

ROOT=/opt/willpn
DATA=/var/lib/willpn
ETC=/etc/willpn
CLI=/usr/bin/willpn
FIREWALL=/usr/local/sbin/willpn-firewall
UNITS=/etc/systemd/system
SYSCTL=/etc/sysctl.d/99-willpn.conf
RUN_AS=willpn
WORK=""

say() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*" >&2; }
die() {
  printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2
  exit 1
}

cleanup() {
  if [[ -n $WORK ]]; then rm -rf -- "$WORK"; fi
}

uninstall() {
  systemctl disable --now willpn.service willpn-firewall.path willpn-firewall.service 2>/dev/null || true
  rm -f "$UNITS/willpn.service" "$UNITS/willpn-firewall.service" "$UNITS/willpn-firewall.path"
  rm -f "$CLI" "$FIREWALL" "$SYSCTL"
  rm -rf "$ROOT"
  systemctl daemon-reload
  if [[ $PURGE == 1 ]]; then
    rm -rf "$DATA" "$ETC"
    userdel "$RUN_AS" 2>/dev/null || true
    say "Removed together with all data."
  else
    say "Removed. Data is kept in $DATA, add --purge to delete it."
  fi
  warn "Opened firewall ports were left as they are."
}

install_packages() {
  local missing=0 tool
  for tool in python3 openssl curl tar; do
    command -v "$tool" >/dev/null || missing=1
  done
  [[ -s /etc/ssl/certs/ca-certificates.crt || -s /etc/pki/tls/certs/ca-bundle.crt ]] || missing=1
  if [[ $missing == 1 ]]; then
    say "Installing python3, openssl, curl"
    if command -v apt-get >/dev/null; then
      export DEBIAN_FRONTEND=noninteractive
      apt-get -o DPkg::Lock::Timeout=300 update -qq
      apt-get -o DPkg::Lock::Timeout=300 install -y -qq --no-install-recommends \
        python3 openssl curl tar ca-certificates >/dev/null
    elif command -v dnf >/dev/null; then
      dnf install -y -q python3 openssl curl tar ca-certificates
    elif command -v yum >/dev/null; then
      yum install -y -q python3 openssl curl tar ca-certificates
    else
      die "Install python3, openssl, curl and tar, then run this again."
    fi
  fi
  python3 -c 'import sys, ssl, sqlite3; sys.exit(sys.version_info < (3, 8))' ||
    die "Python 3.8+ is required: use Ubuntu 20.04+, Debian 11+ or AlmaLinux/Rocky 9+."
}

detect_ip() {
  local url found
  for url in https://api.ipify.org https://checkip.amazonaws.com https://ifconfig.me/ip; do
    found=$(curl -4fsS --max-time 8 "$url" 2>/dev/null | tr -d '[:space:]') || continue
    if [[ $found =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
      echo "$found"
      return 0
    fi
  done
  return 1
}

as_service() {
  (cd "$ROOT/app" && runuser -u "$RUN_AS" -- env WILLPN_DATA="$DATA" PYTHONDONTWRITEBYTECODE=1 \
    "$PYTHON" -m willpn "$@")
}

write_units() {
  cat >"$UNITS/willpn.service" <<EOF
[Unit]
Description=WillPn VPN (Xray + management API)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
Type=simple
User=$RUN_AS
Group=$RUN_AS
WorkingDirectory=$ROOT/app
Environment=WILLPN_DATA=$DATA
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=$PYTHON -m willpn serve
Restart=always
RestartSec=3
KillMode=mixed
TimeoutStopSec=25
LimitNOFILE=1048576
TasksMax=4096
UMask=0077
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$DATA
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
DevicePolicy=closed
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectKernelLogs=true
ProtectControlGroups=true
ProtectClock=true
ProtectHostname=true
ProtectProc=invisible
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictNamespaces=true
RestrictRealtime=true
RestrictSUIDSGID=true
RemoveIPC=true
LockPersonality=true
KeyringMode=private
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM

[Install]
WantedBy=multi-user.target
EOF

  cat >"$UNITS/willpn-firewall.service" <<EOF
[Unit]
Description=Open WillPn ports in the firewall
After=network-online.target ufw.service firewalld.service netfilter-persistent.service
StartLimitIntervalSec=0

[Service]
Type=oneshot
ExecStart=$FIREWALL

[Install]
WantedBy=multi-user.target
EOF

  cat >"$UNITS/willpn-firewall.path" <<EOF
[Unit]
Description=Watch WillPn ports

[Path]
PathChanged=$DATA/ports

[Install]
WantedBy=multi-user.target
EOF
}

write_firewall() {
  cat >"$FIREWALL" <<EOF
#!/usr/bin/env bash
set -uo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ports=\$(runuser -u $RUN_AS -- head -c 16384 $DATA/ports) || exit 0
EOF
  cat >>"$FIREWALL" <<'EOF'
backend=""
if command -v ufw >/dev/null; then
  status=$(LC_ALL=C ufw status 2>/dev/null)
  [[ $status == *"Status: active"* ]] && backend=ufw
fi
if [[ -z $backend ]] && command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
  backend=firewalld
fi
if [[ -z $backend ]] && command -v iptables >/dev/null; then
  rules=$(iptables -S INPUT 2>/dev/null)
  if grep -Eq -- '^-P INPUT DROP|^-A INPUT .*-j (DROP|REJECT)' <<<"$rules"; then backend=iptables; fi
fi
[[ -n $backend ]] || exit 0

while IFS= read -r entry; do
  [[ $entry =~ ^([0-9]{1,5})/(tcp|udp)$ ]] || continue
  port=$((10#${BASH_REMATCH[1]})) proto=${BASH_REMATCH[2]}
  ((port >= 1 && port <= 65535)) || continue
  case $backend in
    ufw) ufw allow "$port/$proto" >/dev/null ;;
    firewalld)
      firewall-cmd --quiet --add-port="$port/$proto"
      firewall-cmd --quiet --permanent --add-port="$port/$proto"
      ;;
    iptables)
      rule=(INPUT -p "$proto" --dport "$port" -m comment --comment willpn -j ACCEPT)
      iptables -w -C "${rule[@]}" 2>/dev/null || iptables -w -I "${rule[@]}"
      ;;
  esac
done <<<"$ports"
exit 0
EOF
  chmod 0755 "$FIREWALL"
}

write_cli() {
  cat >"$CLI" <<EOF
#!/usr/bin/env bash
set -euo pipefail
ROOT=$ROOT DATA=$DATA RUN_AS=$RUN_AS PYTHON=$PYTHON
EOF
  cat >>"$CLI" <<'EOF'
if [[ $EUID -ne 0 ]]; then
  echo "Run it with sudo: sudo willpn ${*:-help}" >&2
  exit 1
fi
case "${1:-help}" in
  info | token | api | health | port)
    cd "$ROOT/app"
    exec runuser -u "$RUN_AS" -- env WILLPN_DATA="$DATA" PYTHONDONTWRITEBYTECODE=1 "$PYTHON" -m willpn "$@"
    ;;
  status) exec systemctl --no-pager status willpn ;;
  start | stop | restart) exec systemctl "$1" willpn ;;
  logs)
    case "${2:-}" in
      "") exec journalctl -u willpn -n 200 -f ;;
      willpn | access | xray | security) exec runuser -u "$RUN_AS" -- tail -n 200 -F "$DATA/logs/$2.log" ;;
      *)
        echo "Usage: willpn logs [willpn|access|xray|security]" >&2
        exit 1
        ;;
    esac
    ;;
  update | uninstall)
    copy_dir=$(mktemp -d)
    copy=$copy_dir/install.sh
    cp "$ROOT/install.sh" "$copy"
    action=$1
    shift
    if [[ $action == uninstall ]]; then set -- --uninstall "$@"; fi
    code=0
    bash "$copy" "$@" || code=$?
    rm -rf "$copy_dir"
    exit "$code"
    ;;
  *)
    cat <<'HELP'
willpn info                    API address, token, SSL, ports
willpn token [rotate]          show or replace the main token
willpn api METHOD PATH [JSON]  call the API, e.g. willpn api GET users
willpn status                  service state
willpn logs [FILE]             live logs: willpn, access, xray, security
willpn start | stop | restart  manage the service
willpn update                  update WillPn from GitHub
willpn uninstall [--purge]     remove it
HELP
    ;;
esac
EOF
  chmod 0755 "$CLI"
}

tune_network() {
  modprobe tcp_bbr 2>/dev/null || true
  {
    echo "net.core.rmem_max=16777216"
    echo "net.core.wmem_max=16777216"
    echo "net.core.somaxconn=4096"
    echo "net.core.netdev_max_backlog=16384"
    echo "net.ipv4.tcp_syncookies=1"
    echo "net.ipv4.tcp_max_syn_backlog=8192"
    echo "net.ipv4.tcp_synack_retries=2"
    echo "net.ipv4.tcp_fin_timeout=15"
    echo "net.ipv4.tcp_rfc1337=1"
    echo "net.ipv4.conf.all.accept_redirects=0"
    echo "net.ipv4.conf.default.accept_redirects=0"
    echo "net.ipv4.conf.all.send_redirects=0"
    echo "net.ipv4.conf.all.accept_source_route=0"
    echo "net.ipv6.conf.all.accept_redirects=0"
    echo "net.ipv6.conf.default.accept_redirects=0"
    echo "net.ipv4.icmp_echo_ignore_broadcasts=1"
    echo "net.ipv4.icmp_ignore_bogus_error_responses=1"
    if grep -qw bbr /proc/sys/net/ipv4/tcp_available_congestion_control 2>/dev/null; then
      echo "net.core.default_qdisc=fq"
      echo "net.ipv4.tcp_congestion_control=bbr"
    fi
  } >"$SYSCTL"
  sysctl -q -e -p "$SYSCTL" >/dev/null 2>&1 || warn "Could not tune the network, this is harmless."
}

restore_previous() {
  [[ -d $ROOT/app.old ]] || return 0
  warn "Restoring the previous version"
  rm -rf "$ROOT/app"
  mv "$ROOT/app.old" "$ROOT/app"
  systemctl restart willpn || true
}

download_and_run() {
  if [[ -z $REPO && -r $ETC/repo ]]; then read -r REPO <"$ETC/repo" || true; fi
  if [[ -z $BRANCH && -r $ETC/branch ]]; then read -r BRANCH <"$ETC/branch" || true; fi
  REPO=${REPO:-$DEFAULT_REPO}
  BRANCH=${BRANCH:-main}
  [[ $REPO =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] ||
    die "Invalid repository name. Example: curl -fsSL .../install.sh | sudo bash -s -- PlaySkam/WillPnUi"
  [[ $BRANCH =~ ^[A-Za-z0-9_./-]+$ ]] || die "Invalid branch name."

  WORK=$(mktemp -d)
  say "Downloading $REPO ($BRANCH)"
  curl -fsSL --retry 3 --max-time 120 -o "$WORK/src.tar.gz" \
    "https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH" || die "Cannot download. Is the repository public?"
  mkdir "$WORK/src"
  tar -xzf "$WORK/src.tar.gz" -C "$WORK/src" --strip-components=1 --no-same-owner
  [[ -f $WORK/src/willpn/__main__.py && -f $WORK/src/install.sh ]] || die "That repository does not contain WillPn."
  WILLPN_REPO=$REPO WILLPN_BRANCH=$BRANCH bash "$WORK/src/install.sh" "$@"
}

install_from() {
  local src=$1 first=1 args=() _ summary nologin
  PYTHON=$(command -v python3)

  say "Installing"
  if ! id "$RUN_AS" >/dev/null 2>&1; then
    nologin=$(command -v nologin || echo /bin/false)
    getent group "$RUN_AS" >/dev/null || groupadd --system "$RUN_AS"
    useradd --system --gid "$RUN_AS" --home-dir "$DATA" --no-create-home --shell "$nologin" "$RUN_AS"
  fi
  install -d -m 0755 "$ROOT" "$ETC"
  install -d -m 0700 -o "$RUN_AS" -g "$RUN_AS" "$DATA"
  if runuser -u "$RUN_AS" -- test -f "$DATA/willpn.db"; then first=0; fi

  rm -rf "$ROOT/app.new" "$ROOT/app.old"
  mkdir "$ROOT/app.new"
  cp -R "$src/willpn" "$ROOT/app.new/"
  find "$ROOT/app.new" -depth -type d -name __pycache__ -exec rm -rf {} +
  chmod -R u=rwX,go=rX "$ROOT/app.new"

  systemctl stop willpn 2>/dev/null || true
  if [[ -d $ROOT/app ]]; then mv "$ROOT/app" "$ROOT/app.old"; fi
  mv "$ROOT/app.new" "$ROOT/app"
  install -m 0755 "$src/install.sh" "$ROOT/install.sh"
  if [[ -n ${WILLPN_REPO:-$REPO} ]]; then
    echo "${WILLPN_REPO:-$REPO}" >"$ETC/repo"
    echo "${WILLPN_BRANCH:-${BRANCH:-main}}" >"$ETC/branch"
  fi

  if [[ $first == 0 && -z $(as_service port) ]]; then first=1; fi
  if [[ -z $IP && $first == 1 ]]; then
    IP=$(detect_ip) || die "Cannot detect the public IP, add: --ip 1.2.3.4"
  fi
  if [[ -n $IP ]]; then args+=(--host "$IP"); fi
  if [[ -n $PORT ]]; then args+=(--port "$PORT"); fi
  if [[ $FLAG_SET == 1 ]]; then args+=("--flag=$FLAG"); fi

  say "Downloading Xray and creating keys"
  if ! as_service init ${args[@]+"${args[@]}"}; then
    restore_previous
    die "Initialization failed, see the error above."
  fi

  write_units
  write_firewall
  write_cli
  tune_network
  systemctl daemon-reload
  systemctl enable --quiet willpn.service willpn-firewall.service willpn-firewall.path
  systemctl start willpn-firewall.path
  systemctl start willpn-firewall.service || warn "Firewall rules were not applied, open the ports manually."
  systemctl restart willpn.service

  say "Waiting for the service"
  local healthy=0
  for _ in $(seq 1 30); do
    if as_service health 2>/dev/null; then
      healthy=1
      break
    fi
    sleep 1
  done
  if [[ $healthy == 0 ]]; then
    journalctl -u willpn -n 30 --no-pager >&2 || true
    restore_previous
    die "The service did not start, the log is above."
  fi
  rm -rf "$ROOT/app.old"

  say "Requesting the SSL certificate (up to 90 seconds)"
  for _ in $(seq 1 45); do
    summary=$(as_service info)
    case $summary in
      *"SSL:    Let's Encrypt"* | *"Let's Encrypt error:"* | *"SSL:    manual"*) break ;;
    esac
    sleep 2
  done

  printf '\n'
  as_service info
  cat <<'EOF'

Done. WillPn runs in the background and starts again after crashes and reboots.
Keep the token secret. Show it again with: sudo willpn info

If your provider has a cloud firewall, open the ports listed above and 80/tcp.
EOF
}

main() {
  REPO="" BRANCH="" IP="" PORT="" FLAG="" FLAG_SET=0 PURGE=0
  local remove=0 self dir
  local original=("$@")

  while (($#)); do
    case $1 in
      --ip | --port | --flag | --branch | --repo)
        (($# >= 2)) || die "$1 needs a value."
        case $1 in
          --ip) IP=$2 ;;
          --port) PORT=$2 ;;
          --flag) FLAG=$2 FLAG_SET=1 ;;
          --branch) BRANCH=$2 ;;
          --repo) REPO=$2 ;;
        esac
        shift
        ;;
      --uninstall) remove=1 ;;
      --purge) PURGE=1 ;;
      --) ;;
      -*) die "Unknown option: $1" ;;
      *) REPO=$1 ;;
    esac
    shift
  done

  [[ $EUID -eq 0 ]] || die "Run as root (sudo)."
  [[ -d /run/systemd/system ]] || die "systemd is required."
  umask 022
  trap cleanup EXIT

  if [[ $remove == 1 ]]; then
    uninstall
    return
  fi
  case $(uname -m) in
    x86_64 | amd64 | aarch64 | arm64) ;;
    *) die "Only x86_64 and ARM64 are supported." ;;
  esac
  if [[ -n $PORT ]]; then
    [[ $PORT =~ ^[1-9][0-9]{0,4}$ ]] && ((PORT <= 65535 && PORT != 80)) || die "Invalid --port."
  fi
  install_packages

  self=${BASH_SOURCE[0]:-}
  if [[ -n $self && -f $self ]]; then
    dir=$(cd "$(dirname "$self")" && pwd)
    if [[ ! -k $dir && -f $dir/willpn/__main__.py ]]; then
      install_from "$dir"
      return
    fi
  fi
  download_and_run ${original[@]+"${original[@]}"}
}

main "$@" </dev/null
