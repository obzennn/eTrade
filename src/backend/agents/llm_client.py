import asyncio
import json
import logging
import re
import time
from typing import Dict, Any, Optional
import aiohttp

from src.backend.config.settings import APP_NAME, APP_VERSION

logger = logging.getLogger("LLMClient")


class LLMClient:
    """
    Asynchronous Groq Cloud LPU Client for the eTrade 5-Agent Council.
    Supports:
    - Tier 1A: Groq Cloud LPU Primary (openai/gpt-oss-120b)
    - Tier 1B: Groq Cloud LPU Fast Fallback (openai/gpt-oss-20b) on HTTP 404/429/timeout
    - Tier 2:  Deterministic Mathematical Fallback (when generate_json returns None)
    """

    def __init__(
        self,
        groq_api_key: str = "",
        groq_model: str = "openai/gpt-oss-120b",
        groq_fast_model: str = "openai/gpt-oss-20b",
        groq_timeout_seconds: float = 5.0,
        groq_base_url: str = "https://api.groq.com/openai/v1",
        event_bus: Optional[Any] = None,
        **kwargs: Any
    ):
        self.groq_api_key = groq_api_key.strip()
        self.groq_model = groq_model.strip()
        self.groq_fast_model = groq_fast_model.strip()
        self.groq_timeout = groq_timeout_seconds
        self.groq_base_url = groq_base_url.rstrip("/")
        self.active_groq_model = self.groq_model
        self.event_bus = event_bus
        self.session: Optional[aiohttp.ClientSession] = None
        self._custom_primary_model: Optional[str] = None

        # TR-026 / TR-032.5: Health check TTL cache (60s) to eliminate upstream spam from UI polling loops
        self._health_cache_ttl = 60.0
        self._last_health_check_time = 0.0
        self._last_health_status = False

    @property
    def is_groq_active(self) -> bool:
        """Determines if Groq Cloud LPU inference is credentialed and active."""
        return bool(self.groq_api_key)

    @property
    def primary_model(self) -> str:
        """Returns the currently active primary model identifier."""
        if self._custom_primary_model:
            return self._custom_primary_model
        if self.is_groq_active:
            return f"groq:{self.active_groq_model}"
        return "algorithmic-fallback"

    @primary_model.setter
    def primary_model(self, value: str):
        self._custom_primary_model = value

    async def _get_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            timeout_config = aiohttp.ClientTimeout(
                total=self.groq_timeout,
                connect=2.0,
                sock_read=self.groq_timeout
            )
            self.session = aiohttp.ClientSession(timeout=timeout_config)
        return self.session

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()

    async def check_health(self, force: bool = False) -> bool:
        """Checks if Groq Cloud LPU is responsive, cached for 60s (TR-026 / TR-032.5)."""
        now = time.monotonic()
        if not force and (now - self._last_health_check_time < self._health_cache_ttl):
            return self._last_health_status

        if not self.is_groq_active:
            self._last_health_check_time = now
            self._last_health_status = False
            return False

        session = await self._get_session()
        result = False

        try:
            headers = {
                "Authorization": f"Bearer {self.groq_api_key}",
                "User-Agent": f"{APP_NAME}/{APP_VERSION}"
            }
            async with session.get(f"{self.groq_base_url}/models", headers=headers, timeout=aiohttp.ClientTimeout(total=5.0)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    available_models = [m.get("id") for m in data.get("data", [])] if isinstance(data, dict) else []

                    # Self-healing model auto-negotiation if configured model is deprecated / enterprise-gated
                    if available_models and self.groq_model not in available_models:
                        logger.warning(
                            f"Configured Groq model '{self.groq_model}' is not accessible on this account. "
                            f"Auto-negotiating fallback from available models: {available_models}..."
                        )
                        if self.groq_fast_model in available_models:
                            self.active_groq_model = self.groq_fast_model
                        elif "openai/gpt-oss-120b" in available_models:
                            self.active_groq_model = "openai/gpt-oss-120b"
                        elif "openai/gpt-oss-20b" in available_models:
                            self.active_groq_model = "openai/gpt-oss-20b"
                        elif "qwen/qwen3.6-27b" in available_models:
                            self.active_groq_model = "qwen/qwen3.6-27b"
                        logger.info(f"Auto-negotiated active Groq model to '{self.active_groq_model}'.")
                    else:
                        self.active_groq_model = self.groq_model

                    logger.info(f"Groq Cloud LPU engine healthy and verified (Active Model: {self.active_groq_model}).")
                    result = True
                else:
                    logger.warning(f"Groq Cloud health check returned HTTP {resp.status}.")
        except Exception as e:
            err_msg = str(e).strip()
            err_type = type(e).__name__
            if isinstance(e, asyncio.TimeoutError) or "Timeout" in err_type:
                logger.warning("Groq Cloud health check timed out (exceeded 5.0s). Will retry on next cycle.")
            elif "getaddrinfo failed" in err_msg or "Cannot connect to host" in err_msg:
                logger.warning("Groq Cloud health check: DNS/network currently unreachable, will retry on next cycle.")
            else:
                logger.warning(f"Groq Cloud health check failed: {err_type}{f' - {err_msg}' if err_msg else ''}")

        self._last_health_check_time = now
        self._last_health_status = result
        return result

    async def generate_json(
        self,
        prompt: str,
        system_prompt: str = "",
        model: Optional[str] = None,
        use_fast_fallback: bool = True
    ) -> Optional[Dict[str, Any]]:
        """
        Sends prompt to Groq Cloud LPU with JSON output enforcement and multi-tier fallback:
        Tier 1A: Groq Cloud LPU Primary (e.g. openai/gpt-oss-120b)
        Tier 1B: Groq Cloud LPU Fast Fallback (e.g. openai/gpt-oss-20b) on 404/429/timeout
        Tier 2:  Returns None -> triggers deterministic mathematical fallback in agents
        """
        if not self.is_groq_active:
            return None

        target_groq_model = model or self.active_groq_model
        groq_result = await self._call_groq(target_groq_model, prompt, system_prompt)
        if groq_result is not None:
            return groq_result

        # Tier 1B: If primary Groq model failed (404 deprecated or 429 rate limit), try fast fallback model
        if use_fast_fallback and self.groq_fast_model and target_groq_model != self.groq_fast_model:
            logger.info(f"Attempting Tier 1B Groq fast fallback model ({self.groq_fast_model})...")
            fast_groq_result = await self._call_groq(self.groq_fast_model, prompt, system_prompt)
            if fast_groq_result is not None:
                return fast_groq_result

        logger.warning("Groq Cloud inference unavailable across Tier 1A/1B. Using deterministic algorithmic fallback.")
        return None

    async def _call_groq(
        self,
        model: str,
        prompt: str,
        system_prompt: str
    ) -> Optional[Dict[str, Any]]:
        """Executes ultra-low latency JSON inference on Groq Cloud LPU."""
        url = f"{self.groq_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.groq_api_key}",
            "Content-Type": "application/json",
            "User-Agent": f"{APP_NAME}/{APP_VERSION}"
        }

        # Ensure explicit JSON instruction in both system and user prompts to satisfy Groq JSON validator
        json_explicit_system = system_prompt or "You are a quantitative crypto trading agent. Always respond with valid JSON only."
        if "json" not in json_explicit_system.lower():
            json_explicit_system = f"{json_explicit_system}\nRespond strictly with a valid JSON object only."

        json_explicit_prompt = prompt
        if "json" not in prompt.lower():
            json_explicit_prompt = f"{prompt.rstrip()}\n\nRespond with a valid JSON object format only."

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": json_explicit_system},
                {"role": "user", "content": json_explicit_prompt}
            ],
            "temperature": 0.1,
            "max_tokens": 2048,
            "response_format": {"type": "json_object"}
        }

        try:
            session = await self._get_session()
            timeout_groq = aiohttp.ClientTimeout(total=self.groq_timeout, connect=2.0)
            async with session.post(url, headers=headers, json=payload, timeout=timeout_groq) as response:
                if response.status == 200:
                    data = await response.json()
                    choices = data.get("choices", [])
                    if choices:
                        raw_text = choices[0].get("message", {}).get("content", "").strip()
                        return self._parse_json(raw_text)
                    logger.warning("Groq response missing choices.")
                    return None
                elif response.status == 400:
                    err_text = await response.text()

                    # 1. Attempt recovery from Groq's failed_generation payload if provided
                    try:
                        err_obj = json.loads(err_text)
                        failed_gen = err_obj.get("error", {}).get("failed_generation") or err_obj.get("failed_generation")
                        if failed_gen:
                            recovered = self._parse_json(str(failed_gen))
                            if recovered:
                                logger.info("Successfully recovered JSON directly from Groq failed_generation field.")
                                return recovered
                    except Exception:
                        pass

                    # 2. Self-healing retry without response_format constraint
                    if any(k in err_text for k in ("json_validate_failed", "Failed to validate JSON", "Failed to generate JSON")):
                        logger.info("Groq strict JSON validator triggered. Self-healing with natural JSON extraction retry...")
                        payload_retry = dict(payload)
                        payload_retry.pop("response_format", None)
                        payload_retry["max_tokens"] = 2048
                        payload_retry["messages"] = [
                            {"role": "system", "content": f"{json_explicit_system}\nCRITICAL: Output ONLY a raw JSON object without markdown code blocks, backticks, or conversational preamble."},
                            {"role": "user", "content": f"{json_explicit_prompt}\nReturn strictly raw JSON format only."}
                        ]
                        try:
                            async with session.post(url, headers=headers, json=payload_retry, timeout=timeout_groq) as retry_resp:
                                if retry_resp.status == 200:
                                    retry_data = await retry_resp.json()
                                    retry_choices = retry_data.get("choices", [])
                                    if retry_choices:
                                        retry_text = retry_choices[0].get("message", {}).get("content", "").strip()
                                        parsed = self._parse_json(retry_text)
                                        if parsed:
                                            logger.info("Self-healing JSON extraction succeeded on Groq Cloud LPU.")
                                            return parsed
                        except Exception as retry_ex:
                            logger.warning(f"Groq self-healing retry failed: {retry_ex}")
                    logger.warning(f"Groq API returned HTTP 400: {err_text[:150]}")
                    return None
                elif response.status == 429:
                    logger.warning("Groq Cloud Rate Limit reached (HTTP 429).")
                    if self.event_bus:
                        try:
                            await self.event_bus.emit("api_rate_limit", {
                                "provider": "Groq Cloud LPU",
                                "status_code": 429,
                                "cooldown": "Dynamic 1-minute backoff window",
                                "reason": f"Groq Cloud rate limit (TPM/RPM) reached on model `{model}`.",
                                "fallback": f"Cascading to Tier 1B ({self.groq_fast_model}) or Deterministic Algorithmic Engine"
                            })
                        except Exception as bus_err:
                            logger.warning(f"Could not dispatch Groq api_rate_limit event: {bus_err}")
                    return None
                elif response.status == 404:
                    err_text = await response.text()
                    logger.warning(f"Groq API returned HTTP 404 (Model Not Found / Deprecated / Enterprise): {err_text[:150]}")
                    return None
                else:
                    err_text = await response.text()
                    logger.warning(f"Groq API returned HTTP {response.status}: {err_text[:150]}")
                    return None
        except asyncio.TimeoutError:
            logger.warning(f"Groq API call to {model} timed out (> {self.groq_timeout}s).")
            return None
        except Exception as e:
            logger.warning(f"Groq Cloud communication error: {e}")
            return None

    def _parse_json(self, text: str) -> Optional[Dict[str, Any]]:
        """Robust JSON extraction from LLM response text with markdown fence stripping and truncation repair."""
        if not text:
            return None
        text = text.strip()

        # 1. Direct parse attempt
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # 2. Markdown fence extraction (```json { ... } ``` or ``` { ... } ```)
        fence_match = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
        if fence_match:
            try:
                return json.loads(fence_match.group(1))
            except Exception:
                pass

        # 3. Outer curly braces span with trailing comma cleanup
        first_brace = text.find("{")
        last_brace = text.rfind("}")
        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            candidate = text[first_brace:last_brace + 1]
            try:
                return json.loads(candidate)
            except Exception:
                pass
            try:
                cleaned = re.sub(r",\s*([\]}])", r"\1", candidate)
                return json.loads(cleaned)
            except Exception:
                pass

        # 4. Truncated JSON repair (if generation cut off before closing quotes or braces)
        if first_brace != -1:
            snippet = text[first_brace:]
            quote_count = snippet.count('"') - snippet.count('\\"')
            if quote_count % 2 != 0:
                snippet += '"'
            open_b = snippet.count("{")
            close_b = snippet.count("}")
            if open_b > close_b:
                snippet += "}" * (open_b - close_b)
            try:
                return json.loads(snippet)
            except Exception:
                pass

        logger.error(f"Failed to parse JSON from LLM output: {text[:120]}...")
        return None
