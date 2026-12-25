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
export type OptionalCapabilities = {
    pdf_export: { available: boolean; provider?: string | null }
    docx_export: { available: boolean }
    ffmpeg: { available: boolean; source: "data_dir" | "system" | "static_ffmpeg" | "none"; managed: boolean }
    tts: { service?: string | null; mode: "cloud" | "local_kokoro" | "unconfigured"; ready: boolean; output_format: "mp3" | "wav" }
    local_ml: { available: boolean }
}
export type RuntimeView = {
    profile: "local" | "server"
    version: string
    desktop_mode?: boolean
    search_mode: string
    features: Record<string, boolean>
    instance_id?: string
    schema_version?: string
    runner?: {alive: boolean; status: "idle" | "busy" | "offline"; current_task?: {name:string} }
    storage?: {data_dir:string; database_bytes:number; checkpoint_bytes:number; files_bytes:number; exports_bytes:number; backups_bytes:number; backup_count:number}
    fts_index?: {mode:string; reason?:string}
    optional_capabilities?: OptionalCapabilities
}
export type IndexReport = { mode:string; total:number; pending_repairs:number; reason?:string }
export type Backup = {
    name:string; created_at:string; total_bytes:number; file_count:number; schema_version:string
    pending_tasks:Record<string,number>; restore_command:string; desktop_restore_hint?:string | null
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
        if (response.status === 400) {
            try {
                const err = await response.json()
                if (typeof err?.detail === "string" && err.detail.trim()) throw new Error(err.detail)
            } catch (parsed) {
                if (parsed instanceof Error && parsed.message) throw parsed
            }
        }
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
export const installLocalFfmpeg = (payload?: { download_url?: string; expected_sha256?: string }) =>
    request<{available:boolean; source:string; path?:string; version?:string}>(
        maintenance + "/tools/ffmpeg/install",
        "POST",
        payload && Object.keys(payload).length > 0 ? payload : undefined,
    )
export const removeLocalFfmpeg = () =>
    request<{removed:boolean}>(maintenance + "/tools/ffmpeg", "DELETE")
