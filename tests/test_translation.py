"""Deterministic tests for the translation provider core and fallback router.

Run with: python -m unittest tests.test_translation -v
All HTTP traffic uses httpx.MockTransport. No live Ollama or Cloud API calls
are made, and no models are downloaded or loaded.
"""

from __future__ import annotations

import io
import json
import logging
import traceback
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import FrozenInstanceError
from unittest.mock import patch

import httpx

from engines import (
    CloudApiProvider,
    GlossaryEntry,
    OllamaProvider,
    TranslationConfigError,
    TranslationError,
    TranslationRequest,
    TranslationResponseError,
    TranslationResult,
    TranslationTimeoutError,
    TranslationUnavailableError,
)
from engines.api import cloud_api_provider as cloud_module
from engines.api.cloud_api_provider import DEFAULT_CLOUD_BASE_URL
from engines.llm.ollama_provider import DEFAULT_OLLAMA_BASE_URL
from translation import TranslationRouter

_SECRET = "sk-test-secret-key-123456789"
_MODEL = "test-model"


def _ollama_response(content: str = "Xin chào") -> httpx.Response:
    return httpx.Response(
        200,
        json={"message": {"role": "assistant", "content": content}},
    )


def _cloud_response(content: str = "Xin chào") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {"message": {"role": "assistant", "content": content}}
            ]
        },
    )


def _request_payload(request: httpx.Request) -> dict:
    return json.loads(request.content)


