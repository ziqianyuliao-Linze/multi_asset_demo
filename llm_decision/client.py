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

from openai import APIConnectionError, APIStatusError, OpenAI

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


MODEL_NAME = "deepseek-flash"
BASE_URL = "https://api.deepseek.com"

MAX_RETRIES = 3
REQUEST_TIMEOUT = 60
MAX_OUTPUT_TOKENS = 4096
TEMPERATURE = 0.1
THINKING = "disabled"
RESPONSE_FORMAT = {"type": "json_object"}


class DeepSeekTruncationError(RuntimeError):
    """DeepSeek reached the output or context limit before finishing."""


class DeepSeekClient:

    def __init__(self):
        api_key = os.getenv("DEEPSEEK_API_KEY")
        if not api_key:
            raise RuntimeError(
                "DEEPSEEK_API_KEY environment variable not found."
            )

        self.client = OpenAI(
            api_key=api_key,
            base_url=BASE_URL,
            timeout=REQUEST_TIMEOUT,
            max_retries=0,
        )
        self.ledger = BudgetLedger()

    @staticmethod
    def _request_params() -> dict:
        return {
            "model": MODEL_NAME,
            "temperature": TEMPERATURE,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "response_format": dict(RESPONSE_FORMAT),
            "thinking": THINKING,
            "stream": False,
            "tools_enabled": False,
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
            "model": getattr(response, "model", None) or MODEL_NAME,
            "request_params": self._request_params(),
            "response_id": getattr(response, "id", None) if response is not None else None,
            "started_at": started_at,
            "elapsed_seconds": round(elapsed, 4),
            "prompt_tokens": getattr(usage, "prompt_tokens", None) if usage is not None else None,
            "completion_tokens": (
                getattr(usage, "completion_tokens", None) if usage is not None else None
            ),
            "total_tokens": getattr(usage, "total_tokens", None) if usage is not None else None,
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
        reservation = estimate_reservation_cny(prompt_bound, MAX_OUTPUT_TOKENS, peak)

        response = None
        attempt = 0
        for attempt in range(1, MAX_RETRIES + 1):
            reservation_id = self.ledger.reserve(
                reservation, label=f"{MODEL_NAME}:attempt={attempt}"
            )
            start_time = time.perf_counter()
            started_at = beijing_now().isoformat()
            response = None
            terminal_error = None
            failure = None

            try:
                response = self.client.chat.completions.create(
                    model=MODEL_NAME,
                    messages=messages,
                    response_format=dict(RESPONSE_FORMAT),
                    temperature=TEMPERATURE,
                    max_tokens=MAX_OUTPUT_TOKENS,
                    extra_body={"thinking": {"type": THINKING}},
                    stream=False,
                )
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
                if attempt == MAX_RETRIES:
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
                f"max_tokens={MAX_OUTPUT_TOKENS}, prompt_tokens={prompt_tokens}, "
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
            "model": getattr(response, "model", None) or MODEL_NAME,
            "finish_reason": choice.finish_reason,
            "attempt": attempt,
            "elapsed_seconds": round(elapsed, 4),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": getattr(usage, "total_tokens", None),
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
