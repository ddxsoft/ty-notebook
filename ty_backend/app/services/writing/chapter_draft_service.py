"""Beat-by-beat chapter drafting for the v0.4.0 book writing studio (M3-3a).

Drafting is deliberately non-destructive: every unfinished beat is written with
the assembled book context, the result is concatenated into one ``chapter_patch``
proposal and the author decides whether to adopt it. Cancellation is checked
between beats so a cancelled job leaves no partial proposal behind.
"""

from __future__ import annotations

from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Book, BookChapter, BookProposal
from app.services.writing.callbacks import maybe_await
from app.services.writing.context_assembler import assemble_book_context
from app.services.writing.llm_factory import get_writing_llm

TAIL_CHARS = 1200


class ChapterDraftCancelledError(Exception):
    """Raised when the author cancels a draft job between beats."""


def _message_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    content = getattr(result, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(block.get("text") or "") if isinstance(block, dict) else str(block)
            for block in content
        )
    return str(content)


def _unfinished_beats(
    chapter: BookChapter, beat_ids: list[str] | None
) -> list[dict[str, Any]]:
    beats = chapter.beat_sheet if isinstance(chapter.beat_sheet, list) else []
    wanted = {str(item) for item in beat_ids} if beat_ids else None
    selected: list[dict[str, Any]] = []
    for beat in beats:
        if not isinstance(beat, dict):
            continue
        if bool(beat.get("done")):
            continue
        if wanted is not None:
            beat_id = str(beat.get("id") or "")
            if beat_id not in wanted:
                continue
        selected.append(beat)
    return selected


def _beat_prompt(
    *,
    book: Book,
    chapter: BookChapter,
    beat: dict[str, Any],
    context_prompt: str,
    tail: str,
) -> str:
    heading = str(beat.get("heading") or "").strip() or "本节"
    goal = str(beat.get("goal") or "").strip()
    key_points = beat.get("key_points")
    points = (
        "\n".join(f"- {item}" for item in key_points if isinstance(item, str))
        if isinstance(key_points, list)
        else ""
    )
    target_words = beat.get("target_words")
    target = f"目标字数约 {target_words} 字。" if target_words else ""
    return "\n".join(
        part
        for part in (
            context_prompt,
            f"正在起草《{book.title}》的《{chapter.title}》中的节拍「{heading}」。",
            f"节拍目标：{goal}" if goal else "",
            f"要点：\n{points}" if points else "",
            target,
            f"已经写好的前文尾部（用于衔接，不要重复）：\n{tail}" if tail else "",
            "只输出本节正文 Markdown，不要标题、不要解释、不要引用不存在的来源。",
        )
        if part
    )


async def run_chapter_draft(
    session: AsyncSession,
    *,
    book: Book,
    chapter: BookChapter,
    beat_ids: list[str] | None = None,
    job_id: int | None = None,
    progress_callback: Any = None,
    is_cancelled: Any = None,
) -> BookProposal | None:
    """Draft every unfinished beat and queue one non-destructive chapter patch."""
    beats = _unfinished_beats(chapter, beat_ids)
    if not beats:
        outline_brief = (chapter.outline_brief or "").strip()
        if beat_ids is None and outline_brief:
            beats = [
                {
                    "id": "outline-brief",
                    "heading": chapter.title or "本章",
                    "goal": outline_brief,
                }
            ]
        else:
            raise ValueError("该章节没有未完成的节拍或细纲，无法起草")

    if is_cancelled and await maybe_await(is_cancelled()):
        raise ChapterDraftCancelledError()

    model = await get_writing_llm(temperature=0.35)
    if model is None:
        raise RuntimeError("写作模型未配置，无法起草章节")

    total = len(beats)
    sections: list[str] = []
    tail = ""
    citations: dict[str, dict[str, Any]] = {}
    for index, beat in enumerate(beats, start=1):
        context = await assemble_book_context(
            session,
            book=book,
            chapter=chapter,
        )
        citations = dict(context.citations or {})
        prompt = _beat_prompt(
            book=book,
            chapter=chapter,
            beat=beat,
            context_prompt=context.prompt_text,
            tail=tail,
        )
        response = await model.ainvoke(
            [
                SystemMessage(
                    content=(
                        "你是严谨的作者型写作助手。保持书稿既定文风与术语，"
                        "只写正文，不虚构引用，不输出解释。"
                    )
                ),
                HumanMessage(content=prompt),
            ]
        )
        text = _message_text(response).strip()
        heading = str(beat.get("heading") or "").strip()
        section = f"## {heading}\n\n{text}" if heading else text
        sections.append(section)
        tail = "\n\n".join(sections)[-TAIL_CHARS:]
        if progress_callback:
            await maybe_await(
                progress_callback(index, total, f"已完成节拍：{heading or index}")
            )
        if is_cancelled and await maybe_await(is_cancelled()):
            raise ChapterDraftCancelledError()

    draft = "\n\n".join(sections).strip()
    if not draft:
        return None

    mode = "append" if (chapter.content_md or "").strip() else "replace_all"
    proposal = BookProposal(
        book_id=book.id,
        chapter_id=chapter.id,
        proposal_type="chapter_patch",
        title=f"AI 起草：{chapter.title}",
        rationale=(f"按细纲逐节拍起草了 {total} 个未完成节拍，等待作者审阅采纳。"),
        payload={
            "mode": mode,
            "replacement_text": draft,
            "citations": citations,
            "beats": [
                str(beat.get("heading") or beat.get("id") or "") for beat in beats
            ],
        },
        status="pending",
        source_job_id=job_id,
    )
    session.add(proposal)
    await session.commit()
    return proposal


__all__ = [
    "TAIL_CHARS",
    "ChapterDraftCancelledError",
    "run_chapter_draft",
]
