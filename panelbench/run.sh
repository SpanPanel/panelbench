#!/usr/bin/env bash
set -euo pipefail

# Import s6-overlay container environment so Supervisor-injected vars
# (SUPERVISOR_TOKEN, etc.) are visible to this process tree.
if [ -d /run/s6/container_environment ]; then
    for _f in /run/s6/container_environment/*; do
        [ -f "$_f" ] || continue
        export "$(basename "$_f")=$(cat "$_f")"
    done
    unset _f
fi

# Read add-on options from standard HA location
OPTIONS_FILE="/data/options.json"

TICK_INTERVAL=$(jq -r '.tick_interval' "${OPTIONS_FILE}")
LOG_LEVEL=$(jq -r '.log_level' "${OPTIONS_FILE}")
DASHBOARD_ENABLED=$(jq -r '.dashboard_enabled' "${OPTIONS_FILE}")
BASE_HTTP_PORT=$(jq -r '.base_http_port // 8081' "${OPTIONS_FILE}")

# Auto-detect the address a client on the LAN reaches this add-on at. It goes
# into the leaf certificate's SAN and into the mDNS advertisement, so getting it
# wrong leaves no address a client can verify us by.
#
# This ran `ip route | awk '/default/ { print $3 }'` and took the *gateway*. The
# reasoning held for a bridge-networked container, where the default gateway is
# the host -- but this add-on sets `host_network: true` (config.yaml), so the
# container shares the host's network namespace and reads the host's routing
# table. `$3` of `default via 192.168.65.1 dev eth0` is then the upstream
# router: a neighbouring device, named in our certificate, that is not us.
#
# `ip route get` is a routing-table lookup rather than a probe -- it sends no
# packets and needs nothing at the far address to be reachable. It answers the
# question that actually matters, which source address the kernel would put on a
# reply, and stays right on an interface holding several addresses where taking
# the first one listed would not.
#
#   $ ip -4 route get 1.1.1.1
#   1.1.1.1 via 192.168.65.1 dev eth0 src 192.168.65.19 uid 0
#                                         ^^^^^^^^^^^^^ what we want
#
# Control characters are stripped because some container `ip` implementations
# emit trailing non-printables, which would break cert generation downstream.
detect_advertise_address() {
    ip -4 route get 1.1.1.1 2>/dev/null \
        | awk '{ for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit } }' \
        | tr -d '[:cntrl:]' || true
}

# An address supplied by the environment wins over detection: scripts/run-local.sh
# sets one, and an operator on a multi-homed host may need to pick which of its
# addresses the panel is known by.
ADVERTISE_ADDRESS="${ADVERTISE_ADDRESS:-$(detect_advertise_address)}"
export ADVERTISE_ADDRESS
export CERT_DIR="/data/certs"
# Source panels' passphrases and broker credentials. In /data, which only the add-on
# reads, rather than beside the configs in the folder Home Assistant shares.
export SECRETS_DIR="/data/secrets"
export BROKER_USERNAME="span"
export BROKER_PASSWORD="sim-password"

# The app's own config folder (`map: app_config`). It goes into the app's backup
# and is removed with the app.
#
# Earlier releases kept configs in Home Assistant's config folder, through the
# deprecated `map: config`, at /config/panelbench, which this app now sees
# read-only as /homeassistant/panelbench (`map: homeassistant_config`).
#
# Before that it was /config/span_simulator, which the flat SPAN Panel Simulator
# add-on also writes to and still does -- the slug changed in the rename and the
# config path did not. Two add-ons publishing incompatible schemas shared one
# config store, and because seeding only ever creates a file that is missing,
# whichever add-on got there first decided what the other one loaded, permanently.
# A host that had run the flat simulator handed PanelBench a flat-era
# default_MAIN_40.yaml with no `grid_forming` and no `islandable`, so the BESS
# published no MID and nothing said why.
LEGACY_CONFIG_DIR="/homeassistant/span_simulator"
PREVIOUS_CONFIG_DIR="/homeassistant/panelbench"
CONFIG_DIR="/config"
mkdir -p "${CONFIG_DIR}"

# Copy the configs an earlier release kept in Home Assistant's config folder into
# the app's own, once.
#
# Unlike the span_simulator folder below, the old folder is safe to copy from:
# PanelBench alone wrote it. Everything in it is copied but the `ref_*` templates,
# which belong to the release and are laid down fresh below -- clones, the history
# databases beside them, `.last_config` and the dashboard's rate cache. Nothing is
# overwritten and nothing is deleted: the old folder is mounted read-only, and
# stays as it was for the user to remove.
#
# It starts only while the app's folder holds no config of the user's, so a folder
# already in use is never mixed with the old one, and it finishes once: the done
# marker is what every later start reads, so a config deleted after the copy is
# never brought back.
#
# A start can be cut off mid-copy -- power lost, the app stopped -- and a history
# database can be large. So the in-progress marker is written before anything is
# copied, and while it is there a start resumes rather than judging the folder by
# what it already holds. Each entry is copied under a temporary name and renamed
# into place, so a name the app reads only ever holds a whole copy; a temporary
# left by a cut-off start is removed when the next one resumes. An entry that fails
# to copy is reported and the start goes on, since the original is still there,
# and the next start tries it again: the done marker is written only once every
# entry has landed.
#
# The in-progress marker lists each entry as it lands, and a resumed start copies
# only entries it does not list. So while one entry keeps failing, a config the
# user deleted after it was copied is not brought back either.
migrate_configs() {
    local old_dir="$1" new_dir="$2" done_marker in_progress src name temporary failed=0
    done_marker="${new_dir}/.config_migration_done"
    in_progress="${new_dir}/.config_migration_in_progress"
    if [ -e "${done_marker}" ]; then
        return 0
    fi

    if [ -e "${in_progress}" ]; then
        echo "Config migration: resuming a copy from ${old_dir} that an earlier start did not finish"
        for temporary in "${new_dir}"/.migrating.*; do
            [ -e "${temporary}" ] || continue
            rm -rf "${temporary}"
            echo "Config migration: removed $(basename "${temporary}"), a copy an earlier start did not finish"
        done
    else
        for src in "${new_dir}"/*.yaml "${new_dir}"/*.yml; do
            [ -f "${src}" ] || continue
            name="$(basename "${src}")"
            if [[ "${name}" != ref_* ]]; then
                echo "Config migration: ${new_dir} already holds configs, so nothing is copied from ${old_dir}"
                echo "not copied from ${old_dir}: ${new_dir} already held configs" > "${done_marker}"
                return 0
            fi
        done
        if [ ! -d "${old_dir}" ]; then
            echo "nothing to copy: ${old_dir} did not exist" > "${done_marker}"
            return 0
        fi
        echo "# copying from ${old_dir}; each entry copied so far follows" > "${in_progress}"
        echo "Config migration: copying an earlier release's configs from ${old_dir} into the app's own config folder, ${new_dir}"
    fi

    if [ ! -d "${old_dir}" ]; then
        echo "WARNING: Config migration: ${old_dir} is gone, so nothing more can be copied from it"
    else
        for src in "${old_dir}"/* "${old_dir}"/.[!.]* "${old_dir}"/..?*; do
            [ -e "${src}" ] || continue
            name="$(basename "${src}")"
            if [[ "${name}" == ref_* ]]; then
                continue
            fi
            if grep -Fxq -- "${name}" "${in_progress}"; then
                continue
            fi
            if [ -e "${new_dir}/${name}" ]; then
                echo "Config migration: ${name} is already in ${new_dir}, so it is left as it is"
                continue
            fi
            temporary="${new_dir}/.migrating.${name}"
            if cp -Rp "${src}" "${temporary}" && mv "${temporary}" "${new_dir}/${name}"; then
                printf '%s\n' "${name}" >> "${in_progress}"
                echo "Config migration: copied ${name} from ${old_dir}"
            else
                rm -rf "${temporary}"
                failed=$((failed + 1))
                echo "WARNING: Config migration: could not copy ${name} from ${old_dir}; the original is still there, and the next start tries again"
            fi
        done
    fi

    if [ "${failed}" -ne 0 ]; then
        echo "WARNING: Config migration: ${failed} of the entries in ${old_dir} are not copied yet; the next start tries them again"
        return 0
    fi
    echo "copied from ${old_dir}" > "${done_marker}"
    rm -f "${in_progress}"
    echo "Config migration: done; ${old_dir} is left as it was, for you to remove once the copies are confirmed"
}

migrate_configs "${PREVIOUS_CONFIG_DIR}" "${CONFIG_DIR}"

# Lay the shipped configs into the config directory.
#
# The `ref_*` templates belong to PanelBench: the dashboard refuses to save,
# delete or rename them, so a copy here can only ever be one a release laid
# down. The image ships only the tracked, hand-written ones -- the start builds
# the rest from the emitter's reference captures -- and they are refreshed on
# every start. Seeding them only where they were missing left an upgraded
# install on the previous release's copy, and a template that names no SPAN
# firmware release publishes the newest release's conventions, so the old copy
# silently changed what the panel published.
#
# Every other file here is the user's -- clones live in this directory, and so
# does any `default_*` template an earlier release laid down -- so it is never
# touched. Any other shipped file is seeded once, where it is missing.
seed_configs() {
    local shipped_dir="$1" config_dir="$2" src name dest
    for src in "${shipped_dir}"/*.yaml "${shipped_dir}"/*.yml; do
        [ -f "${src}" ] || continue
        name="$(basename "${src}")"
        dest="${config_dir}/${name}"
        if [ ! -f "${dest}" ]; then
            cp "${src}" "${dest}"
            echo "Seeded config: ${name}"
        elif [[ "${name}" == ref_* ]] && ! cmp -s "${src}" "${dest}"; then
            cp "${src}" "${dest}"
            echo "Refreshed shipped template: ${name}"
        fi
    done
}

seed_configs /app/configs "${CONFIG_DIR}"

# Nothing is migrated from the old directory. A file there may have been written
# by either add-on and nothing distinguishes them, so copying would reintroduce
# exactly the defect this removes. Say where the old panels are instead of
# leaving them to be discovered.
if [ -d "${LEGACY_CONFIG_DIR}" ]; then
    # `set -e` plus `pipefail` would abort the whole start-up if find tripped on a
    # permission, so a failure here means "nothing to report", not "die".
    legacy_count=$(find "${LEGACY_CONFIG_DIR}" -maxdepth 1 -type f \( -name '*.yaml' -o -name '*.yml' \) 2>/dev/null | wc -l | tr -d ' ') || legacy_count=0
    if [ "${legacy_count}" != "0" ]; then
        echo "NOTE: ${legacy_count} config(s) remain in ${LEGACY_CONFIG_DIR} (span_simulator in Home Assistant's"
        echo "NOTE: config folder), which PanelBench no longer reads. PanelBench now keeps configs in its own"
        echo "NOTE: app config folder. Copy a panel across by hand if you want it back,"
        echo "NOTE: but check it declares 'grid_forming' under 'bess:' -- configs written by the flat"
        echo "NOTE: simulator predate that key, and without it a battery publishes no MID."
    fi
fi

mkdir -p "${CERT_DIR}"

# Generate TLS certs
python3 -c "
import os
from panelbench.certs import generate_certificates
from pathlib import Path
addr = os.environ.get('ADVERTISE_ADDRESS') or None
generate_certificates(Path(os.environ['CERT_DIR']), advertise_address=addr)
"

chmod 644 "${CERT_DIR}"/*.crt "${CERT_DIR}"/*.key

# Set up Mosquitto credentials
mosquitto_passwd -b -c /app/mosquitto/passwd "${BROKER_USERNAME}" "${BROKER_PASSWORD}"
chmod 644 /app/mosquitto/passwd

# Generate Mosquitto config with correct cert paths
cat > /app/mosquitto/mosquitto.conf <<CONF
listener 18883
cafile ${CERT_DIR}/ca.crt
certfile ${CERT_DIR}/server.crt
keyfile ${CERT_DIR}/server.key
require_certificate false

allow_anonymous false
password_file /app/mosquitto/passwd

persistence false

# One subscription to ebus/5/# receives every panel's retained tree at once.
# Mosquitto's default of 1000 queued messages per client drops the excess over
# a real network, so the limit is lifted.
max_queued_messages 0

log_dest stdout
log_type warning
log_type error
log_type notice
CONF

# Start Mosquitto
mosquitto -c /app/mosquitto/mosquitto.conf -d
sleep 1

# Build simulator CLI arguments
ARGS=(
    --config-dir "${CONFIG_DIR}"
    --tick-interval "${TICK_INTERVAL}"
    --log-level "${LOG_LEVEL}"
    --base-http-port "${BASE_HTTP_PORT}"
)

if [ "${DASHBOARD_ENABLED}" = "true" ]; then
    ARGS+=(--dashboard-port 18080)
fi

exec python3 -m panelbench "${ARGS[@]}"
