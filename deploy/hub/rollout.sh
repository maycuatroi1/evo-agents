#!/bin/sh
# Deploy the hub's compose project without dropping a request (docs/hub-deployment.md, section Deploying without
# downtime). For each HTTP service it starts a new container beside the running one, with the same labels and network
# aliases, waits until Docker reports it healthy (the proxy routes only to a healthy container), drains the old one,
# then stops it within its stop_grace_period. The services it does not roll are then brought up as
# `docker compose up -d` does. A new container that is not healthy within the deadline is removed, the old one keeps
# serving, and the script exits 1.
#
# Run as the compose service deployer (`docker compose run --rm deployer`), it reads the project name, the compose
# files and the env file from its own container's labels, and finds them under /src, where the deployer mounts the
# checkout. Run on a host, it takes them as `docker compose` does: -p, -f, --env-file.
#
# What a service asks for is written as labels on it in the compose file:
#   evo-agents.rollout.drain=signal:USR1   drain by sending the signal; its healthcheck then fails
#   evo-agents.rollout.drain=exec:<cmd>    drain by running <cmd> in it (docker exec); its healthcheck then fails
#   evo-agents.rollout.memory-env=<NAME>   when the host lacks the memory of a second copy, start the new one with
#                                          <NAME>=<bytes>, the resident memory past which it warms nothing more
#   evo-agents.rollout.migrations=<dir>    a revision in <dir> (repo-relative) that the running container lacks and
#                                          that sets EXPAND_ONLY_EXCEPTION: recreate (stop, then start), no rollout
#   evo-agents.rollout.retire=detach       after the drain signal, do not stop the old container: it ends itself once the
#                                          work it runs ends (worker-kg and its builds), and the script does not wait. Its
#                                          restart policy is set to "no" first, so it is not started again, and it is renamed
#                                          with the suffix -ending; the next roll
#                                          removes it once exited. While one still runs, the next roll stops the old
#                                          container as without the label, and so does a host short of memory
# A service without a drain label is stopped after the settle time once the new one is healthy.
#
# POSIX sh: the deployer image (docker:cli) has busybox and no bash. Paths must not hold spaces.
set -eu

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
LABEL=evo-agents.rollout
DEFAULT_SERVICES="api plugins web worker-kg"  # the order: the api before what calls it, the web before the worker
DEPLOYER=deployer

project="" files="" env_file="" project_dir="" services="" recreate="" build=1 others=1
ready_timeout="" settle=5 reserve_mb=1024 host_memory_kb=""

usage() {
	cat <<'EOF'
usage: rollout.sh [-p PROJECT] [-f FILE]... [--env-file FILE] [--project-directory DIR]
                  [--service NAME]... [--recreate NAME]... [--no-build] [--only]
                  [--ready-timeout SECONDS] [--settle SECONDS] [--memory-reserve MB] [--host-memory-kb KB]

  --service NAME       roll this service out (repeatable); default: api plugins web worker-kg, those the
                       compose project has
  --recreate NAME      take the recreate path for this service: stop the old container, then start the new
  --no-build           do not run `docker compose build` first
  --only               leave the services it does not roll as they are
  --ready-timeout S    seconds a new container has to turn healthy; default: its start_period plus 60
  --settle S           seconds between a container leaving the proxy and its stop; default 5
  --memory-reserve MB  memory the host keeps free beside a second copy; default 1024
  --host-memory-kb KB  the memory the host has available; default: MemAvailable of /proc/meminfo
EOF
}

log() { printf 'rollout: %s\n' "$*" >&2; }
die() {
	log "$*"
	exit 1
}

while [ $# -gt 0 ]; do
	case "$1" in
	-p | --project-name) project=$2 && shift ;;
	-f | --file) files="$files $2" && shift ;;
	--env-file) env_file=$2 && shift ;;
	--project-directory) project_dir=$2 && shift ;;
	--service) services="$services $2" && shift ;;
	--recreate) recreate="$recreate $2" && shift ;;
	--no-build) build=0 ;;
	--only) others=0 ;;
	--ready-timeout) ready_timeout=$2 && shift ;;
	--settle) settle=$2 && shift ;;
	--memory-reserve) reserve_mb=$2 && shift ;;
	--host-memory-kb) host_memory_kb=$2 && shift ;;
	-h | --help) usage && exit 0 ;;
	*) usage >&2 && exit 2 ;;
	esac
	shift
