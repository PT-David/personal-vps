"""Versioned program settings stored atomically alongside the portable data."""
from contextlib import closing
from copy import deepcopy
import json
from math import ceil

from probes import QUICK_LIGHT
from run_context import INGRESS


PREFERENCE_KEY = "netlab_preferences"
PREFERENCE_VERSION = 1
TARGET_LIMIT = next(target.limit for target in QUICK_LIGHT if target.key == "https_small")

DEFAULTS = {
    "display": {"font_scale": 100},
    "quick": {"ingress": "socks5", "reuse_recent": True},
    "monitor": {"duration": 300, "passive_interval": 3, "interval": 30, "max_failures": 3,
                "budget": None, "boost": False, "reserve": 0},
    "runtime": {"idle_minutes": 0},
    "data": {"retention_days": 14},
}


def choices(*items):
    return lambda value: type(value) in {int, float, str} and value in items


def integer(low, high):
    return lambda value: type(value) is int and low <= value <= high


VALIDATORS = {
    "display": {"font_scale": choices(90, 100, 112.5, 125)},
    "quick": {"ingress": choices(*INGRESS), "reuse_recent": lambda value: type(value) is bool},
    "monitor": {
        "duration": integer(60, 86_400), "passive_interval": integer(2, 5),
        "interval": integer(30, 300), "max_failures": integer(2, 10),
        "budget": lambda value: value is None or integer(0, (2880 + 12) * TARGET_LIMIT)(value),
        "boost": lambda value: type(value) is bool, "reserve": integer(0, 12 * TARGET_LIMIT),
    },
    "runtime": {"idle_minutes": lambda value: type(value) is int and value in {0, 15, 30, 60}},
    "data": {"retention_days": lambda value: type(value) is int and value in {7, 14, 30}},
}


def monitor_limit(values):
    return ceil(values["duration"] / values["interval"]) * TARGET_LIMIT + values["reserve"]


def valid_budget(values):
    budget = values["budget"]
    return budget is None or values["reserve"] <= budget <= monitor_limit(values)


def decode(raw):
    if raw is None:
        return {}, False
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}, False
    if not isinstance(parsed, dict):
        return {}, False
    version = parsed.get("version")
    if type(version) is int and version > PREFERENCE_VERSION:
        return {}, True
    return (parsed, False) if type(version) is int and version == PREFERENCE_VERSION else ({}, False)


def normalise(raw):
    values, _ = decode(raw)
    output = {"version": PREFERENCE_VERSION, **deepcopy(DEFAULTS)}
    for group, rules in VALIDATORS.items():
        overrides = values.get(group)
        if isinstance(overrides, dict):
            output[group].update({key: overrides[key] for key, rule in rules.items()
                                  if key in overrides and rule(overrides[key])})
    if not valid_budget(output["monitor"]):
        output["monitor"]["budget"] = None
    return output


def raw_preferences(conn):
    result = conn.execute("SELECT value FROM app_state WHERE key=?", (PREFERENCE_KEY,)).fetchone()
    return result[0] if result else None


def read_preferences(store):
    with closing(store.connect()) as connection:
        return normalise(raw_preferences(connection))


def save_preferences(store, group, updates, *, reset=False, field=None):
    if not isinstance(group, str) or group not in VALIDATORS:
        raise ValueError("未知设置分组。")
    rules = VALIDATORS[group]
    if reset:
        if field is not None and (not isinstance(field, str) or field not in rules):
            raise ValueError("未知设置项。")
        updates = DEFAULTS[group] if field is None else {field: DEFAULTS[group][field]}
    if not isinstance(updates, dict) or any(key not in rules or not rules[key](value)
                                            for key, value in updates.items()):
        raise ValueError("设置值超出支持范围。")
    with closing(store.connect()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        raw = raw_preferences(connection)
        if decode(raw)[1]:
            raise ValueError("检测到更新版本的设置，请使用对应版本修改。")
        current = normalise(raw)
        values = {**current[group], **updates}
        if group == "monitor" and not valid_budget(values):
            if reset:
                values["budget"] = None
            else:
                raise ValueError("总预算须包含加密采样预留，且不能超过预计请求上限。")
        if values != current[group]:
            current[group] = values
            connection.execute("INSERT INTO app_state(key,value) VALUES (?,?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                               (PREFERENCE_KEY, json.dumps(current, separators=(",", ":"))))
    return current


def monitor_defaults(preferences, overrides):
    selected = {**preferences["monitor"], **overrides}
    # A quick preset can shorten a session without changing saved defaults.
    if "budget" not in overrides:
        if selected["budget"] is None:
            selected.pop("budget")
        elif all(type(selected[key]) is int and selected[key] > 0 for key in ("duration", "interval")) \
                and type(selected["reserve"]) is int:
            selected["budget"] = min(selected["budget"], monitor_limit(selected))
            if "reserve" not in overrides:
                selected["reserve"] = min(selected["reserve"], selected["budget"])
    elif selected["budget"] is None:
        selected.pop("budget")
    return selected
