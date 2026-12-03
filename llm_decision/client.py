"""
DeepSeek API client for multi-asset allocation.

Stage-five live pilot request contract (frozen):
model ``deepseek-flash``, prompt V2.1, thinking disabled, temperature 0.1,
max_tokens 4096, JSON object output, no web search and no external tools.

Every HTTP attempt is reserved against the shared CNY budget before the call
and settled afterwards.  One audit row per attempt is appended to the shared
JSONL log.  API keys are never recorded.
"""

import json
import os
import time
from pathlib import Path

from openai import APIConnectionError, APIStatusError, OpenAI

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv is optional at import time
    load_dotenv = None

from llm_decision.pricing import (
    PRICING_EFFECTIVE_DATE,
    PRICING_SOURCE,
    BudgetLedger,
    beijing_now,
    estimate_cost_cny,
    estimate_prompt_token_upper_bound,
    estimate_reservation_cny,
    pricing_period,
    write_audit,
)


CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "llm_params.json"
ENV_PATH = CONFIG_PATH.parents[1] / ".env"

# .env lives at the repository root; load it here so the Windows deployment
# checklist works without asking non-technical users to edit code.
if load_dotenv is not None:
    load_dotenv(ENV_PATH)

# Candidate formal-experiment parameters.  Values are read from
# config/llm_params.json; the defaults below keep the frozen contract when the
# file is absent and are also used by tests.
DEFAULT_PARAMS = {
    "model": "deepseek-flash",
    "base_url": "https://api.deepseek.com",
    "temperature": 0.1,
    "max_tokens": 4096,
    "thinking_mode": "disabled",
    "thinking_extra_body": {"thinking": {"type": "disabled"}},
    "request_timeout_seconds": 60,
    "max_retries": 3,
}


def load_llm_params(path=None):
    """Load LLM request parameters, falling back to the built-in defaults."""

    params = dict(DEFAULT_PARAMS)
    source = Path(path) if path is not None else CONFIG_PATH
    if source.exists():
        with source.open(encoding="utf-8") as stream:
            loaded = json.load(stream)
        if not isinstance(loaded, dict):
            raise ValueError(f"LLM parameter config must be a JSON object: {source}")
        params.update(
            {key: value for key, value in loaded.items() if not key.startswith("_")}
        )
    if not isinstance(params.get("model"), str) or not params["model"].strip():
        raise ValueError("LLM parameter 'model' must be a non-empty string")
    if isinstance(params.get("max_tokens"), bool) or not isinstance(params.get("max_tokens"), int):
        raise ValueError("LLM parameter 'max_tokens' must be an integer")
    if params["max_tokens"] < 1:
        raise ValueError("LLM parameter 'max_tokens' must be positive")
    return params


PARAMS = load_llm_params()

MODEL_NAME = PARAMS["model"]
BASE_URL = PARAMS["base_url"]

MAX_RETRIES = PARAMS["max_retries"]
REQUEST_TIMEOUT = PARAMS["request_timeout_seconds"]
MAX_OUTPUT_TOKENS = PARAMS["max_tokens"]
TEMPERATURE = PARAMS["temperature"]
THINKING = PARAMS.get("thinking_mode", "disabled")
RESPONSE_FORMAT = {"type": "json_object"}


class DeepSeekTruncationError(RuntimeError):
    """DeepSeek reached the output or context limit before finishing."""


