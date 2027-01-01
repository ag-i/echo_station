#!/bin/sh
# Brings up the Echo's assistant and its music, in order, and looks after them.  Logs stay next to each piece.
#   server/start-all.sh [echo-ip]                       start whatever is not running (default IP: 172.16.99.114)
#   ./start-all.sh start   [all|resolver|bridge|voice] [echo-ip]
#   ./start-all.sh status                            what runs, since when, and whether it answers
#   ./start-all.sh restart [all|resolver|bridge|voice] [echo-ip]
#   ./start-all.sh stop    [all|resolver|bridge|voice]
#   ./start-all.sh install | uninstall               the bridge and the voice assistant as OpenRC user services
#   ./start-all.sh run     bridge|voice [echo-ip]    one of them in the foreground (what those services run)
# Restarting the bridge cuts the song that plays; the voice assistant reaches it over HTTP, so it needs no restart.
#
# Installed (openrc/echo-musicbridge, openrc/echo-voice, linked into ~/.config/rc/init.d and added to the user
# "default" runlevel), they start at login and supervise-daemon starts them again whenever they exit; start, stop and
# restart then go through `rc-service --user`.  Not installed, they run detached under nohup, and nothing restarts them.
set -e
cd "$(dirname "$0")"
MB=voice/musicbridge            # the music bridge (network play), with its own .venv

CMD=start
case "${1:-}" in start|status|stop|restart|run|install|uninstall) CMD=$1; shift ;; esac
WHAT=all
case "${1:-}" in all|resolver|bridge|voice) WHAT=$1; shift ;; esac
IP=${1:-172.16.99.114}
# Music Station's Sendspin server (the TV box, 172.16.99.245): the bridge joins it as the player "Echo Dot"
NETPLAY=${ECHO_NETPLAY_URL:-ws://172.16.99.245:8927/sendspin}

# what each one's command line looks like, for pgrep/pkill -f
PAT_resolver='resolver-1.0.jar serve'
PAT_bridge='bridge.py [0-9]'
PAT_voice='server.py [0-9]'

say() { printf '  %s\n' "$1"; }

# OpenRC user services (openrc/): bridge -> echo-musicbridge, voice -> echo-voice
RC_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/rc/init.d
svc() { case $1 in bridge) echo echo-musicbridge ;; voice) echo echo-voice ;; *) echo "" ;; esac; }
managed() { s=$(svc "$1"); [ -n "$s" ] && [ -e "$RC_DIR/$s" ]; }
pat() { eval "printf '%s' \"\$PAT_$1\""; }
pid_of() { pgrep -o -f "$(pat "$1")" 2>/dev/null || true; }
up()  { [ -n "$(pid_of "$1")" ]; }
wait_for() { i=0; while [ $i -lt "$1" ] && ! eval "$2" > /dev/null 2>&1; do i=$((i+1)); sleep 1; done; eval "$2" > /dev/null 2>&1; }

# musicbridge/proxy.upstream ("host:port" of an HTTPS proxy) -> tlsproxy.py on 127.0.0.1:9102, and the resolver and the
# bridge go out through it (YT_PROXY).  Without the file nothing changes.
YT_PROXY=
start_relay() {
    [ -f $MB/proxy.upstream ] || return 0
    YT_PROXY=http://127.0.0.1:9102; export YT_PROXY
    if pgrep -f 'tlsproxy.py' > /dev/null; then return; fi
    (cd $MB && setsid -f nohup python3 tlsproxy.py "$(cat proxy.upstream)" 9102 > tlsproxy.log 2>&1 < /dev/null)
    sleep 1; say "proxy relay on 9102 -> $(cat $MB/proxy.upstream)"
}

start_resolver() {
    start_relay
    if up resolver; then say "resolver already running"; return; fi
    # optional: YouTube songs of the bridge's own; the network-play bridge does without it
    [ -f $MB/resolver/target/resolver-1.0.jar ] || { say "resolver not installed (YouTube songs off)"; return 0; }
    (cd $MB && setsid -f nohup java -Djdk.httpclient.keepalive.timeout=2 -jar resolver/target/resolver-1.0.jar serve 4300 > resolver.log 2>&1 < /dev/null)
    if wait_for 30 "curl -s -m 2 http://127.0.0.1:4300/health"; then say "resolver on 4300"
    else say "resolver did not answer on 4300: see $MB/resolver.log"; fi
}

