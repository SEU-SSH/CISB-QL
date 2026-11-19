"""Use .env DS credentials first; fail over on API errors, never on query quality."""

import asyncio
from contextlib import AsyncExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import os
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from openai import AsyncOpenAI, APIConnectionError, APIError, APIStatusError, APITimeoutError

from .protocol import BackendError, redact, validate_response


class ResponsesBackend:
    def __init__(self, config, api_key, base_url, http_client=None):
        self.config = config
        self.client = AsyncOpenAI(api_key=api_key, base_url=base_url, max_retries=0,
                                  timeout=config["timeout_seconds"], http_client=http_client)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.client.close()

    async def generate(self, instructions, input_items, trace, *, tools=None, tool_choice="auto"):
        request = {"model": self.config["model"], "instructions": instructions, "input": input_items,
                   "temperature": self.config["temperature"],
                   "max_output_tokens": self.config["max_output_tokens"]}
        if tools is not None:
            request.update(tools=tools, tool_choice=tool_choice, parallel_tool_calls=False)
        # Only connection failures get one retry, within the same candidate attempt.
        for retry in range(2):
            event = {"retry": retry, "request": deepcopy(request)}
            trace.append(event)
            started = time.monotonic()
            try:
                response = await asyncio.wait_for(self.client.responses.create(**request),
                                                  self.config["timeout_seconds"])
                event["response"] = response.model_dump(mode="json", exclude_none=True)
                validate_response(event["response"])
                return event["response"]
            except BackendError as error:
                event["error"] = {"type": type(error).__name__, "message": str(error)}
                raise
            except (TimeoutError, APITimeoutError) as error:
                event["error"] = {"type": type(error).__name__, "message": str(error)}
                raise BackendError("model_timeout: no code repair attempted") from error
            except APIConnectionError as error:
                event["error"] = {"type": type(error).__name__, "message": str(error)}
                if retry == 1:
                    raise BackendError(f"model_transport_error: {error}") from error
            except APIStatusError as error:
                event["error"] = {"type": type(error).__name__, "message": str(error),
                                  "status_code": error.status_code}
                raise BackendError(f"model_api_error ({error.status_code}): {error}") from error
            except APIError as error:
                event["error"] = {"type": type(error).__name__, "message": str(error)}
                raise BackendError(f"model_protocol_error: {error}") from error
            except asyncio.CancelledError:
                event["error"] = {"type": "CancelledError", "message": "request cancelled"}
                raise
            finally:
                event["seconds"] = time.monotonic() - started


@dataclass(frozen=True)
class Profile:
    name: str
    model: str
    api_key: str = field(repr=False)
    api_url: str = field(repr=False)
    source: str = ""

    def public(self):
        return {"name": self.name, "model": self.model, "source": self.source,
                "api_host": urlsplit(self.api_url).hostname,
                "api_url_sha256": hashlib.sha256(self.api_url.encode()).hexdigest()}


@dataclass
class ProviderPlan:
    profiles: list
    sensitive: tuple = field(repr=False)
    events: list = field(default_factory=list)
    active: int = 0

    def public(self):
        return {"profiles": [profile.public() for profile in self.profiles],
                "initial_profile": self.profiles[0].name,
                "policy": ".env DS pair first; FALLBACK_DS pair on missing configuration or API failure; sticky within batch"}


def load_providers(env_file, default_model, environ=None):
    """Select complete credential pairs without mutating the process environment.

    An explicit (even empty) pair in .env takes precedence over that pair in the
    process environment. Legacy QL_* variables are deliberately not consulted.
    """
    values = dotenv_values(env_file)
    environ = os.environ if environ is None else environ

    def setting(name, default=None):
        value = values[name] if name in values else environ.get(name)
        return value.strip() if isinstance(value, str) and value.strip() else default

    common_model = setting("DS_MODEL_NAME", default_model)
    profiles, rejected, sensitive = [], [], []
    for label, prefix in (("primary", "DS"), ("fallback", "FALLBACK_DS")):
        key_name, url_name = prefix + "_API_KEY", prefix + "_API_URL"
        from_file = key_name in values or url_name in values
        source = values if from_file else environ
        key, url = source.get(key_name), source.get(url_name)
        key = key.strip() if isinstance(key, str) else ""
        url = url.strip() if isinstance(url, str) else ""
        sensitive.extend(value for value in (key, url) if value)
        if not key or not url:
            rejected.append({"profile": label, "reason": "missing complete key/URL pair"})
            continue
        if any(ord(char) < 32 or ord(char) == 127 for char in key):
            rejected.append({"profile": label, "reason": "invalid API key characters"})
            continue
        try:
            parsed = urlsplit(url)
            valid = (parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username
                     and not parsed.password and not parsed.query and not parsed.fragment
                     and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url))
            parsed.port
        except ValueError:
            valid = False
        if not valid:
            rejected.append({"profile": label, "reason": "invalid API URL"})
            continue
        model = setting("FALLBACK_DS_MODEL_NAME", common_model) if label == "fallback" else common_model
        profiles.append(Profile(label, model, key, url,
                                (".env:" if from_file else "environment:") + key_name + "/" + url_name))
    if not profiles:
        raise ValueError("Configure DS_API_KEY/DS_API_URL or FALLBACK_DS_API_KEY/FALLBACK_DS_API_URL as a complete pair")
    plan = ProviderPlan(profiles, tuple(sensitive))
    plan.events.append({"event": "configured", "selected": profiles[0].name,
                        "unavailable_configurations": rejected})
    return plan


class FailoverBackend:
    """Keep an API failover active across subsequent module requests."""

    def __init__(self, config, plan, backend_factory=ResponsesBackend):
        self.config, self.plan, self.backend_factory = config, plan, backend_factory
        self.stack = AsyncExitStack()
        self.backends = []

    async def __aenter__(self):
        try:
            for profile in self.plan.profiles:
                backend = self.backend_factory({**self.config, "model": profile.model},
                                               profile.api_key, profile.api_url)
                self.backends.append(await self.stack.enter_async_context(backend))
        except BaseException:
            await self.stack.aclose()
            raise
        return self

    async def __aexit__(self, *args):
        await self.stack.aclose()

    async def generate(self, instructions, input_items, trace, **kwargs):
        while True:
            index = self.plan.active
            profile = self.plan.profiles[index]
            start = len(trace)
            try:
                return await self.backends[index].generate(instructions, input_items, trace, **kwargs)
            except BackendError as error:
                if index + 1 >= len(self.plan.profiles):
                    raise
                self.plan.active = index + 1
                self.plan.events.append({"event": "api_failover", "from": profile.name,
                                        "to": self.plan.profiles[self.plan.active].name,
                                        "at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
                                        "reason": redact(str(error), self.plan.sensitive)})
            finally:
                for event in trace[start:]:
                    event["provider"] = profile.public()
