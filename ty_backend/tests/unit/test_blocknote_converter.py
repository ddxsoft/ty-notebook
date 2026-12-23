import pytest

from app.utils.blocknote_converter import (
    convert_blocknote_to_markdown,
    convert_markdown_to_blocknote,
)


@pytest.mark.asyncio
async def test_convert_markdown_to_blocknote_and_back():
    sample = (
        "# 标题一\n\n"
        "第一段正文内容。\n\n"
        "- 列表项 A\n"
        "- 列表项 B\n\n"
        "1. 步骤一\n\n"
        "> 引用段落\n\n"
        "```python\n"
        "print('hello')\n"
        "```"
    )

    blocks = await convert_markdown_to_blocknote(sample)
    assert blocks is not None
    assert [b["type"] for b in blocks] == [
        "heading",
        "paragraph",
        "bulletListItem",
        "bulletListItem",
        "numberedListItem",
        "quote",
        "codeBlock",
    ]
    assert blocks[0]["props"]["level"] == 1
    assert blocks[-1]["props"]["language"] == "python"

    markdown = await convert_blocknote_to_markdown(blocks)
    assert markdown is not None
    assert "# 标题一" in markdown
    assert "第一段正文内容。" in markdown
    assert "- 列表项 A" in markdown
    assert "1. 步骤一" in markdown
    assert "> 引用段落" in markdown
    assert "```python\nprint('hello')\n```" in markdown


@pytest.mark.asyncio
async def test_convert_simple_note_blocknote_to_markdown():
    note_blocks = [
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": "阅读笔记 · 测试", "styles": {}}],
            "children": [],
        },
        {
            "type": "paragraph",
            "content": [{"type": "text", "text": "摘录正文", "styles": {}}],
            "children": [],
        },
    ]

    markdown = await convert_blocknote_to_markdown(note_blocks)
    assert markdown == "阅读笔记 · 测试\n\n摘录正文"


@pytest.mark.asyncio
async def test_convert_empty_inputs_return_none():
    assert await convert_markdown_to_blocknote("") is None
    assert await convert_markdown_to_blocknote("   \n  ") is None
    assert await convert_blocknote_to_markdown([]) is None