start_bridge() {
    if managed bridge; then
        rc-service --user echo-musicbridge start > /dev/null 2>&1 || true
        if wait_for 30 "curl -s -m 2 http://127.0.0.1:4301/status"; then say "music bridge on 4301 (service echo-musicbridge)"
        else say "music bridge did not answer on 4301: rc-service --user echo-musicbridge status; see $MB/bridge.log"; fi
        return
    fi
    start_relay
    if up bridge; then say "music bridge already running"; return; fi
    # its own venv (aiosendspin[server]): cd voice/musicbridge && uv venv .venv --python 3.13 && uv pip install --python .venv/bin/python 'aiosendspin[server]'
    [ -x $MB/.venv/bin/python ] || { say "$MB/.venv missing (see voice/musicbridge/README.md)"; return 1; }
    (cd $MB && setsid -f nohup .venv/bin/python bridge.py "$IP" --netplay "$NETPLAY" > bridge.log 2>&1 < /dev/null)
    if wait_for 30 "curl -s -m 2 http://127.0.0.1:4301/status"; then say "music bridge on 4301"
    else say "music bridge did not answer on 4301: see $MB/bridge.log"; tail -3 $MB/bridge.log | sed 's/^/    /'; fi
}

voice_args() {   # sets STT TTS PHONE ISO MQTT from the files next to the voice assistant
    # Phone calls (voice/PHONE.md): on when voice/phone.args and the AMI secret it names are both there
    PHONE=
    if [ -f voice/phone.args ] && [ -f voice/.phone_ami_secret ]; then PHONE=$(cat voice/phone.args); say "phone calls on"; fi
    # Speech to text: Groq's API, unless voice/stt.args (e.g. "--stt api --stt-url http://host:8899/v1") and its key voice/.stt_api_key are there
    STT="--stt groq"
    if [ -f voice/stt.args ] && [ -f voice/.stt_api_key ]; then STT=$(cat voice/stt.args); say "speech to text: $STT"; fi
    # The voice: voice/tts.args (e.g. "--tts kokoro --kokoro-voice af_nicole"), else Groq's Orpheus
    TTS="--tts groq"
    if [ -f voice/tts.args ]; then TTS=$(cat voice/tts.args); say "voice: $TTS"; fi
    # Voice isolation of the microphone (voice/isolate.py): on when voice/.venv-isolate is there
    ISO=""
    if [ -x voice/.venv-isolate/bin/python ]; then ISO="--isolate"; say "voice isolation on"; fi
    # Power cuts and the server room's climate (voice/integrations/power.py): voice/mqtt.args (e.g. "--mqtt 172.16.99.200:1833") and voice/.mqtt_pass
    MQTT=
    if [ -f voice/mqtt.args ] && [ -f voice/.mqtt_pass ]; then MQTT=$(cat voice/mqtt.args); say "power and climate: $MQTT"; fi
}