done

# Inside the deployer: the labels compose set on this container name the project and its files as host paths; the
# checkout is mounted at /src, so a host path under the mount's source is read under /src.
if [ -z "$project" ] && [ -f /.dockerenv ] && self=$(docker inspect "$(hostname)" 2>/dev/null); then
	label() { docker inspect -f "{{index .Config.Labels \"$1\"}}" "$(hostname)"; }
	project=$(label com.docker.compose.project)
	source=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/src"}}{{.Source}}{{end}}{{end}}' "$(hostname)")
	[ -n "$source" ] || die "the deployer must mount the checkout at /src"
	inside() { printf '/src%s' "${1#"$source"}"; }
	for file in $(label com.docker.compose.project.config_files | tr ',' ' '); do
		files="$files $(inside "$file")"
	done
	project_dir=$(inside "$(label com.docker.compose.project.working_dir)")
	found=$(label com.docker.compose.project.environment_file)
	[ -z "$found" ] || env_file=$(inside "${found%%,*}")
	unset self
fi

args=""
[ -z "$project" ] || args="$args -p $project"
[ -z "$project_dir" ] || args="$args --project-directory $project_dir"
for file in $files; do args="$args -f $file"; done
[ -z "$env_file" ] || args="$args --env-file $env_file"
# shellcheck disable=SC2086 # the arguments are words without spaces
dc() { docker compose $args "$@"; }

project=${project:-$(dc config --format json | sed -n 's/^ *"name": *"\([^"]*\)".*/\1/p' | head -1)}
[ -n "$project" ] || die "no compose project: pass -p"
active=$(dc config --services)
has() { printf '%s\n' "$active" | grep -qx "$1"; }
if [ -z "$services" ]; then
	for name in $DEFAULT_SERVICES; do
		! has "$name" || services="$services $name"
	done
fi
for name in $services; do has "$name" || die "$name is not a service of $project (or its profile is off)"; done
log "project $project: rolling out$services"

# The running containers of a service (not the one-off ones of `run`), and those of it that are not running.
listed() {
	docker ps -q --no-trunc --filter "label=com.docker.compose.project=$project" \
		--filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False
}
# A container that ends itself after a detached drain is renamed with the suffix -ending.
is_detached() { case "$(name_of "$1")" in *-ending) return 0 ;; *) return 1 ;; esac; }
running() {
	for each in $(listed "$1"); do is_detached "$each" || echo "$each"; done
}
detached() {
	for each in $(listed "$1"); do ! is_detached "$each" || echo "$each"; done
}
stale() {
	docker ps -aq --no-trunc --filter "label=com.docker.compose.project=$project" \
		--filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False \
		--filter status=created --filter status=exited --filter status=dead
}
name_of() { docker inspect -f '{{.Name}}' "$1" | sed 's,^/,,'; }
label_of() { docker inspect -f "{{index .Config.Labels \"$LABEL.$2\"}}" "$1"; }
seconds() { echo $(($1 / 1000000000)); }  # a duration of docker inspect, in nanoseconds
health() {  # interval, timeout, retries and start period, in seconds; Docker's defaults where unset
	set -- $(docker inspect -f '{{with .Config.Healthcheck}}{{printf "%d %d %d %d" .Interval .Timeout .Retries .StartPeriod}}{{end}}' "$1") 0 0 0 0
	interval=$(seconds "$1") timeout=$(seconds "$2") retries=$3 start=$(seconds "$4")
	[ "$interval" -gt 0 ] || interval=30
	[ "$timeout" -gt 0 ] || timeout=30
	[ "$retries" -gt 0 ] || retries=3
}
state() { docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$1"; }

# Wait until the container is healthy (running, for one without a healthcheck); 1 when it is not by the deadline,
# exits or turns unhealthy.
wait_ready() {
	health "$1"
	limit=${ready_timeout:-$((start + 60))}
	deadline=$(($(date +%s) + limit))
	while :; do
		case "$(state "$1")" in
		"running healthy" | "running none") return 0 ;;
		"running unhealthy") log "$(name_of "$1") turned unhealthy" && return 1 ;;
		running*) ;;
		*) log "$(name_of "$1") is $(state "$1")" && return 1 ;;
		esac
		if [ "$(date +%s)" -ge "$deadline" ]; then
			log "$(name_of "$1") not healthy within ${limit} s"
			return 1
		fi
		sleep 2
	done
}

