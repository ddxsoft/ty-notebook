# Podcasts & Team Pages Design (2026-02-05)

## Goal
Add two independent pages for Podcast management and Team/RBAC visibility, sharing the existing app shell and visual system. Scope is “minimal viable”: list, view, and delete podcasts; team page is read-only with invite link creation (default role only).

## Constraints
- Use existing backend routes only.
- Keep the three-column home layout unchanged; new pages are separate routes.
- Maintain current warm editorial UI language and mobile drawer behavior.

## Route Plan
- `app/podcasts/page.tsx` — podcast list + detail panel.
- `app/team/page.tsx` — team overview + members/roles/invites.
- Shared shell: new `components/app-shell.tsx` (background + TopBar + layout container).

## UI Structure
### Shared Shell
- Background texture layer (existing `app-shell` style)
- TopBar with Home/Podcast/Team navigation
- Content container with responsive padding

### Podcasts Page
- Header: title, short description, refresh button.
- Stats row: total, latest, failures (placeholders allowed).
- List: title, created_at, status; actions: play/download/delete.
- Detail panel: audio player, metadata, status.

### Team Page
- Header: title, short description, “Create Invite Link” button.
- Summary cards: search space name, my role, owner flag.
- Members list (read-only).
- Roles list (read-only).
- Invites list (read-only), with new invites added to top.

## Data Flow
### Podcasts
- `GET /podcasts?search_space_id=...`
- `GET /podcasts/{id}` for detail (optional)
- `GET /podcasts/{id}/audio` for play/download
- `DELETE /podcasts/{id}`

### Team
- `GET /searchspaces/{id}/my-access`
- `GET /searchspaces/{id}/members`
- `GET /searchspaces/{id}/roles`
- `GET /searchspaces/{id}/invites`
- `POST /searchspaces/{id}/invites` (no role_id)

## State Model
- Standard: `loading` → `empty` → `ready`.
- `activePodcastId` controls detail panel.
- `inviteCreating` indicates invite creation state.
- On search space change: reset all page state and refetch.

## Error Handling
- Inline error banners + retry buttons on failed fetch.
- Deleting shows confirm dialog and local removal on success.

## Open Items
- Future: URL/paste ingestion, invite limits, and podcast task progress UI.
