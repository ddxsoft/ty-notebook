"use client";

import * as React from "react";
import ReactMarkdown, {
	defaultUrlTransform,
	type Components,
} from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import { cn } from "@/lib/utils";
import type { ZenKBCitationEntry, ZenKBLocator } from "@/lib/api";

const REMARK_PLUGINS = [remarkGfm, remarkMath];
const REHYPE_PLUGINS = [rehypeKatex];

function transformMarkdownUrl(url: string): string {
	return url.startsWith("citation:") ? url : defaultUrlTransform(url);
}

interface MarkdownViewerProps {
	content: string;
	className?: string;
	citations?: Record<string, ZenKBCitationEntry>;
	onCitationClick?: (citationId: string) => void;
}

function shortLocator(locator?: ZenKBLocator | null): string | null {
	if (!locator) {
		return null;
	}
	const pageStart = locator.page_start;
	if (typeof pageStart === "number") {
		const pageEnd = locator.page_end;
		return typeof pageEnd === "number" && pageEnd !== pageStart
			? `P.${pageStart}-${pageEnd}`
			: `P.${pageStart}`;
	}
	const lineStart = locator.start_line;
	if (typeof lineStart === "number") {
		const lineEnd = locator.end_line;
		return typeof lineEnd === "number" && lineEnd !== lineStart
			? `L.${lineStart}-${lineEnd}`
			: `L.${lineStart}`;
	}
	return null;
}

function linkifyCitations(content: string): string {
	const citationPattern =
		/\[citation:(\d+|zk-\d+|zk-[0-9a-f]{8}|rd-\d+|ra-\d+|src-\d+)\]/g;
	let result = "";
	let index = 0;

	while (index < content.length) {
		if (
			content.startsWith("```", index) ||
			content.startsWith("~~~", index)
		) {
			const fence = content.slice(index, index + 3);
			const closeIndex = content.indexOf(fence, index + 3);
			const end = closeIndex === -1 ? content.length : closeIndex + 3;
			result += content.slice(index, end);
			index = end;
			continue;
		}
		if (content[index] === "`") {
			let runLength = 1;
			while (content[index + runLength] === "`") {
				runLength += 1;
			}
			const marker = "`".repeat(runLength);
			const closeIndex = content.indexOf(marker, index + runLength);
			const end = closeIndex === -1 ? content.length : closeIndex + runLength;
			result += content.slice(index, end);
			index = end;
			continue;
		}

		let nextCode = content.indexOf("`", index);
		if (nextCode === -1) {
			nextCode = content.length;
		}
		const segment = content.slice(index, nextCode);
		result += segment.replace(
			citationPattern,
			(_match, citationId: string) =>
				`[citation:${citationId}](citation:${citationId})`,
		);
		index = nextCode;
	}
	return result;
}

function CitationBadge({
	citationId,
	entry,
	onClick,
}: {
	citationId: string;
	entry?: ZenKBCitationEntry;
	onClick?: (citationId: string) => void;
}) {
	const isZenKB = citationId.startsWith("zk-");
	const isReader =
		citationId.startsWith("rd-") || citationId.startsWith("ra-");
	const isNamedKey = isZenKB || isReader || citationId.startsWith("src-");
	const locator = shortLocator(entry?.locator);
	const label = isNamedKey ? citationId : `#${citationId}`;
	const tooltip = entry
		? [entry.title, locator, entry.ranking_method].filter(Boolean).join(" · ")
		: isZenKB
			? "ZenKB 引用：点击验证签名并查看原文"
			: isReader
				? "阅读器书库/批注引用：点击查看原文、译文与批注"
				: "本地资料引用：点击查看原文片段";

	return (
		<button
			type="button"
			title={tooltip}
			onClick={(event) => {
				event.preventDefault();
				event.stopPropagation();
				onClick?.(citationId);
			}}
			className={cn(
				"mx-0.5 inline-flex max-w-full items-baseline gap-1 rounded-full border px-2 py-0.5 align-baseline text-[11px] font-semibold leading-4 transition-colors",
				isZenKB
					? "border-primary/30 bg-primary/10 text-primary hover:bg-primary/20"
					: isReader
						? "border-amber-500/35 bg-amber-500/10 text-amber-800 hover:bg-amber-500/20 dark:text-amber-300"
						: "border-border/70 bg-muted text-muted-foreground hover:bg-muted/80",
			)}
		>
			<span>{label}</span>
			{(isZenKB || isReader) && locator && (
				<span className="text-[10px] font-normal opacity-80">
					{locator}
				</span>
			)}
		</button>
	);
}

