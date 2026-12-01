"""Semantic merge for concurrently updated crypto alert storage."""
import json
import sys
from copy import deepcopy


def _merge_seen(remote, local, limit=1200):
    merged = {}
    for entry in list(remote or []) + list(local or []):
        if not isinstance(entry, dict):
            continue
        key = entry.get("id") or entry.get("url")
        if not key:
            key = "{}|{}".format(entry.get("symbol", ""), entry.get("title", ""))
        old = merged.get(key)
        if old is None or float(entry.get("ts", 0) or 0) >= float(old.get("ts", 0) or 0):
            merged[key] = deepcopy(entry)
    return sorted(merged.values(), key=lambda x: float(x.get("ts", 0) or 0))[-limit:]


def _merge_history(remote, local, limit=500):
    by_sample = {}
    for entry in list(remote or []) + list(local or []):
        if not isinstance(entry, dict):
            continue
        try:
            key = (float(entry["timestamp"]), float(entry["price"]))
        except (KeyError, TypeError, ValueError):
            continue
        by_sample[key] = {"timestamp": key[0], "price": key[1]}
    return sorted(by_sample.values(), key=lambda x: x["timestamp"])[-limit:]


def merge_storage(remote, local):
    """Merge local run state onto latest remote state without dropping news IDs."""
    result = deepcopy(remote if isinstance(remote, dict) else {})
    local = local if isinstance(local, dict) else {}

    for key, value in local.items():
        if key == "news_seen":
            continue
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            merged_token = deepcopy(result[key])
            for subkey, subvalue in value.items():
                if subkey == "price_history":
                    merged_token[subkey] = _merge_history(
                        merged_token.get(subkey, []), subvalue
                    )
                elif subkey == "alert_levels" and isinstance(subvalue, dict):
                    old_levels = merged_token.get(subkey, {})
                    if not isinstance(old_levels, dict):
                        old_levels = {}
                    levels = deepcopy(old_levels)
                    for interval, state in subvalue.items():
                        if not isinstance(state, dict):
                            levels[interval] = state
                            continue
                        old_state = levels.get(interval, {})
                        if not isinstance(old_state, dict):
                            old_state = {}
                        combined = deepcopy(old_state)
                        combined.update(state)
                        old_times = old_state.get("last_alert_at", {})
                        new_times = state.get("last_alert_at", {})
                        if isinstance(old_times, dict) and isinstance(new_times, dict):
                            combined["last_alert_at"] = {
                                name: max(float(old_times.get(name, 0) or 0),
                                          float(new_times.get(name, 0) or 0))
                                for name in set(old_times) | set(new_times)
                            }
                        levels[interval] = combined
                    merged_token[subkey] = levels
                else:
                    merged_token[subkey] = deepcopy(subvalue)
            result[key] = merged_token
        else:
            result[key] = deepcopy(value)

    result["news_seen"] = _merge_seen(
        result.get("news_seen", []), local.get("news_seen", [])
    )
    return result


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: merge_storage.py REMOTE.json LOCAL.json OUTPUT.json")
    with open(sys.argv[1], encoding="utf-8") as file:
        remote_data = json.load(file)
    with open(sys.argv[2], encoding="utf-8") as file:
        local_data = json.load(file)
    with open(sys.argv[3], "w", encoding="utf-8") as file:
        json.dump(merge_storage(remote_data, local_data), file, indent=4, ensure_ascii=False)
