"""Focused tests for the SQLite translation cache and router integration."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from engines.base_provider import (
    GlossaryEntry,
    TranslationRequest,
    TranslationResult,
    TranslationUnavailableError,
)
from translation import (
    TranslationCache,
    TranslationRouter,
    build_cache_key,
)


class FakeProvider:
    def __init__(
        self,
        provider_id: str = "primary",
        model_name: str = "model-a",
        *,
        translated_text: str = "Xin chào",
        uses_glossary: bool = True,
        uses_context: bool = True,
        errors: list[Exception] | None = None,
    ) -> None:
        self.provider_id = provider_id
        self.model_name = model_name
        self.uses_glossary = uses_glossary
        self.uses_context = uses_context
        self.translated_text = translated_text
        self.errors = list(errors) if errors else []
        self.calls: list[tuple[TranslationRequest, float | None]] = []
        self.close_count = 0

    def translate(
        self,
        request: TranslationRequest,
        *,
        timeout: float | None = None,
    ) -> TranslationResult:
        self.calls.append((request, timeout))
        if self.errors:
            raise self.errors.pop(0)
        return TranslationResult(
            translated_text=self.translated_text,
            provider_id=self.provider_id,
            model_name=self.model_name,
            latency_ms=12.5,
            attempted_providers=(self.provider_id,),
        )

    def close(self) -> None:
        self.close_count += 1


def make_result(
    *,
    provider_id: str = "provider",
    model_name: str = "model",
    translated_text: str = "Xin chào",
) -> TranslationResult:
    return TranslationResult(
        translated_text=translated_text,
        provider_id=provider_id,
        model_name=model_name,
        latency_ms=7.25,
        fallback_used=False,
        attempted_providers=(provider_id,),
    )


class TranslationCacheTests(unittest.TestCase):
    def test_set_and_get_round_trip_preserves_metadata_and_marks_cache_hit(
        self,
    ):
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        key = build_cache_key(
            TranslationRequest("Hello"),
            provider_id="provider",
            model_name="model",
        )
        result = make_result(translated_text="Xin chào")

        self.assertIsNone(cache.get(key))
        cache.set(key, result)
        cached = cache.get(key)

        self.assertIsNotNone(cached)
        assert cached is not None
        self.assertEqual(cached.translated_text, "Xin chào")
        self.assertEqual(cached.provider_id, "provider")
        self.assertEqual(cached.model_name, "model")
        self.assertEqual(cached.latency_ms, 7.25)
        self.assertTrue(cached.from_cache)
        self.assertFalse(cached.fallback_used)
        self.assertEqual(cached.attempted_providers, ("provider",))

    def test_cache_key_normalizes_source_and_separates_configuration(self):
        glossary = (GlossaryEntry("hero", "anh hùng", note="title"),)
        base = TranslationRequest(
            "Hello,   world!",
            source_lang="en",
            target_lang="vi",
            glossary=glossary,
            context_summary="  Summary  ",
            recent_turns=("Welcome.",),
        )

        def key(request: TranslationRequest, **kwargs: object) -> str:
            arguments = {
                "provider_id": "provider-a",
                "model_name": "model-a",
                "include_glossary": True,
                "include_context": True,
            }
            arguments.update(kwargs)
            return build_cache_key(request, **arguments)

        normalized_same = TranslationRequest(
            "  Hello,\tworld!  ",
            source_lang="en",
            target_lang="vi",
            glossary=glossary,
            context_summary="Summary",
            recent_turns=("Welcome.",),
        )
        self.assertEqual(key(base), key(normalized_same))

        variants = (
            TranslationRequest("Hello world!", glossary=glossary),
            TranslationRequest(base.text, source_lang="fr", glossary=glossary),
            TranslationRequest(base.text, target_lang="en", glossary=glossary),
            TranslationRequest(
                base.text,
                glossary=(GlossaryEntry("hero", "dũng sĩ", note="title"),),
            ),
            TranslationRequest(
                base.text,
                glossary=(GlossaryEntry("hero", "anh hùng", note="other"),),
            ),
            TranslationRequest(base.text, context_summary="Other summary"),
            TranslationRequest(base.text, recent_turns=("Other turn.",)),
        )
        for index, request in enumerate(variants):
            with self.subTest(variant=index):
                self.assertNotEqual(key(base), key(request))

        self.assertNotEqual(key(base), key(base, provider_id="provider-b"))
        self.assertNotEqual(key(base), key(base, model_name="model-b"))

        glossary_changed = TranslationRequest(
            base.text,
            glossary=(GlossaryEntry("hero", "dũng sĩ"),),
            context_summary=base.context_summary,
            recent_turns=base.recent_turns,
        )
        context_changed = TranslationRequest(
            base.text,
            glossary=glossary,
            context_summary="Different summary",
            recent_turns=("Different turn.",),
        )
        self.assertEqual(
            key(base, include_glossary=False),
            key(glossary_changed, include_glossary=False),
        )
        self.assertEqual(
            key(base, include_context=False),
            key(context_changed, include_context=False),
        )

    def test_max_entries_evicts_oldest_entry(self):
        cache = TranslationCache(":memory:", max_entries=2)
        self.addCleanup(cache.close)
        request = TranslationRequest("Hello")
        keys = [
            build_cache_key(
                request, provider_id="provider", model_name=f"model-{i}"
            )
            for i in range(3)
        ]

        for index, cache_key in enumerate(keys[:2]):
            cache.set(
                keys[index], make_result(model_name=f"model-{index}")
            )
        self.assertIsNotNone(cache.get(keys[0]))

        cache.set(keys[2], make_result(model_name="model-2"))

        self.assertIsNone(cache.get(keys[0]))
        self.assertIsNotNone(cache.get(keys[1]))
        self.assertIsNotNone(cache.get(keys[2]))

    def test_clear_close_and_file_persistence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "cache.sqlite3"
            key = build_cache_key(
                TranslationRequest("Hello"),
                provider_id="provider",
                model_name="model",
            )

            cache = TranslationCache(db_path)
            cache.set(key, make_result())
            self.assertIsNotNone(cache.get(key))
            cache.clear()
            self.assertIsNone(cache.get(key))
            cache.set(key, make_result(translated_text="Persisted"))
            cache.close()
            cache.close()
            self.assertFalse(cache.enabled)
            self.assertIsNone(cache.get(key))
            cache.set(key, make_result())
            cache.clear()

            reopened = TranslationCache(db_path)
            try:
                cached = reopened.get(key)
                self.assertIsNotNone(cached)
                assert cached is not None
                self.assertEqual(cached.translated_text, "Persisted")
            finally:
                reopened.close()

    def test_disabled_cache_ignores_operations_and_does_not_create_database(
        self,
    ):
        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "disabled.sqlite3"
            cache = TranslationCache(db_path, enabled=False)
            key = build_cache_key(
                TranslationRequest("Hello"),
                provider_id="provider",
                model_name="model",
            )

            cache.set(key, make_result())
            self.assertIsNone(cache.get(key))
            cache.clear()
            cache.close()
            self.assertFalse(cache.enabled)
            self.assertFalse(db_path.exists())

    def test_invalid_configuration_is_rejected(self):
        for max_entries in (0, -1, True, 1.5, "10", None):
            with self.subTest(max_entries=max_entries):
                with self.assertRaises(Exception):
                    TranslationCache(":memory:", max_entries=max_entries)

        for enabled in (1, "yes", None):
            with self.subTest(enabled=enabled):
                with self.assertRaises(Exception):
                    TranslationCache(":memory:", enabled=enabled)

    def test_database_errors_degrade_to_safe_noops(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            invalid_path = Path(temp_dir) / "missing" / "cache.sqlite3"
            with self.assertLogs(
                "translation.translation_cache", level="WARNING"
            ):
                unavailable = TranslationCache(invalid_path)
            self.addCleanup(unavailable.close)
            key = build_cache_key(
                TranslationRequest("Hello"),
                provider_id="provider",
                model_name="model",
            )
            unavailable.set(key, make_result())
            self.assertIsNone(unavailable.get(key))
            unavailable.clear()

        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        cache.set(key, make_result())
        self.assertIsNotNone(cache.get(key))
        assert cache._connection is not None
        cache._connection.close()

        with self.assertLogs(
            "translation.translation_cache", level="WARNING"
        ):
            self.assertIsNone(cache.get(key))
            cache.set(key, make_result())
            cache.clear()


class TranslationRouterCacheIntegrationTests(unittest.TestCase):
    def test_miss_then_hit_reuses_entry_without_duplicate_provider_call(self):
        provider = FakeProvider()
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        router = TranslationRouter(
            {"primary": provider},
            primary="primary",
            cache=cache,
        )

        first = router.translate(TranslationRequest("Hello,   world!"))
        second = router.translate(TranslationRequest("  Hello,\tworld!  "))

        self.assertEqual(len(provider.calls), 1)
        self.assertFalse(first.from_cache)
        self.assertTrue(second.from_cache)
        self.assertEqual(second.translated_text, first.translated_text)
        self.assertEqual(second.provider_id, "primary")
        self.assertEqual(second.model_name, "model-a")
        self.assertEqual(second.latency_ms, 12.5)
        self.assertEqual(second.attempted_providers, ("primary",))

    def test_different_model_uses_separate_cache_entry(self):
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        first_provider = FakeProvider(model_name="model-a", translated_text="A")
        second_provider = FakeProvider(
            model_name="model-b", translated_text="B"
        )
        first_router = TranslationRouter(
            {"primary": first_provider},
            primary="primary",
            cache=cache,
        )
        second_router = TranslationRouter(
            {"primary": second_provider},
            primary="primary",
            cache=cache,
        )
        request = TranslationRequest("Hello")

        first = first_router.translate(request)
        second = second_router.translate(request)
        first_again = first_router.translate(request)

        self.assertEqual(first.translated_text, "A")
        self.assertEqual(second.translated_text, "B")
        self.assertFalse(second.from_cache)
        self.assertTrue(first_again.from_cache)
        self.assertEqual(first_again.translated_text, "A")
        self.assertEqual(len(first_provider.calls), 1)
        self.assertEqual(len(second_provider.calls), 1)

    def test_different_provider_ids_use_separate_cache_entries(self):
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        first_provider = FakeProvider(
            provider_id="provider-a",
            model_name="shared-model",
            translated_text="A",
        )
        second_provider = FakeProvider(
            provider_id="provider-b",
            model_name="shared-model",
            translated_text="B",
        )
        first_router = TranslationRouter(
            {"first": first_provider}, primary="first", cache=cache
        )
        second_router = TranslationRouter(
            {"second": second_provider}, primary="second", cache=cache
        )
        request = TranslationRequest("Hello")

        first = first_router.translate(request)
        second = second_router.translate(request)
        first_again = first_router.translate(request)

        self.assertEqual(first.translated_text, "A")
        self.assertEqual(second.translated_text, "B")
        self.assertFalse(second.from_cache)
        self.assertTrue(first_again.from_cache)
        self.assertEqual(first_again.translated_text, "A")
        self.assertEqual(len(first_provider.calls), 1)
        self.assertEqual(len(second_provider.calls), 1)

    def test_unused_glossary_and_context_do_not_split_cache_entries(self):
        provider = FakeProvider(uses_glossary=False, uses_context=False)
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        router = TranslationRouter(
            {"primary": provider}, primary="primary", cache=cache
        )

        first = router.translate(TranslationRequest("Hello"))
        second = router.translate(
            TranslationRequest(
                "Hello",
                glossary=(GlossaryEntry("Hello", "Chào"),),
                context_summary="Different context",
                recent_turns=("Turn one.",),
            )
        )

        self.assertEqual(len(provider.calls), 1)
        self.assertTrue(second.from_cache)
        self.assertEqual(second.translated_text, first.translated_text)

    def test_used_glossary_and_context_create_separate_cache_entries(self):
        provider = FakeProvider(uses_glossary=True, uses_context=True)
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        router = TranslationRouter(
            {"primary": provider}, primary="primary", cache=cache
        )

        router.translate(TranslationRequest("Hello"))
        router.translate(TranslationRequest("Hello", context_summary="Summary"))
        router.translate(
            TranslationRequest(
                "Hello",
                context_summary="Summary",
                glossary=(GlossaryEntry("Hello", "Chào"),),
            )
        )

        self.assertEqual(len(provider.calls), 3)

    def test_disabled_cache_always_calls_provider(self):
        provider = FakeProvider()
        cache = TranslationCache(":memory:", enabled=False)
        self.addCleanup(cache.close)
        router = TranslationRouter(
            {"primary": provider}, primary="primary", cache=cache
        )

        first = router.translate(TranslationRequest("Hello"))
        second = router.translate(TranslationRequest("Hello"))

        self.assertEqual(len(provider.calls), 2)
        self.assertFalse(first.from_cache)
        self.assertFalse(second.from_cache)

    def test_failures_are_not_cached_and_fallback_result_is_preserved(self):
        primary = FakeProvider(
            errors=[
                TranslationUnavailableError("primary down"),
                TranslationUnavailableError("primary still down"),
            ]
        )
        fallback = FakeProvider(
            provider_id="fallback",
            model_name="fallback-model",
            translated_text="Fallback",
        )
        cache = TranslationCache(":memory:")
        self.addCleanup(cache.close)
        router = TranslationRouter(
            {"primary": primary, "fallback": fallback},
            primary="primary",
            fallbacks=("fallback",),
            allow_fallback=True,
            cache=cache,
        )

        first = router.translate(TranslationRequest("Hello"))
        second = router.translate(TranslationRequest("Hello"))

        self.assertEqual(first.translated_text, "Fallback")
        self.assertFalse(first.from_cache)
        self.assertTrue(first.fallback_used)
        self.assertEqual(first.attempted_providers, ("primary", "fallback"))
        self.assertTrue(second.from_cache)
        self.assertTrue(second.fallback_used)
        self.assertEqual(second.provider_id, "fallback")
        self.assertEqual(second.model_name, "fallback-model")
        self.assertEqual(second.attempted_providers, ("primary", "fallback"))
        self.assertEqual(len(primary.calls), 2)
        self.assertEqual(len(fallback.calls), 1)

    def test_database_failure_does_not_prevent_translation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            invalid_path = Path(temp_dir) / "missing" / "cache.sqlite3"
            with self.assertLogs(
                "translation.translation_cache", level="WARNING"
            ):
                cache = TranslationCache(invalid_path)
        self.addCleanup(cache.close)
        provider = FakeProvider(translated_text="Translated")
        router = TranslationRouter(
            {"primary": provider}, primary="primary", cache=cache
        )

        result = router.translate(TranslationRequest("Hello"))

        self.assertEqual(result.translated_text, "Translated")
        self.assertFalse(result.from_cache)
        self.assertEqual(len(provider.calls), 1)

    def test_router_close_closes_provider_and_cache(self):
        provider = FakeProvider()
        cache = TranslationCache(":memory:")
        router = TranslationRouter(
            {"primary": provider}, primary="primary", cache=cache
        )
        router.translate(TranslationRequest("Hello"))

        router.close()
        router.close()

        self.assertEqual(provider.close_count, 1)
        self.assertFalse(cache.enabled)


if __name__ == "__main__":
    unittest.main()
