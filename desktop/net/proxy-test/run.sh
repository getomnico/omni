#!/usr/bin/env bash
# Tests the desktop app's network path behind corporate-style proxies, all in containers.
#
# The client sits on an internal network with no route out except the proxy. Proxy settings come
# from GNOME settings (manual or PAC), as on a managed Linux desktop. Each scenario prints the
# probe's route and result.
#
#   desktop/net/proxy-test/run.sh            # every scenario
#   desktop/net/proxy-test/run.sh pac-ntlm   # one scenario
#   KEEP=1 desktop/net/proxy-test/run.sh ... # leave the containers up to inspect
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
desktop="$(cd "$here/../.." && pwd)"
image=omni-proxytest
inner=omni-pt-inner
outer=omni-pt-outer
work="$(mktemp -d)"
chmod 755 "$work"
trap cleanup EXIT
[ -n "${KEEP:-}" ] && trap - EXIT

cleanup() {
  docker rm -f omni-pt-squid omni-pt-ws omni-pt-kdc omni-pt-pac omni-pt-client >/dev/null 2>&1 || true
  docker network rm "$inner" "$outer" >/dev/null 2>&1 || true
  rm -rf "$work"
}

log() { printf '\n=== %s\n' "$*"; }

build() {
  docker build -q -t "$image" "$here" >/dev/null
  (cd "$desktop" && cargo build -q -p omni-desktop-net --example probe)
  cp "$desktop/target/debug/examples/probe" "$work/probe"
  cp "$here"/{mock_workspace.py,ntlm_proxy.py,proxy.pac,krb5.conf} "$work/"
}

pki() {
  local d="$work/pki"
  mkdir -p "$d"
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=Omni Test Public Root" \
    -keyout "$d/ca.key" -out "$d/ca.pem" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=workspace.corp.test" \
    -keyout "$d/workspace.key" -out "$d/workspace.csr" 2>/dev/null
  printf 'subjectAltName=DNS:workspace.corp.test\n' > "$d/san.ext"
  openssl x509 -req -in "$d/workspace.csr" -CA "$d/ca.pem" -CAkey "$d/ca.key" -CAcreateserial \
    -days 2 -extfile "$d/san.ext" -out "$d/workspace.pem" 2>/dev/null
  # The TLS-inspecting proxy's own CA, which a managed machine would have installed.
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=Corp Inspection CA" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -keyout "$d/bump.key" -out "$d/bump.pem" 2>/dev/null
  htpasswd -bc "$d/passwd" alice 'correct horse' 2>/dev/null || \
    docker run --rm "$image" htpasswd -nb alice 'correct horse' > "$d/passwd"
  chmod -R a+rX "$d"
}

networks() {
  docker network create --internal "$inner" >/dev/null
  docker network create "$outer" >/dev/null
}

start_world() {
  docker run -d --name omni-pt-ws --network "$outer" --network-alias workspace.corp.test \
    -v "$work:/w:ro" -v "$work/pki:/pki:ro" "$image" python3 /w/mock_workspace.py >/dev/null
  docker run -d --name omni-pt-pac --network "$inner" --network-alias pac.lan.test \
    -v "$work:/w:ro" -w /w "$image" python3 -m http.server 80 >/dev/null
  docker run -d --name omni-pt-kdc --network "$inner" --network-alias kdc.corp.test \
    -v "$work:/w" "$image" bash -c '
      cp /w/krb5.conf /etc/krb5.conf
      kdb5_util create -s -r CORP.TEST -P masterpw >/dev/null 2>&1
      kadmin.local -q "addprinc -pw alicepw alice" >/dev/null 2>&1
      kadmin.local -q "addprinc -randkey HTTP/squid.corp.test" >/dev/null 2>&1
      kadmin.local -q "ktadd -k /w/HTTP.keytab HTTP/squid.corp.test" >/dev/null 2>&1
      chmod 644 /w/HTTP.keytab
      exec krb5kdc -n' >/dev/null
  for _ in $(seq 30); do [ -f "$work/HTTP.keytab" ] && break; sleep 1; done
}

