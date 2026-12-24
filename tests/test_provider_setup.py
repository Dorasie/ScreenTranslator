"""Focused tests for provider configuration and router integration.

No model artifacts are loaded and no network access is used.
"""

from __future__ import annotations

import unittest
from unittest.mock import patch

from engines.base_provider import (
    TranslationConfigError,
    TranslationRequest,
    TranslationResult,
    TranslationUnavailableError,
)
from translation import (
    TranslationCache,
    TranslationRequest,
    create_translation_router,
)
import translation.provider_setup as setup_module


class FakeProvider:
    def __init__(
        self,
        provider_id: str,
        *,
        translated_text: str = "Bản dịch",
        error: Exception | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.model_name = f"{provider_id}-model"
        self.uses_glossary = True
        self.uses_context = True
        self.translated_text = translated_text
        self.error = error
        self.calls = 0
        self.close_count = 0

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return TranslationResult(
            translated_text=self.translated_text,
            provider_id=self.provider_id,
            model_name=f"{self.provider_id}-model",
            latency_ms=1.0,
            attempted_providers=(self.provider_id,),
        )

    def close(self) -> None:
        self.close_count += 1


def make_fake_opus_class() -> tuple[type[FakeProvider], list[FakeProvider]]:
    created: list[FakeProvider] = []

    class FakeOpusMtProvider(FakeProvider):
        def __init__(
            self,
            model_dir: object,
            *,
            timeout: float,
            intra_threads: int,
            inter_threads: int,
        ) -> None:
            super().__init__("opus_mt", translated_text="Xin chào")
            self.model_dir = model_dir
            self.timeout = timeout
            self.intra_threads = intra_threads
            self.inter_threads = inter_threads
            created.append(self)

    return FakeOpusMtProvider, created


class ProviderSetupTests(unittest.TestCase):
    def test_creates_one_configured_provider_and_reuses_it_through_router(self):
        fake_opus, created = make_fake_opus_class()

        with patch.object(setup_module, "OpusMtProvider", fake_opus):
            router = create_translation_router(
                model_dir="custom/opus-mt-en-vi",
                timeout=12.5,
                intra_threads=2,
                inter_threads=3,
            )
            self.assertEqual(len(created), 1)
            provider = created[0]
            self.assertEqual(provider.model_dir, "custom/opus-mt-en-vi")
            self.assertEqual(provider.timeout, 12.5)
            self.assertEqual(provider.intra_threads, 2)
            self.assertEqual(provider.inter_threads, 3)

            first = router.translate(TranslationRequest("Hello"))
            second = router.translate(TranslationRequest("Goodbye"))

        self.assertEqual(provider.calls, 2)
        self.assertEqual(first.translated_text, "Xin chào")
        self.assertEqual(first.provider_id, "opus_mt")
        self.assertEqual(first.attempted_providers, ("opus_mt",))
        self.assertFalse(first.fallback_used)
        self.assertEqual(second.provider_id, "opus_mt")
        router.close()
        self.assertEqual(provider.close_count, 1)

    def test_existing_providers_preserve_router_fallback_contract(self):
        fake_opus, created = make_fake_opus_class()
        ollama = FakeProvider("ollama", translated_text="Bản dịch Ollama")
        cloud = FakeProvider("cloud_api", translated_text="Bản dịch Cloud")

        with patch.object(setup_module, "OpusMtProvider", fake_opus):
            router = create_translation_router(
                additional_providers={
                    "ollama": ollama,
                    "cloud_api": cloud,
                },
                primary="opus_mt",
                fallbacks=("ollama", "cloud_api"),
                allow_fallback=True,
            )

        created[0].error = TranslationUnavailableError("model unavailable")
        result = router.translate(TranslationRequest("Hello"))

        self.assertEqual(result.translated_text, "Bản dịch Ollama")
        self.assertEqual(result.provider_id, "ollama")
        self.assertTrue(result.fallback_used)
        self.assertEqual(
            result.attempted_providers, ("opus_mt", "ollama")
        )
        self.assertEqual(created[0].calls, 1)
        self.assertEqual(ollama.calls, 1)
        self.assertEqual(cloud.calls, 0)
        self.assertEqual(cloud.close_count, 0)

    def test_initialization_failure_is_reported_without_touching_existing_providers(
        self,
    ):
        existing = FakeProvider("ollama")

        with patch.object(
            setup_module,
            "OpusMtProvider",
            side_effect=TranslationConfigError(
                "Missing required OPUS-MT model file: model.bin"
            ),
        ):
            with self.assertRaises(TranslationConfigError) as caught:
                create_translation_router(
                    additional_providers=(existing,),
                )

        self.assertIn(
            "Failed to initialize OPUS-MT provider", str(caught.exception)
        )
        self.assertIn(
            "Missing required OPUS-MT model file: model.bin",
            str(caught.exception),
        )
        self.assertIsInstance(
            caught.exception.__cause__, TranslationConfigError
        )
        self.assertEqual(existing.calls, 0)
        self.assertEqual(existing.close_count, 0)

    def test_router_configuration_failure_closes_created_provider_only(self):
        fake_opus, created = make_fake_opus_class()
        existing = FakeProvider("ollama")

        with patch.object(setup_module, "OpusMtProvider", fake_opus):
            with self.assertRaises(TranslationConfigError):
                create_translation_router(
                    additional_providers=(existing,),
                    primary="missing",
                )

        self.assertEqual(len(created), 1)
        self.assertEqual(created[0].close_count, 1)
        self.assertEqual(existing.close_count, 0)

    def test_factory_wires_optional_cache_into_router_lifecycle(self):
        fake_opus, created = make_fake_opus_class()
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)

        with patch.object(setup_module, "OpusMtProvider", fake_opus):
            router = create_translation_router(cache=cache)
            first = router.translate(TranslationRequest("Hello"))
            second = router.translate(TranslationRequest("Hello"))
            router.close()

        self.assertFalse(first.from_cache)
        self.assertTrue(second.from_cache)
        self.assertEqual(second.translated_text, "Xin chào")
        self.assertEqual(created[0].calls, 1)
        self.assertEqual(created[0].close_count, 1)
        self.assertFalse(cache.enabled)

    def test_invalid_additional_providers_are_rejected_before_model_load(self):
        existing = FakeProvider("opus_mt")

        with patch.object(setup_module, "OpusMtProvider") as opus_constructor:
            for additional in ("bad", 123, {"opus_mt": existing}):
                with self.subTest(additional=additional):
                    with self.assertRaises(TranslationConfigError):
                        create_translation_router(
                            additional_providers=additional  # type: ignore[arg-type]
                        )

        opus_constructor.assert_not_called()
        self.assertEqual(existing.close_count, 0)


if __name__ == "__main__":
    unittest.main()
