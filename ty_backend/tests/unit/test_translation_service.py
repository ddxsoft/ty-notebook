"""Behavioral tests for placeholder protection and translation orchestration."""

from __future__ import annotations

import logging
from collections import deque
from types import SimpleNamespace

import pytest

from app.db import BlockTranslation
from app.services.translation.base import TranslationResult
from app.services.translation.placeholder import PlaceholderProtector
from app.services.translation.service import (
    lookup_or_reuse_translation,
    match_glossary_terms,
    stream_translate_blocks,
    upsert_block_translation,
)


class _Scalars:
    def __init__(self, values):
        self._values = list(values)

    def first(self):
        return self._values[0] if self._values else None

    def all(self):
        return list(self._values)


class _Result:
    def __init__(self, scalars=None, rows=None):
        self._scalars = list(scalars or [])
        self._rows = list(rows or [])

    def scalars(self):
        return _Scalars(self._scalars)

    def all(self):
        return list(self._rows)


class FakeSession:
    next_id = 500

    def __init__(self, results=None):
        self.results = deque(results or [])
        self.statements = []
        self.objects = []
        self.flushes = 0
        self.commits = 0
        self.rollbacks = 0

    async def execute(self, statement):
        self.statements.append(statement)
        if self.results:
            return self.results.popleft()
        return _Result()

    def add(self, obj):
        self.objects.append(obj)

    async def flush(self):
        self.flushes += 1
        for obj in self.objects:
            if isinstance(obj, BlockTranslation) and getattr(obj, "id", None) is None:
                FakeSession.next_id += 1
                obj.id = FakeSession.next_id

    async def commit(self):
        await self.flush()
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


class FakeProvider:
    provider_name = "openai_compatible"
    model_name = "fake-translator"
    placeholder_mode = "llm"

    def __init__(self, chunks=("译文",), retry_text=None):
        self.chunks = list(chunks)
        self.retry_text = retry_text
        self.stream_calls = 0
        self.once_calls = 0
        self.requests = []

    async def translate_stream(self, req):
        self.stream_calls += 1
        self.requests.append(req)
        for chunk in self.chunks:
            yield chunk

    async def translate_once(self, req):
        self.once_calls += 1
        self.requests.append(req)
        return TranslationResult(
            text=self.retry_text
            if self.retry_text is not None
            else "".join(self.chunks),
            provider=self.provider_name,
            model_name=self.model_name,
        )


def _item(item_id=10, space_id=5, source_lang="en"):
    return SimpleNamespace(
        id=item_id,
        search_space_id=space_id,
        source_lang=source_lang,
    )


def _chapter(chapter_id=20, item_id=10):
    return SimpleNamespace(id=chapter_id, reader_item_id=item_id)


def _block(
    block_id=101,
    *,
    source_text="Energy is conserved.",
    content_hash="hash-101",
    translatable=True,
    order_index=0,
    item_id=10,
    chapter_id=20,
):
    return SimpleNamespace(
        id=block_id,
        reader_item_id=item_id,
        chapter_id=chapter_id,
        order_index=order_index,
        block_type="paragraph" if translatable else "code",
        source_text=source_text,
        content_hash=content_hash,
        translatable=translatable,
    )


def _translation(
    block_id=101,
    *,
    translated_text="能量守恒。",
    target_lang="zh-CN",
    style="standard",
    provider="openai_compatible",
    model_name="fake-translator",
    content_hash="hash-101",
    is_user_edited=False,
    item_id=10,
    chapter_id=20,
):
    return BlockTranslation(
        block_id=block_id,
        reader_item_id=item_id,
        chapter_id=chapter_id,
        content_hash=content_hash,
        target_lang=target_lang,
        style=style,
        translated_text=translated_text,
        provider=provider,
        model_name=model_name,
        is_user_edited=is_user_edited,
    )


