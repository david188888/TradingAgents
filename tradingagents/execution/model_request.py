"""One provider request with injected lifecycle hooks, without a research journal."""

import re
from collections.abc import Callable

from openai import APIStatusError

from tradingagents.llm_clients.chatgpt_errors import ChatGPTError
from tradingagents.llm_clients.chatgpt_policy import validate_request_policy
from tradingagents.llm_clients.provider_kwargs import provider_llm_kwargs


def _token_usage(response) -> dict[str, int]:
    def mapping(value):
        return value if isinstance(value, dict) else {}

    usage = mapping(getattr(response, "usage_metadata", None))
    raw = mapping(mapping(getattr(response, "response_metadata", None)).get("token_usage"))
    input_details = mapping(usage.get("input_token_details"))
    output_details = mapping(usage.get("output_token_details"))
    prompt_details = mapping(raw.get("prompt_tokens_details"))
    completion_details = mapping(raw.get("completion_tokens_details"))
    counters = {
        "input_tokens": (usage.get("input_tokens"), raw.get("prompt_tokens")),
        "output_tokens": (usage.get("output_tokens"), raw.get("completion_tokens")),
        "cached_tokens": (input_details.get("cache_read"), prompt_details.get("cached_tokens")),
        "cache_creation_tokens": (input_details.get("cache_creation"), raw.get("cache_creation_input_tokens"),
                                  prompt_details.get("cache_creation_input_tokens")),
        "reasoning_tokens": (output_details.get("reasoning"), completion_details.get("reasoning_tokens")),
    }
    normalized = {}
    for key, candidates in counters.items():
        for value in candidates:
            if type(value) is int and value >= 0:
                normalized[key] = value
                break
    # Within one reported request, zero is an observation; a missing counter is not.
    return normalized if {"input_tokens", "output_tokens"} <= normalized.keys() else {}


def truncated_completion(exc: Exception):
    """The SDK raises instead of returning a length-limited choice; its usage is still billed."""
    completion = getattr(exc, "completion", None)
    choices = getattr(completion, "choices", None)
    if not choices or getattr(choices[0], "finish_reason", None) != "length":
        return None
    return completion


def _completion_usage(completion) -> dict[str, int]:
    """Read usage from a raw SDK completion, which does not use LangChain metadata."""
    usage = getattr(completion, "usage", None)
    details = getattr(usage, "completion_tokens_details", None)
    values = {
        "input_tokens": getattr(usage, "prompt_tokens", None),
        "output_tokens": getattr(usage, "completion_tokens", None),
        "reasoning_tokens": getattr(details, "reasoning_tokens", None),
    }
    normalized = {key: value for key, value in values.items() if type(value) is int and value >= 0}
    return normalized if {"input_tokens", "output_tokens"} <= normalized.keys() else {}


def safe_model_error(category: str, exc: Exception) -> dict:
    """Record typed diagnostics, never the exception message, body or request."""
    result = {"category": category, "error_class": type(exc).__name__}
    if exc.__cause__ is not None:
        result["cause_class"] = type(exc.__cause__).__name__
    if isinstance(exc, APIStatusError):
        result["http_status"] = exc.status_code
        if isinstance(exc.code, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,63}", exc.code):
            result["provider_code"] = exc.code
        request_id = exc.request_id
        if (isinstance(request_id, str) and not request_id.lower().startswith(('sk-', 'token-', 'key-'))
                and re.fullmatch(r"[A-Za-z0-9_-]{8,128}", request_id)):
            result["request_id"] = request_id
    return result


def invoke_model_request(*, config, model, task, prompt, client_factory, slots,
                         ensure_active, cancelled, deadline, dispatch,
                         on_error: Callable, on_usage: Callable, chatgpt_auth=None,
                         chatgpt_request_policy=None, response_format=None):
    ensure_active()
    while not slots.acquire(timeout=min(0.1, ensure_active())):
        ensure_active()
    try:
        remaining = ensure_active()
        try:
            kwargs = provider_llm_kwargs(config, task=task)
            kwargs.update(max_retries=0, timeout=remaining)
            if response_format is not None:
                kwargs["response_format"] = response_format
            if config["llm_provider"] == "chatgpt":
                if validate_request_policy(chatgpt_request_policy) is None:
                    # Unmarked frozen runs predate effort transmission.
                    kwargs.pop("reasoning_effort", None)
                if chatgpt_auth is None:
                    raise ChatGPTError("not_signed_in")
                kwargs.update(auth=chatgpt_auth, account_ref=config.get("chatgpt_account_ref"),
                              cancelled=cancelled, deadline=deadline, before_request=dispatch)
            client = client_factory(provider=config["llm_provider"], model=model,
                                    base_url=config.get("backend_url"), **kwargs)
            llm = client.get_llm()
        except Exception as exc:
            on_error("configuration_unavailable", exc)
            raise
        ensure_active()
        if config["llm_provider"] != "chatgpt":
            dispatch()
        try:
            response = llm.invoke(prompt)
        except Exception as exc:
            if truncated := truncated_completion(exc):
                if usage := _completion_usage(truncated):
                    on_usage(usage)
                on_error("output_limit", exc)
                raise
            on_error("request_failed", exc)
            raise
        if usage := _token_usage(response):
            on_usage(usage)
        ensure_active()
        return response
    finally:
        slots.release()
