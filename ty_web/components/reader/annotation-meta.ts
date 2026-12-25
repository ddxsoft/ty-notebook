import type {
    BookSourceDraftInput,
    ReaderAnnotationColor,
    ReaderAnnotationKind,
    ReaderAnnotationRead,
} from "@/lib/api";

export const ANNOTATION_COLOR_META: Record<
    ReaderAnnotationColor,
    {
        label: string;
        swatchClass: string;
        markClass: string;
        borderClass: string;
    }
> = {
    amber: {
        label: "暖琥珀",
        swatchClass: "bg-amber-400",
        markClass:
            "rounded bg-amber-200/80 px-0.5 text-foreground dark:bg-amber-500/35",
        borderClass: "border-l-amber-400",
    },
    emerald: {
        label: "翠青",
        swatchClass: "bg-emerald-400",
        markClass:
            "rounded bg-emerald-200/75 px-0.5 text-foreground dark:bg-emerald-500/30",
        borderClass: "border-l-emerald-400",
    },
    sky: {
        label: "晴蓝",
        swatchClass: "bg-sky-400",
        markClass:
            "rounded bg-sky-200/75 px-0.5 text-foreground dark:bg-sky-500/30",
        borderClass: "border-l-sky-400",
    },
    rose: {
        label: "绯红",
        swatchClass: "bg-rose-400",
        markClass:
            "rounded bg-rose-200/75 px-0.5 text-foreground dark:bg-rose-500/30",
        borderClass: "border-l-rose-400",
    },
    violet: {
        label: "黛紫",
        swatchClass: "bg-violet-400",
        markClass:
            "rounded bg-violet-200/75 px-0.5 text-foreground dark:bg-violet-500/30",
        borderClass: "border-l-violet-400",
    },
};

export const ANNOTATION_COLOR_ORDER: ReaderAnnotationColor[] = [
    "amber",
    "emerald",
    "sky",
    "rose",
    "violet",
];

export interface AnnotationKindMeta {
    key: ReaderAnnotationKind;
    label: string;
    group: "research" | "creative";
    badgeClass: string;
}

export const ANNOTATION_KIND_LIST: AnnotationKindMeta[] = [
    {
        key: "evidence",
        label: "论据/证据",
        group: "research",
        badgeClass:
            "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    },
    {
        key: "claim",
        label: "核心论点",
        group: "research",
        badgeClass:
            "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
    },
    {
        key: "counterpoint",
        label: "反例/质疑",
        group: "research",
        badgeClass:
            "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300",
    },
    {
        key: "question",
        label: "待查问题",
        group: "research",
        badgeClass:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    },
    {
        key: "lore",
        label: "设定/世界观",
        group: "creative",
        badgeClass:
            "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300",
    },
    {
        key: "foreshadow",
        label: "伏笔/线索",
        group: "creative",
        badgeClass:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    },
    {
        key: "quote",
        label: "金句/摘录",
        group: "creative",
        badgeClass: "border-primary/30 bg-primary/10 text-primary",
    },
    {
        key: "note",
        label: "通用批注",
        group: "creative",
        badgeClass: "border-border/70 bg-muted text-muted-foreground",
    },
];

export const ANNOTATION_KIND_MAP: Record<
    ReaderAnnotationKind,
    AnnotationKindMeta
> = Object.fromEntries(
    ANNOTATION_KIND_LIST.map((item) => [item.key, item]),
) as Record<ReaderAnnotationKind, AnnotationKindMeta>;

export interface HighlightSegment {
    text: string;
    annotation?: ReaderAnnotationRead;
}

/**
 * Safely splits plain text into highlighted and non-highlighted segments.
 * Returns null if the text contains math delimiters, or if no valid non-overlapping
 * inline spans apply (caller then falls back to normal MarkdownViewer + badge).
 */
export function buildSafeInlineSegments(
    text: string,
    annotations: ReaderAnnotationRead[],
): HighlightSegment[] | null {
    if (!text || annotations.length === 0) return null;
    // Never risk breaking KaTeX math expressions or fenced code blocks.
    if (text.includes("$") || text.includes("```")) return null;

    const valid = annotations
        .filter(
            (a) =>
                typeof a.start_offset === "number" &&
                typeof a.end_offset === "number" &&
                a.start_offset >= 0 &&
                a.end_offset > a.start_offset &&
                a.end_offset <= text.length,
        )
        .sort((a, b) => (a.start_offset ?? 0) - (b.start_offset ?? 0));

    if (valid.length === 0) return null;

    const segments: HighlightSegment[] = [];
    let cursor = 0;
    for (const ann of valid) {
        const start = ann.start_offset!;
        const end = ann.end_offset!;
        if (start < cursor) {
            // Overlapping inline highlights degrade to block-level badge.
            return null;
        }
        if (start > cursor) {
            segments.push({ text: text.slice(cursor, start) });
        }
        segments.push({ text: text.slice(start, end), annotation: ann });
        cursor = end;
    }
    if (cursor < text.length) {
        segments.push({ text: text.slice(cursor) });
    }
    return segments;
}

export function annotationToBookSource(
    ann: ReaderAnnotationRead,
    fallbackTitle?: string,
): BookSourceDraftInput {
    return {
        source_type: "reader_annotation",
        source_ref_id: String(ann.id),
        citation_key: `ra-${ann.id}`,
        title:
            [ann.item_title || fallbackTitle || "阅读批注", ann.chapter_title]
                .filter(Boolean)
                .join(" · ") || "阅读批注",
        excerpt: ann.quote_text,
        author_note: ann.note_text || undefined,
        locator: {
            reader_item_id: ann.reader_item_id,
            chapter_id: ann.chapter_id,
            chapter_title: ann.chapter_title ?? undefined,
            block_id: ann.block_id,
            annotation_id: ann.id,
            ...(ann.locator ?? {}),
        },
    };
}
