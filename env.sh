#!/usr/bin/env bash
_ROOT="$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]:-$0}")")"
export CAMOU_PLUS_ROOT="$_ROOT"
export XDG_CACHE_HOME="$_ROOT/.cache"
export XDG_CONFIG_HOME="$_ROOT/.config"
case ":${PATH:-}:" in
    *":$_ROOT/.venv/bin:"*) ;;
    *) export PATH="$_ROOT/.venv/bin${PATH:+:$PATH}" ;;
esac