# Take the old container out of the proxy (its healthcheck fails once drained) and stop it within its grace.
retire() {
	how=$(label_of "$1" drain)
	name=$(name_of "$1")
	if [ "$(label_of "$1" retire)" = detach ] && [ -n "$how" ] && [ "$detach" = 1 ]; then
		docker update --restart=no "$1" >/dev/null
		docker rename "$1" "$name-ending"
		case "$how" in
		signal:*) docker kill --signal "${how#signal:}" "$1" >/dev/null ;;
		# shellcheck disable=SC2086 # the command's words
		exec:*) docker exec "$1" ${how#exec:} ;;
		esac
		log "$name draining: it ends itself once its work ends, and is not stopped"
		return 0
	fi
	case "$how" in
	signal:*) docker kill --signal "${how#signal:}" "$1" >/dev/null ;;
	# shellcheck disable=SC2086 # the command's words
	exec:*) docker exec "$1" ${how#exec:} ;;
	"") ;;
	*) log "$name: unknown $LABEL.drain '$how'; stopping it without a drain" && how="" ;;
	esac
	if [ -n "$how" ] && [ "$(state "$1")" != "running none" ]; then
		health "$1"
		limit=$((interval * (retries + 1) + timeout + 10))
		deadline=$(($(date +%s) + limit))
		log "$name draining (up to ${limit} s)"
		while [ "$(state "$1")" = "running healthy" ] || [ "$(state "$1")" = "running starting" ]; do
			if [ "$(date +%s)" -ge "$deadline" ]; then
				log "$name still healthy after ${limit} s; stopping it anyway"
				break
			fi
			sleep 1
		done
	fi
	sleep "$settle"  # the proxy reads the health change, and the requests under way end
	docker stop "$1" >/dev/null  # within the StopTimeout compose set from stop_grace_period
	docker rm "$1" >/dev/null
	log "$name stopped"
}

# The bytes of anonymous memory (resident, not cache) of a container's cgroup; empty when not readable.
used_by() {
	docker exec "$1" cat /sys/fs/cgroup/memory.stat 2>/dev/null | awk '$1 == "anon" || $1 == "total_rss" { print $2; exit }'
}

# The environment of the new container: NAME=<bytes> when the host lacks the memory a second copy of the old one takes.
memory_env() {
	var=$(label_of "$1" memory-env)
	[ -n "$var" ] || return 0
	used=$(used_by "$1")
	available=${host_memory_kb:-$(awk '$1 == "MemAvailable:" { print $2 }' /proc/meminfo)}
	if [ -z "$used" ] || [ -z "$available" ]; then
		log "memory: not read (container ${used:-?} B, host ${available:-?} kB); the new copy warms as usual" && return 0
	fi
	room=$((available * 1024 - reserve_mb * 1048576))
	mib() { echo $(($1 / 1048576)); }
	if [ "$room" -ge "$used" ]; then
		log "memory: host has $(mib $((available * 1024))) MiB available, $(name_of "$1") holds $(mib "$used") MiB: a full warm"
		return 0
	fi
	[ "$room" -gt 0 ] || room=1
	log "memory: host has $(mib $((available * 1024))) MiB available, $(name_of "$1") holds $(mib "$used") MiB:" \
		"the new copy warms until it holds $(mib "$room") MiB ($var=$room)"
	printf '%s=%s' "$var" "$room"
}

# Whether the host has the memory to keep the old containers running beside the new ones while they end their work;
# true when the label asks nothing, or the memory is not readable (the rollout then waits for nothing it could not do).
fits_beside() {
	[ "$(label_of "$(printf '%s\n' "$1" | head -1)" retire)" = detach ] || return 0
	held=0
	for each in $1; do
		bytes=$(used_by "$each")
		held=$((held + ${bytes:-0}))
	done
	available=${host_memory_kb:-$(awk '$1 == "MemAvailable:" { print $2 }' /proc/meminfo)}
	[ -n "$available" ] && [ "$held" -gt 0 ] || return 0
	if [ $((available * 1024 - reserve_mb * 1048576)) -ge "$held" ]; then return 0; fi
	log "memory: the host has $((available / 1024)) MiB available and the old containers hold $((held / 1048576)) MiB: they are stopped, not left to end their work"
	return 1
}

