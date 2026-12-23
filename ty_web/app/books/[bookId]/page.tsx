"use client";

import * as React from "react";
import { useParams, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { BookStudioShell } from "@/components/books/book-studio-shell";

function StudioFallback() {
    return (
        <main className="app-shell flex h-screen w-full items-center justify-center">
            <div className="flex items-center gap-2 rounded-full border border-border/70 bg-card/80 px-5 py-3 text-sm text-muted-foreground shadow-sm">
                <Loader2 className="h-4 w-4 animate-spin text-primary" />
                正在打开写作台…
            </div>
        </main>
    );
}

export default function BookStudioPage() {
    return (
        <React.Suspense fallback={<StudioFallback />}>
            <BookStudioRoute />
        </React.Suspense>
    );
}

function BookStudioRoute() {
    const params = useParams<{ bookId: string }>();
    const router = useRouter();
    const rawBookId = params?.bookId;
    const bookIdText = Array.isArray(rawBookId) ? rawBookId[0] : rawBookId;
    const bookId =
        bookIdText && /^\d+$/.test(bookIdText) ? Number(bookIdText) : null;

    if (bookId == null) {
        return (
            <main className="app-shell flex h-screen w-full items-center justify-center">
                <div className="max-w-sm rounded-3xl border border-border/70 bg-card/80 p-8 text-center">
                    <p className="font-display text-lg text-foreground">
                        书稿地址无效
                    </p>
                    <p className="mt-2 text-sm text-muted-foreground">
                        请从书架选择一本书进入写作台。
                    </p>
                    <Button
                        type="button"
                        className="mt-4 rounded-full"
                        onClick={() => router.push("/books")}
                    >
                        返回书架
                    </Button>
                </div>
            </main>
        );
    }

    return <BookStudioShell bookId={bookId} />;
}
