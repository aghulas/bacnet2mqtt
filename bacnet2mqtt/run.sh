#!/usr/bin/env bash
set -euo pipefail

OPTIONS_FILE="/data/options.json"
DEFAULT_CONFIG_YAML="/config/bacnet2mqtt/config.yaml"

if [ -z "${B2M_CONFIG_FILE:-}" ] && [ -f "${DEFAULT_CONFIG_YAML}" ]; then
    export B2M_CONFIG_FILE="${DEFAULT_CONFIG_YAML}"
fi

if [ -f "${OPTIONS_FILE}" ]; then
    export B2M_LOG_LEVEL="$(jq -r '.log_level // "info"' "${OPTIONS_FILE}")"
    export B2M_BACNET_IP="$(jq -r '.bacnet_ip // "0.0.0.0/24"' "${OPTIONS_FILE}")"
    export B2M_BACNET_PORT="$(jq -r '.bacnet_port // 47808' "${OPTIONS_FILE}")"
    export B2M_DEVICE_ID="$(jq -r '.device_id // 99001' "${OPTIONS_FILE}")"
    export B2M_DISCOVERY_PREFIX="$(jq -r '.discovery_prefix // "homeassistant"' "${OPTIONS_FILE}")"
    export B2M_MQTT_HOST="$(jq -r '.mqtt_host // ""' "${OPTIONS_FILE}")"
    export B2M_MQTT_PORT="$(jq -r '.mqtt_port // 1883' "${OPTIONS_FILE}")"
    export B2M_MQTT_USERNAME="$(jq -r '.mqtt_username // ""' "${OPTIONS_FILE}")"
    export B2M_MQTT_PASSWORD="$(jq -r '.mqtt_password // ""' "${OPTIONS_FILE}")"
fi

# Découverte automatique du service MQTT via l'API Supervisor Home Assistant
if [ -n "${SUPERVISOR_TOKEN:-}" ] && [ -z "${B2M_MQTT_HOST:-}" ]; then
    MQTT_JSON="$(curl -fsSL -H "Authorization: Bearer ${SUPERVISOR_TOKEN}" http://supervisor/services/mqtt || true)"
    if [ -n "${MQTT_JSON}" ]; then
        export B2M_MQTT_HOST="$(echo "${MQTT_JSON}" | jq -r '.data.host // "core-mosquitto"')"
        export B2M_MQTT_PORT="$(echo "${MQTT_JSON}" | jq -r '.data.port // 1883')"
        export B2M_MQTT_USERNAME="$(echo "${MQTT_JSON}" | jq -r '.data.username // ""')"
        export B2M_MQTT_PASSWORD="$(echo "${MQTT_JSON}" | jq -r '.data.password // ""')"
        echo "[bacnet2mqtt] Service MQTT Supervisor détecté (${B2M_MQTT_HOST}:${B2M_MQTT_PORT})."
    fi
fi

exec python3 -m bacnet2mqtt.main
