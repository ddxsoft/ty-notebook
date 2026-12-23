"use client"

import * as React from "react"
import { Copy, Loader2, ShieldCheck, Users, UserPlus } from "lucide-react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"
import {
    createInvite,
    getInvites,
    getMembers,
    getMyAccess,
    getRoles,
    type InviteRead,
    type MembershipRead,
    type RoleRead,
    type UserSearchSpaceAccess,
} from "@/lib/api"

interface TeamPanelProps {
    searchSpaceId: number | null
}

function formatPermissionsSummary(
    permissions: string[] | undefined | null,
    isOwner?: boolean,
): string {
    if (isOwner || permissions?.includes("*")) {
        return "全部权限"
    }
    const count = permissions?.length ?? 0
    return `${count} 项权限`
}

export function TeamPanel({ searchSpaceId }: TeamPanelProps) {
    const [access, setAccess] = React.useState<UserSearchSpaceAccess | null>(null)
    const [members, setMembers] = React.useState<MembershipRead[]>([])
    const [roles, setRoles] = React.useState<RoleRead[]>([])
    const [invites, setInvites] = React.useState<InviteRead[]>([])
    const [loading, setLoading] = React.useState(true)
    const [error, setError] = React.useState<string | null>(null)
    const [creatingInvite, setCreatingInvite] = React.useState(false)
    const [copiedCode, setCopiedCode] = React.useState<string | null>(null)

    const fetchTeamData = React.useCallback(async () => {
        if (!searchSpaceId) return
        setLoading(true)
        setError(null)
        try {
            const [accessInfo, membersData, rolesData, invitesData] = await Promise.all([
                getMyAccess(searchSpaceId),
                getMembers(searchSpaceId),
                getRoles(searchSpaceId),
                getInvites(searchSpaceId),
            ])
            setAccess(accessInfo)
            setMembers(membersData)
            setRoles(rolesData)
            setInvites(invitesData)
        } catch (err) {
            console.error("Failed to fetch team data", err)
            setError("加载团队信息失败，请稍后重试。")
        } finally {
            setLoading(false)
        }
    }, [searchSpaceId])

    React.useEffect(() => {
        if (!searchSpaceId) return
        fetchTeamData()
    }, [fetchTeamData, searchSpaceId])

    React.useEffect(() => {
        setAccess(null)
        setMembers([])
        setRoles([])
        setInvites([])
        setError(null)
    }, [searchSpaceId])

    const copyToClipboard = async (text: string) => {
        if (navigator.clipboard?.writeText) {
            await navigator.clipboard.writeText(text)
            return
        }
        const textarea = document.createElement("textarea")
        textarea.value = text
        textarea.style.position = "fixed"
        textarea.style.opacity = "0"
        document.body.appendChild(textarea)
        textarea.focus()
        textarea.select()
        document.execCommand("copy")
        document.body.removeChild(textarea)
    }

    const handleCreateInvite = async () => {
        if (!searchSpaceId) return
        try {
            setCreatingInvite(true)
            const invite = await createInvite(searchSpaceId)
            setInvites((prev) => [invite, ...prev])
            await copyToClipboard(invite.invite_code)
            setCopiedCode(invite.invite_code)
            window.setTimeout(() => setCopiedCode(null), 2000)
        } catch (err) {
            console.error("Failed to create invite", err)
            alert("创建邀请失败")
        } finally {
            setCreatingInvite(false)
        }
    }

    return (
        <section className="flex h-full min-h-0 w-full min-w-0 flex-1 flex-col gap-4 overflow-y-auto pb-8 pr-1">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                    <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
                        Team & Access
                    </p>
                    <h2 className="font-display text-2xl text-foreground">团队与权限</h2>
                    <p className="mt-1 text-sm text-muted-foreground">
                        查看成员与角色，生成默认邀请链接。
                    </p>
                </div>
                <Button
                    className="gap-2 rounded-full"
                    onClick={handleCreateInvite}
                    disabled={!searchSpaceId || creatingInvite}
                >
                    {creatingInvite ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                    ) : (
                        <UserPlus className="h-4 w-4" />
                    )}
                    生成邀请链接
                </Button>
            </div>

            <div className="grid gap-3 md:grid-cols-3">
                <div className="min-w-0 rounded-3xl border border-border/70 bg-card/70 p-4 shadow-sm">
                    <p className="text-xs text-muted-foreground">当前空间</p>
                    <p className="truncate font-display text-lg text-foreground">
                        {access?.search_space_name ?? "-"}
                    </p>
                </div>
                <div className="min-w-0 rounded-3xl border border-border/70 bg-card/70 p-4 shadow-sm">
                    <p className="text-xs text-muted-foreground">我的角色</p>
                    <p className="truncate font-display text-lg text-foreground">
                        {access?.role_name ?? "-"}
                    </p>
                </div>
                <div className="min-w-0 rounded-3xl border border-border/70 bg-card/70 p-4 shadow-sm">
                    <p className="text-xs text-muted-foreground">权限</p>
                    <p className="truncate font-display text-lg text-foreground">
                        {access
                            ? formatPermissionsSummary(
                                  access.permissions,
                                  access.is_owner,
                              )
                            : "-"}
                    </p>
                </div>
            </div>

            <div className="grid gap-4 lg:flex-1 lg:grid-cols-[1.2fr_0.8fr]">
                <div className="flex min-w-0 flex-col gap-4">
                    <div className="flex min-h-[220px] flex-1 flex-col rounded-3xl border border-border/70 bg-card/60 p-4 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
                        <div className="mb-3 flex items-center justify-between">
                            <h3 className="font-display text-lg text-foreground">成员列表</h3>
                            {error && (
                                <span className="text-xs text-destructive">{error}</span>
                            )}
                        </div>
                        <div className="flex-1 overflow-y-auto pr-1">
                            {!searchSpaceId ? (
                                <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-6 text-sm text-muted-foreground">
                                    请选择一个知识库查看成员。
                                </div>
                            ) : loading ? (
                                <div className="flex items-center justify-center py-12">
                                    <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
                                </div>
                            ) : members.length === 0 ? (
                                <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-6 text-sm text-muted-foreground">
                                    暂无成员信息。
                                </div>
                            ) : (
                                <div className="space-y-2">
                                    {members.map((member) => (
                                        <div
                                            key={member.id}
                                            className="flex items-center justify-between gap-3 rounded-2xl border border-border/70 bg-background/70 px-4 py-3 text-sm"
                                        >
                                            <div className="min-w-0">
                                                <p className="truncate font-semibold text-foreground">
                                                    {member.user_email ?? "未命名成员"}
                                                </p>
                                                <p className="text-xs text-muted-foreground">
                                                    {member.role?.name ?? "未分配角色"}
                                                </p>
                                            </div>
                                            <span className={cn(
                                                "shrink-0 rounded-full px-2 py-1 text-xs",
                                                member.is_owner
                                                    ? "bg-primary/10 text-primary"
                                                    : "bg-muted/60 text-muted-foreground"
                                            )}>
                                                {member.is_owner ? "Owner" : "Member"}
                                            </span>
                                        </div>
                                    ))}
                                </div>
                            )}
                        </div>
                    </div>

                    <div className="rounded-3xl border border-border/70 bg-card/60 p-4 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
                        <h3 className="font-display text-lg text-foreground">邀请列表</h3>
                        <div className="mt-3 space-y-2">
                            {invites.length === 0 ? (
                                <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-4 text-sm text-muted-foreground">
                                    暂无邀请记录。
                                </div>
                            ) : (
                                invites.map((invite) => (
                                    <div
                                        key={invite.id}
                                        className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border/70 bg-background/70 px-4 py-3 text-sm"
                                    >
                                        <div className="min-w-0">
                                            <p className="truncate font-semibold text-foreground">
                                                {invite.invite_code}
                                            </p>
                                            <p className="text-xs text-muted-foreground">
                                                使用次数 {invite.uses_count}
                                            </p>
                                        </div>
                                        <div className="flex items-center gap-2">
                                            <span className={cn(
                                                "rounded-full px-2 py-1 text-xs",
                                                invite.is_active
                                                    ? "bg-primary/10 text-primary"
                                                    : "bg-muted/60 text-muted-foreground"
                                            )}>
                                                {invite.is_active ? "有效" : "已关闭"}
                                            </span>
                                            <Button
                                                variant="outline"
                                                className="h-8 rounded-full"
                                                onClick={async () => {
                                                    await copyToClipboard(invite.invite_code)
                                                    setCopiedCode(invite.invite_code)
                                                    window.setTimeout(() => setCopiedCode(null), 2000)
                                                }}
                                            >
                                                <Copy className="mr-2 h-3.5 w-3.5" />
                                                {copiedCode === invite.invite_code ? "已复制" : "复制"}
                                            </Button>
                                        </div>
                                    </div>
                                ))
                            )}
                        </div>
                    </div>
                </div>

                <div className="flex min-w-0 flex-col gap-4">
                    <div className="rounded-3xl border border-border/70 bg-card/60 p-4 shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
                        <div className="flex items-center gap-2">
                            <ShieldCheck className="h-4 w-4 text-primary" />
                            <h3 className="font-display text-lg text-foreground">角色概览</h3>
                        </div>
                        <div className="mt-3 space-y-2">
                            {roles.length === 0 ? (
                                <div className="rounded-2xl border border-dashed border-border/70 bg-background/60 p-4 text-sm text-muted-foreground">
                                    暂无角色。
                                </div>
                            ) : (
                                roles.map((role) => (
                                    <div
                                        key={role.id}
                                        className="flex items-center justify-between gap-3 rounded-2xl border border-border/70 bg-background/70 px-4 py-3 text-sm"
                                    >
                                        <div className="min-w-0">
                                            <p className="truncate font-semibold text-foreground">{role.name}</p>
                                            <p className="text-xs text-muted-foreground">
                                                {formatPermissionsSummary(role.permissions)}
                                            </p>
                                        </div>
                                        <span className={cn(
                                            "shrink-0 rounded-full px-2 py-1 text-xs",
                                            role.is_system_role
                                                ? "bg-muted/60 text-muted-foreground"
                                                : "bg-primary/10 text-primary"
                                        )}>
                                            {role.is_system_role ? "系统" : "自定义"}
                                        </span>
                                    </div>
                                ))
                            )}
                        </div>
                    </div>

                    <div className="rounded-3xl border border-border/70 bg-card/60 p-4 text-sm text-muted-foreground shadow-[0_16px_40px_rgba(22,20,18,0.08)]">
                        <div className="flex items-center gap-2">
                            <Users className="h-4 w-4 text-primary" />
                            <p className="font-semibold text-foreground">权限说明</p>
                        </div>
                        <p className="mt-2">
                            当前为只读视图。如需修改角色或成员，请联系管理员或扩展
                            RBAC 功能模块。
                        </p>
                    </div>
                </div>
            </div>
        </section>
    )
}
