"use client";

import * as React from "react";
import { isLocal, spaceKey } from "@/lib/api/client";
import { TopBar } from "@/components/top-bar";
import { createSearchSpace, getSearchSpaces, type SearchSpace } from "@/lib/api";

interface AppShellRenderProps {
    searchSpaces: SearchSpace[];
    activeSpaceId: number | null;
    setActiveSpaceId: (id: number) => void;
    searchQuery: string;
    setSearchQuery: (value: string) => void;
}

interface AppShellProps {
    children: (props: AppShellRenderProps) => React.ReactNode;
    onToggleSources?: () => void;
    onToggleNotes?: () => void;
    hideTopBar?: boolean;
}

export function AppShell({
    children,
    onToggleSources,
    onToggleNotes,
    hideTopBar = false,
}: AppShellProps) {
    const [spaceError, setSpaceError] = React.useState(false);
    const [searchSpaces, setSearchSpaces] = React.useState<SearchSpace[]>([]);
    const [activeSpaceId, setActiveSpaceIdState] = React.useState<number | null>(null);
    const [searchQuery, setSearchQuery] = React.useState("");

    React.useEffect(() => {
        let isMounted = true;
        const loadSpaces = async () => {
            try {
                const spaces = await getSearchSpaces();
                if (!isMounted) return;

                if (spaces.length === 0) {
                    if (isLocal()) return setSpaceError(true);
                    const created = await createSearchSpace("默认知识库", "默认知识库");
                    if (!isMounted) return;
                    setSearchSpaces([created]);
                    setActiveSpaceIdState(created.id);
                    if (typeof window !== "undefined") {
                        window.localStorage.setItem(
                            spaceKey(),
                            String(created.id),
                        );
                    }
                    return;
                }

                setSearchSpaces(spaces);
                let activeId: number | null = null;
                if (typeof window !== "undefined") {
                    const cached = window.localStorage.getItem(
                        spaceKey(),
                    );
                    if (cached) {
                        const parsed = Number(cached);
                        if (!Number.isNaN(parsed)) {
                            activeId = parsed;
                        }
                    }
                }
                const matched = spaces.find((space) => space.id === activeId);
                const resolved = matched ? matched.id : spaces[0].id;
                setActiveSpaceIdState(resolved);
                if (typeof window !== "undefined") {
                    window.localStorage.setItem(
                        spaceKey(),
                        String(resolved),
                    );
                }
            } catch (error) {
                if (isMounted && isLocal()) setSpaceError(true);
                console.error("Failed to load search spaces", error);
            }
        };

        loadSpaces();
        return () => {
            isMounted = false;
        };
    }, []);

    const setActiveSpaceId = (id: number) => {
        setActiveSpaceIdState(id);
        if (typeof window !== "undefined") {
            window.localStorage.setItem(spaceKey(), String(id));
        }
    };

    const handleCreateSpace = async () => {
        const name = window.prompt("请输入知识库名称", "新的知识库");
        if (!name) return;
        try {
            const created = await createSearchSpace(name, "");
            setSearchSpaces((prev) => [created, ...prev]);
            setActiveSpaceId(created.id);
        } catch (error) {
            console.error("Failed to create search space", error);
            alert("创建失败");
        }
    };

    if (spaceError) return <p role="alert">无法加载可访问的工作空间，请核对账户权限后刷新。</p>;

    return (
        <main className="app-shell h-screen w-full">
            <div className="relative z-10 flex h-full flex-col">
                {!hideTopBar && (
                    <TopBar
                        searchSpaces={searchSpaces}
                        activeSpaceId={activeSpaceId}
                        onSelectSpace={setActiveSpaceId}
                        onCreateSpace={handleCreateSpace}
                        searchQuery={searchQuery}
                        onSearchQueryChange={setSearchQuery}
                        onToggleSources={onToggleSources}
                        onToggleNotes={onToggleNotes}
                    />
                )}

                {children({
                    searchSpaces,
                    activeSpaceId,
                    setActiveSpaceId,
                    searchQuery,
                    setSearchQuery,
                })}
            </div>
        </main>
    );
}