start_voice() {
    if managed voice; then
        rc-service --user echo-voice start > /dev/null 2>&1 || true
        if wait_for 90 "pgrep -f 'server.py [0-9]'" && wait_for 60 "tail -n 400 voice/server.log | grep -q 'connected to'"; then
            say "voice assistant connected (service echo-voice)"
        else say "voice assistant not connected yet: rc-service --user echo-voice status; see voice/server.log"; fi
        return
    fi
    if up voice; then say "voice assistant already running"; return; fi
    [ -x voice/.venv/bin/python ] || { say "voice/.venv missing"; return 1; }
    voice_args
    (cd voice && setsid -f nohup ./run.sh "$IP" --music http://127.0.0.1:4301 $STT $TTS $PHONE $ISO $MQTT > server.log 2>&1 < /dev/null)
    if wait_for 60 "grep -q 'connected to' voice/server.log"; then say "voice assistant connected"
    else say "voice assistant not connected yet: see voice/server.log"; tail -3 voice/server.log | sed 's/^/    /'; fi
}

stop_one() {   # $1 = resolver|bridge|voice
    if managed "$1" && rc-service --user "$(svc "$1")" status > /dev/null 2>&1; then
        rc-service --user "$(svc "$1")" stop > /dev/null 2>&1 || true
        i=0; while [ $i -lt 15 ] && up "$1"; do i=$((i+1)); sleep 1; done
        if up "$1"; then say "$1 still running after its service stopped: pgrep -af '$(pat "$1")'"; else say "$1 stopped (service $(svc "$1"))"; fi
        return
    fi
    if ! up "$1"; then say "$1 not running"; return; fi
    pkill -f "$(pat "$1")" || true
    i=0; while [ $i -lt 10 ] && up "$1"; do i=$((i+1)); sleep 1; done
    if up "$1"; then pkill -9 -f "$(pat "$1")" || true; sleep 1; say "$1 killed (did not stop in 10 s)"
    else say "$1 stopped"; fi
}

status_one() {   # $1 = name, $2 = how it answers
    p=$(pid_of "$1")
    if [ -z "$p" ]; then printf '  %-9s DOWN\n' "$1"; return; fi
    how=""
    if managed "$1"; then
        if rc-service --user "$(svc "$1")" status > /dev/null 2>&1; then how=" [service $(svc "$1")]"
        else how=" [NOT under its service $(svc "$1"): ./start-all.sh restart $1]"; fi
    fi
    printf '  %-9s up %s (pid %s)%s  %s\n' "$1" "$(ps -o etime= -p "$p" | tr -d ' ')" "$p" "$how" "$2"
}

status() {
    r=$(curl -s -m 2 http://127.0.0.1:4300/health > /dev/null 2>&1 && echo "answers on 4300" || echo "NOT answering on 4300")
    b=$(curl -s -m 2 http://127.0.0.1:4301/status 2>/dev/null | python3 -c '
import sys, json
try: s = json.load(sys.stdin)
except Exception: print("NOT answering on 4301"); sys.exit()
p = s.get("playing") or {}
echo = "Echo linked" if s.get("echo_connected") else "Echo NOT linked"
now = ("paused: " if s.get("paused") else "playing: ") + "%s (%s s of %s), %s queued" % (
    p.get("title"), s.get("position"), p.get("duration"), s.get("queued")) if p else "nothing playing"
n = s.get("netplay")
if n:   # the phone stream (bridge_netplay.py): its song when the phone says, else where it comes from
    now = "%s from the phone %s (%s, %s)" % ("paused:" if s.get("paused") else "playing", n.get("group") or n.get("phone"),
        ("%s by %s" % (n["title"], n.get("artist"))) if n.get("title") else "no song details", "on the Echo" if n.get("streaming") else "buffering")
print("%s, %s, volume %s" % (echo, now, s.get("volume")))' 2>/dev/null || echo "NOT answering on 4301")
    v=$(tail -n 400 voice/server.log 2>/dev/null | grep -q 'connected to' && echo "connected to the Echo" || echo "NOT connected to the Echo")
    status_one resolver "$r"
    status_one bridge "$b"
    status_one voice "$v"
    e=$(grep -E 'ERROR|failed to run|Traceback' voice/server.log $MB/bridge.log 2>/dev/null | tail -3)
    [ -n "$e" ] && { printf '\n  last errors:\n'; printf '%s\n' "$e" | sed 's/^/    /'; }
    return 0
}

each() {   # $1 = start|stop: $WHAT, or all of them in order (the voice needs the bridge, the bridge the resolver)
    case "$1:$WHAT" in
        start:all) start_resolver; start_bridge; start_voice ;;
        stop:all)  stop_one voice; stop_one bridge; stop_one resolver ;;
        start:*)   "start_$WHAT" ;;
        stop:*)    stop_one "$WHAT" ;;
    esac
}

run_one() {   # in the foreground, as the services run it: the program replaces this script
    case $WHAT in
        bridge) cd $MB && exec .venv/bin/python bridge.py "$IP" --netplay "$NETPLAY" ;;
        voice)  voice_args; cd voice && exec ./run.sh "$IP" --music http://127.0.0.1:4301 $STT $TTS $PHONE $ISO $MQTT ;;
        *)      echo "run: bridge or voice" >&2; exit 2 ;;
    esac
}

install_services() {   # link openrc/echo-* into the user's OpenRC and add them to its default runlevel (started at login)
    mkdir -p "$RC_DIR"
    for s in echo-musicbridge echo-voice; do
        ln -sfn "$PWD/openrc/$s" "$RC_DIR/$s"
        rc-update --user add "$s" default > /dev/null 2>&1 || true
        say "$s installed (starts at login, restarted when it exits)"
    done
    for w in bridge voice; do
        if up "$w" && ! rc-service --user "$(svc "$w")" status > /dev/null 2>&1; then
            say "$w runs outside its service now: ./start-all.sh restart $w moves it under it (a voice restart cuts a call)"
        fi
    done
}

uninstall_services() {
    for s in echo-voice echo-musicbridge; do
        rc-service --user "$s" stop > /dev/null 2>&1 || true
        rc-update --user del "$s" default > /dev/null 2>&1 || true
        rm -f "$RC_DIR/$s"; say "$s removed (start-all.sh starts them by hand again)"
    done
}

case $CMD in
    run)       run_one ;;
    install)   install_services; exit 0 ;;
    uninstall) uninstall_services; exit 0 ;;
    status)  status; exit 0 ;;
    stop)    each stop ;;
    restart) each stop; each start ;;
    start)   each start ;;
esac

if [ "$CMD" != stop ]; then
    printf '\nmusic:  curl -X POST http://127.0.0.1:4301/play -d %s\n' "'{\"query\":\"a song\"}'"
    printf 'status: ./start-all.sh status\n'
    ADDR=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
    printf 'dashboard: http://%s:4303   (password: cd voice && .venv/bin/python dashboard.py --set-password)\n' "${ADDR:-<this PC>}"
fi