def _collect_keys(value: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, nested in value.items():
            keys.add(str(key))
            keys.update(_collect_keys(nested))
    elif isinstance(value, list):
        for item in value:
            keys.update(_collect_keys(item))
    return keys


class TranslationTestBase(unittest.TestCase):
    def make_client(self, handler) -> httpx.Client:
        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.addCleanup(client.close)
        return client

    def standard_request(self) -> TranslationRequest:
        return TranslationRequest(
            text="Hello hero",
            source_lang="en",
            target_lang="vi",
            glossary=(
                GlossaryEntry("hero", "anh hùng", note="player title"),
                GlossaryEntry("guild", "bang hội"),
            ),
            context_summary="The hero enters a guild hall.",
            recent_turns=("Welcome back.", "The guild awaits."),
        )


class BaseContractTests(unittest.TestCase):
    def test_frozen_values_and_defaults(self):
        entry = GlossaryEntry(source="Guild", target="bang hội")
        self.assertIsNone(entry.note)
        with self.assertRaises(FrozenInstanceError):
            entry.source = "Other"  # type: ignore[misc]

        request = TranslationRequest(text="Hello")
        self.assertEqual(request.source_lang, "en")
        self.assertEqual(request.target_lang, "vi")
        self.assertEqual(request.glossary, ())
        self.assertIsNone(request.context_summary)
        self.assertEqual(request.recent_turns, ())
        with self.assertRaises(FrozenInstanceError):
            request.text = "Changed"  # type: ignore[misc]

        result = TranslationResult(
            translated_text="Xin chào",
            provider_id="provider",
            model_name="model",
            latency_ms=1.25,
        )
        self.assertFalse(result.from_cache)
        self.assertFalse(result.fallback_used)
        self.assertEqual(result.attempted_providers, ())
        with self.assertRaises(FrozenInstanceError):
            result.fallback_used = True  # type: ignore[misc]

    def test_rejects_empty_or_whitespace_translation_text(self):
        for text in ("", "   ", "\t\r\n", None, 123):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    TranslationRequest(text=text)  # type: ignore[arg-type]

    def test_exception_hierarchy(self):
        for error_type in (
            TranslationConfigError,
            TranslationTimeoutError,
            TranslationUnavailableError,
            TranslationResponseError,
        ):
            with self.subTest(error_type=error_type.__name__):
                self.assertTrue(issubclass(error_type, TranslationError))
        self.assertTrue(issubclass(TranslationError, RuntimeError))


class OllamaProviderTests(TranslationTestBase):
    def test_success_posts_expected_chat_payload_and_returns_result(self):
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return _ollama_response("  Xin chào  ")

        client = self.make_client(handler)
        provider = OllamaProvider(
            "local-model",
            base_url="http://ollama.test:11434/",
            timeout=7.5,
            keep_alive="10m",
            client=client,
        )

        result = provider.translate(self.standard_request())

        self.assertEqual(len(captured), 1)
        request = captured[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(
            str(request.url), "http://ollama.test:11434/api/chat"
        )
        payload = _request_payload(request)
        self.assertEqual(payload["model"], "local-model")
        self.assertIs(payload["stream"], False)
        self.assertEqual(payload["keep_alive"], "10m")
        self.assertEqual(len(payload["messages"]), 2)
        self.assertEqual(
            [message["role"] for message in payload["messages"]],
            ["system", "user"],
        )
        self.assertIn("en", payload["messages"][0]["content"])
        self.assertIn("vi", payload["messages"][0]["content"])
        user_content = payload["messages"][1]["content"]
        self.assertIn("Hello hero", user_content)
        self.assertIn("hero => anh hùng", user_content)
        self.assertIn("player title", user_content)
        self.assertIn("guild => bang hội", user_content)
        self.assertIn("The hero enters a guild hall.", user_content)
        self.assertIn("Welcome back.", user_content)
        self.assertIn("The guild awaits.", user_content)
        self.assertNotIn("Authorization", request.headers)
        self.assertEqual(
            request.extensions["timeout"],
            {"connect": 7.5, "read": 7.5, "write": 7.5, "pool": 7.5},
        )

        self.assertIsInstance(result, TranslationResult)
        self.assertEqual(result.translated_text, "Xin chào")
        self.assertEqual(result.provider_id, "ollama")
        self.assertEqual(result.model_name, "local-model")
        self.assertIsInstance(result.latency_ms, float)
        self.assertGreaterEqual(result.latency_ms, 0.0)
        self.assertFalse(result.from_cache)
        self.assertFalse(result.fallback_used)
        self.assertEqual(result.attempted_providers, ("ollama",))
        self.assertFalse(client.is_closed)

    def test_default_base_url_and_minimal_prompt_omit_optional_context(self):
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return _ollama_response()

        provider = OllamaProvider(
            _MODEL,
            client=self.make_client(handler),
        )
        provider.translate(TranslationRequest(text="Hello"))

        self.assertEqual(
            str(captured[0].url), f"{DEFAULT_OLLAMA_BASE_URL}/api/chat"
        )
        payload = _request_payload(captured[0])
        self.assertEqual(payload["keep_alive"], "5m")
        self.assertIs(payload["stream"], False)
        user_content = payload["messages"][1]["content"]
        self.assertIn("Hello", user_content)
        self.assertNotIn("Glossary", user_content)
        self.assertNotIn("Context summary", user_content)
        self.assertNotIn("Recent turns", user_content)

    def test_maps_timeout_connection_status_and_malformed_response_errors(self):
        request = TranslationRequest("Hello")

        def timeout_handler(_: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        provider = OllamaProvider(
            _MODEL, client=self.make_client(timeout_handler)
        )
        with self.assertRaises(TranslationTimeoutError):
            provider.translate(request)

        def connection_handler(_: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        provider = OllamaProvider(
            _MODEL, client=self.make_client(connection_handler)
        )
        with self.assertRaises(TranslationUnavailableError):
            provider.translate(request)

        for status, error_type in (
            (429, TranslationUnavailableError),
            (500, TranslationUnavailableError),
            (503, TranslationUnavailableError),
            (599, TranslationUnavailableError),
            (404, TranslationResponseError),
        ):
            with self.subTest(status=status):
                calls: list[httpx.Request] = []

                def status_handler(
                    request: httpx.Request,
                    *,
                    status: int = status,
                    calls: list[httpx.Request] = calls,
                ) -> httpx.Response:
                    calls.append(request)
                    return httpx.Response(
                        status, json={"error": "request failed"}
                    )

                provider = OllamaProvider(
                    _MODEL, client=self.make_client(status_handler)
                )
                with self.assertRaises(error_type) as caught:
                    provider.translate(request)
                self.assertEqual(len(calls), 1)
                self.assertIn(str(status), str(caught.exception))

        malformed_payloads = (
            ("invalid json", lambda: httpx.Response(200, content=b"not-json")),
            ("json list", lambda: httpx.Response(200, json=[])),
            ("missing message", lambda: httpx.Response(200, json={})),
            ("bad message", lambda: httpx.Response(200, json={"message": "x"})),
            (
                "missing content",
                lambda: httpx.Response(200, json={"message": {}}),
            ),
            (
                "empty content",
                lambda: httpx.Response(
                    200, json={"message": {"content": ""}}
                ),
            ),
            (
                "whitespace content",
                lambda: httpx.Response(
                    200, json={"message": {"content": "   "}}
                ),
            ),
            (
                "non-string content",
                lambda: httpx.Response(
                    200, json={"message": {"content": 42}}
                ),
            ),
        )
        for label, factory in malformed_payloads:
            with self.subTest(case=label):
                provider = OllamaProvider(
                    _MODEL,
                    client=self.make_client(
                        lambda _request, factory=factory: factory()
                    ),
                )
                with self.assertRaises(TranslationResponseError):
                    provider.translate(request)

    def test_per_call_timeout_override_and_validation(self):
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return _ollama_response()

        provider = OllamaProvider(
            _MODEL,
            timeout=9.0,
            client=self.make_client(handler),
        )
        provider.translate(TranslationRequest("Hello"), timeout=1.25)
        self.assertEqual(
            captured[0].extensions["timeout"],
            {"connect": 1.25, "read": 1.25, "write": 1.25, "pool": 1.25},
        )

        for invalid in (0, -1, True, "2"):
            with self.subTest(timeout=invalid):
                with self.assertRaises(TranslationConfigError):
                    provider.translate(
                        TranslationRequest("Hello"), timeout=invalid
                    )
        self.assertEqual(len(captured), 1)

    def test_rejects_invalid_configuration(self):
        client = self.make_client(lambda _: _ollama_response())
        for model in ("", "   ", None, 123):
            with self.subTest(model=model):
                with self.assertRaises(TranslationConfigError):
                    OllamaProvider(model, client=client)  # type: ignore[arg-type]
        for base_url in (
            "",
            "   ",
            "localhost:11434",
            "ftp://localhost:11434",
            "http://",
            "http://user:password@localhost:11434",
            "http://localhost:11434?x=1",
            "http://localhost:11434/#fragment",
            "http://local host:11434",
            "http://localhost:bad",
        ):
            with self.subTest(base_url=base_url):
                with self.assertRaises(TranslationConfigError):
                    OllamaProvider(
                        _MODEL, base_url=base_url, client=client
                    )
        for timeout in (
            0,
            -1,
            True,
            "5",
            None,
            float("nan"),
            float("inf"),
            float("-inf"),
        ):
            with self.subTest(timeout=timeout):
                with self.assertRaises(TranslationConfigError):
                    OllamaProvider(
                        _MODEL, timeout=timeout, client=client  # type: ignore[arg-type]
                    )
        for keep_alive in (
            "",
            "   ",
            None,
            True,
            -1,
            float("nan"),
            float("inf"),
            object(),
        ):
            with self.subTest(keep_alive=keep_alive):
                with self.assertRaises(TranslationConfigError):
                    OllamaProvider(
                        _MODEL, keep_alive=keep_alive, client=client  # type: ignore[arg-type]
                    )
        with self.assertRaises(TranslationConfigError):
            OllamaProvider(_MODEL, client=object())  # type: ignore[arg-type]

        provider = OllamaProvider(_MODEL, client=client)
        with self.assertRaises(TypeError):
            provider.translate(object())  # type: ignore[arg-type]

    def test_closes_only_owned_client_idempotently_and_supports_context_manager(self):
        captured: list[httpx.Request] = []
        injected = self.make_client(
            lambda request: (captured.append(request), _ollama_response())[1]
        )
        provider = OllamaProvider(_MODEL, client=injected)
        provider.close()
        provider.close()
        self.assertFalse(injected.is_closed)
        response = injected.get("https://example.test/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(captured), 1)
        with self.assertRaises(TranslationError):
            provider.translate(TranslationRequest("Closed provider"))

        own_provider = OllamaProvider(_MODEL)
        own_client = own_provider._client
        own_provider.close()
        own_provider.close()
        self.assertTrue(own_client.is_closed)

        with OllamaProvider(_MODEL) as managed_provider:
            managed_client = managed_provider._client
            self.assertFalse(managed_client.is_closed)
        self.assertTrue(managed_client.is_closed)


class CloudApiProviderTests(TranslationTestBase):
    def test_success_posts_expected_payload_with_bearer_auth(self):
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return _cloud_response("  Xin chào  ")

        client = self.make_client(handler)
        provider = CloudApiProvider(
            _SECRET,
            "cloud-model",
            base_url="https://api.example.test/v1///",
            timeout=8.0,
            max_retries=1,
            client=client,
        )
        request = self.standard_request()

        result = provider.translate(request)

        self.assertEqual(len(captured), 1)
        sent = captured[0]
        self.assertEqual(sent.method, "POST")
        self.assertEqual(
            str(sent.url),
            "https://api.example.test/v1/chat/completions",
        )
        self.assertEqual(
            sent.headers["authorization"], f"Bearer {_SECRET}"
        )
        payload = _request_payload(sent)
        self.assertEqual(set(payload), {"model", "messages"})
        self.assertEqual(payload["model"], "cloud-model")
        self.assertEqual(
            [message["role"] for message in payload["messages"]],
            ["system", "user"],
        )
        self.assertIn("en", payload["messages"][0]["content"])
        self.assertIn("vi", payload["messages"][0]["content"])
        user_content = payload["messages"][1]["content"]
        self.assertIn(request.text, user_content)
        self.assertIn("hero => anh hùng", user_content)
        self.assertIn("guild => bang hội", user_content)
        self.assertIn("The hero enters a guild hall.", user_content)
        self.assertIn("Welcome back.", user_content)
        self.assertIn("The guild awaits.", user_content)
        self.assertNotIn(_SECRET, sent.content.decode("utf-8"))
        self.assertFalse(
            _collect_keys(payload)
            & {"image", "images", "image_url", "screenshot", "screenshots"}
        )
        self.assertEqual(
            sent.extensions["timeout"],
            {"connect": 8.0, "read": 8.0, "write": 8.0, "pool": 8.0},
        )

        self.assertEqual(result.translated_text, "Xin chào")
        self.assertEqual(result.provider_id, "cloud_api")
        self.assertEqual(result.model_name, "cloud-model")
        self.assertIsInstance(result.latency_ms, float)
        self.assertGreaterEqual(result.latency_ms, 0.0)
        self.assertFalse(result.from_cache)
        self.assertFalse(result.fallback_used)
        self.assertEqual(result.attempted_providers, ("cloud_api",))
        self.assertFalse(client.is_closed)

    def test_default_base_url_is_openai_compatible_endpoint(self):
        captured: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(request)
            return _cloud_response()

        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            client=self.make_client(handler),
        )
        provider.translate(TranslationRequest("Hello"))
        self.assertEqual(
            str(captured[0].url),
            f"{DEFAULT_CLOUD_BASE_URL}/chat/completions",
        )

    def test_rejects_invalid_configuration_and_redacts_bad_keys(self):
        valid_client = self.make_client(lambda _: _cloud_response())
        for api_key in ("", "   ", None, 123, "key\nwith-newline"):
            with self.subTest(api_key=api_key):
                with self.assertRaises(TranslationConfigError) as caught:
                    CloudApiProvider(api_key, _MODEL, client=valid_client)  # type: ignore[arg-type]
                if isinstance(api_key, str) and api_key.strip():
                    self.assertNotIn("with-newline", str(caught.exception))
        for model in ("", "   ", None, 123):
            with self.subTest(model=model):
                with self.assertRaises(TranslationConfigError):
                    CloudApiProvider(_SECRET, model, client=valid_client)  # type: ignore[arg-type]
        for base_url in (
            "",
            "   ",
            "api.example.test/v1",
            "ftp://api.example.test/v1",
            "https://",
            "https://user:password@api.example.test/v1",
            "https://api.example.test/v1?x=1",
            "https://api.example.test/v1#fragment",
            "https://api.example.test:bad/v1",
            "https://api example.test/v1",
        ):
            with self.subTest(base_url=base_url):
                with self.assertRaises(TranslationConfigError):
                    CloudApiProvider(
                        _SECRET,
                        _MODEL,
                        base_url=base_url,
                        client=valid_client,
                    )
        for timeout in (
            0,
            -1,
            True,
            "5",
            None,
            float("nan"),
            float("inf"),
        ):
            with self.subTest(timeout=timeout):
                with self.assertRaises(TranslationConfigError):
                    CloudApiProvider(
                        _SECRET,
                        _MODEL,
                        timeout=timeout,  # type: ignore[arg-type]
                        client=valid_client,
                    )
        for max_retries in (-1, 3, True, False, 1.5, "2", None):
            with self.subTest(max_retries=max_retries):
                with self.assertRaises(TranslationConfigError):
                    CloudApiProvider(
                        _SECRET,
                        _MODEL,
                        max_retries=max_retries,  # type: ignore[arg-type]
                        client=valid_client,
                    )
        with self.assertRaises(TranslationConfigError):
            CloudApiProvider(_SECRET, _MODEL, client=object())  # type: ignore[arg-type]

        provider = CloudApiProvider(_SECRET, _MODEL, client=valid_client)
        with self.assertRaises(TypeError):
            provider.translate(object())  # type: ignore[arg-type]
        for invalid_timeout in (0, -1, True, "2"):
            with self.subTest(invalid_timeout=invalid_timeout):
                with self.assertRaises(TranslationConfigError):
                    provider.translate(
                        TranslationRequest("Hello"),
                        timeout=invalid_timeout,  # type: ignore[arg-type]
                    )

    def test_retries_retryable_status_codes_then_succeeds(self):
        for status in (429, 500, 502, 503, 504):
            with self.subTest(status=status):
                calls: list[httpx.Request] = []

                def handler(request: httpx.Request) -> httpx.Response:
                    calls.append(request)
                    if len(calls) == 1:
                        return httpx.Response(
                            status, json={"error": "transient"}
                        )
                    return _cloud_response("Xin chào")

                provider = CloudApiProvider(
                    _SECRET,
                    _MODEL,
                    base_url="https://api.example.test/v1",
                    max_retries=2,
                    client=self.make_client(handler),
                )
                with patch.object(cloud_module.time, "sleep") as sleep_mock:
                    result = provider.translate(TranslationRequest("Hello"))

                self.assertEqual(result.translated_text, "Xin chào")
                self.assertEqual(len(calls), 2)
                self.assertEqual(sleep_mock.call_count, 1)
                delay = sleep_mock.call_args.args[0]
                self.assertGreater(delay, 0.0)
                self.assertLessEqual(delay, 1.0)

    def test_exhausted_retryable_status_raises_unavailable_with_bounded_delays(self):
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(429, json={"error": "rate limited"})

        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            base_url="https://api.example.test/v1",
            max_retries=2,
            client=self.make_client(handler),
        )
        with patch.object(cloud_module.time, "sleep") as sleep_mock:
            with self.assertRaises(TranslationUnavailableError) as caught:
                provider.translate(TranslationRequest("Hello"))

        self.assertEqual(len(calls), 3)
        self.assertEqual(sleep_mock.call_count, 2)
        delays = [call.args[0] for call in sleep_mock.call_args_list]
        self.assertEqual(delays, [0.25, 0.5])
        self.assertTrue(all(0.0 < delay <= 1.0 for delay in delays))
        self.assertIn("429", str(caught.exception))
        self.assertNotIn(_SECRET, str(caught.exception))

        calls.clear()
        no_retry_provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            base_url="https://api.example.test/v1",
            max_retries=0,
            client=self.make_client(
                lambda request: (
                    calls.append(request),
                    httpx.Response(503, json={"error": "unavailable"}),
                )[1]
            ),
        )
        with patch.object(cloud_module.time, "sleep") as sleep_mock:
            with self.assertRaises(TranslationUnavailableError):
                no_retry_provider.translate(TranslationRequest("Hello"))
        self.assertEqual(len(calls), 1)
        sleep_mock.assert_not_called()

    def test_timeout_retries_and_exhaustion(self):
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            raise httpx.ReadTimeout("timed out")

        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            base_url="https://api.example.test/v1",
            max_retries=2,
            client=self.make_client(handler),
        )
        with patch.object(cloud_module.time, "sleep") as sleep_mock:
            with self.assertRaises(TranslationTimeoutError) as caught:
                provider.translate(TranslationRequest("Hello"))

        self.assertEqual(len(calls), 3)
        self.assertEqual(sleep_mock.call_count, 2)
        self.assertEqual(
            [call.args[0] for call in sleep_mock.call_args_list],
            [0.25, 0.5],
        )
        self.assertIsNone(caught.exception.__cause__)
        self.assertNotIn(_SECRET, str(caught.exception))

        calls.clear()
        no_retry_provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            max_retries=0,
            client=self.make_client(handler),
        )
        with patch.object(cloud_module.time, "sleep") as sleep_mock:
            with self.assertRaises(TranslationTimeoutError):
                no_retry_provider.translate(TranslationRequest("Hello"))
        self.assertEqual(len(calls), 1)
        sleep_mock.assert_not_called()

    def test_connection_errors_retry_then_succeed_or_raise_unavailable(self):
        calls: list[httpx.Request] = []

        def flaky_handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            if len(calls) == 1:
                raise httpx.ConnectError("connection refused")
            return _cloud_response("Xin chào")

        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            max_retries=2,
            client=self.make_client(flaky_handler),
        )
        with patch.object(cloud_module.time, "sleep") as sleep_mock:
            result = provider.translate(TranslationRequest("Hello"))
        self.assertEqual(result.translated_text, "Xin chào")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleep_mock.call_count, 1)

        calls.clear()

        def failing_handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            raise httpx.ConnectError("connection refused")

        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            max_retries=1,
            client=self.make_client(failing_handler),
        )
        with patch.object(cloud_module.time, "sleep") as sleep_mock:
            with self.assertRaises(TranslationUnavailableError) as caught:
                provider.translate(TranslationRequest("Hello"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleep_mock.call_count, 1)
        self.assertIsNone(caught.exception.__cause__)
        self.assertNotIn(_SECRET, str(caught.exception))

    def test_non_retryable_status_codes_raise_response_error_without_retry(self):
        for status in (400, 401, 403, 404, 418, 422, 501):
            with self.subTest(status=status):
                calls: list[httpx.Request] = []

                def handler(request: httpx.Request) -> httpx.Response:
                    calls.append(request)
                    return httpx.Response(
                        status, json={"error": "request rejected"}
                    )

                provider = CloudApiProvider(
                    _SECRET,
                    _MODEL,
                    max_retries=2,
                    client=self.make_client(handler),
                )
                with patch.object(cloud_module.time, "sleep") as sleep_mock:
                    with self.assertRaises(
                        TranslationResponseError
                    ) as caught:
                        provider.translate(TranslationRequest("Hello"))

                self.assertEqual(len(calls), 1)
                sleep_mock.assert_not_called()
                self.assertIn(str(status), str(caught.exception))
                self.assertNotIn(_SECRET, str(caught.exception))
                self.assertIsNone(caught.exception.__cause__)

    def test_malformed_or_missing_content_is_not_retried(self):
        factories = (
            (
                "invalid json",
                lambda: httpx.Response(200, content=b"not-json"),
            ),
            ("json list", lambda: httpx.Response(200, json=[])),
            ("missing choices", lambda: httpx.Response(200, json={})),
            (
                "empty choices",
                lambda: httpx.Response(200, json={"choices": []}),
            ),
            (
                "non-object choice",
                lambda: httpx.Response(200, json={"choices": [None]}),
            ),
            (
                "missing message",
                lambda: httpx.Response(200, json={"choices": [{}]}),
            ),
            (
                "non-object message",
                lambda: httpx.Response(
                    200, json={"choices": [{"message": "bad"}]}
                ),
            ),
            (
                "missing content",
                lambda: httpx.Response(
                    200, json={"choices": [{"message": {}}]}
                ),
            ),
            (
                "empty content",
                lambda: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": ""}}]},
                ),
            ),
            (
                "whitespace content",
                lambda: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "   "}}]},
                ),
            ),
            (
                "non-string content",
                lambda: httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": 123}}]},
                ),
            ),
        )
        calls: list[httpx.Request] = []
        current_factory = factories[0][1]

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return current_factory()

        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            max_retries=2,
            client=self.make_client(handler),
        )
        for label, factory in factories:
            with self.subTest(case=label):
                calls.clear()
                current_factory = factory
                with patch.object(cloud_module.time, "sleep") as sleep_mock:
                    with self.assertRaises(
                        TranslationResponseError
                    ) as caught:
                        provider.translate(TranslationRequest("Hello"))
                self.assertEqual(len(calls), 1)
                sleep_mock.assert_not_called()
                self.assertNotIn(_SECRET, str(caught.exception))

    def test_other_transport_errors_are_unavailable_without_retry(self):
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            raise httpx.TransportError("transport failure")

        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            max_retries=2,
            client=self.make_client(handler),
        )
        with patch.object(cloud_module.time, "sleep") as sleep_mock:
            with self.assertRaises(TranslationUnavailableError):
                provider.translate(TranslationRequest("Hello"))
        self.assertEqual(len(calls), 1)
        sleep_mock.assert_not_called()

    def test_key_redaction_cleanup_and_context_manager(self):
        injected = self.make_client(lambda _: _cloud_response())
        provider = CloudApiProvider(
            _SECRET,
            _MODEL,
            base_url="https://api.example.test/v1",
            client=injected,
        )
        self.assertNotIn(_SECRET, repr(provider))
        self.assertNotIn(_SECRET, str(provider))
        self.assertIn("[REDACTED]", repr(provider))
        self.assertFalse(hasattr(provider, "api_key"))

        provider.close()
        provider.close()
        self.assertFalse(injected.is_closed)
        injected_after_close = self.make_client(
            lambda _: _cloud_response()
        )
        provider = CloudApiProvider(
            _SECRET, _MODEL, client=injected_after_close
        )
        provider.translate(TranslationRequest("Hello"))
        provider.close()
        self.assertFalse(injected_after_close.is_closed)
        with self.assertRaises(TranslationError):
            provider.translate(TranslationRequest("Closed provider"))

        own_provider = CloudApiProvider(_SECRET, _MODEL)
        own_client = own_provider._client
        own_provider.close()
        own_provider.close()
        self.assertTrue(own_client.is_closed)

        with CloudApiProvider(_SECRET, _MODEL) as managed_provider:
            managed_client = managed_provider._client
            self.assertFalse(managed_client.is_closed)
        self.assertTrue(managed_client.is_closed)

    def test_key_never_appears_in_errors_output_or_logs(self):
        scenarios = (
            (
                "unauthorized",
                TranslationResponseError,
                lambda _: httpx.Response(401, json={"error": "unauthorized"}),
                0,
            ),
            (
                "timeout",
                TranslationTimeoutError,
                lambda _: (_ for _ in ()).throw(httpx.ReadTimeout("slow")),
                0,
            ),
            (
                "connection",
                TranslationUnavailableError,
                lambda _: (_ for _ in ()).throw(httpx.ConnectError("refused")),
                0,
            ),
            (
                "invalid_json",
                TranslationResponseError,
                lambda _: httpx.Response(200, content=b"not-json"),
                0,
            ),
        )

        class CaptureHandler(logging.Handler):
            def __init__(self) -> None:
                super().__init__()
                self.messages: list[str] = []

            def emit(self, record: logging.LogRecord) -> None:
                self.messages.append(self.format(record))

        capture = CaptureHandler()
        capture.setLevel(logging.DEBUG)
        root_logger = logging.getLogger()
        previous_level = root_logger.level
        root_logger.addHandler(capture)
        root_logger.setLevel(logging.DEBUG)
        try:
            for label, expected_error, handler, retries in scenarios:
                with self.subTest(case=label):
                    provider = CloudApiProvider(
                        _SECRET,
                        _MODEL,
                        max_retries=retries,
                        client=self.make_client(handler),
                    )
                    stdout = io.StringIO()
                    stderr = io.StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        with self.assertRaises(expected_error) as caught:
                            provider.translate(TranslationRequest("Hello"))
                    error = caught.exception
                    error_text = "".join(
                        traceback.format_exception_only(type(error), error)
                    )
                    self.assertNotIn(_SECRET, str(error))
                    self.assertNotIn(_SECRET, repr(error))
                    self.assertNotIn(_SECRET, error_text)
                    self.assertNotIn(_SECRET, stdout.getvalue())
                    self.assertNotIn(_SECRET, stderr.getvalue())
        finally:
            root_logger.removeHandler(capture)
            root_logger.setLevel(previous_level)

        self.assertTrue(capture.messages)
        for message in capture.messages:
            self.assertNotIn(_SECRET, message)
            self.assertNotIn("Authorization", message)
            self.assertNotIn("Bearer", message)