def _term(source, target, *, book=False, space_id=5, notes=None):
    return SimpleNamespace(
        search_space_id=space_id,
        reader_item_id=77 if book else None,
        source_term=source,
        target_term=target,
        notes=notes,
    )


async def _collect(generator):
    return [event async for event in generator]


@pytest.mark.parametrize(
    ("mode", "token_template"),
    [("llm", "[[PH_{}]]"), ("xml", '<x id="{}"/>')],
)
def test_placeholder_protector_preserves_block_math_inline_math_code_and_urls(
    mode, token_template
):
    source = (
        r"Equation $$ \sigma = E \varepsilon $$ and inline $x_i^2$ use "
        r"`np.linalg.solve`; see [paper](https://example.com/a)."
    )
    protector = PlaceholderProtector(mode)
    protected = protector.protect(source)

    assert len(protected.mapping) == 4
    for index in range(4):
        assert token_template.format(index) in protected.masked
    assert r"$$ \sigma = E \varepsilon $$" not in protected.masked
    assert "$x_i^2$" not in protected.masked
    assert "`np.linalg.solve`" not in protected.masked
    assert "https://example.com/a" not in protected.masked
    # Only the destination is protected: the link label remains translatable.
    assert "paper" in protected.masked

    translated_mask = protected.masked.replace("Equation", "方程").replace(
        "paper", "论文"
    )
    restored, missing = protector.restore(translated_mask, protected.mapping)
    assert missing == []
    assert restored == source.replace("Equation", "方程").replace("paper", "论文")
    assert r"$$ \sigma = E \varepsilon $$" in restored
    assert "$x_i^2$" in restored
    assert "`np.linalg.solve`" in restored
    assert "[论文](https://example.com/a)" in restored


def test_placeholder_protector_does_not_misclassify_currency_dollars():
    protector = PlaceholderProtector("llm")
    sentence = "It costs $50 to $100 per year, or $5-$10 monthly."
    protected = protector.protect(sentence)
    assert protected.mapping == []
    assert protected.masked == sentence


@pytest.mark.asyncio
async def test_translate_block_retries_once_when_llm_drops_placeholder():
    block = _block(source_text=r"Energy $$E=mc^2$$ is conserved.")
    provider = FakeProvider(
        chunks=["能量 守恒。"],
        retry_text="能量 [[PH_0]] 守恒。",
    )
    session = FakeSession(
        [
            _Result(scalars=[]),  # batch exact cache
            _Result(scalars=[]),  # batch content-hash reuse
            _Result(scalars=[]),  # glossary
            _Result(rows=[]),  # previous context
            _Result(scalars=[]),  # upsert lookup
        ]
    )
    events = await _collect(
        stream_translate_blocks(
            session,
            _item(),
            _chapter(),
            [block],
            "zh-CN",
            "standard",
            False,
            provider,
            lambda: _false(),
        )
    )

    names = [event["event"] for event in events]
    assert names[0] == "block_start"
    assert "block_delta" in names
    assert names[-2:] == ["block_done", "stream_done"]
    assert provider.stream_calls == 1
    assert provider.once_calls == 1
    done = next(event for event in events if event["event"] == "block_done")
    assert done["translated_text"] == r"能量 $$E=mc^2$$ 守恒。"
    assert session.commits == 1
    saved = next(obj for obj in session.objects if isinstance(obj, BlockTranslation))
    assert saved.translated_text == r"能量 $$E=mc^2$$ 守恒。"
    assert saved.provider == "openai_compatible"
    assert saved.model_name == "fake-translator"


async def _false():
    return False


