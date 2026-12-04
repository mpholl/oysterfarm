import json
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
STATE_PATH = os.path.join(BASE_DIR, "state.json")

# webcam timelapse storage
TIMELAPSE_DIR = os.path.join(BASE_DIR, "timelapse")
STILLS_DIR = os.path.join(TIMELAPSE_DIR, "stills")
VIDEOS_DIR = os.path.join(TIMELAPSE_DIR, "videos")
LATEST_STILL_PATH = os.path.join(STILLS_DIR, "latest.jpg")
TIMELAPSE_PERIODS = ("daily", "weekly", "monthly", "yearly")

# settings adjustable from the web interface
DEFAULTS = {
    "hum_low": 80,        # if humidity lower, run humidifier
    "hum_high": 90,       # if humidity higher, stop humidifier
    "hum_purge": 95,      # if humidity higher, purge tent with fan
    "fan_on": 2 * 60,     # [s] run fan for this time
    "fan_pause": 45 * 60, # [s] switch on fan, if off for more than this time
    "humidifier_on": 5 * 60,      # [s] humidifier burst duration, while humidity < hum_low
    "humidifier_pause": 25 * 60,  # [s] pause between humidifier bursts, to let humidity diffuse before re-checking
    "purge_max": 15 * 60,  # [s] max time to run the fan while purging, once humidity is back below hum_purge
    "timelapse_interval": 10 * 60,  # [s] time between timelapse stills
    "predict_max_wait": 10 * 60,  # [s] if the bounce-back predictor keeps deferring the humidifier longer than this, start it anyway
}


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "r") as f:
            data = json.load(f)
        for key in DEFAULTS:
            if key in data:
                cfg[key] = data[key]
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return cfg


def save_config(updates):
    cfg = load_config()
    cfg.update({k: v for k, v in updates.items() if k in DEFAULTS})
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)
    return cfg


# transient runtime state (not a user-adjustable setting): a manual fan
# "run for x minutes" request, and manual on/off overrides for each device,
# both requested from the web interface
DEVICE_OVERRIDE_STATES = ("auto", "on", "off")


def _load_state():
    try:
        with open(STATE_PATH, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_state(updates):
    state = _load_state()
    state.update(updates)
    with open(STATE_PATH, "w") as f:
        json.dump(state, f, indent=2)
    return state


def get_fan_force_until():
    return _load_state().get("fan_force_until")


def set_fan_force_until(until):
    _save_state({"fan_force_until": until})


def get_device_override(device):
    return _load_state().get(f"{device}_override", "auto")


def set_device_override(device, state):
    if state not in DEVICE_OVERRIDE_STATES:
        raise ValueError(f"invalid override state: {state!r}")
    _save_state({f"{device}_override": state})


def get_timelapse_enabled():
    return bool(_load_state().get("timelapse_enabled", False))


def set_timelapse_enabled(enabled):
    _save_state({"timelapse_enabled": bool(enabled)})


def request_timelapse_snapshot():
    _save_state({"timelapse_snapshot_requested": True})


def consume_timelapse_snapshot_request():
    """Atomically check-and-clear the manual "snapshot now" request flag."""
    if _load_state().get("timelapse_snapshot_requested"):
        _save_state({"timelapse_snapshot_requested": False})
        return True
    return False


def get_predict_enabled():
    return bool(_load_state().get("predict_enabled", True))


def set_predict_enabled(enabled):
    _save_state({"predict_enabled": bool(enabled)})


def get_last_prediction():
    return _load_state().get("last_prediction")


def set_last_prediction(prediction):
    _save_state({"last_prediction": prediction})
