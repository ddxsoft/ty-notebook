import { render, screen, waitFor } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"
import { TeamPanel } from "@/components/team-panel"

const getMyAccessMock = vi.fn()
const getMembersMock = vi.fn()
const getRolesMock = vi.fn()
const getInvitesMock = vi.fn()

vi.mock("@/lib/api", () => ({
    getMyAccess: (...args: unknown[]) => getMyAccessMock(...args),
    getMembers: (...args: unknown[]) => getMembersMock(...args),
    getRoles: (...args: unknown[]) => getRolesMock(...args),
    getInvites: (...args: unknown[]) => getInvitesMock(...args),
    createInvite: vi.fn(),
}))

describe("TeamPanel layout and permissions summary", () => {
    beforeEach(() => {
        vi.clearAllMocks()
    })

    it("renders full-width scrollable root and displays 全部权限 for wildcard Owner role", async () => {
        getMyAccessMock.mockResolvedValue({
            search_space_id: 1,
            search_space_name: "默认知识库",
            is_owner: true,
            role_name: "Owner",
            permissions: ["*"],
        })
        getMembersMock.mockResolvedValue([])
        getRolesMock.mockResolvedValue([
            {
                id: 1,
                name: "Owner",
                permissions: ["*"],
                is_system_role: true,
                is_default: false,
                search_space_id: 1,
                created_at: "2026-12-22T00:00:00Z",
            },
            {
                id: 2,
                name: "Viewer",
                permissions: ["a", "b", "c", "d", "e", "f", "g"],
                is_system_role: true,
                is_default: true,
                search_space_id: 1,
                created_at: "2026-12-22T00:00:00Z",
            },
        ])
        getInvitesMock.mockResolvedValue([])

        const { container } = render(<TeamPanel searchSpaceId={1} />)

        await waitFor(() => {
            expect(screen.getAllByText("全部权限")).toHaveLength(2)
        })
        expect(screen.getByText("7 项权限")).toBeInTheDocument()
        expect(screen.queryByText("1 项权限")).not.toBeInTheDocument()

        const section = container.querySelector("section")
        expect(section?.className).toContain("w-full")
        expect(section?.className).toContain("flex-1")
        expect(section?.className).toContain("overflow-y-auto")
    })
})