@pytest.mark.asyncio
async def test_translate_block_falls_back_to_source_when_retry_still_missing(caplog):
    block = _block(source_text=r"Energy $$E=mc^2$$ is conserved.")
    provider = FakeProvider(chunks=["能量 守恒。"], retry_text="能量 守恒。")
    session = FakeSession(
        [
            _Result(scalars=[]),
            _Result(scalars=[]),
            _Result(scalars=[]),
            _Result(rows=[]),
        ]
    )
    with caplog.at_level(logging.WARNING, logger="app.services.translation.service"):
        events = await _collect(
            stream_translate_blocks(
                session,
                _item(),
                _chapter(),
                [block],
                "zh-CN",
                "standard",
                False,
                provider,
                lambda: _false(),
            )
        )
    assert provider.once_calls == 1
    error = next(event for event in events if event["event"] == "block_error")
    assert error["fallback_text"] == block.source_text
    assert all(event["event"] != "block_done" for event in events)
    assert session.commits == 0
    assert any(
        "placeholder" in record.getMessage().lower() for record in caplog.records
    )


def test_glossary_matching_prefers_book_terms_over_space_terms():
    space_terms = [
        _term("energy", "能量(空间)", notes="space"),
        _term("momentum", "动量", notes="physics"),
        _term("unmatched", "不应出现"),
    ]
    book_terms = [
        _term("ENERGY", "能量(本书)", book=True, notes="book"),
        _term("Conserved", "守恒的", book=True),
    ]
    matched = match_glossary_terms(
        "Energy and momentum are conserved.", space_terms, book_terms
    )
    by_source = {entry.source_term.lower(): entry for entry in matched}
    assert by_source["energy"].target_term == "能量(本书)"
    assert by_source["energy"].notes == "book"
    assert by_source["momentum"].target_term == "动量"
    assert by_source["conserved"].target_term == "守恒的"
    assert "unmatched" not in by_source
    assert len(matched) == 3

    many_space = [_term(f"term{i}", f"术语{i}") for i in range(35)]
    many_text = " ".join(f"term{i}" for i in range(35))
    assert len(match_glossary_terms(many_text, many_space, [])) == 30


@pytest.mark.asyncio
async def test_lookup_cached_translation_hits_exact_block_and_reuses_content_hash():
    old_block_id = 77
    shared = _translation(
        old_block_id, translated_text="复用译文。", content_hash="same"
    )
    session = FakeSession(
        [_Result(scalars=[shared]), _Result(scalars=[]), _Result(scalars=[shared])]
    )
    exact = await lookup_or_reuse_translation(
        session,
        _block(old_block_id, content_hash="same"),
        "zh-CN",
        "standard",
        "openai_compatible",
    )
    assert exact is shared
    assert len(session.statements) == 1

    new_block = _block(101, content_hash="same")
    reused = await lookup_or_reuse_translation(
        session, new_block, "zh-CN", "standard", "openai_compatible"
    )
    assert reused is not shared
    assert reused.block_id == 101
    assert reused.reader_item_id == 10
    assert reused.chapter_id == 20
    assert reused.translated_text == "复用译文。"
    assert reused.content_hash == "same"
    assert reused.provider == "openai_compatible"
    assert reused.model_name == "fake-translator"
    assert reused.style == "standard"
    assert reused in session.objects
    statements = [str(statement) for statement in session.statements]
    assert any("content_hash" in sql for sql in statements[1:])


