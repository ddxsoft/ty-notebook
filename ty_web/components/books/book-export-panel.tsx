"use client";

import * as React from "react";
import {
    BookOpen,
    Check,
    Download,
    FileArchive,
    FileText,
    Loader2,
    RefreshCw,
    Save,
    Settings2,
    SlidersHorizontal,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { useCapabilities } from "@/components/capabilities";
import { cn } from "@/lib/utils";
import { getSystemRuntime } from "@/lib/api/settings";
import {
    createBookJob,
    downloadBookExport,
    getBookJobs,
    publishBookToReader,
    updateBook,
} from "@/lib/api";
import type {
    BookJobRead,
    BookType,
    ChapterHeadingStyle,
    CitationMode,
    ExportFontFamily,
    ExportFooterStyle,
    ExportFormat,
    ExportPresetConfig,
    ExportTemplateId,
    PdfPageSize,
    PublishToReaderResponse,
} from "@/lib/api/books";

export interface BookExportPanelProps {
    bookId: number;
    bookType?: BookType | string;
    coverConfig?: Record<string, unknown> | null;
    exportEnabled: boolean;
    exportFormats: string[];
    linkedReaderItemId?: number | null;
    refreshToken?: number;
    onReaderItemLinked?: (readerItemId: number) => void;
    onPresetSaved?: (coverConfig: Record<string, unknown>) => void;
    onJobCreated?: () => void;
    onError?: (message: string) => void;
}

interface FormatMeta {
    value: ExportFormat;
    label: string;
    suffix: string;
    hint: string;
    icon: typeof FileText;
}

const FORMATS: FormatMeta[] = [
    {
        value: "markdown_zip",
        label: "Markdown / Quarto",
        suffix: ".zip",
        hint: "工程包与真相库备份",
        icon: FileArchive,
    },
    {
        value: "epub",
        label: "EPUB",
        suffix: ".epub",
        hint: "电子书与多级目录",
        icon: BookOpen,
    },
    {
        value: "pdf",
        label: "PDF",
        suffix: ".pdf",
        hint: "印刷级离线排版",
        icon: FileText,
    },
    {
        value: "docx",
        label: "Word (.docx)",
        suffix: ".docx",
        hint: "可选 Word 渲染",
        icon: FileText,
    },
];

const CITATION_MODES: Array<{ value: CitationMode; label: string }> = [
    { value: "endnotes", label: "书末参考文献" },
    { value: "chapter_notes", label: "每章注释" },
    { value: "inline", label: "保留行内句柄" },
];

const PAGE_SIZES: Array<{ value: PdfPageSize; label: string }> = [
    { value: "A4", label: "A4" },
    { value: "B5", label: "B5" },
    { value: "6x9in", label: "6×9 英寸" },
];

interface ExportTemplateMeta {
    id: ExportTemplateId;
    label: string;
    hint: string;
    defaults: Omit<ExportPresetConfig, "template_id" | "header_text">;
}

const EXPORT_TEMPLATE_CARDS: ExportTemplateMeta[] = [
    {
        id: "classic_book",
        label: "经典出版书稿",
        hint: "通用非虚构 / 书稿",
        defaults: {
            font_family: "serif_sc",
            font_size_pt: 11.0,
            line_height: 1.75,
            footer_style: "page_of_total",
            chapter_heading_style: "standard",
        },
    },
    {
        id: "academic_monograph",
        label: "学术专著 / 论文",
        hint: "严谨注疏 / 首行缩进",
        defaults: {
            font_family: "academic_cn",
            font_size_pt: 10.5,
            line_height: 1.65,
            footer_style: "page_of_total",
            chapter_heading_style: "centered",
        },
    },
    {
        id: "technical_manual",
        label: "技术手册 / 文档",
        hint: "清晰代码 / 紧凑版面",
        defaults: {
            font_family: "sans_sc",
            font_size_pt: 10.5,
            line_height: 1.68,
            footer_style: "page_of_total",
            chapter_heading_style: "standard",
        },
    },
    {
        id: "warm_fiction",
        label: "暖纸小说 / 文学",
        hint: "舒缓行距 / 装饰章题",
        defaults: {
            font_family: "serif_sc",
            font_size_pt: 11.5,
            line_height: 1.85,
            footer_style: "page_number",
            chapter_heading_style: "ornamental",
        },
    },
    {
        id: "minimal_report",
        label: "极简研报 / 白皮书",
        hint: "现代无衬线 / 轻量留白",
        defaults: {
            font_family: "sans_sc",
            font_size_pt: 10.5,
            line_height: 1.65,
            footer_style: "page_of_total",
            chapter_heading_style: "standard",
        },
    },
];

const FONT_FAMILIES: Array<{ value: ExportFontFamily; label: string }> = [
    { value: "serif_sc", label: "宋体 / 衬线（离线）" },
    { value: "sans_sc", label: "黑体 / 无衬线（离线）" },
    { value: "academic_cn", label: "学术书宋（离线）" },
];

const FOOTER_STYLES: Array<{ value: ExportFooterStyle; label: string }> = [
    { value: "page_of_total", label: "第 N / M 页" },
    { value: "page_number", label: "仅页码" },
    { value: "none", label: "无页脚" },
];

const HEADING_STYLES: Array<{ value: ChapterHeadingStyle; label: string }> = [
    { value: "standard", label: "左对齐竖线" },
    { value: "centered", label: "居中底线" },
    { value: "ornamental", label: "居中装饰符" },
];

function recommendedTemplateId(bookType?: string): ExportTemplateId {
    switch ((bookType ?? "nonfiction").toLowerCase()) {
        case "academic":
            return "academic_monograph";
        case "technical":
            return "technical_manual";
        case "fiction":
            return "warm_fiction";
        default:
            return "classic_book";
    }
}

function readInitialPreset(
    bookType: string | undefined,
    coverConfig: Record<string, unknown> | null | undefined,
): ExportPresetConfig {
    const saved =
        coverConfig &&
        typeof coverConfig.export_preset === "object" &&
        coverConfig.export_preset !== null
            ? (coverConfig.export_preset as Partial<ExportPresetConfig>)
            : null;
    const recommended = recommendedTemplateId(bookType);
    const tplId =
        saved?.template_id &&
        EXPORT_TEMPLATE_CARDS.some((card) => card.id === saved.template_id)
            ? saved.template_id
            : recommended;
    const card =
        EXPORT_TEMPLATE_CARDS.find((item) => item.id === tplId) ??
        EXPORT_TEMPLATE_CARDS[0];
    return {
        template_id: tplId,
        font_family: saved?.font_family ?? card.defaults.font_family,
        font_size_pt:
            typeof saved?.font_size_pt === "number"
                ? saved.font_size_pt
                : card.defaults.font_size_pt,
        line_height:
            typeof saved?.line_height === "number"
                ? saved.line_height
                : card.defaults.line_height,
        header_text: typeof saved?.header_text === "string" ? saved.header_text : "",
        footer_style: saved?.footer_style ?? card.defaults.footer_style,
        chapter_heading_style:
            saved?.chapter_heading_style ?? card.defaults.chapter_heading_style,
        pdf_page_size: saved?.pdf_page_size,
    };
}

function errorText(error: unknown, fallback: string): string {
    return error instanceof Error ? error.message : fallback;
}

function formatBytes(value: unknown): string {
    const size = Number(value ?? 0);
    if (!Number.isFinite(size) || size <= 0) {
        return "—";
    }
    const units = ["B", "KB", "MB", "GB"];
    let remaining = size;
    let unit = 0;
    while (remaining >= 1024 && unit < units.length - 1) {
        remaining /= 1024;
        unit += 1;
    }
    const digits = remaining >= 10 || unit === 0 ? 0 : 1;
    return `${remaining.toFixed(digits)} ${units[unit]}`;
}

function jobFormat(job: BookJobRead): ExportFormat | null {
    const payload = (job.result_payload ?? {}) as Record<string, unknown>;
    const value = payload.format ?? (job.params ?? {}).format;
    return typeof value === "string" ? (value as ExportFormat) : null;
}

function jobFilename(job: BookJobRead): string {
    const payload = (job.result_payload ?? {}) as Record<string, unknown>;
    if (typeof payload.filename === "string" && payload.filename) {
        return payload.filename;
    }
    if (job.artifact_path) {
        return job.artifact_path.split("/").pop() ?? job.artifact_path;
    }
    return `导出任务 #${job.id}`;
}

function statusLabel(job: BookJobRead): string {
    switch (job.status) {
        case "completed":
            return "已完成";
        case "running":
            return `导出中 ${job.progress_current}/${job.progress_total || "?"}`;
        case "queued":
            return "排队中";
        case "failed":
            return "失败";
        case "cancelled":
            return "已取消";
        default:
            return String(job.status);
    }
}

export function BookExportPanel({
    bookId,
    bookType,
    coverConfig,
    exportEnabled,
    exportFormats,
    linkedReaderItemId = null,
    refreshToken = 0,
    onReaderItemLinked,
    onPresetSaved,
    onJobCreated,
    onError,
}: BookExportPanelProps) {
    const available = React.useMemo(
        () => new Set(exportFormats),
        [exportFormats],
    );
    const recommendedId = React.useMemo(
        () => recommendedTemplateId(bookType),
        [bookType],
    );
    const initialPreset = React.useMemo(
        () => readInitialPreset(bookType, coverConfig),
        [bookType, coverConfig],
    );
    const [selected, setSelected] = React.useState<Set<ExportFormat>>(
        () => new Set<ExportFormat>(["markdown_zip"]),
    );
    const [templateId, setTemplateId] = React.useState<ExportTemplateId>(
        initialPreset.template_id,
    );
    const [fontFamily, setFontFamily] = React.useState<ExportFontFamily>(
        initialPreset.font_family,
    );
    const [fontSizePt, setFontSizePt] = React.useState<number>(
        initialPreset.font_size_pt,
    );
    const [lineHeight, setLineHeight] = React.useState<number>(
        initialPreset.line_height,
    );
    const [headerText, setHeaderText] = React.useState<string>(
        initialPreset.header_text ?? "",
    );
    const [footerStyle, setFooterStyle] = React.useState<ExportFooterStyle>(
        initialPreset.footer_style,
    );
    const [chapterHeadingStyle, setChapterHeadingStyle] =
        React.useState<ChapterHeadingStyle>(
            initialPreset.chapter_heading_style,
        );
    const [typographyOpen, setTypographyOpen] = React.useState(false);
    const [savingPreset, setSavingPreset] = React.useState(false);
    const [presetSaved, setPresetSaved] = React.useState(false);

    const [pdfPageSize, setPdfPageSize] = React.useState<PdfPageSize>(
        initialPreset.pdf_page_size ?? "A4",
    );
    const [citationMode, setCitationMode] =
        React.useState<CitationMode>("endnotes");
    const [onlyFinished, setOnlyFinished] = React.useState(false);
    const [autoNumber, setAutoNumber] = React.useState(true);
    const [normalizeTypography, setNormalizeTypography] =
        React.useState(true);
    const [createSnapshot, setCreateSnapshot] = React.useState(false);
    const [advancedOpen, setAdvancedOpen] = React.useState(false);

    const capabilities = useCapabilities();
    const [pdfBrowserAvailable, setPdfBrowserAvailable] = React.useState<boolean | null>(null);
    const [jobs, setJobs] = React.useState<BookJobRead[]>([]);

    React.useEffect(() => {
        if (capabilities.profile !== "local") {
            setPdfBrowserAvailable(null);
            return;
        }
        let cancelled = false;
        void getSystemRuntime()
            .then((runtime) => {
                if (!cancelled) {
                    setPdfBrowserAvailable(
                        runtime.optional_capabilities?.pdf_export?.available ?? null,
                    );
                }
            })
            .catch(() => {
                if (!cancelled) setPdfBrowserAvailable(null);
            });
        return () => {
            cancelled = true;
        };
    }, [capabilities.profile]);
    const [jobsError, setJobsError] = React.useState<string | null>(null);
    const [starting, setStarting] = React.useState(false);
    const [downloadingId, setDownloadingId] = React.useState<number | null>(
        null,
    );
    const [publishing, setPublishing] = React.useState(false);
    const [publishResult, setPublishResult] =
        React.useState<PublishToReaderResponse | null>(null);
    const [actionError, setActionError] = React.useState<string | null>(null);
    const [reloadToken, setReloadToken] = React.useState(0);
    const [readerItemId, setReaderItemId] = React.useState<number | null>(
        linkedReaderItemId,
    );

    React.useEffect(() => {
        setReaderItemId(linkedReaderItemId);
    }, [linkedReaderItemId]);

    React.useEffect(() => {
        let cancelled = false;
        setJobsError(null);
        getBookJobs(bookId, { jobType: "export_book", limit: 10 })
            .then((items) => {
                if (!cancelled) {
                    setJobs(items);
                }
            })
            .catch((error: unknown) => {
                if (!cancelled) {
                    setJobsError(errorText(error, "无法读取导出任务"));
                }
            });
        return () => {
            cancelled = true;
        };
    }, [bookId, refreshToken, reloadToken]);

    const hasActiveJobs = jobs.some(
        (job) => job.status === "queued" || job.status === "running",
    );

    React.useEffect(() => {
        if (!hasActiveJobs) {
            return;
        }
        let cancelled = false;
        const timer = setInterval(() => {
            getBookJobs(bookId, { jobType: "export_book", limit: 10 })
                .then((items) => {
                    if (!cancelled) {
                        setJobs(items);
                    }
                })
                .catch(() => {
                    // Keep showing the last known list while polling.
                });
        }, 2000);
        return () => {
            cancelled = true;
            clearInterval(timer);
        };
    }, [bookId, hasActiveJobs]);

    const reportError = React.useCallback(
        (message: string) => {
            setActionError(message);
            onError?.(message);
        },
        [onError],
    );

    const toggleFormat = (format: ExportFormat) => {
        if (!available.has(format)) {
            return;
        }
        setSelected((current) => {
            const next = new Set(current);
            if (next.has(format)) {
                next.delete(format);
            } else {
                next.add(format);
            }
            return next;
        });
    };

    const selectTemplate = (card: ExportTemplateMeta) => {
        setTemplateId(card.id);
        setFontFamily(card.defaults.font_family);
        setFontSizePt(card.defaults.font_size_pt);
        setLineHeight(card.defaults.line_height);
        setFooterStyle(card.defaults.footer_style);
        setChapterHeadingStyle(card.defaults.chapter_heading_style);
        setPresetSaved(false);
    };

    const currentPresetPayload = (): ExportPresetConfig => ({
        template_id: templateId,
        font_family: fontFamily,
        font_size_pt: fontSizePt,
        line_height: lineHeight,
        header_text: headerText.trim() || null,
        footer_style: footerStyle,
        chapter_heading_style: chapterHeadingStyle,
        pdf_page_size: pdfPageSize,
    });

    const savePreset = async () => {
        if (savingPreset) {
            return;
        }
        setSavingPreset(true);
        setActionError(null);
        try {
            const nextCoverConfig = {
                ...(coverConfig ?? {}),
                export_preset: currentPresetPayload(),
            };
            const updated = await updateBook(bookId, {
                cover_config: nextCoverConfig,
            });
            setPresetSaved(true);
            onPresetSaved?.(updated.cover_config ?? nextCoverConfig);
        } catch (error: unknown) {
            reportError(errorText(error, "保存默认导出模板失败"));
        } finally {
            setSavingPreset(false);
        }
    };

    const startExport = async () => {
        if (!exportEnabled || starting) {
            return;
        }
        const formats = FORMATS.filter((item) => selected.has(item.value)).filter(
            (item) => available.has(item.value),
        );
        if (formats.length === 0) {
            reportError("请至少选择一种可用导出格式。");
            return;
        }
        setStarting(true);
        setActionError(null);
        try {
            for (const format of formats) {
                await createBookJob(bookId, {
                    job_type: "export_book",
                    params: {
                        format: format.value,
                        include_statuses: onlyFinished
                            ? ["reviewing", "final"]
                            : null,
                        auto_number_chapters: autoNumber,
                        normalize_typography: normalizeTypography,
                        citation_mode: citationMode,
                        pdf_page_size: pdfPageSize,
                        create_export_snapshot: createSnapshot,
                        template_id: templateId,
                        font_family: fontFamily,
                        font_size_pt: fontSizePt,
                        line_height: lineHeight,
                        header_text: headerText.trim() || null,
                        footer_style: footerStyle,
                        chapter_heading_style: chapterHeadingStyle,
                    },
                });
            }
            onJobCreated?.();
            setReloadToken((token) => token + 1);
        } catch (error: unknown) {
            reportError(errorText(error, "创建导出任务失败"));
        } finally {
            setStarting(false);
        }
    };

    const downloadJob = async (job: BookJobRead) => {
        setDownloadingId(job.id);
        setActionError(null);
        try {
            await downloadBookExport(bookId, job.id, jobFilename(job));
        } catch (error: unknown) {
            reportError(errorText(error, "下载导出文件失败"));
        } finally {
            setDownloadingId(null);
        }
    };

    const publishToReader = async () => {
        if (publishing) {
            return;
        }
        setPublishing(true);
        setActionError(null);
        try {
            const result = await publishBookToReader(bookId);
            setPublishResult(result);
            setReaderItemId(result.reader_item_id);
            onReaderItemLinked?.(result.reader_item_id);
        } catch (error: unknown) {
            reportError(errorText(error, "发布到阅读器失败"));
        } finally {
            setPublishing(false);
        }
    };

    return (
        <div
            aria-label="版本与导出"
            className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto p-3"
        >
            <section className="space-y-2">
                <div className="flex items-center justify-between">
                    <h3 className="text-xs font-semibold text-foreground">
                        编译与导出
                    </h3>
                    <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label="刷新导出任务"
                        className="h-6 w-6 rounded-full"
                        onClick={() => setReloadToken((token) => token + 1)}
                    >
                        <RefreshCw className="h-3 w-3" />
                    </Button>
                </div>

                <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                        <span className="text-[10px] font-medium text-muted-foreground">
                            排版模板（离线安全）
                        </span>
                        <button
                            type="button"
                            aria-expanded={typographyOpen}
                            onClick={() => setTypographyOpen((v) => !v)}
                            className="inline-flex items-center gap-1 text-[10px] text-muted-foreground transition hover:text-foreground"
                        >
                            <SlidersHorizontal className="h-3 w-3" />
                            排版微调
                        </button>
                    </div>
                    <div
                        role="group"
                        aria-label="导出模板"
                        className="grid grid-cols-1 gap-1"
                    >
                        {EXPORT_TEMPLATE_CARDS.map((card) => {
                            const active = templateId === card.id;
                            const isRec = recommendedId === card.id;
                            return (
                                <button
                                    key={card.id}
                                    type="button"
                                    aria-pressed={active}
                                    onClick={() => selectTemplate(card)}
                                    className={cn(
                                        "flex items-center justify-between gap-2 rounded-xl border px-2 py-1.5 text-left transition",
                                        active
                                            ? "border-primary/50 bg-primary/10"
                                            : "border-border/60 bg-background/60 hover:border-primary/30",
                                    )}
                                >
                                    <div className="min-w-0">
                                        <div className="flex items-center gap-1 text-[11px] font-semibold text-foreground">
                                            <span className="truncate">
                                                {card.label}
                                            </span>
                                            {isRec ? (
                                                <span className="shrink-0 rounded-full bg-primary/15 px-1.5 py-0.2 text-[9px] font-medium text-primary">
                                                    推荐
                                                </span>
                                            ) : null}
                                        </div>
                                        <p className="text-[9px] text-muted-foreground">
                                            {card.hint}
                                        </p>
                                    </div>
                                    {active ? (
                                        <Check className="h-3.5 w-3.5 shrink-0 text-primary" />
                                    ) : null}
                                </button>
                            );
                        })}
                    </div>

                    {typographyOpen ? (
                        <div className="space-y-1.5 rounded-xl border border-border/60 bg-background/50 p-2 text-[10px] text-muted-foreground">
                            <label className="flex items-center justify-between gap-2">
                                <span>字体族</span>
                                <select
                                    aria-label="字体族"
                                    value={fontFamily}
                                    onChange={(e) => {
                                        setFontFamily(
                                            e.target.value as ExportFontFamily,
                                        );
                                        setPresetSaved(false);
                                    }}
                                    className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-0.5 text-[10px]"
                                >
                                    {FONT_FAMILIES.map((f) => (
                                        <option key={f.value} value={f.value}>
                                            {f.label}
                                        </option>
                                    ))}
                                </select>
                            </label>
                            <div className="grid grid-cols-2 gap-1.5">
                                <label className="flex flex-col gap-0.5">
                                    <span>正文字号 (pt)</span>
                                    <input
                                        aria-label="正文字号"
                                        type="number"
                                        min={9.5}
                                        max={14}
                                        step={0.5}
                                        value={fontSizePt}
                                        onChange={(e) => {
                                            const n = Number(e.target.value);
                                            if (Number.isFinite(n)) {
                                                setFontSizePt(n);
                                                setPresetSaved(false);
                                            }
                                        }}
                                        className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-0.5 text-[10px]"
                                    />
                                </label>
                                <label className="flex flex-col gap-0.5">
                                    <span>行距</span>
                                    <input
                                        aria-label="行距"
                                        type="number"
                                        min={1.4}
                                        max={2.2}
                                        step={0.05}
                                        value={lineHeight}
                                        onChange={(e) => {
                                            const n = Number(e.target.value);
                                            if (Number.isFinite(n)) {
                                                setLineHeight(n);
                                                setPresetSaved(false);
                                            }
                                        }}
                                        className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-0.5 text-[10px]"
                                    />
                                </label>
                            </div>
                            <label className="flex flex-col gap-0.5">
                                <span>页眉文字（留空默认书名）</span>
                                <input
                                    aria-label="页眉文字"
                                    type="text"
                                    value={headerText}
                                    placeholder="例如：书稿审校版"
                                    onChange={(e) => {
                                        setHeaderText(e.target.value);
                                        setPresetSaved(false);
                                    }}
                                    className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-0.5 text-[10px]"
                                />
                            </label>
                            <div className="grid grid-cols-2 gap-1.5">
                                <label className="flex flex-col gap-0.5">
                                    <span>页脚样式</span>
                                    <select
                                        aria-label="页脚样式"
                                        value={footerStyle}
                                        onChange={(e) => {
                                            setFooterStyle(
                                                e.target
                                                    .value as ExportFooterStyle,
                                            );
                                            setPresetSaved(false);
                                        }}
                                        className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-0.5 text-[10px]"
                                    >
                                        {FOOTER_STYLES.map((s) => (
                                            <option
                                                key={s.value}
                                                value={s.value}
                                            >
                                                {s.label}
                                            </option>
                                        ))}
                                    </select>
                                </label>
                                <label className="flex flex-col gap-0.5">
                                    <span>章题样式</span>
                                    <select
                                        aria-label="章节标题样式"
                                        value={chapterHeadingStyle}
                                        onChange={(e) => {
                                            setChapterHeadingStyle(
                                                e.target
                                                    .value as ChapterHeadingStyle,
                                            );
                                            setPresetSaved(false);
                                        }}
                                        className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-0.5 text-[10px]"
                                    >
                                        {HEADING_STYLES.map((s) => (
                                            <option
                                                key={s.value}
                                                value={s.value}
                                            >
                                                {s.label}
                                            </option>
                                        ))}
                                    </select>
                                </label>
                            </div>
                        </div>
                    ) : null}

                    <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={savingPreset}
                        onClick={() => void savePreset()}
                        className="h-7 w-full rounded-full text-[10px]"
                    >
                        {savingPreset ? (
                            <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                        ) : presetSaved ? (
                            <Check className="mr-1 h-3 w-3 text-emerald-600" />
                        ) : (
                            <Save className="mr-1 h-3 w-3" />
                        )}
                        {presetSaved ? "已保存为本书默认模板" : "保存为本书默认模板"}
                    </Button>
                </div>

                <div
                    role="group"
                    aria-label="导出格式"
                    className="grid grid-cols-2 gap-1.5"
                >
                    {FORMATS.map((format) => {
                        const supported = available.has(format.value);
                        const active = selected.has(format.value);
                        return (
                            <button
                                key={format.value}
                                type="button"
                                aria-label={`选择导出格式 ${format.label}`}
                                aria-pressed={active}
                                disabled={!supported}
                                onClick={() => toggleFormat(format.value)}
                                className={cn(
                                    "flex flex-col items-start gap-0.5 rounded-xl border px-2 py-1.5 text-left transition",
                                    active
                                        ? "border-primary/50 bg-primary/10"
                                        : "border-border/60 bg-background/60 hover:border-primary/30",
                                    !supported &&
                                        "cursor-not-allowed opacity-50",
                                )}
                            >
                                <span className="flex items-center gap-1 text-[11px] font-semibold text-foreground">
                                    <format.icon className="h-3 w-3 text-primary" />
                                    {format.label}
                                </span>
                                <span className="text-[9px] text-muted-foreground">
                                    {supported ? format.hint : "当前环境不可用"}
                                </span>
                            </button>
                        );
                    })}
                </div>
                {!available.has("docx") ? (
                    <p className="text-[10px] text-muted-foreground">
                        后端未安装 python-docx
                    </p>
                ) : null}
                {!available.has("pdf") ? (
                    <p className="text-[10px] text-muted-foreground">
                        后端未安装 Playwright，PDF 导出不可用。
                    </p>
                ) : pdfBrowserAvailable === false ? (
                    <p className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[10px] text-amber-800 dark:text-amber-200">
                        未检测到系统 Edge/Chrome，导出 PDF 可能失败，建议安装 Edge / Chrome 或改选 EPUB / DOCX。
                    </p>
                ) : null}

                {selected.has("pdf") ? (
                    <label className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                        <span>PDF 纸张尺寸</span>
                        <select
                            aria-label="PDF 纸张尺寸"
                            value={pdfPageSize}
                            onChange={(event) =>
                                setPdfPageSize(
                                    event.target.value as PdfPageSize,
                                )
                            }
                            className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-1 text-[11px]"
                        >
                            {PAGE_SIZES.map((size) => (
                                <option key={size.value} value={size.value}>
                                    {size.label}
                                </option>
                            ))}
                        </select>
                    </label>
                ) : null}

                <button
                    type="button"
                    aria-expanded={advancedOpen}
                    onClick={() => setAdvancedOpen((value) => !value)}
                    className="inline-flex items-center gap-1 text-[10px] text-muted-foreground transition hover:text-foreground"
                >
                    <Settings2 className="h-3 w-3" />
                    高级选项
                </button>

                {advancedOpen ? (
                    <div className="space-y-1.5 rounded-xl border border-border/60 bg-background/50 p-2 text-[10px] text-muted-foreground">
                        <label className="flex items-center gap-1.5">
                            <input
                                type="checkbox"
                                checked={onlyFinished}
                                onChange={(event) =>
                                    setOnlyFinished(event.target.checked)
                                }
                            />
                            仅导出审校/定稿章节
                        </label>
                        <label className="flex items-center gap-1.5">
                            <input
                                type="checkbox"
                                checked={autoNumber}
                                onChange={(event) =>
                                    setAutoNumber(event.target.checked)
                                }
                            />
                            自动编排章节号
                        </label>
                        <label className="flex items-center gap-1.5">
                            <input
                                type="checkbox"
                                checked={normalizeTypography}
                                onChange={(event) =>
                                    setNormalizeTypography(event.target.checked)
                                }
                            />
                            中英排版规范化
                        </label>
                        <label className="flex items-center gap-1.5">
                            <input
                                type="checkbox"
                                checked={createSnapshot}
                                onChange={(event) =>
                                    setCreateSnapshot(event.target.checked)
                                }
                            />
                            导出前封存快照
                        </label>
                        <label className="flex items-center justify-between gap-2">
                            <span>参考文献样式</span>
                            <select
                                aria-label="参考文献样式"
                                value={citationMode}
                                onChange={(event) =>
                                    setCitationMode(
                                        event.target.value as CitationMode,
                                    )
                                }
                                className="rounded-lg border border-border/70 bg-background/70 px-1.5 py-0.5"
                            >
                                {CITATION_MODES.map((mode) => (
                                    <option key={mode.value} value={mode.value}>
                                        {mode.label}
                                    </option>
                                ))}
                            </select>
                        </label>
                    </div>
                ) : null}

                <Button
                    type="button"
                    className="h-8 w-full rounded-full text-[11px]"
                    disabled={!exportEnabled || starting}
                    onClick={() => void startExport()}
                >
                    {starting ? (
                        <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                    ) : (
                        <Download className="mr-1 h-3 w-3" />
                    )}
                    开始编译导出
                </Button>
                {!exportEnabled ? (
                    <p
                        role="status"
                        className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[10px] leading-4 text-amber-800 dark:text-amber-200"
                    >
                        导出已关闭（WRITING_EXPORT_ENABLED=FALSE）——快捷快照与「发布到阅读器」仍然可用。
                    </p>
                ) : null}
                {actionError ? (
                    <p role="alert" className="text-[10px] text-destructive">
                        {actionError}
                    </p>
                ) : null}
            </section>

            <section className="space-y-1.5">
                <h3 className="text-xs font-semibold text-foreground">
                    近期导出产物
                </h3>
                {jobsError ? (
                    <p className="text-[10px] text-destructive">{jobsError}</p>
                ) : jobs.length === 0 ? (
                    <p className="text-[10px] text-muted-foreground">
                        还没有导出记录。
                    </p>
                ) : (
                    <ul className="space-y-1.5">
                        {jobs.map((job) => {
                            const format = jobFormat(job);
                            const meta = FORMATS.find(
                                (item) => item.value === format,
                            );
                            const filename = jobFilename(job);
                            const payload = (job.result_payload ??
                                {}) as Record<string, unknown>;
                            return (
                                <li
                                    key={job.id}
                                    data-testid={`export-job-${job.id}`}
                                    className="rounded-xl border border-border/60 bg-background/60 px-2 py-1.5"
                                >
                                    <div className="flex items-center justify-between gap-1">
                                        <span className="min-w-0 truncate text-[10px] text-foreground">
                                            {filename}
                                        </span>
                                        {meta ? (
                                            <span className="shrink-0 rounded-full bg-primary/10 px-1.5 py-0.5 text-[9px] font-semibold text-primary">
                                                {meta.label}
                                            </span>
                                        ) : null}
                                    </div>
                                    <div className="mt-0.5 flex items-center justify-between gap-1 text-[9px] text-muted-foreground">
                                        <span>{statusLabel(job)}</span>
                                        <span>
                                            {formatBytes(payload.size_bytes)}
                                        </span>
                                    </div>
                                    {job.status === "completed" ? (
                                        <Button
                                            type="button"
                                            variant="outline"
                                            size="sm"
                                            className="mt-1 h-6 w-full rounded-full text-[10px]"
                                            aria-label={`下载 ${filename}`}
                                            disabled={downloadingId === job.id}
                                            onClick={() => void downloadJob(job)}
                                        >
                                            <Download className="mr-1 h-2.5 w-2.5" />
                                            下载
                                        </Button>
                                    ) : null}
                                    {job.status === "failed" &&
                                    job.error_message ? (
                                        <p className="mt-0.5 text-[9px] text-destructive">
                                            {job.error_message}
                                        </p>
                                    ) : null}
                                </li>
                            );
                        })}
                    </ul>
                )}
            </section>

            <section className="space-y-1.5">
                <h3 className="text-xs font-semibold text-foreground">
                    阅读器回灌预览
                </h3>
                <p className="text-[10px] leading-4 text-muted-foreground">
                    发布后可在阅读器里通读全文，或开启中→英双语翻译；再次同步会按段落
                    hash 保留已校对译文与阅读进度。
                </p>
                <Button
                    type="button"
                    variant="outline"
                    className="h-8 w-full rounded-full text-[11px]"
                    disabled={publishing}
                    onClick={() => void publishToReader()}
                >
                    {publishing ? (
                        <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                    ) : (
                        <BookOpen className="mr-1 h-3 w-3" />
                    )}
                    {readerItemId
                        ? "同步最新书稿到阅读器"
                        : "发布到阅读器预览"}
                </Button>
                {publishResult ? (
                    <p className="text-[10px] text-muted-foreground">
                        已发布 {publishResult.total_chapters} 章 /{" "}
                        {publishResult.total_blocks} 段，继承译文{" "}
                        {publishResult.inherited_translations} 条。
                    </p>
                ) : null}
                {readerItemId ? (
                    <a
                        href={`/reader/${readerItemId}`}
                        className="inline-flex items-center gap-1 text-[10px] font-semibold text-primary hover:underline"
                    >
                        在阅读器中打开 ↗
                    </a>
                ) : null}
            </section>
        </div>
    );
}

export default BookExportPanel;
