import type {
    BookRead,
    BookStatus,
    BookType,
    ChapterNodeKind,
    ChapterStatus,
    EntityType,
} from "@/lib/api/books";

interface BookTypeMeta {
    key: BookType;
    label: string;
    shortLabel: string;
    description: string;
    badgeClass: string;
    accentClass: string;
    entityLabels: string[];
}

export const BOOK_TYPE_ORDER: BookType[] = [
    "nonfiction",
    "technical",
    "academic",
    "fiction",
];

export const BOOK_TYPE_META: Record<BookType, BookTypeMeta> = {
    nonfiction: {
        key: "nonfiction",
        label: "非虚构专著",
        shortLabel: "非虚构",
        description: "研究驱动型专著、深度报告与科普读物",
        badgeClass: "border-primary/30 bg-primary/10 text-primary",
        accentClass: "from-primary/15 to-transparent",
        entityLabels: ["术语表", "核心论点", "核心概念", "案例库"],
    },
    technical: {
        key: "technical",
        label: "技术与工程书",
        shortLabel: "技术",
        description: "架构手册、实战指南与工程方法论",
        badgeClass: "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
        accentClass: "from-sky-500/15 to-transparent",
        entityLabels: ["术语表", "核心概念", "图表/公式", "案例库"],
    },
    academic: {
        key: "academic",
        label: "学术专著 / 教材",
        shortLabel: "学术",
        description: "学术专著、教材与论文型书稿",
        badgeClass:
            "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300",
        accentClass: "from-violet-500/15 to-transparent",
        entityLabels: ["术语表", "核心论点", "图表/公式", "核心概念"],
    },
    fiction: {
        key: "fiction",
        label: "虚构 / 小说",
        shortLabel: "小说",
        description: "长篇与中短篇小说",
        badgeClass:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
        accentClass: "from-amber-500/15 to-transparent",
        entityLabels: ["人物卡", "世界观规则", "时间线", "地点/组织"],
    },
};

export function bookTypeMeta(bookType: string | null | undefined): BookTypeMeta {
    if (bookType && bookType in BOOK_TYPE_META) {
        return BOOK_TYPE_META[bookType as BookType];
    }
    return BOOK_TYPE_META.nonfiction;
}

export const BOOK_STATUS_META: Record<
    BookStatus,
    { label: string; badgeClass: string }