# $1: auth (none|basic|ntlm|negotiate|all), $2: bump (yes|no)
start_squid() {
  local auth="$1" bump="$2" conf="$work/squid.conf"
  docker rm -f omni-pt-squid >/dev/null 2>&1 || true
  {
    if [ "$bump" = yes ]; then
      echo "http_port 3128 ssl-bump generate-host-certificates=on dynamic_cert_mem_cache_size=4MB tls-cert=/pki/bump.pem tls-key=/pki/bump.key"
      echo "sslcrtd_program /usr/lib/squid/security_file_certgen -s /var/spool/squid/ssl_db -M 4MB"
      echo "acl step1 at_step SslBump1"
      echo "ssl_bump peek step1"
      echo "ssl_bump bump all"
      echo "tls_outgoing_options cafile=/pki/ca.pem"
    else
      echo "http_port 3128"
    fi
    case "$auth" in
      negotiate|all)
        echo "auth_param negotiate program /usr/lib/squid/negotiate_kerberos_auth -k /w/HTTP.keytab -s HTTP/squid.corp.test@CORP.TEST"
        echo "auth_param negotiate children 2"
        echo "auth_param negotiate keep_alive on" ;;
    esac
    case "$auth" in
      ntlm|all)
        echo "auth_param ntlm program /usr/lib/squid/ntlm_fake_auth"
        echo "auth_param ntlm children 2"
        echo "auth_param ntlm keep_alive on" ;;
    esac
    case "$auth" in
      basic|all)
        echo "auth_param basic program /usr/lib/squid/basic_ncsa_auth /pki/passwd"
        echo "auth_param basic realm corp" ;;
    esac
    if [ "$auth" = none ]; then
      echo "http_access allow all"
    else
      echo "acl authed proxy_auth REQUIRED"
      echo "http_access allow authed"
      echo "http_access deny all"
    fi
    echo "access_log stdio:/var/log/squid/access.log"
    echo "cache deny all"
    echo "pid_filename /run/squid-test.pid"
  } > "$conf"
  docker create --name omni-pt-squid --network "$outer" -v "$work:/w:ro" -v "$work/pki:/pki:ro" "$image" bash -c '
    cp /w/krb5.conf /etc/krb5.conf
    if grep -q ssl-bump /w/squid.conf; then
      rm -rf /var/spool/squid/ssl_db
      /usr/lib/squid/security_file_certgen -c -s /var/spool/squid/ssl_db -M 4MB >/dev/null
      chown -R proxy:proxy /var/spool/squid/ssl_db
    fi
    exec squid -N -f /w/squid.conf' >/dev/null
  docker network connect --alias squid.corp.test "$inner" omni-pt-squid
  docker start omni-pt-squid >/dev/null
  for _ in $(seq 30); do
    docker exec omni-pt-squid bash -c 'echo > /dev/tcp/127.0.0.1/3128' 2>/dev/null && return 0
    sleep 0.5
  done
  docker logs omni-pt-squid | tail -20
  return 1
}

# A Windows-domain-style proxy with real NTLMv2 checks, in place of squid.
start_ntlm_proxy() {
  docker rm -f omni-pt-squid >/dev/null 2>&1 || true
  printf 'CORP:alice:correct horse\n' > "$work/ntlm-users"
  docker create --name omni-pt-squid --network "$outer" -v "$work:/w:ro" -e NTLM_USER_FILE=/w/ntlm-users \
    "$image" python3 /w/ntlm_proxy.py >/dev/null
  docker network connect --alias squid.corp.test "$inner" omni-pt-squid
  docker start omni-pt-squid >/dev/null
  for _ in $(seq 30); do
    docker exec omni-pt-squid bash -c 'echo > /dev/tcp/127.0.0.1/3128' 2>/dev/null && return 0
    sleep 0.5
  done
  return 1
}