class FakeProvider:
    def __init__(
        self,
        provider_id: str,
        *,
        result_text: str | None = None,
        error: Exception | None = None,
        errors: list[Exception | None] | None = None,
        result_attempts: tuple[str, ...] | None = None,
        result_fallback_used: bool = False,
        from_cache: bool = False,
    ) -> None:
        self.provider_id = provider_id
        self.result_text = result_text
        self.error = error
        self._errors = list(errors) if errors is not None else None
        self.result_attempts = result_attempts
        self.result_fallback_used = result_fallback_used
        self.from_cache = from_cache
        self.calls: list[tuple[TranslationRequest, float | None]] = []
        self.close_count = 0
        self.close_error: Exception | None = None

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        self.calls.append((request, timeout))
        if self._errors is not None:
            if not self._errors:
                raise AssertionError("No scripted errors left")
            error = self._errors.pop(0)
            if error is not None:
                raise error
        elif self.error is not None:
            raise self.error
        attempts = (
            (self.provider_id,)
            if self.result_attempts is None
            else self.result_attempts
        )
        return TranslationResult(
            translated_text=(
                self.result_text
                if self.result_text is not None
                else f"{self.provider_id}:{request.text}"
            ),
            provider_id=self.provider_id,
            model_name=f"{self.provider_id}-model",
            latency_ms=2.5,
            from_cache=self.from_cache,
            fallback_used=self.result_fallback_used,
            attempted_providers=attempts,
        )

    def close(self) -> None:
        self.close_count += 1
        if self.close_error is not None:
            raise self.close_error