> = {
    planning: {
        label: "构思中",
        badgeClass: "border-border/70 bg-muted text-muted-foreground",
    },
    drafting: {
        label: "起草中",
        badgeClass: "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
    },
    revising: {
        label: "修订中",
        badgeClass:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    },
    completed: {
        label: "已完稿",
        badgeClass:
            "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    },
    archived: {
        label: "已归档",
        badgeClass: "border-border/70 bg-muted text-muted-foreground",
    },
};

export function bookStatusMeta(status: string | null | undefined) {
    if (status && status in BOOK_STATUS_META) {
        return BOOK_STATUS_META[status as BookStatus];
    }
    return BOOK_STATUS_META.planning;
}

export const CHAPTER_STATUS_ORDER: ChapterStatus[] = [
    "idea",
    "outlined",
    "drafting",
    "reviewing",
    "final",
];

export const CHAPTER_STATUS_META: Record<
    ChapterStatus,
    { label: string; dotClass: string; badgeClass: string }
> = {
    idea: {
        label: "构思",
        dotClass: "bg-muted-foreground/50",
        badgeClass: "border-border/70 bg-muted text-muted-foreground",
    },
    outlined: {
        label: "已出细纲",
        dotClass: "bg-violet-500",
        badgeClass:
            "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300",
    },
    drafting: {
        label: "起草中",
        dotClass: "bg-sky-500",
        badgeClass: "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
    },
    reviewing: {
        label: "审校中",
        dotClass: "bg-amber-500",
        badgeClass:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
    },
    final: {
        label: "定稿",
        dotClass: "bg-emerald-500",
        badgeClass:
            "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
    },
};

export function chapterStatusMeta(status: string | null | undefined) {
    if (status && status in CHAPTER_STATUS_META) {
        return CHAPTER_STATUS_META[status as ChapterStatus];
    }
    return CHAPTER_STATUS_META.idea;
}

export const NODE_KIND_META: Record<ChapterNodeKind, { label: string }> = {
    frontmatter: { label: "前言/序" },
    part: { label: "卷/部" },
    chapter: { label: "章" },
    section: { label: "节" },
    appendix: { label: "附录" },
};

export function nodeKindMeta(nodeKind: string | null | undefined) {
    if (nodeKind && nodeKind in NODE_KIND_META) {
        return NODE_KIND_META[nodeKind as ChapterNodeKind];
    }
    return NODE_KIND_META.chapter;
}

// ---------------------------------------------------------------------------
// v0.4.0 M2: dual-mode truth library metadata (10 entity types, 2 families)
// ---------------------------------------------------------------------------

export type EntityFamily = "nonfiction" | "fiction";

export interface EntityFieldMeta {
    key: string;
    label: string;
    placeholder?: string;
    multiline?: boolean;
    list?: boolean;
}

export interface EntityTypeMeta {
    key: EntityType;
    label: string;
    family: EntityFamily;
    hint: string;
    badgeClass: string;
    fields: EntityFieldMeta[];
}

export const ENTITY_TYPE_ORDER: EntityType[] = [
    "glossary",
    "concept",
    "argument",
    "case",
    "figure_formula",
    "character",
    "world_rule",
    "location",
    "faction",
    "timeline",
];

export const NONFICTION_ENTITY_TYPES: EntityType[] = [
    "glossary",
    "concept",
    "argument",
    "case",
    "figure_formula",
];

export const FICTION_ENTITY_TYPES: EntityType[] = [
    "character",
    "world_rule",
    "location",
    "faction",
    "timeline",
];

export const ENTITY_TYPE_META: Record<EntityType, EntityTypeMeta> = {
    glossary: {
        key: "glossary",
        label: "术语表",
        family: "nonfiction",
        hint: "全书统一译名与首选用法",
        badgeClass:
            "border-primary/30 bg-primary/10 text-primary dark:text-primary",
        fields: [
            { key: "target_term", label: "统一译法", placeholder: "如：弹性理论" },
            { key: "preferred_usage", label: "首选用法", placeholder: "如：弹性模量" },
            {
                key: "forbidden_translations",
                label: "禁用译法",
                list: true,
                placeholder: "逗号分隔",
            },
            { key: "definition", label: "定义", multiline: true },
        ],
    },
    concept: {
        key: "concept",
        label: "核心概念",
        family: "nonfiction",
        hint: "可复用的分析框架与基本范畴",
        badgeClass:
            "border-sky-500/30 bg-sky-500/10 text-sky-700 dark:text-sky-300",
        fields: [{ key: "definition", label: "定义", multiline: true }],
    },
    argument: {
        key: "argument",
        label: "核心论点",
        family: "nonfiction",
        hint: "全书主张与证据状态",
        badgeClass:
            "border-violet-500/30 bg-violet-500/10 text-violet-700 dark:text-violet-300",
        fields: [
            { key: "claim", label: "主张", multiline: true },
            { key: "evidence_status", label: "证据状态", placeholder: "supported / pending" },
            { key: "counter_arguments", label: "反方观点", list: true },
            { key: "chapter_anchor", label: "章节锚点", placeholder: "如：ch-03" },
        ],
    },
    case: {
        key: "case",
        label: "案例库",
        family: "nonfiction",
        hint: "实证案例、实验与数据",
        badgeClass:
            "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
        fields: [
            { key: "subject", label: "研究对象" },
            { key: "year_or_period", label: "时间", placeholder: "如：2020 / 第三年冬" },
            { key: "key_data", label: "关键数据", multiline: true },
            { key: "takeaway", label: "结论", multiline: true },
        ],
    },
    figure_formula: {
        key: "figure_formula",
        label: "图表/公式",
        family: "nonfiction",
        hint: "图表编号与核心公式",
        badgeClass:
            "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
        fields: [
            { key: "ref_label", label: "编号", placeholder: "如：式 1-1" },
            { key: "latex_or_caption", label: "公式/图注", multiline: true },
            { key: "first_chapter_key", label: "首次出现", placeholder: "如：ch-01" },
        ],
    },
    character: {
        key: "character",
        label: "人物卡",
        family: "fiction",
        hint: "人物定位、动机、弧光与关系",
        badgeClass:
            "border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300",
        fields: [
            { key: "role", label: "定位", placeholder: "主角 / 对手 / 配角" },
            { key: "appearance", label: "外貌", multiline: true },
            { key: "personality", label: "性格" },
            { key: "motivation", label: "动机", multiline: true },
            { key: "flaw", label: "缺陷" },
            { key: "voice_notes", label: "口吻" },
            { key: "arc_stages", label: "人物弧光", multiline: true },
            { key: "relations", label: "人物关系", multiline: true },
        ],
    },
    world_rule: {
        key: "world_rule",
        label: "世界观规则",
        family: "fiction",
        hint: "设定约束、代价与例外",
        badgeClass:
            "border-indigo-500/30 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300",
        fields: [
            { key: "domain", label: "领域" },
            { key: "constraint", label: "规则约束", multiline: true },
            { key: "cost_or_limit", label: "代价与限制", multiline: true },
            { key: "exceptions", label: "例外", list: true },
        ],
    },
    location: {
        key: "location",
        label: "地点",
        family: "fiction",
        hint: "场景氛围与空间描述",
        badgeClass:
            "border-teal-500/30 bg-teal-500/10 text-teal-700 dark:text-teal-300",
        fields: [
            { key: "atmosphere", label: "氛围" },
            { key: "description", label: "描述", multiline: true },
        ],
    },
    faction: {
        key: "faction",
        label: "组织/势力",
        family: "fiction",
        hint: "阵营目标与首领",
        badgeClass:
            "border-slate-500/30 bg-slate-500/10 text-slate-700 dark:text-slate-300",
        fields: [
            { key: "goal", label: "目标", multiline: true },
            { key: "leader", label: "首领" },
        ],
    },
    timeline: {
        key: "timeline",
        label: "时间线",
        family: "fiction",
        hint: "故事时间、参与者与后果",
        badgeClass:
            "border-orange-500/30 bg-orange-500/10 text-orange-700 dark:text-orange-300",
        fields: [
            { key: "story_time", label: "故事时间", placeholder: "如：第三年冬" },
            { key: "timeline_order", label: "顺序" },
            { key: "participants", label: "参与者", list: true },
            { key: "consequences", label: "后果", multiline: true },
            { key: "chapter_key", label: "关联章节", placeholder: "如：ch-01" },
        ],
    },
};

export function entityTypeMeta(
    entityType: string | null | undefined,
): EntityTypeMeta {
    if (entityType && entityType in ENTITY_TYPE_META) {
        return ENTITY_TYPE_META[entityType as EntityType];
    }
    return ENTITY_TYPE_META.concept;
}

/** Enabled types: `style_guide.enabled_entity_types`, else the book-type default. */
export function enabledEntityTypes(book: BookRead | null | undefined): EntityType[] {
    const configured = book?.style_guide?.enabled_entity_types;
    const allowed = new Set<string>(ENTITY_TYPE_ORDER);
    if (Array.isArray(configured)) {
        const picked = configured
            .filter((item): item is string => typeof item === "string")
            .filter((item) => allowed.has(item));
        const unique = Array.from(new Set(picked)) as EntityType[];
        if (unique.length > 0) {
            return unique;
        }
    }
    return book?.book_type === "fiction"
        ? [...FICTION_ENTITY_TYPES]
        : [...NONFICTION_ENTITY_TYPES];
}
