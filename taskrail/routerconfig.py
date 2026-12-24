"""What router.json may contain. A setting TaskRail does not know is refused by name before a key is read or a request is made:
a guessed or mistyped name (`base_url` on an OpenAI account, `providr`) must not send a key to the default provider."""
from __future__ import annotations

import datetime, difflib, json, urllib.parse

# A name that starts with "_" and the four words in NOTES are comments and always allowed.
NOTES = {"note", "notes", "comment", "description"}
TOP = {"accounts", "tiers", "usd_per_1m", "default_account", "daily_token_cap", "cache_24h_models", "max_output_tokens_per_call", "spend_log",
       "route_log", "policy", "pools", "allow_shared_data", "allow_metered", "economic_routing", "resources_home", "task_classes"}
ACCOUNT = {"kind", "provider", "api_key_env", "key_var", "env_file", "base_url", "anthropic_version", "prompt_cache", "tiers", "spend_log",
           "limit", "credit_usd", "reserve_usd", "expires", "pace_multiplier", "free", "shared_data", "disabled", "reserve", "reserve_for",
           "cmd", "host", "home", "home_env", "env_set", "env_drop", "env_keep", "timeout_s", "cap", "meter", "paid", "allow_paid_wrapper",
           "usd_per_request", "usage_format", "output_format", "subscription", "auth_probe", "file_tools_only_note"}
PRICE = {"in", "cached", "out", "cache_write", "long_prompt_mult", "long_prompt_over"}
DEFAULT_URL = {"openai": "https://api.openai.com", "anthropic": "https://api.anthropic.com"}


DICTS = {"tiers", "usd_per_1m", "daily_token_cap", "policy", "pools", "task_classes", "meter", "auth_probe", "env_set"}
TEXTS = {"provider", "kind", "api_key_env", "key_var", "env_file", "base_url", "anthropic_version", "spend_log", "route_log", "limit", "expires", "host",
         "home", "default_account", "resources_home"}
NUMBERS = {"credit_usd", "reserve_usd", "pace_multiplier", "timeout_s", "max_output_tokens_per_call"}  # `cap` and `usd_per_request` may be text: they are converted


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_note(key):
    return str(key).startswith("_") or key in NOTES


def _kinds(where, given):
    """Settings whose value has the wrong JSON type. The value is never repeated: it may be a key in the wrong place."""
    for key, value in given.items():
        if value is None and key not in ("reserve_usd", "pace_multiplier", "max_output_tokens_per_call"):
            continue  # null is the same as leaving it out
        cli_text = key in ("credit_usd", "timeout_s") and given.get("kind") == "cli" and isinstance(value, str)
        want = "an object {...}" if key in DICTS and not isinstance(value, dict) else "text" if key in TEXTS and not isinstance(value, str) else \
            "a number" if key in NUMBERS and not _number(value) and not (cli_text and key == "credit_usd") else \
            "a list of texts" if key == "cmd" and not (isinstance(value, list) and value and all(isinstance(x, str) for x in value)) else None
        if want:
            yield f"{where}: {key!r} must be {want}"
    if isinstance(given.get("tiers"), dict) and any(not isinstance(m, str) for t, m in given["tiers"].items() if not _is_note(t)):
        yield f"{where}: every entry of 'tiers' must be a model name"
    if isinstance(given.get("expires"), str):
        try:
            datetime.date.fromisoformat(given["expires"])
        except ValueError:
            yield f"{where}: 'expires' must be a date like 2027-01-31"
    if isinstance(given.get("base_url"), str):
        try:
            url = urllib.parse.urlsplit(given["base_url"])
            good = url.scheme in ("http", "https") and url.hostname and (url.port or True)
        except ValueError:
            good = False
        if not good:
            yield f"{where}: 'base_url' is not a web address"