export const MarkdownViewer = React.memo(function MarkdownViewer({
	content,
	className,
	citations,
	onCitationClick,
}: MarkdownViewerProps) {
	const processedContent = React.useMemo(
		() => linkifyCitations(content),
		[content],
	);

	const components = React.useMemo<Components>(
		() => ({
					h1: ({ className: headingClass, ...props }) => (
						<h1
							className={cn("font-display text-2xl font-semibold tracking-tight text-foreground", headingClass)}
							{...props}
						/>
					),
					h2: ({ className: headingClass, ...props }) => (
						<h2 className={cn("font-display text-xl font-semibold tracking-tight text-foreground", headingClass)} {...props} />
					),
					h3: ({ className: headingClass, ...props }) => (
						<h3 className={cn("font-display text-lg font-semibold tracking-tight text-foreground", headingClass)} {...props} />
					),
					h4: ({ className: headingClass, ...props }) => (
						<h4 className={cn("font-display text-base font-semibold", headingClass)} {...props} />
					),
					p: ({ className: paragraphClass, ...props }) => (
						<p className={cn("leading-7", paragraphClass)} {...props} />
					),
					a: ({ className: linkClass, href, children, ...props }) => {
						if (typeof href === "string" && href.startsWith("citation:")) {
							const citationId = decodeURIComponent(
								href.slice("citation:".length),
							);
							return (
								<CitationBadge
									citationId={citationId}
									entry={citations?.[citationId]}
									onClick={onCitationClick}
								/>
							);
						}
						return (
							<a
								className={cn("font-semibold text-primary underline decoration-2 underline-offset-4", linkClass)}
								target="_blank"
								rel="noopener noreferrer"
								href={href}
								{...props}
							>
								{children}
							</a>
						);
					},
					ul: ({ className: listClass, ...props }) => (
						<ul className={cn("list-disc pl-5", listClass)} {...props} />
					),
					ol: ({ className: listClass, ...props }) => (
						<ol className={cn("list-decimal pl-5", listClass)} {...props} />
					),
					li: ({ className: listItemClass, ...props }) => (
						<li className={cn("my-1", listItemClass)} {...props} />
					),
					blockquote: ({ className: quoteClass, ...props }) => (
						<blockquote
							className={cn("border-l-2 border-primary/30 pl-4 italic text-muted-foreground", quoteClass)}
							{...props}
						/>
					),
					hr: ({ className: hrClass, ...props }) => (
						<hr className={cn("border-0 bg-transparent", hrClass)} {...props} />
					),
					table: ({ className: tableClass, children, ...props }) => (
						<div className="overflow-x-auto">
							<table className={cn("w-full border-collapse text-left text-sm", tableClass)} {...props}>
								{children}
							</table>
						</div>
					),
					th: ({ className: headerClass, ...props }) => (
						<th className={cn("bg-muted px-3 py-2", headerClass)} {...props} />
					),
					td: ({ className: cellClass, ...props }) => (
						<td className={cn("px-3 py-2", cellClass)} {...props} />
					),
					pre: ({ className: preClass, ...props }) => (
						<pre
							className={cn(
								"overflow-x-auto rounded-lg bg-muted/70 p-3 text-xs text-foreground",
								preClass
							)}
							{...props}
						/>
					),
					code: ({ className: codeClass, children, ...props }) => {
						const code = String(children).replace(/\n$/, "");
						const isInline = !codeClass;
						return (
							<code
								className={cn(
									isInline
										? "rounded bg-muted px-1 py-0.5 font-mono text-xs"
										: "font-mono text-xs",
									codeClass
								)}
								{...props}
							>
								{code}
							</code>
						);
					},
		}),
		[citations, onCitationClick],
	);

	return (
		<div className={cn("space-y-3 text-sm leading-relaxed text-foreground/90", className)}>
			<ReactMarkdown
				remarkPlugins={REMARK_PLUGINS}
				rehypePlugins={REHYPE_PLUGINS}
				urlTransform={transformMarkdownUrl}
				components={components}
			>
				{processedContent}
			</ReactMarkdown>
		</div>
	);
});