@pytest.mark.asyncio
async def test_user_edited_translation_is_protected_unless_forced():
    block = _block()
    edited = _translation(is_user_edited=True, translated_text="人工校准译文。")
    provider = FakeProvider(chunks=["机器新译文。"])

    # Regular stream: exact cached edited row is returned verbatim, no provider call.
    session = FakeSession(
        [_Result(scalars=[edited]), _Result(scalars=[]), _Result(rows=[])]
    )
    events = await _collect(
        stream_translate_blocks(
            session,
            _item(),
            _chapter(),
            [block],
            "zh-CN",
            "standard",
            False,
            provider,
            lambda: _false(),
        )
    )
    cached = next(event for event in events if event["event"] == "block_cached")
    assert cached["translated_text"] == "人工校准译文。"
    assert cached["is_user_edited"] is True
    assert provider.stream_calls == 0

    # Explicit force re-translation may overwrite the protected row and clears the flag.
    forced_provider = FakeProvider(chunks=["新的机器译文。"])
    forced_session = FakeSession(
        [
            _Result(scalars=[edited]),  # exact batch (ignored because force)
            _Result(scalars=[]),  # glossary
            _Result(rows=[]),  # context
            _Result(scalars=[edited]),  # upsert lookup
        ]
    )
    forced_events = await _collect(
        stream_translate_blocks(
            forced_session,
            _item(),
            _chapter(),
            [block],
            "zh-CN",
            "standard",
            True,
            forced_provider,
            lambda: _false(),
        )
    )
    assert forced_provider.stream_calls == 1
    assert any(event["event"] == "block_done" for event in forced_events)
    assert edited.translated_text == "新的机器译文。"
    assert edited.is_user_edited is False
    assert forced_session.commits == 1

    # Inline proofreading save always wins over a user-edited row.
    saved_session = FakeSession([_Result(scalars=[edited])])
    saved = await upsert_block_translation(
        saved_session,
        block,
        "zh-CN",
        "standard",
        "再次人工校对。",
        "openai_compatible",
        "fake-translator",
        is_user_edited=True,
    )
    assert saved is edited
    assert edited.translated_text == "再次人工校对。"
    assert edited.is_user_edited is True
    await saved_session.commit()
    assert saved_session.commits == 1


@pytest.mark.asyncio
async def test_non_translatable_block_returns_skipped_without_calling_provider():
    block = _block(translatable=False, source_text="print('hello')")
    provider = FakeProvider()
    session = FakeSession([_Result(scalars=[]), _Result(scalars=[]), _Result(rows=[])])
    events = await _collect(
        stream_translate_blocks(
            session,
            _item(),
            _chapter(),
            [block],
            "zh-CN",
            "standard",
            False,
            provider,
            lambda: _false(),
        )
    )
    cached = next(event for event in events if event["event"] == "block_cached")
    assert cached["status"] == "skipped"
    assert cached["skipped"] is True
    assert cached["translated_text"] is None
    assert provider.stream_calls == 0
    assert provider.once_calls == 0
    assert not any(isinstance(obj, BlockTranslation) for obj in session.objects)


@pytest.mark.asyncio
async def test_stream_emits_deltas_cached_events_and_continues_after_single_failure():
    cached = _translation(100, translated_text="已有缓存。", content_hash="h100")
    first = _block(100, source_text="Cached.", content_hash="h100", order_index=0)
    second = _block(101, source_text="Second.", content_hash="h101", order_index=1)
    third = _block(102, source_text="Third.", content_hash="h102", order_index=2)

    class MixedProvider(FakeProvider):
        async def translate_stream(self, req):
            self.stream_calls += 1
            if req.text == "Second.":
                raise RuntimeError("upstream unavailable")
            for chunk in self.chunks:
                yield chunk

    provider = MixedProvider(chunks=["第三", "段。"])
    session = FakeSession(
        [
            _Result(scalars=[cached]),
            _Result(scalars=[]),  # no hash reuse
            _Result(scalars=[]),  # glossary
            _Result(rows=[]),
            _Result(scalars=[]),  # upsert for third
        ]
    )
    events = await _collect(
        stream_translate_blocks(
            session,
            _item(),
            _chapter(),
            [first, second, third],
            "zh-CN",
            "standard",
            False,
            provider,
            lambda: _false(),
        )
    )
    names = [event["event"] for event in events]
    assert names[0] == "block_cached"
    assert "block_error" in names
    assert names.count("block_delta") == 2
    assert names.count("block_done") == 1
    assert names[-1] == "stream_done"
    error = next(event for event in events if event["event"] == "block_error")
    assert error["block_id"] == 101
    done = next(event for event in events if event["event"] == "block_done")
    assert done["block_id"] == 102
    assert done["translated_text"] == "第三段。"