class DeepSeekClient:

    def __init__(self, params=None):
        self.params = dict(PARAMS if params is None else params)
        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            raise RuntimeError(
                "DEEPSEEK_API_KEY environment variable not found."
            )

        self.client = OpenAI(
            api_key=api_key,
            base_url=self.params["base_url"],
            timeout=self.params["request_timeout_seconds"],
            max_retries=0,
        )
        self.ledger = BudgetLedger()

    def _request_params(self) -> dict:
        return {
            "model": self.params["model"],
            "temperature": self.params["temperature"],
            "max_tokens": self.params["max_tokens"],
            "response_format": dict(RESPONSE_FORMAT),
            "thinking": self.params.get("thinking_mode", "disabled"),
            "stream": False,
            "tools_enabled": False,
        }

    def _thinking_extra_body(self):
        if self.params.get("thinking_mode") != "disabled":
            return None
        payload = self.params.get("thinking_extra_body")
        return dict(payload) if payload else None

    @staticmethod
    def _reasoning_fields(response) -> dict:
        """Thinking-mode evidence.

        Both keys are always present.  ``reasoning_tokens`` comes from
        ``usage.completion_tokens_details``.  ``reasoning_content`` records only
        whether the response carried non-empty reasoning text: ``"present"``,
        ``"empty"``, or ``None`` when the API omitted the field.  The text
        itself is never persisted.
        """

        if response is None:
            return {"reasoning_tokens": None, "reasoning_content": None}

        usage = getattr(response, "usage", None)
        details = (
            getattr(usage, "completion_tokens_details", None)
            if usage is not None
            else None
        )
        reasoning_tokens = (
            getattr(details, "reasoning_tokens", None)
            if details is not None
            else None
        )

        choices = getattr(response, "choices", None) or []
        message = getattr(choices[0], "message", None) if choices else None
        content = getattr(message, "reasoning_content", None) if message is not None else None
        if content is None:
            reasoning_content = None
        elif str(content).strip():
            reasoning_content = "present"
        else:
            reasoning_content = "empty"

        return {
            "reasoning_tokens": reasoning_tokens,
            "reasoning_content": reasoning_content,
        }

    @staticmethod
    def _usage_cost(response, peak):
        """Return (cost, uncertain, upper_bound, basis, hit, miss) for a response."""

        usage = getattr(response, "usage", None)
        if usage is None:
            return None, True, True, "usage missing; API cost unknown", None, None
        prompt = getattr(usage, "prompt_tokens", None)
        completion = getattr(usage, "completion_tokens", None)
        hit = getattr(usage, "prompt_cache_hit_tokens", None)
        miss = getattr(usage, "prompt_cache_miss_tokens", None)
        if prompt is None or completion is None:
            return None, True, True, "usage token counts missing; cost unknown", hit, miss
        if hit is not None and miss is not None and int(hit) + int(miss) == int(prompt):
            cost = estimate_cost_cny(int(hit), int(miss), int(completion), peak)
            return cost, False, False, "usage prompt_cache_hit/miss tokens", hit, miss
        # Split unavailable: price every prompt token as a cache miss (upper bound).
        cost = estimate_cost_cny(0, int(prompt), int(completion), peak)
        return (
            cost,
            False,
            True,
            "cache token split unavailable; all prompt tokens priced as cache-miss (upper bound)",
            None,
            None,
        )

    def _audit(
        self,
        *,
        reservation_id,
        reservation_cny,
        attempt,
        started_at,
        elapsed,
        status,
        peak,
        snapshot,
        response=None,
        actual_cost_cny=None,
        cost_uncertain=False,
        cost_is_upper_bound=False,
        cost_basis="",
        cache_hit_tokens=None,
        cache_miss_tokens=None,
        error_type=None,
    ):
        usage = getattr(response, "usage", None) if response is not None else None
        record = {
            "timestamp": beijing_now().isoformat(),
            "event": "api_attempt",
            "request_id": reservation_id,
            "attempt": attempt,
            "status": status,
            "model": getattr(response, "model", None) or self.params["model"],
            "request_params": self._request_params(),
            "response_id": getattr(response, "id", None) if response is not None else None,
            "started_at": started_at,
            "elapsed_seconds": round(elapsed, 4),
            "prompt_tokens": getattr(usage, "prompt_tokens", None) if usage is not None else None,
            "completion_tokens": (
                getattr(usage, "completion_tokens", None) if usage is not None else None
            ),
            "total_tokens": getattr(usage, "total_tokens", None) if usage is not None else None,
            **self._reasoning_fields(response),
            "cache_hit_tokens": cache_hit_tokens,
            "cache_miss_tokens": cache_miss_tokens,
            "cache_tokens_known": cache_hit_tokens is not None and cache_miss_tokens is not None,
            "reservation_cny": round(float(reservation_cny), 8),
            "cost_cny": None if actual_cost_cny is None else round(float(actual_cost_cny), 8),
            "cost_uncertain": bool(cost_uncertain),
            "cost_is_upper_bound": bool(cost_is_upper_bound),
            "cost_is_estimate": True,
            "cost_note": "estimated from the DeepSeek official CNY list price; not an invoice",
            "cost_basis": cost_basis,
            "pricing_period": "peak" if peak else "off_peak",
            "pricing_source": PRICING_SOURCE,
            "pricing_effective_date": PRICING_EFFECTIVE_DATE,
            "budget_limit_cny": snapshot["limit_cny"],
            "budget_spent_cny": snapshot["spent_cny"],
            "budget_uncertain_cny": snapshot["uncertain_cny"],
            "budget_remaining_cny": snapshot["remaining_cny"],
            "api_key_recorded": False,
        }
        if error_type:
            record["error_type"] = error_type
        write_audit(record)

    def generate(
        self,
        system_prompt: str,
        model_input: dict,
    ) -> tuple[dict, dict]:
        if not isinstance(system_prompt, str) or not system_prompt.strip():
            raise ValueError("System prompt cannot be empty.")

        if not isinstance(model_input, dict):
            raise TypeError("Model input must be a dictionary.")

        user_content = json.dumps(
            model_input,
            ensure_ascii=False,
            allow_nan=False,
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ]

        peak = pricing_period() == "peak"
        prompt_bound = estimate_prompt_token_upper_bound(system_prompt, user_content)
        reservation = estimate_reservation_cny(
            prompt_bound, self.params["max_tokens"], peak
        )

        response = None
        attempt = 0
        max_retries = self.params["max_retries"]
        for attempt in range(1, max_retries + 1):
            reservation_id = self.ledger.reserve(
                reservation, label=f"{self.params['model']}:attempt={attempt}"
            )
            start_time = time.perf_counter()
            started_at = beijing_now().isoformat()
            response = None
            terminal_error = None
            failure = None

            try:
                request_kwargs = {
                    "model": self.params["model"],
                    "messages": messages,
                    "response_format": dict(RESPONSE_FORMAT),
                    "temperature": self.params["temperature"],
                    "max_tokens": self.params["max_tokens"],
                    "stream": False,
                }
                thinking = self._thinking_extra_body()
                if thinking is not None:
                    request_kwargs["extra_body"] = thinking
                response = self.client.chat.completions.create(**request_kwargs)
            except APIStatusError as exc:
                status = exc.status_code
                failure = f"HTTP {status}"
                snapshot = self.ledger.settle(
                    reservation_id, None, uncertain=True, status=failure
                )
                self._audit(
                    reservation_id=reservation_id,
                    reservation_cny=reservation,
                    attempt=attempt,
                    started_at=started_at,
                    elapsed=time.perf_counter() - start_time,
                    status=failure,
                    peak=peak,
                    snapshot=snapshot,
                    cost_uncertain=True,
                    cost_basis="request failed; reserved amount recorded as uncertain cost",
                    error_type=type(exc).__name__,
                )
                if status == 402:
                    terminal_error = RuntimeError(
                        "DeepSeek API returned HTTP 402 (insufficient balance)."
                    )
                elif status not in {408, 429} and not 500 <= status < 600:
                    terminal_error = RuntimeError(
                        f"DeepSeek API request failed ({failure})."
                    )
            except APIConnectionError as exc:
                failure = type(exc).__name__
                snapshot = self.ledger.settle(
                    reservation_id, None, uncertain=True, status=failure
                )
                self._audit(
                    reservation_id=reservation_id,
                    reservation_cny=reservation,
                    attempt=attempt,
                    started_at=started_at,
                    elapsed=time.perf_counter() - start_time,
                    status=failure,
                    peak=peak,
                    snapshot=snapshot,
                    cost_uncertain=True,
                    cost_basis="connection failed; reserved amount recorded as uncertain cost",
                    error_type=type(exc).__name__,
                )
            except BaseException as exc:
                snapshot = self.ledger.settle(
                    reservation_id, None, uncertain=True, status="interrupted"
                )
                self._audit(
                    reservation_id=reservation_id,
                    reservation_cny=reservation,
                    attempt=attempt,
                    started_at=started_at,
                    elapsed=time.perf_counter() - start_time,
                    status="interrupted",
                    peak=peak,
                    snapshot=snapshot,
                    cost_uncertain=True,
                    cost_basis="request interrupted; reserved amount recorded as uncertain cost",
                    error_type=type(exc).__name__,
                )
                raise

            if terminal_error is not None:
                raise terminal_error from None

            if response is None:
                if attempt == max_retries:
                    raise RuntimeError(
                        f"DeepSeek API failed after {attempt} attempts ({failure})."
                    )
                time.sleep(2 ** (attempt - 1))
                continue

            elapsed = time.perf_counter() - start_time
            cost, cost_uncertain, upper_bound, basis, hit, miss = self._usage_cost(
                response, peak
            )
            snapshot = self.ledger.settle(
                reservation_id, cost, uncertain=cost_uncertain, status="success"
            )
            self._audit(
                reservation_id=reservation_id,
                reservation_cny=reservation,
                attempt=attempt,
                started_at=started_at,
                elapsed=elapsed,
                status="success",
                peak=peak,
                snapshot=snapshot,
                response=response,
                actual_cost_cny=cost,
                cost_uncertain=cost_uncertain,
                cost_is_upper_bound=upper_bound,
                cost_basis=basis,
                cache_hit_tokens=hit,
                cache_miss_tokens=miss,
            )
            budget = snapshot
            break

        if not response.choices:
            raise RuntimeError("DeepSeek API returned no choices.")

        choice = response.choices[0]
        usage = response.usage
        prompt_tokens = getattr(usage, "prompt_tokens", None)
        completion_tokens = getattr(usage, "completion_tokens", None)
        if choice.finish_reason == "length":
            raise DeepSeekTruncationError(
                "DeepSeek output was truncated (finish_reason=length, "
                f"max_tokens={self.params['max_tokens']}, prompt_tokens={prompt_tokens}, "
                f"completion_tokens={completion_tokens}, attempt={attempt}). "
                "The output or context limit was reached."
            )
        if choice.finish_reason != "stop":
            raise RuntimeError(
                f"DeepSeek output did not finish normally (finish_reason={choice.finish_reason})."
            )

        content = choice.message.content
        if not content or not content.strip():
            raise ValueError("DeepSeek returned empty JSON content.")

        try:
            result = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"DeepSeek returned invalid JSON at line {exc.lineno}, column {exc.colno}."
            ) from None

        if not isinstance(result, dict):
            raise ValueError("DeepSeek response must be a JSON object.")

        metadata = {
            "model": getattr(response, "model", None) or self.params["model"],
            "finish_reason": choice.finish_reason,
            "attempt": attempt,
            "elapsed_seconds": round(elapsed, 4),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": getattr(usage, "total_tokens", None),
            **self._reasoning_fields(response),
            "response_id": getattr(response, "id", None),
            "requested_at": started_at,
            "request_params": self._request_params(),
            "cache_hit_tokens": hit,
            "cache_miss_tokens": miss,
            "cache_tokens_known": hit is not None and miss is not None,
            "cost_cny": None if cost is None else round(float(cost), 8),
            "cost_basis": basis,
            "cost_uncertain": cost_uncertain,
            "cost_is_upper_bound": upper_bound,
            "pricing_period": "peak" if peak else "off_peak",
            "pricing_source": PRICING_SOURCE,
            "pricing_effective_date": PRICING_EFFECTIVE_DATE,
            "budget_limit_cny": budget["limit_cny"],
            "budget_spent_cny": budget["spent_cny"],
            "budget_uncertain_cny": budget["uncertain_cny"],
            "budget_remaining_cny": budget["remaining_cny"],
        }
        return result, metadata