# Whether this deploy brings a revision of the label's directory that the running container lacks and that marks an
# exception to expand only (AGENTS.md, section Migrations): the old code cannot run on that schema.
breaks_schema() {
	dir=$(label_of "$1" migrations)
	[ -n "$dir" ] || return 1
	marked=$(grep -l '^EXPAND_ONLY_EXCEPTION *=' "$ROOT/$dir"/*.py 2>/dev/null || true)
	[ -n "$marked" ] || return 1
	known=$(docker exec "$1" python -c 'import importlib, pathlib, sys
top, rest = sys.argv[1].split("/", 1)
print("\n".join(p.name for p in (pathlib.Path(importlib.import_module(top).__file__).parent / rest).glob("*.py")))' \
		"$dir" 2>/dev/null) || log "the revisions of $(name_of "$1") were not read: every marked one counts as new"
	for file in $marked; do
		if ! printf '%s\n' "$known" | grep -qx "$(basename "$file")"; then
			log "$(basename "$file") sets EXPAND_ONLY_EXCEPTION and is new: recreate, no rollout"
			return 0
		fi
	done
	return 1
}

roll() {
	service=$1
	for gone in $(stale "$service"); do docker rm "$gone" >/dev/null; done  # compose would start them, old config
	old=$(running "$service")
	count=$(printf '%s\n' "$old" | grep -c . || true)
	first=$(printf '%s\n' "$old" | head -1)
	ending=$(detached "$service")
	kept=$(printf '%s\n' "$ending" | grep -c . || true)
	detach=1
	if [ "$kept" -gt 0 ]; then
		detach=0
		log "$service: $kept of an earlier deploy still end their work; the old ones are stopped, not detached"
		if [ "$count" -eq 0 ]; then
			for each in $ending; do docker stop "$each" >/dev/null && docker rm "$each" >/dev/null; done
			kept=0
		fi
	fi
	path=rollout
	if [ "$count" -eq 0 ]; then
		path=start
	elif printf ' %s ' "$recreate" | grep -q " $service " || breaks_schema "$first"; then
		path=recreate
	fi
	log "$service: $path ($count running)"
	if [ "$path" != rollout ]; then
		for each in $ending; do docker stop "$each" >/dev/null && docker rm "$each" >/dev/null; done
		[ "$path" = start ] || dc up -d --no-deps --force-recreate "$service"
		[ "$path" = recreate ] || dc up -d --no-deps "$service"
		for new in $(running "$service"); do wait_ready "$new" || die "$service is not healthy"; done
		return 0
	fi
	[ "$detach" -eq 0 ] || fits_beside "$old" || detach=0
	extra=$(memory_env "$first")
	# shellcheck disable=SC2086 # empty, or one NAME=value word
	env $extra docker compose $args up -d --no-deps --no-recreate --scale "$service=$((count * 2 + kept))" "$service"
	new=$(running "$service" | grep -vxF "$old" || true)
	[ -n "$new" ] || die "$service: no new container started"
	for container in $new; do
		if ! wait_ready "$container"; then
			docker logs --tail 30 "$container" >&2 2>&1 || true
			for container in $new; do
				docker stop "$container" >/dev/null 2>&1 || true
				docker rm -f "$container" >/dev/null 2>&1 || true
			done
			die "$service: the new container was removed; the old one still serves"
		fi
		log "$(name_of "$container") healthy"
	done
	for container in $old; do retire "$container"; done
}

if [ "$build" -eq 1 ]; then
	dc build
fi
for service in $services; do roll "$service"; done
if [ "$others" -eq 1 ]; then
	rest=""
	for name in $active; do
		case " $services $DEPLOYER " in *" $name "*) ;; *) rest="$rest $name" ;; esac
	done
	if [ -n "$rest" ]; then
		log "up:$rest"
		# shellcheck disable=SC2086 # service names
		dc up -d --no-deps --remove-orphans $rest
	fi
fi
log "done"