def malformed(cfg):
    """Values of the wrong type: the router and `taskrail-onboard` could not even read them."""
    if not isinstance(cfg, dict) or not isinstance(cfg.get("accounts"), dict):
        return ["it needs an \"accounts\" section"]
    out = list(_kinds("top level", cfg))
    for name, acct in cfg["accounts"].items():
        out += _kinds(f"account {name!r}", acct) if isinstance(acct, dict) else [f"account {name!r}: its settings must be an object {{...}}"]
    for section, inner in (("usd_per_1m", "price"), ("daily_token_cap", "cap")):
        for model, value in (cfg.get(section) if isinstance(cfg.get(section), dict) else {}).items():
            if _is_note(model):
                continue
            if inner == "cap" and not _number(value):
                out.append(f"daily_token_cap of {model!r} must be a number")
            if inner == "price" and not isinstance(value, dict):
                out.append(f"price of {model!r} must be an object {{\"in\": ..., \"cached\": ..., \"out\": ...}}")
            elif inner == "price" and any(not _number(v) for k, v in value.items() if k in PRICE):
                out.append(f"price of {model!r}: every value must be a number")
    return out


def address(acct):
    """The server that receives this API account's key. OpenAI accounts have one fixed address."""
    provider = acct.get("provider", "openai")
    url = (acct.get("base_url") if provider == "anthropic" else None) or DEFAULT_URL.get(provider, "")
    return urllib.parse.urlsplit(str(url)).netloc.rpartition("@")[2] or "an unknown address"


def _unknown(where, given, known):
    for key in given:
        if key in known or _is_note(key):
            continue
        near = difflib.get_close_matches(str(key), sorted(known), 1, 0.75)
        yield f"{where}: unknown setting {key!r}" + (f" (did you mean {near[0]!r}?)" if near else "")


def problems(cfg):
    """Everything in this configuration the router does not understand, as sentences."""
    out = malformed(cfg)
    if out:
        return out
    out = list(_unknown("top level", cfg, TOP))
    for name, acct in cfg["accounts"].items():
        out += _unknown(f"account {name!r}", acct, ACCOUNT)
        if acct.get("cmd") and acct.get("kind") != "cli":  # any other kind was always an API account; with a command it is a slip, and its key would be used
            out.append(f"account {name!r}: it has 'cmd', but its kind is not \"cli\"")
        elif acct.get("kind") != "cli" and "base_url" in acct and acct.get("provider", "openai") != "anthropic":
            out.append(f"account {name!r}: 'base_url' works only with \"provider\": \"anthropic\"; the key of this account would go to {address(acct)}")
    for model, price in (cfg.get("usd_per_1m") or {}).items():
        if isinstance(price, dict):
            out += _unknown(f"price of {model!r}", price, PRICE)
    return out


def require_known(cfg, path):
    bad = problems(cfg)
    if bad:
        raise SystemExit(f"router config refused, nothing was sent: {'; '.join(bad)}. Correct {path} (settings: docs/PROVIDERS.md).")
    return cfg


def load(path):
    """The configuration, checked. SystemExit with one sentence when it cannot be used."""
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as ex:
        raise SystemExit(f"router config refused, nothing was sent: {path} is not valid JSON ({ex}).")
    return require_known(cfg, path)


def model_problems(cfg, acct):
    """Why the router would refuse this API account's models, whatever its budget."""
    tiers = acct.get("tiers") or cfg.get("tiers")
    if not tiers:
        return ["no model is set: add \"tiers\""]
    prices, by_model, out = cfg.get("usd_per_1m") or {}, {}, []
    for tier, model in tiers.items():
        if not _is_note(tier):
            by_model.setdefault(model, []).append(tier)
    for model, names in by_model.items():
        price, use = prices.get(model), f"model {model} (tier {', '.join(names)})"
        if price is None:
            out.append(f"{use} has no price in usd_per_1m, so its runs are refused")
        elif any(k not in price for k in ("in", "cached", "out")):
            out.append(f"the price of {use} lacks {', '.join(repr(k) for k in ('in', 'cached', 'out') if k not in price)}, so its runs are refused")
        elif acct.get("limit") == "daily_token_cap" and model not in (cfg.get("daily_token_cap") or {}):
            out.append(f"{use} has no entry in daily_token_cap, so its runs are refused")
    if acct.get("limit", "none") not in ("none", "daily_token_cap") and acct.get("credit_usd") is None:
        out.append("its dollar limit needs credit_usd, so every run is refused")
    return out