class TranslationRouterTests(unittest.TestCase):
    def test_primary_success_sets_flags_and_attempts_without_fallback(self):
        primary = FakeProvider(
            "primary",
            result_text="Xin chào",
            result_attempts=(),
            result_fallback_used=True,
        )
        fallback = FakeProvider("fallback", result_text="unused")
        router = TranslationRouter(
            {"primary": primary, "fallback": fallback},
            primary="primary",
            fallbacks=["fallback"],
            allow_fallback=True,
        )
        request = TranslationRequest("Hello")

        result = router.translate(request, timeout=3.5)

        self.assertEqual(result.translated_text, "Xin chào")
        self.assertEqual(result.provider_id, "primary")
        self.assertEqual(result.model_name, "primary-model")
        self.assertEqual(result.latency_ms, 2.5)
        self.assertFalse(result.from_cache)
        self.assertFalse(result.fallback_used)
        self.assertEqual(result.attempted_providers, ("primary",))
        self.assertEqual(primary.calls, [(request, 3.5)])
        self.assertEqual(fallback.calls, [])

    def test_sequence_providers_and_provider_objects_are_supported(self):
        primary = FakeProvider("primary", result_text="Primary")
        fallback = FakeProvider("fallback", result_text="Fallback")
        router = TranslationRouter(
            [primary, fallback],
            primary=primary,
            fallbacks=[fallback],
            allow_fallback=True,
        )

        result = router.translate(TranslationRequest("Hello"))

        self.assertEqual(result.translated_text, "Primary")
        self.assertEqual(result.provider_id, "primary")
        self.assertEqual(result.fallback_used, False)
        self.assertEqual(result.attempted_providers, ("primary",))
        self.assertEqual(fallback.calls, [])

    def test_fallback_enabled_for_timeout_and_unavailable_preserves_result_fields(self):
        for error in (
            TranslationTimeoutError("primary timeout"),
            TranslationUnavailableError("primary unavailable"),
        ):
            with self.subTest(error=type(error).__name__):
                primary = FakeProvider("primary", errors=[error])
                fallback = FakeProvider(
                    "fallback",
                    result_text="Xin chào",
                    from_cache=True,
                )
                router = TranslationRouter(
                    {"primary": primary, "fallback": fallback},
                    primary="primary",
                    fallbacks=["fallback"],
                    allow_fallback=True,
                )
                request = TranslationRequest("Hello")

                result = router.translate(request, timeout=6.0)

                self.assertEqual(result.translated_text, "Xin chào")
                self.assertEqual(result.provider_id, "fallback")
                self.assertEqual(result.model_name, "fallback-model")
                self.assertEqual(result.latency_ms, 2.5)
                self.assertTrue(result.from_cache)
                self.assertTrue(result.fallback_used)
                self.assertEqual(
                    result.attempted_providers, ("primary", "fallback")
                )
                self.assertEqual(primary.calls, [(request, 6.0)])
                self.assertEqual(fallback.calls, [(request, 6.0)])

    def test_ordered_fallbacks_are_attempted_until_success(self):
        primary_error = TranslationUnavailableError("primary down")
        first_fallback_error = TranslationTimeoutError("first fallback slow")
        primary = FakeProvider("primary", errors=[primary_error])
        first_fallback = FakeProvider(
            "fallback-one", errors=[first_fallback_error]
        )
        second_fallback = FakeProvider("fallback-two", result_text="Second")
        router = TranslationRouter(
            {
                "primary": primary,
                "fallback-one": first_fallback,
                "fallback-two": second_fallback,
            },
            primary="primary",
            fallbacks=["fallback-one", "fallback-two"],
            allow_fallback=True,
        )

        result = router.translate(TranslationRequest("Hello"))

        self.assertEqual(result.translated_text, "Second")
        self.assertTrue(result.fallback_used)
        self.assertEqual(
            result.attempted_providers,
            ("primary", "fallback-one", "fallback-two"),
        )
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(first_fallback.calls), 1)
        self.assertEqual(len(second_fallback.calls), 1)

    def test_fallback_disabled_raises_original_eligible_error(self):
        for error in (
            TranslationTimeoutError("primary timeout"),
            TranslationUnavailableError("primary unavailable"),
        ):
            with self.subTest(error=type(error).__name__):
                primary = FakeProvider("primary", errors=[error])
                fallback = FakeProvider("fallback", result_text="unused")
                router = TranslationRouter(
                    {"primary": primary, "fallback": fallback},
                    primary="primary",
                    fallbacks=["fallback"],
                    allow_fallback=False,
                )
                with self.assertRaises(
                    (TranslationTimeoutError, TranslationUnavailableError)
                ) as caught:
                    router.translate(TranslationRequest("Hello"))
                self.assertIs(caught.exception, error)
                self.assertEqual(fallback.calls, [])

    def test_config_and_response_errors_never_fallback(self):
        cases = (
            TranslationConfigError("invalid config"),
            TranslationResponseError("malformed response"),
        )
        for error in cases:
            with self.subTest(error=type(error).__name__):
                primary = FakeProvider("primary", errors=[error])
                fallback = FakeProvider("fallback", result_text="unused")
                router = TranslationRouter(
                    {"primary": primary, "fallback": fallback},
                    primary="primary",
                    fallbacks=["fallback"],
                    allow_fallback=True,
                )
                with self.assertRaises(type(error)) as caught:
                    router.translate(TranslationRequest("Hello"))
                self.assertIs(caught.exception, error)
                self.assertEqual(fallback.calls, [])

        final_error = TranslationResponseError("fallback malformed")
        primary = FakeProvider(
            "primary", errors=[TranslationTimeoutError("primary timeout")]
        )
        first_fallback = FakeProvider("fallback-one", errors=[final_error])
        second_fallback = FakeProvider("fallback-two", result_text="unused")
        router = TranslationRouter(
            {
                "primary": primary,
                "fallback-one": first_fallback,
                "fallback-two": second_fallback,
            },
            primary="primary",
            fallbacks=["fallback-one", "fallback-two"],
            allow_fallback=True,
        )
        with self.assertRaises(TranslationResponseError) as caught:
            router.translate(TranslationRequest("Hello"))
        self.assertIs(caught.exception, final_error)
        self.assertEqual(second_fallback.calls, [])

    def test_exhausted_fallbacks_raise_meaningful_translation_error_chained(self):
        first_error = TranslationTimeoutError("primary timeout")
        second_error = TranslationUnavailableError("first fallback down")
        final_error = TranslationTimeoutError("last fallback timeout")
        primary = FakeProvider("primary", errors=[first_error])
        first_fallback = FakeProvider(
            "fallback-one", errors=[second_error]
        )
        second_fallback = FakeProvider(
            "fallback-two", errors=[final_error]
        )
        router = TranslationRouter(
            {
                "primary": primary,
                "fallback-one": first_fallback,
                "fallback-two": second_fallback,
            },
            primary="primary",
            fallbacks=["fallback-one", "fallback-two"],
            allow_fallback=True,
        )

        with self.assertRaises(TranslationError) as caught:
            router.translate(TranslationRequest("Hello"))

        error = caught.exception
        self.assertIs(type(error), TranslationError)
        self.assertIs(error.__cause__, final_error)
        message = str(error)
        self.assertIn("primary", message)
        self.assertIn("fallback-one", message)
        self.assertIn("fallback-two", message)
        self.assertIn("last fallback timeout", message)

        no_fallback_error = TranslationUnavailableError("only provider down")
        only_primary = FakeProvider(
            "primary", errors=[no_fallback_error]
        )
        router = TranslationRouter(
            {"primary": only_primary},
            primary="primary",
            allow_fallback=True,
        )
        with self.assertRaises(TranslationError) as caught:
            router.translate(TranslationRequest("Hello"))
        self.assertIs(type(caught.exception), TranslationError)
        self.assertIs(caught.exception.__cause__, no_fallback_error)
        self.assertIn("only provider down", str(caught.exception))

    def test_router_rejects_invalid_configuration(self):
        provider = FakeProvider("primary")
        fallback = FakeProvider("fallback")

        with self.assertRaises(TranslationConfigError):
            TranslationRouter({}, "primary")
        with self.assertRaises(TranslationConfigError):
            TranslationRouter([], "primary")
        with self.assertRaises(TranslationConfigError):
            TranslationRouter("primary", "primary")  # type: ignore[arg-type]
        with self.assertRaises(TranslationConfigError):
            TranslationRouter({"primary": provider}, "missing")
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": provider}, FakeProvider("unconfigured")
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": provider},
                "primary",
                fallbacks=["missing"],
                allow_fallback=True,
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": provider},
                "primary",
                fallbacks=["primary"],
                allow_fallback=True,
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": provider, "fallback": fallback},
                "primary",
                fallbacks=["fallback", "fallback"],
                allow_fallback=True,
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": provider},
                "primary",
                fallbacks="primary",  # type: ignore[arg-type]
                allow_fallback=True,
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": provider},
                "primary",
                fallbacks=123,  # type: ignore[arg-type]
                allow_fallback=True,
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": provider},
                "primary",
                allow_fallback="yes",  # type: ignore[arg-type]
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {"primary": object()},  # type: ignore[dict-item]
                "primary",
            )
        with self.assertRaises(TranslationConfigError):
            TranslationRouter({"": provider}, "primary")
        with self.assertRaises(TranslationConfigError):
            TranslationRouter(
                {
                    "one": FakeProvider("duplicate"),
                    "two": FakeProvider("duplicate"),
                },
                "one",
            )

    def test_router_closes_all_providers_safely_and_idempotently(self):
        primary = FakeProvider("primary", result_text="Primary")
        fallback = FakeProvider("fallback", result_text="Fallback")
        router = TranslationRouter(
            {"primary": primary, "fallback": fallback},
            primary="primary",
            fallbacks=["fallback"],
            allow_fallback=True,
        )
        with router as entered:
            self.assertIs(entered, router)
        self.assertEqual(primary.close_count, 1)
        self.assertEqual(fallback.close_count, 1)
        router.close()
        self.assertEqual(primary.close_count, 1)
        self.assertEqual(fallback.close_count, 1)
        with self.assertRaises(TranslationError):
            router.translate(TranslationRequest("Hello"))

        first = FakeProvider("first", result_text="First")
        second = FakeProvider("second", result_text="Second")
        close_error = RuntimeError("close failure")
        first.close_error = close_error
        router = TranslationRouter(
            {"first": first, "second": second}, primary="first"
        )
        with self.assertRaises(RuntimeError) as caught:
            router.close()
        self.assertIs(caught.exception, close_error)
        self.assertEqual(first.close_count, 1)
        self.assertEqual(second.close_count, 1)
        router.close()
        self.assertEqual(first.close_count, 1)
        self.assertEqual(second.close_count, 1)


if __name__ == "__main__":
    unittest.main()
