"use client";

import { AppShell } from "@/components/app-shell";
import { BooksShelf } from "@/components/books/books-shelf";

export default function BooksPage() {
    return (
        <AppShell>
            {({ activeSpaceId }) => (
                <div className="flex min-h-0 flex-1 px-4 pb-4 pt-4">
                    <BooksShelf searchSpaceId={activeSpaceId} />
                </div>
            )}
        </AppShell>
    );
}
