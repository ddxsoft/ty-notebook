"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { cn } from "@/lib/utils";

interface MarkdownViewerProps {
	content: string;
	className?: string;
}

export function MarkdownViewer({ content, className }: MarkdownViewerProps) {
	return (
		<div className={cn("space-y-3 text-sm leading-relaxed text-foreground/90", className)}>
			<ReactMarkdown
				remarkPlugins={[remarkGfm]}
				components={{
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
					a: ({ className: linkClass, ...props }) => (
						<a
							className={cn("font-semibold text-primary underline decoration-2 underline-offset-4", linkClass)}
							target="_blank"
							rel="noopener noreferrer"
							{...props}
						/>
					),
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
				}}
			>
				{content}
			</ReactMarkdown>
		</div>
	);
}
