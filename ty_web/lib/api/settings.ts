import { apiFetch, BACKEND_URL, getAuthHeaders } from "./client"

export type SettingValue = string | number | boolean | string[] | null
export type SettingField = {
    value?: SettingValue
    configured?: boolean
    masked?: string | null
    source?: "env" | "default" | "override" | "unset"
}
export type SettingsView = {
    profile: "local" | "server"
    editable: boolean
    revision: number
    warnings: string[]
    groups: Record<string, Record<string, SettingField>>
}
export type SettingsPatch = {
    values: Record<string, SettingValue>
    secrets: Record<string, string | {action: "clear" | "unset"}>
    unset: string[]
}
export type RuntimeView = {
    profile: "local" | "server"
    version: string
    search_mode: string
    features: Record<string, boolean>
    instance_id?: string
    schema_version?: string
    runner?: {alive: boolean; status: "idle" | "busy" | "offline"; current_task?: {name:string} }
    storage?: {data_dir:string; database_bytes:number; checkpoint_bytes:number; files_bytes:number; exports_bytes:number; backups_bytes:number; backup_count:number}
    fts_index?: {mode:string; reason?:string}
}
export type IndexReport = { mode:string; total:number; pending_repairs:number; reason?:string }
export type Backup = {
    name:string; created_at:string; total_bytes:number; file_count:number; schema_version:string
    pending_tasks:Record<string,number>; restore_command:string
}

async function request<T>(path:string, method="GET", body?:unknown):Promise<T> {
    const response = await apiFetch(BACKEND_URL + path, {
        method, cache:"no-store", headers:{...getAuthHeaders(), ...(body ? {"Content-Type":"application/json"} : {})},
        body: body ? JSON.stringify(body) : undefined,
        signal: path.endsWith("/test") ? AbortSignal.timeout(12000) : undefined,
    })
    if (!response.ok) {
        if (response.status === 409) throw new Error("有任务或维护操作正在进行，请稍后重试。")
        if (response.status === 422) throw new Error("请检查配置格式、地址和数值范围。")
        if (response.status === 403) throw new Error("此操作仅限本地所有者。")
        throw new Error("请求失败，请检查服务状态后重试。")
    }
    return response.json()
}

const maintenance = "/local/maintenance"
const backups = maintenance + "/backups"
export const getSystemSettings = () => request<SettingsView>("/system/settings")
export const updateLocalSettings = (patch:SettingsPatch) => request<SettingsView>("/local/settings","PUT",patch)
export const testLocalSettings = (target:string,patch:SettingsPatch) =>
    request<{ok:boolean; detail:string; latency_ms:number; model_or_version?:string}>("/local/settings/test","POST",{
        target, draft_values:patch.values, draft_secrets:patch.secrets, draft_unset:patch.unset,
    })
export const getSystemRuntime = () => request<RuntimeView>("/system/runtime")
export const checkLocalIndex = (space?:number|null) => request<IndexReport>(maintenance+"/index-check"+(space ? "?space_id="+space : ""))
export const rebuildLocalIndex = (space:number|null=null) => request<IndexReport>(maintenance+"/index-rebuild","POST",{space_id:space})
export const listLocalBackups = () => request<{backups:Backup[]}>(backups)
export const createLocalBackup = () => request<Backup>(backups,"POST")
export const verifyLocalBackup = (name:string) => request<{ok:boolean;detail:string}>(backups+"/"+encodeURIComponent(name)+"/verify","POST")
export const deleteLocalBackup = (name:string) => request<{deleted:boolean}>(backups+"/"+encodeURIComponent(name),"DELETE")
