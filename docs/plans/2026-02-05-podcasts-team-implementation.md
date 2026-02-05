# Podcasts & Team Pages Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add standalone Podcast and Team pages that reuse the existing app shell, list data from backend APIs, and provide minimal actions (play/download/delete podcasts; read-only RBAC with invite creation).

**Architecture:** Create a shared `AppShell` that owns search-space selection and TopBar, then render page-specific panels inside it. Extend `lib/api.ts` with Podcast and RBAC wrappers. Add `/podcasts` and `/team` routes with dedicated panels and local state.

**Tech Stack:** Next.js App Router, React, Tailwind, existing API proxy and UI components.

---

### Task 1: Create Shared AppShell + Navigation

**Files:**
- Create: `components/app-shell.tsx`
- Modify: `components/top-bar.tsx`
- Modify: `components/home-shell.tsx`

**Step 1: Add AppShell (client)**

Create `components/app-shell.tsx` that:
- loads search spaces on mount
- manages `activeSpaceId` and `searchQuery`
- renders `TopBar` with callbacks
- exposes context via render prop

```tsx
"use client";

import * as React from "react";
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
}

export function AppShell({ children, onToggleSources, onToggleNotes }: AppShellProps) {
  // load search spaces, create default if empty, persist localStorage
  // pass to TopBar and render children
}
```

**Step 2: Update TopBar to include nav links**

In `components/top-bar.tsx`:
- add `"use client"`
- use `next/link` and `usePathname`
- add nav items: Home, Podcasts, Team
- highlight active path

**Step 3: Refactor HomeShell to use AppShell**

In `components/home-shell.tsx`:
- remove search space loading logic
- wrap content inside `<AppShell>` render-prop
- wire `activeSpaceId` and `searchQuery` to `SourcePanel`/`ChatPanel`/`NotesPanel`

**Step 4: Run lint**

Run: `npm run lint`
Expected: `eslint` exits with 0

**Step 5: Commit**

```bash
git add components/app-shell.tsx components/top-bar.tsx components/home-shell.tsx
git commit -m "feat: add shared app shell and navigation"
```

---

### Task 2: Extend API Wrapper for Podcasts + Team

**Files:**
- Modify: `lib/api.ts`

**Step 1: Add Podcast types + API functions**

Add types and functions:
- `getPodcasts(searchSpaceId)`
- `getPodcast(podcastId)`
- `deletePodcast(podcastId)`

**Step 2: Add RBAC types + API functions**

Add types and functions:
- `getMyAccess(searchSpaceId)`
- `getMembers(searchSpaceId)`
- `getRoles(searchSpaceId)`
- `getInvites(searchSpaceId)`
- `createInvite(searchSpaceId)`

**Step 3: Run lint**

Run: `npm run lint`
Expected: `eslint` exits with 0

**Step 4: Commit**

```bash
git add lib/api.ts
git commit -m "feat: add podcast and team api helpers"
```

---

### Task 3: Podcasts Page

**Files:**
- Create: `components/podcasts-panel.tsx`
- Create: `app/podcasts/page.tsx`

**Step 1: Build PodcastsPanel**

Panel responsibilities:
- fetch list for `searchSpaceId`
- show loading/empty/ready
- show list + detail panel
- actions: play/download/delete

**Step 2: Create podcasts route**

`app/podcasts/page.tsx` should:
- wrap in `AppShell`
- render `PodcastsPanel` with `activeSpaceId`

**Step 3: Run lint**

Run: `npm run lint`
Expected: `eslint` exits with 0

**Step 4: Commit**

```bash
git add components/podcasts-panel.tsx app/podcasts/page.tsx
git commit -m "feat: add podcasts page"
```

---

### Task 4: Team Page

**Files:**
- Create: `components/team-panel.tsx`
- Create: `app/team/page.tsx`

**Step 1: Build TeamPanel**

Panel responsibilities:
- fetch `my-access`, `members`, `roles`, `invites`
- show loading/empty/ready
- allow `createInvite` (default role)
- show invite list and copyable link

**Step 2: Create team route**

`app/team/page.tsx` should:
- wrap in `AppShell`
- render `TeamPanel` with `activeSpaceId`

**Step 3: Run lint**

Run: `npm run lint`
Expected: `eslint` exits with 0

**Step 4: Commit**

```bash
git add components/team-panel.tsx app/team/page.tsx
git commit -m "feat: add team page"
```

---

### Task 5: Final Verification

**Step 1: Run lint**

Run: `npm run lint`
Expected: `eslint` exits with 0

**Step 2: Manual smoke check (dev)**

Run: `npm run dev`
Expected:
- `/` renders existing 3-column UI
- `/podcasts` shows list panel
- `/team` shows RBAC data and create invite

**Step 3: Commit (if any final tweaks)**

```bash
git add .
git commit -m "chore: polish podcasts and team UI"
```