# $1: mode (manual|auto|none), $2: trust the inspection CA (yes|no), $3: kinit (yes|no), rest: env
run_client() {
  local mode="$1" trust_bump="$2" kinit="$3"
  shift 3
  docker rm -f omni-pt-client >/dev/null 2>&1 || true
  docker run --name omni-pt-client --network "$inner" -v "$work:/w:ro" -v "$work/pki:/pki:ro" \
    -e GSETTINGS_BACKEND=keyfile -e XDG_CONFIG_HOME=/tmp/config -e MODE="$mode" \
    -e TRUST_BUMP="$trust_bump" -e KINIT="$kinit" "$@" "$image" bash -c '
      set -e
      cp /pki/ca.pem /usr/local/share/ca-certificates/omni-test-root.crt
      [ "$TRUST_BUMP" = yes ] && cp /pki/bump.pem /usr/local/share/ca-certificates/corp-inspection.crt
      update-ca-certificates >/dev/null 2>&1
      cp /w/krb5.conf /etc/krb5.conf
      if [ "$KINIT" = yes ]; then echo alicepw | kinit alice >/dev/null; klist | sed -n 1,2p; fi
      case "$MODE" in
        manual)
          gsettings set org.gnome.system.proxy mode manual
          gsettings set org.gnome.system.proxy.https host squid.corp.test
          gsettings set org.gnome.system.proxy.https port 3128 ;;
        auto)
          gsettings set org.gnome.system.proxy mode auto
          gsettings set org.gnome.system.proxy autoconfig-url http://pac.lan.test/proxy.pac ;;
        none) gsettings set org.gnome.system.proxy mode none ;;
      esac
      /w/probe https://workspace.corp.test omnid_probe ${EXTRA_URL:-}' 2>&1 | grep -v "^\s*$" || true
}

scenario() {
  local name="$1"
  case "$name" in
    no-proxy)               start_squid none no;       run_client none no no ;;
    manual-open)            start_squid none no;       run_client manual no no ;;
    manual-basic)           start_squid basic no;      run_client manual no no -e PROBE_PROXY_USER=alice -e "PROBE_PROXY_PASSWORD=correct horse" ;;
    manual-basic-wrong)     start_squid basic no;      run_client manual no no -e PROBE_PROXY_USER=alice -e PROBE_PROXY_PASSWORD=nope ;;
    manual-basic-missing)   start_squid basic no;      run_client manual no no ;;
    pac-basic)              start_squid basic no;      run_client auto no no -e PROBE_PROXY_USER=alice -e "PROBE_PROXY_PASSWORD=correct horse" ;;
    pac-ntlm)               start_ntlm_proxy;          run_client auto no no -e 'PROBE_PROXY_USER=CORP\alice' -e "PROBE_PROXY_PASSWORD=correct horse" ;;
    pac-ntlm-wrong)         start_ntlm_proxy;          run_client auto no no -e 'PROBE_PROXY_USER=CORP\alice' -e PROBE_PROXY_PASSWORD=nope ;;
    pac-negotiate)          start_squid negotiate no;  run_client auto no yes ;;
    pac-negotiate-noticket) start_squid negotiate no;  run_client auto no no ;;
    pac-all-ticket)         start_squid all no;        run_client auto no yes -e PROBE_PROXY_USER=alice -e "PROBE_PROXY_PASSWORD=correct horse" ;;
    pac-all-noticket)       start_squid all no;        run_client auto no no -e PROBE_PROXY_USER=alice -e "PROBE_PROXY_PASSWORD=correct horse" ;;
    pac-bump-basic)         start_squid basic yes;     run_client auto yes no -e PROBE_PROXY_USER=alice -e "PROBE_PROXY_PASSWORD=correct horse" ;;
    pac-bump-untrusted)     start_squid basic yes;     run_client auto no no -e PROBE_PROXY_USER=alice -e "PROBE_PROXY_PASSWORD=correct horse" ;;
    pac-negotiate-internet) start_squid negotiate no;  run_client auto no yes -e EXTRA_URL=https://github.com/getomnico/omni/releases/latest ;;
    *) echo "unknown scenario $name"; return 1 ;;
  esac
}

all=(no-proxy manual-open manual-basic manual-basic-wrong manual-basic-missing pac-basic pac-ntlm pac-ntlm-wrong
     pac-negotiate pac-negotiate-noticket pac-all-ticket pac-all-noticket pac-bump-basic
     pac-bump-untrusted pac-negotiate-internet)

build
pki
networks
start_world
for name in "${@:-${all[@]}}"; do
  log "$name"
  scenario "$name"
done
