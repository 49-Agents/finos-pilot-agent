"""The provider table by prefix, and the models the firm configured.

    MODEL                the default model: anthropic:<name>, openai:<name>, cli:<name> or script
    MODELS               further models users may pick, comma separated; "id=Label" gives a model
                         its name in the picker (also the default, when listed here again)
    ANTHROPIC_API_KEY    or ANTHROPIC_AUTH_TOKEN; ANTHROPIC_BASE_URL for a gateway
    ANTHROPIC_VERSION    the `anthropic-version` header, for a gateway that needs another one
    OPENAI_API_KEY       OPENAI_BASE_URL for any OpenAI-compatible server (ending in /v1)
    MODEL_MAX_TOKENS     longest answer of one model call
    MODEL_CALL_TIMEOUT   seconds one model call may take, retries included
    MODEL_IDLE_TIMEOUT   seconds of silence that end a call. Default: 300 for anthropic:, whose
                         stream carries events while the model thinks; for openai: none, only
                         MODEL_CALL_TIMEOUT
    SCRIPT_FILE          the script of the scripted model
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Mapping
from dataclasses import replace

from . import anthropic_wire, openai_wire
from .http import Limits
from .scripted import ScriptedProvider
from .types import ModelError, Provider

_CLI_MODULE = "server.bridge.provider"
# What the two HTTP providers are built from starts like this.
_HTTP_SETTINGS = ("ANTHROPIC_", "OPENAI_", "MODEL")
_kept: dict[tuple, Provider] = {}


def get_provider(model_id: str, env: Mapping[str, str] | None = None) -> Provider:
    """The provider of a full model id. Raises ModelError when the settings do not allow it.

    An HTTP provider is made once for a model id and its settings, so that what its service
    refused is not sent to it again in the next run.
    """
    env = os.environ if env is None else env
    prefix, _, name = model_id.partition(":")
    factory = _FACTORIES.get(prefix)
    if factory is None or bool(name) == (prefix == "script"):
        raise ModelError("config", f'"{model_id}" is not a model id: it is "script" or starts '
                         "with anthropic:, openai: or cli:.")
    if prefix not in ("anthropic", "openai"):
        return factory(name, env)
    key = (model_id, *sorted((k, v) for k, v in env.items() if k.startswith(_HTTP_SETTINGS)))
    provider = _kept.get(key)
    if provider is None:
        provider = _kept[key] = factory(name, env)
    return provider


def list_models(env: Mapping[str, str] | None = None) -> list[dict]:
    """`[{"id", "name"}]` as `agents.json` lists them, the default first."""
    env = os.environ if env is None else env
    default = env.get("MODEL", "").strip()
    labels: dict[str, str] = {default: ""} if default else {}
    for entry in env.get("MODELS", "").split(","):
        model_id, _, label = (part.strip() for part in entry.partition("="))
        if model_id:
            labels[model_id] = label or labels.get(model_id, "")
    return [{"id": model_id, "name": label or model_id.partition(":")[2] or model_id}
            for model_id, label in labels.items()]


def resolve_model(requested: str | None, env: Mapping[str, str] | None = None) -> str:
    """The model of a request: the one it names if the firm offers it, or else the firm's default.

    Their app keeps its own copy of our model list and may go on naming a model the firm has since
    taken away, so such a request is not refused. Only an id the firm lists is ever returned, so
    nobody spends the firm's key on a model it did not choose.
    """
    ids = [model["id"] for model in list_models(env)]
    if not ids:
        raise ModelError("config", "No model is configured. Set MODEL.")
    return requested if requested in ids else ids[0]


def _anthropic(name: str, env: Mapping[str, str]):
    api_key = env.get("ANTHROPIC_API_KEY", "")
    auth_token = env.get("ANTHROPIC_AUTH_TOKEN", "")
    base_url = env.get("ANTHROPIC_BASE_URL", "")
    if not (api_key or auth_token or base_url):  # a gateway may need no key of ours
        raise ModelError("config", "ANTHROPIC_API_KEY is not set.")
    return anthropic_wire.AnthropicProvider(
        name, api_key=api_key, auth_token=auth_token, base_url=base_url,
        version=env.get("ANTHROPIC_VERSION", "").strip() or anthropic_wire.API_VERSION,
        max_tokens=_number(env, "MODEL_MAX_TOKENS", int, anthropic_wire.MAX_TOKENS),
        limits=_limits(env, Limits()))


def _openai(name: str, env: Mapping[str, str]):
    api_key = env.get("OPENAI_API_KEY", "")
    base_url = env.get("OPENAI_BASE_URL", "")
    if not (api_key or base_url):  # a local server needs no key
        raise ModelError("config", "OPENAI_API_KEY is not set. For a local server set "
                         "OPENAI_BASE_URL.")
    return openai_wire.OpenAIProvider(
        name, api_key=api_key, base_url=base_url,
        max_tokens=_number(env, "MODEL_MAX_TOKENS", int, None),
        limits=_limits(env, openai_wire.LIMITS))


def _script(name: str, env: Mapping[str, str]):
    path = env.get("SCRIPT_FILE", "")
    if not path:
        raise ModelError("config", "MODEL=script needs SCRIPT_FILE.")
    return ScriptedProvider.from_file(path)


def _cli(name: str, env: Mapping[str, str]):
    # Loaded only when asked for: the product's usual start has no bridge.
    try:
        module = importlib.import_module(_CLI_MODULE)
    except ModuleNotFoundError as error:
        if error.name not in ("server.bridge", _CLI_MODULE):
            raise  # something the bridge itself needs is missing
        raise ModelError("config", f"cli: models need the model bridge ({_CLI_MODULE}), which "
                         "is not part of this install.") from error
    return module.Provider(name)


_FACTORIES = {"script": _script, "anthropic": _anthropic, "openai": _openai, "cli": _cli}


def _limits(env: Mapping[str, str], default: Limits) -> Limits:
    return replace(default,
                   total=_number(env, "MODEL_CALL_TIMEOUT", float, default.total),
                   idle=_number(env, "MODEL_IDLE_TIMEOUT", float, default.idle))


def _number(env: Mapping[str, str], name: str, kind: type, default):
    value = env.get(name, "")
    if not value:
        return default
    try:
        number = kind(value)
    except ValueError:
        number = 0
    if not 0 < number < float("inf"):
        raise ModelError("config", f"{name} has to be a positive number.")
    return number
