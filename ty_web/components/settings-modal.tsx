"use client"

import * as React from "react"
import { Check, Languages, Loader2, Palette, PenTool, Plus, X } from "lucide-react"
import { Button } from "@/components/ui/button"
import { ZenKBSpaceSettings } from "@/components/zenkb-space-settings"
import { useCapabilities } from "@/components/capabilities"
import { cn } from "@/lib/utils"
import { THEME_OPTIONS, type AppTheme } from "@/lib/theme"
import {
    getSystemSettings, getSystemRuntime, testLocalSettings, updateLocalSettings,
    checkLocalIndex, rebuildLocalIndex, listLocalBackups, createLocalBackup,
    verifyLocalBackup, deleteLocalBackup, installLocalFfmpeg, removeLocalFfmpeg,
    type SettingsView, type SettingsPatch,
    type SettingValue, type RuntimeView, type IndexReport, type Backup,
} from "@/lib/api/settings"
import {
    getTranslationStatus,
    getWritingStatus,
    type SearchSpace,
    type TranslationStatusResponse,
    type WritingStatusResponse,
} from "@/lib/api"

interface Props {
    open: boolean
    onClose: () => void
    initialTab?: "工作区" | "模型与开关" | "运行与维护"
    searchSpaces: SearchSpace[]
    activeSpaceId: number | null
    onSelectSpace: (id:number) => void
    onCreateSpace: () => void
    activeTheme: AppTheme
    onSelectTheme: (theme:AppTheme) => void
}

export function WorkspaceSettingsModal(props:Props) {
    return props.open ? <SettingsContent {...props} /> : null
}

function SettingsContent({ open:settingsOpen, onClose, initialTab, searchSpaces, activeSpaceId, onSelectSpace, onCreateSpace, activeTheme, onSelectTheme }:Props) {
    const [tab, setTab] = React.useState<string>(initialTab ?? "工作区")
    const [visited, setVisited] = React.useState(initialTab === "模型与开关")
    const {features} = useCapabilities()
    const [translationStatus, setTranslationStatus] =
        React.useState<TranslationStatusResponse | null>(null)
    const [translationLoading, setTranslationLoading] = React.useState(true)
    const [writingStatus, setWritingStatus] =
        React.useState<WritingStatusResponse | null>(null)
    const [writingLoading, setWritingLoading] = React.useState(true)

    React.useEffect(() => {
        if (!settingsOpen) return
        const handleKeyDown = (event: KeyboardEvent) => {
            if (event.key === "Escape") {
                onClose()
            }
        }
        window.addEventListener("keydown", handleKeyDown)
        return () => window.removeEventListener("keydown", handleKeyDown)
    }, [settingsOpen, onClose])

    React.useEffect(() => {
        if (!settingsOpen) return
        let cancelled = false
        void getTranslationStatus()
            .then((status) => {
                if (!cancelled) setTranslationStatus(status)
            })
            .catch(() => {
                if (!cancelled) {
                    setTranslationStatus({
                        enabled: false,
                        ready: false,
                        provider: "",
                        model_name: "",
                        reason: "无法读取翻译引擎状态",
                    })
                }
            })
            .finally(() => {
                if (!cancelled) setTranslationLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [settingsOpen])

    React.useEffect(() => {
        if (!settingsOpen) return
        let cancelled = false
        void getWritingStatus()
            .then((status) => {
                if (!cancelled) setWritingStatus(status)
            })
            .catch(() => {
                if (!cancelled) {
                    setWritingStatus({
                        enabled: false,
                        ai_enabled: false,
                        export_enabled: false,
                        writing_model: "",
                        temperature: 0.4,
                        max_snapshots_per_chapter: 50,
                        export_formats: [],
                    })
                }
            })
            .finally(() => {
                if (!cancelled) setWritingLoading(false)
            })
        return () => {
            cancelled = true
        }
    }, [settingsOpen])


    return <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-3 backdrop-blur-sm" onClick={onClose}>
        <div role="dialog" aria-modal="true" aria-label="工作区与系统设置" onClick={e=>e.stopPropagation()}
            className="flex h-[86dvh] max-h-[850px] w-full max-w-2xl flex-col overflow-hidden rounded-3xl border bg-background shadow-2xl">
            <header className="flex items-center justify-between px-5 pt-4">
                <h2 className="font-display text-xl">工作区与系统设置</h2>
                <Button variant="ghost" size="icon" onClick={onClose} aria-label="关闭设置"><X size={18}/></Button>
            </header>
            <nav className="flex gap-4 border-b px-5 text-sm" aria-label="设置分类">
                {["工作区","模型与开关","运行与维护"].map(name=><button key={name} aria-pressed={tab===name}
                    onClick={()=>{setTab(name); if(name==="模型与开关") setVisited(true)}}
                    className="border-b-2 border-transparent py-3 text-muted-foreground aria-pressed:border-primary aria-pressed:font-semibold aria-pressed:text-primary">{name}</button>)}
            </nav>
            <div hidden={tab!=="工作区"} className="flex-1 space-y-5 overflow-y-auto px-5 py-5 text-sm">
                <section className="space-y-2.5">
                    <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                        <Palette className="h-3.5 w-3.5" />
                        主题显示
                    </h3>
                    <div className="grid gap-2.5 sm:grid-cols-3">
                        {THEME_OPTIONS.map((option) => {
                            const selected = activeTheme === option.id
                            return (
                                <button
                                    key={option.id}
                                    type="button"
                                    aria-pressed={selected}
                                    onClick={() => onSelectTheme(option.id)}
                                    className={cn(
                                        "flex flex-col items-start gap-2 rounded-2xl border p-3 text-left transition",
                                        selected
                                            ? "border-primary bg-primary/10 shadow-sm"
                                            : "border-border/70 bg-card/50 hover:border-primary/40 hover:bg-muted/40",
                                    )}
                                >
                                    <div className="flex w-full items-center justify-between gap-2">
                                        <div
                                            aria-hidden="true"
                                            className="flex items-center gap-1 rounded-full border border-black/10 p-1"
                                            style={{
                                                backgroundColor:
                                                    option.swatches.background,
                                            }}
                                        >
                                            <span
                                                className="h-3 w-3 rounded-full border border-black/10"
                                                style={{
                                                    backgroundColor:
                                                        option.swatches.card,
                                                }}
                                            />
                                            <span
                                                className="h-3 w-3 rounded-full"
                                                style={{
                                                    backgroundColor:
                                                        option.swatches.primary,
                                                }}
                                            />
                                            <span
                                                className="h-3 w-3 rounded-full"
                                                style={{
                                                    backgroundColor:
                                                        option.swatches.accent,
                                                }}
                                            />
                                        </div>
                                        {selected && (
                                            <Check className="h-4 w-4 shrink-0 text-primary" />
                                        )}
                                    </div>
                                    <div>
                                        <p className="text-xs font-semibold text-foreground">
                                            {option.name}
                                        </p>
                                        <p className="mt-0.5 text-[11px] leading-4 text-muted-foreground">
                                            {option.description}
                                        </p>
                                    </div>
                                </button>
                            )
                        })}
                    </div>
                </section>

                <section className="space-y-2.5 border-t border-border/60 pt-4">
                    <div className="flex items-center justify-between gap-2">
                        <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                            知识空间
                        </h3>
                        <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-7 gap-1.5 rounded-full text-xs"
                            onClick={() => {
                                onCreateSpace()
                            }}
                        >
                            <Plus className="h-3.5 w-3.5" />
                            新建空间
                        </Button>
                    </div>
                    {searchSpaces.length === 0 ? (
                        <p className="rounded-2xl border border-dashed border-border/70 bg-card/50 p-3 text-xs text-muted-foreground">
                            暂无可用知识空间。
                        </p>
                    ) : (
                        <div className="space-y-1.5">
                            {searchSpaces.map((space) => {
                                const active =
                                    space.id === activeSpaceId
                                return (
                                    <button
                                        key={space.id}
                                        type="button"
                                        onClick={() => {
                                            onSelectSpace(space.id)
                                        }}
                                        className={cn(
                                            "flex w-full items-center justify-between gap-3 rounded-2xl border px-3.5 py-2.5 text-left transition",
                                            active
                                                ? "border-primary/40 bg-primary/10 text-primary"
                                                : "border-border/70 bg-card/50 text-foreground hover:bg-muted/50",
                                        )}
                                    >
                                        <div className="min-w-0">
                                            <p className="truncate text-sm font-semibold">
                                                {space.name}
                                            </p>
                                            {space.description && (
                                                <p className="truncate text-xs text-muted-foreground">
                                                    {space.description}
                                                </p>
                                            )}
                                        </div>
                                        {active && (
                                            <Check className="h-4 w-4 shrink-0 text-primary" />
                                        )}
                                    </button>
                                )
                            })}
                        </div>
                    )}
                </section>

                <section className="space-y-2.5 border-t border-border/60 pt-4">
                    <h3 className="text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                        ZenKB 集合绑定
                    </h3>
                    <div className="flex items-center justify-between gap-3 rounded-2xl border border-border/70 bg-card/50 px-3.5 py-3">
                        <p className="text-xs text-muted-foreground">
                            配置当前空间检索的 ZenKB 集合范围
                        </p>
                        <ZenKBSpaceSettings
                            searchSpaceId={activeSpaceId}
                        />
                    </div>
                </section>

                <section className="space-y-2.5 border-t border-border/60 pt-4">
                    <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                        <Languages className="h-3.5 w-3.5" />
                        阅读器翻译引擎
                    </h3>
                    <div className="rounded-2xl border border-border/70 bg-card/50 px-3.5 py-3 text-xs">
                        {translationLoading ? (
                            <span className="inline-flex items-center gap-2 text-muted-foreground">
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                正在检查翻译引擎状态…
                            </span>
                        ) : translationStatus?.enabled &&
                          translationStatus?.ready ? (
                            <div className="space-y-1">
                                <p className="font-semibold text-emerald-700 dark:text-emerald-300">
                                    已就绪
                                </p>
                                <p className="text-muted-foreground">
                                    {translationStatus.provider || "默认提供方"} ·{" "}
                                    {translationStatus.model_name || "默认模型"}
                                </p>
                            </div>
                        ) : (
                            <div className="space-y-1">
                                <p className="font-semibold text-amber-700 dark:text-amber-300">
                                    {translationStatus?.enabled
                                        ? "未就绪"
                                        : "未启用"}
                                </p>
                                {translationStatus?.reason && (
                                    <p className="text-muted-foreground">
                                        {translationStatus.reason}
                                    </p>
                                )}
                            </div>
                        )}
                    </div>
                </section>

                <section className="space-y-2.5 border-t border-border/60 pt-4">
                    <h3 className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-[0.14em] text-muted-foreground">
                        <PenTool className="h-3.5 w-3.5" />
                        书籍写作引擎
                    </h3>
                    <div className="rounded-2xl border border-border/70 bg-card/50 px-3.5 py-3 text-xs">
                        {writingLoading ? (
                            <span className="inline-flex items-center gap-2 text-muted-foreground">
                                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                                正在检查写作引擎状态…
                            </span>
                        ) : writingStatus?.enabled ? (
                            <div className="space-y-1">
                                <p className="font-semibold text-emerald-700 dark:text-emerald-300">
                                    已启用
                                </p>
                                <p className="text-muted-foreground">
                                    {writingStatus.writing_model ||
                                        "默认模型"}{" "}
                                    · AI 伴写
                                    {writingStatus.ai_enabled
                                        ? "开启"
                                        : "关闭"}{" "}
                                    · 导出
                                    {writingStatus.export_enabled
                                        ? "开启"
                                        : "关闭"}
                                </p>
                            </div>
                        ) : (
                            <div className="space-y-1">
                                <p className="font-semibold text-amber-700 dark:text-amber-300">
                                    未启用
                                </p>
                                <p className="text-muted-foreground">
                                    WRITING_ENABLED=FALSE
                                    时,/books 将展示降级提示,既有书稿数据保留。
                                </p>
                            </div>
                        )}
                    </div>
                </section>

            </div>
            {visited && <div hidden={tab!=="模型与开关"} className="min-h-0 flex-1"><Models editable={features.settings_editable}/></div>}
            {tab==="运行与维护" && <Runtime allowed={features.maintenance_actions} space={activeSpaceId}/>}
            {tab==="工作区" && <footer className="flex justify-end border-t px-5 py-3"><Button variant="outline" onClick={onClose}>完成</Button></footer>}
        </div>
    </div>
}

const groups: Record<string,string> = {
    llm:"主对话与研究", translation:"翻译引擎", writing:"写作与阅读", agent:"助手能力", zenkb:"ZenKB 知识库", speech:"语音与播客",
}
const labels: Record<string,string> = {
    LLM_PROVIDER:"主模型提供方", LLM_MODEL:"主模型", LLM_BASE_URL:"主服务地址", LLM_API_KEY:"主模型密钥",
    LLM_TEMPERATURE:"主模型温度", LLM_CONTEXT_WINDOW:"上下文长度", LLM_SUMMARY_MODEL:"摘要模型",
    LLM_SUMMARY_TEMPERATURE:"摘要温度", LLM_RESEARCH_MODEL:"研究模型", LLM_RESEARCH_TEMPERATURE:"研究温度",
    ANTHROPIC_MODEL:"Anthropic 模型", ANTHROPIC_BASE_URL:"Anthropic 地址", ANTHROPIC_API_KEY:"Anthropic 密钥",
    TRANSLATION_ENABLED:"开启翻译", TRANSLATION_PROVIDER:"翻译提供方", LLM_TRANSLATION_MODEL:"翻译模型",
    TRANSLATION_BASE_URL:"翻译服务地址", TRANSLATION_TEMPERATURE:"翻译温度", TRANSLATION_API_KEY:"翻译密钥",
    TRANSLATION_MAX_CONCURRENCY:"最大并发数", TRANSLATION_BATCH_MAX_BLOCKS:"每批最大块数",
    DEEPL_API_URL:"DeepL 地址", DEEPL_API_KEY:"DeepL 密钥", READER_ENABLED:"开启阅读器",
    READER_MAX_UPLOAD_MB:"上传上限 (MB)", WRITING_ENABLED:"开启写作", WRITING_AI_ENABLED:"AI 辅助写作",
    WRITING_EXPORT_ENABLED:"允许导出", LLM_WRITING_MODEL:"写作模型", WRITING_BASE_URL:"写作服务地址",
    WRITING_TEMPERATURE:"写作温度", WRITING_MAX_SNAPSHOTS_PER_CHAPTER:"每章快照上限", WRITING_API_KEY:"写作密钥",
    DEEPAGENT_SUBAGENT_ENABLED:"启用子助手", SKILLS_ENABLED:"技能", LONG_TERM_MEMORY_ENABLED:"长期记忆",
    ZENKB_ENABLED:"启用 ZenKB", ZENKB_BASE_URL:"ZenKB 地址", ZENKB_API_TOKEN:"ZenKB 令牌",
    ZENKB_COLLECTION_IDS:"集合 ID（逗号分隔）", ZENKB_SEARCH_DEADLINE_MS:"检索时限 (ms)", ZENKB_ALLOW_DEGRADED:"允许降级",
    TTS_SERVICE:"语音合成服务", TTS_BASE_URL:"语音合成服务地址", TTS_API_KEY:"语音合成密钥", STT_SERVICE:"语音转写服务",
}
const placeholders: Record<string,string> = {
    TTS_SERVICE:"openai/tts-1",
    TTS_BASE_URL:"https://api.openai.com/v1",
}
const providers: Record<string,string[]> = {
    LLM_PROVIDER:["auto","openai_compatible","anthropic"],
    TRANSLATION_PROVIDER:["openai_compatible","deepl","anthropic"],
}
const sources = {override:"本地覆盖",env:"环境配置",default:"默认",unset:"已置空"}
type Draft = {mode:"keep"|"replace"|"clear"|"unset"; value:SettingValue}
const input = "min-w-0 w-full rounded-lg border bg-background px-2.5 py-2 text-sm focus:border-primary"
const card = "rounded-2xl border bg-card/60 p-4 space-y-3"
const action = "rounded-lg border bg-background px-3 py-2 text-xs font-medium hover:bg-muted disabled:opacity-50"
function display(value:SettingValue|undefined) {
    if (typeof value==="boolean") return value ? "已开启" : "已关闭"
    return Array.isArray(value) ? value.join(", ") : String(value ?? "")
}

function Models({editable}:{editable:boolean}) {
    const [data,setData] = React.useState<SettingsView>()
    const [draft,setDraft] = React.useState<Record<string,Draft>>({})
    const [message,setMessage] = React.useState("")
    const [error,setError] = React.useState("")
    const [busy,setBusy] = React.useState(false)
    React.useEffect(()=>{
        let live=true
        getSystemSettings().then(v=>{ if(live) setData(v) }).catch(()=>{ if(live) setError("无法读取配置，请重新打开设置。") })
        return ()=>{live=false}
    },[])
    if(!data) return <p role="status" className="p-5">{error || "正在读取配置…"}</p>
    const write = editable && data.editable && data.profile==="local"
    function change(key:string, value:SettingValue, mode:Draft["mode"]="replace") {
        setDraft(prev=>({...prev,[key]:{value,mode}}))
        setError("")
        setMessage("")
    }
    async function submit(target?:string) {
        if(!write || busy) return
        const patch:SettingsPatch={values:{},secrets:{},unset:[]}
        setError("")
        setMessage("")
        for (const [key,{mode,value}] of Object.entries(draft)) {
            if(mode==="keep") continue
            if(mode==="replace" && value==="") {
                setError("请填写"+(labels[key]??key)+"，或选择回退、置空。")
                return
            }
            if(key.endsWith("_API_KEY") || key.endsWith("_API_TOKEN")) {
                patch.secrets[key]=mode==="replace" ? String(value) : {action:mode}
            } else if(mode==="unset") patch.unset.push(key)
            else if(mode==="clear") patch.values[key]=null
            else if(key==="ZENKB_COLLECTION_IDS") patch.values[key]=String(value).split(/[,，]/).map(x=>x.trim()).filter(Boolean)
            else patch.values[key]=value
        }
        setBusy(true)
        try {
            if(target) {
                const result=await testLocalSettings(target,patch)
                if(result.ok) setMessage(result.detail+" · "+result.latency_ms+" ms")
                else setError(result.detail)
            } else {
                const saved=await updateLocalSettings(patch)
                setData(saved)
                setDraft({})
                setMessage("配置已保存")
            }
        } catch {
            setError(target?"连接测试失败或超时，请检查地址和凭据。":"保存失败，请检查字段及数值范围。草稿已保留。")
        } finally {setBusy(false)}
    }

    return <div className="flex h-full flex-col text-sm">
        <fieldset disabled={busy} className="min-h-0 flex-1 space-y-3 overflow-y-auto p-5">
            {!write && <p className="text-muted-foreground">只读配置，请联系管理员修改。</p>}
            {data.warnings.map(w=><p key={w} className="text-amber-700">{w}</p>)}
            {Object.entries(data.groups).map(([group,fields])=><section key={group} className={card}>
                <div className="flex items-center justify-between gap-2">
                    <h3 className="font-semibold">{groups[group]??group}</h3>
                    {write && ["llm","translation","writing","zenkb"].includes(group) &&
                        <button className={action} onClick={()=>submit(group)}>测试连通性</button>}
                </div>
                {Object.entries(fields).map(([key,field])=>{
                    const secret="configured" in field
                    const mode=draft[key]?.mode ?? "keep"
                    const value=mode==="replace" ? draft[key].value : field.value
                    const title=labels[key]??key
                    const numeric=typeof field.value==="number"
                    const toggle=typeof field.value==="boolean"
                    if(!write) return <div key={key} className="flex justify-between gap-3 text-sm">
                        <span className="text-muted-foreground">{title}</span>
                        <span className="break-all">{secret?(field.configured?"已配置":"未配置"):display(value)||"未设置"}</span>
                    </div>
                    return <div key={key} className="grid items-center gap-2 border-t pt-3 sm:grid-cols-[9rem_1fr_7.5rem]">
                        <label htmlFor={key} title={key}>{title}<span className="block text-xs text-muted-foreground">{field.source && sources[field.source]}</span></label>
                        {toggle ? <input id={key} type="checkbox" className="size-4 accent-primary" checked={mode!=="unset" && Boolean(value)}
                            onChange={e=>change(key,e.target.checked)}/> :
                        providers[key] ? <select className={input} id={key} value={String(value)} onChange={e=>change(key,e.target.value)}>
                            {providers[key].map(v=><option key={v}>{v}</option>)}
                        </select> :
                        <input className={input} id={key} autoComplete={secret?"new-password":"off"} spellCheck={false}
                            type={secret?"password":numeric?"number":"text"} step={numeric?"any":undefined}
                            placeholder={mode==="unset"?"已置空":mode==="clear"?"回退环境配置":field.masked??placeholders[key]??"未设置"}
                            value={mode==="clear"||mode==="unset"?"":display(value)}
                            onChange={e=>change(key,numeric && e.target.value!==""?Number(e.target.value):e.target.value)}/>}
                        <select aria-label={key+" 处理方式"} value={mode} className={input+" text-xs"}
                            onChange={e=>change(key,secret?"":field.value??"",e.target.value as Draft["mode"])}>
                            <option value="keep">保留不改</option>
                            <option value="replace">{secret?"输入新密钥":"修改值"}</option>
                            <option value="clear">回退 .env</option>
                            {!numeric && !providers[key] && <option value="unset">显式置空</option>}
                        </select>
                    </div>
                })}
            </section>)}
        </fieldset>
        <footer className="flex items-center gap-3 border-t px-5 py-3">
            <span className="shrink-0 text-xs text-muted-foreground">版本 {data.revision}</span>
            <span className="flex-1 text-xs" role={error?"alert":"status"}>{error||message}</span>
            {write && <Button disabled={busy} onClick={()=>submit()}>保存配置</Button>}
        </footer>
    </div>
}

function bytes(size:number) {
    const i=Math.min(3, Math.floor(Math.log(Math.max(1,size))/Math.log(1024)))
    return (size/1024**i).toFixed(i?1:0)+" "+["B","KB","MB","GB"][i]
}

function Runtime({allowed,space}:{allowed:boolean;space:number|null}) {
    const [info,setInfo]=React.useState<RuntimeView>()
    const [report,setReport]=React.useState<IndexReport>()
    const [backups,setBackups]=React.useState<Backup[]>([])
    const [busy,setBusy]=React.useState(false)
    const [message,setMessage]=React.useState("")
    const [error,setError]=React.useState("")
    const [all,setAll]=React.useState(false)
    const [showMirror,setShowMirror]=React.useState(false)
    const [mirrorUrl,setMirrorUrl]=React.useState("")
    React.useEffect(()=>{
        let live=true
        async function load() {
            const data=await getSystemRuntime()
            if(!live) return
            setInfo(data)
            if(allowed && data.profile==="local") {
                const result=await listLocalBackups()
                if(live) setBackups(result.backups)
            }
        }
        load().catch(()=>{if(live) setError("无法读取运行信息或备份列表。")})
        return ()=>{live=false}
    },[allowed])
    async function run(fn:()=>Promise<string>) {
        if(busy) return
        setError("")
        setMessage("")
        setBusy(true)
        try { setMessage(await fn()) }
        catch(e) { setError(e instanceof Error ? e.message : "操作失败，请稍后重试。") }
        finally { setBusy(false) }
    }
    function index(rebuild:boolean) {
        const id=all?null:space
        if(rebuild && !window.confirm(id?"确认重建当前空间的索引？":"确认重建全部空间的索引？")) return
        void run(async()=>{
            const value=await (rebuild?rebuildLocalIndex(id):checkLocalIndex(id))
            setReport(value)
            return rebuild?"索引重建完成":"索引检查完成"
        })
    }
    const storage=info?.storage
    const runner=info?.runner
    const caps=info?.optional_capabilities
    const manage=allowed && info?.profile==="local"
    return <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5 text-sm">
        {(error||message||busy) && <p role={error?"alert":"status"} className="sticky top-0 z-10 rounded-lg border bg-background p-3 shadow-sm">{busy?"正在处理，请稍候…":error||message}</p>}
        {info && <section className={card}>
            <div className="flex items-center justify-between">
                <h3 className="font-semibold">{info.profile==="local"?"本地模式":"服务器模式"} · v{info.version}</h3>
                {runner && <span className="rounded-full bg-primary/10 px-3 py-1 text-xs text-primary">执行器 · {{idle:"空闲",busy:"忙碌",offline:"离线"}[runner.status]}</span>}
            </div>
            {runner?.current_task && <p>当前任务 · {runner.current_task.name}</p>}
            <p>检索模式 · {info.search_mode} {info.fts_index?.reason}</p>
            {info.instance_id && <p className="break-all text-xs text-muted-foreground">实例 {info.instance_id} · {info.schema_version}</p>}
            {storage && <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                {Object.entries({"业务库":storage.database_bytes,"检查点":storage.checkpoint_bytes,"附件":storage.files_bytes,"导出":storage.exports_bytes,"备份":storage.backups_bytes}).map(([k,v])=>
                    <div className="rounded-xl bg-muted/60 p-3" key={k}><p className="text-xs text-muted-foreground">{k}</p><strong>{bytes(v)}</strong></div>)}
            </div>}
        </section>}
        {caps && <section className={card}>
            <h3 className="font-semibold">本机可选能力与工具</h3>
            <div className="grid gap-2 text-xs sm:grid-cols-2">
                <div className="rounded-xl bg-muted/60 p-3">
                    <p className="text-muted-foreground">离线 PDF 导出</p>
                    <p className="mt-0.5 font-medium">{caps.pdf_export.available ? `已就绪（${caps.pdf_export.provider ?? "系统浏览器"}）` : "未检测到 Edge / Chrome"}</p>
                </div>
                <div className="rounded-xl bg-muted/60 p-3">
                    <p className="text-muted-foreground">DOCX 导出</p>
                    <p className="mt-0.5 font-medium">{caps.docx_export.available ? "已就绪" : "未安装"}</p>
                </div>
                <div className="rounded-xl bg-muted/60 p-3">
                    <p className="text-muted-foreground">播客语音合成（TTS）</p>
                    <p className="mt-0.5 font-medium">{caps.tts.ready ? `已就绪 · 输出 ${caps.tts.output_format.toUpperCase()}` : "未配置云端 TTS"}</p>
                </div>
                <div className="rounded-xl bg-muted/60 p-3">
                    <p className="text-muted-foreground">本地重型 ML 扩展</p>
                    <p className="mt-0.5 font-medium">{caps.local_ml.available ? "已安装" : "轻量核心模式（未安装）"}</p>
                </div>
            </div>
            <div className="space-y-2 border-t pt-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <p className="font-medium">FFmpeg 音频工具</p>
                        <p className="text-xs text-muted-foreground">
                            {caps.ffmpeg.available
                                ? (caps.ffmpeg.source === "data_dir" ? "已安装（数据目录托管，播客自动压缩 MP3）" : "已检测到系统 FFmpeg（播客自动压缩 MP3）")
                                : "未安装（云端 TTS 播客仍可直接无损输出 WAV）"}
                        </p>
                    </div>
                    {manage && (
                        caps.ffmpeg.source === "data_dir" ? (
                            <button className={action+" text-destructive"} disabled={busy} onClick={()=>{
                                if(window.confirm("移除数据目录中的托管 FFmpeg？移除后播客将回退为 WAV 输出。")) void run(async()=>{
                                    await removeLocalFfmpeg()
                                    setInfo(await getSystemRuntime())
                                    return "已移除托管 FFmpeg"
                                })
                            }}>移除托管 FFmpeg</button>
                        ) : !caps.ffmpeg.available ? (
                            <div className="flex items-center gap-2">
                                <button type="button" className={action} disabled={busy} onClick={()=>setShowMirror(v=>!v)}>自定义镜像地址</button>
                                <button type="button" className={action} disabled={busy} onClick={()=>void run(async()=>{
                                    const trimmed=mirrorUrl.trim()
                                    await installLocalFfmpeg(trimmed ? {download_url:trimmed} : undefined)
                                    setInfo(await getSystemRuntime())
                                    setMirrorUrl("")
                                    setShowMirror(false)
                                    return "FFmpeg 已下载并校验就绪"
                                })}>一键下载 FFmpeg</button>
                            </div>
                        ) : null
                    )}
                </div>
                {manage && !caps.ffmpeg.available && showMirror && (
                    <input
                        aria-label="FFmpeg 自定义下载地址"
                        className={input}
                        placeholder="可选：输入 https:// 镜像地址（留空使用官方默认源）"
                        value={mirrorUrl}
                        onChange={e=>setMirrorUrl(e.target.value)}
                    />
                )}
            </div>
        </section>}
        {manage && <fieldset disabled={busy} className="space-y-4">
            <section className={card}>
                <h3 className="font-semibold">全文索引</h3>
                <div className="flex flex-wrap items-center gap-2">
                    <select aria-label="索引范围" className="mr-auto rounded-lg border bg-background px-2 py-2" value={all||!space?"all":"current"} onChange={e=>{setAll(e.target.value==="all");setReport(undefined)}}>
                        {space && <option value="current">当前空间</option>}<option value="all">全部空间</option>
                    </select>
                    <button className={action} onClick={()=>index(false)}>检查索引</button>
                    <button className={action} onClick={()=>index(true)}>重建索引</button>
                </div>
                {report && <p>{report.mode} · 文档 {report.total} · 待修复 {report.pending_repairs} {report.reason}</p>}
            </section>
            <section className={card}>
                <div className="flex items-center justify-between">
                    <h3 className="font-semibold">本地备份 · {backups.length}</h3>
                    <Button onClick={()=>run(async()=>{
                        const item=await createLocalBackup()
                        setBackups(old=>[item,...old.filter(b=>b.name!==item.name)])
                        setInfo(await getSystemRuntime())
                        return "已创建并校验备份"
                    })}>创建备份</Button>
                </div>
                <p className="text-xs leading-5 text-muted-foreground">
                    {info?.desktop_mode
                        ? "备份不包含本地密钥和模型配置。如需恢复，请在系统托盘菜单选择「从备份恢复…」并指向目标备份目录。"
                        : "备份不包含本地密钥和模型配置。恢复前请停止实例，在项目根目录执行复制的命令。恢复会创建新目录，快照后的修改不会自动合并。"}
                </p>
                {backups.map(b=><div className="space-y-2 border-t pt-3" key={b.name}>
                    <p className="break-all font-medium">{b.name} · {bytes(b.total_bytes)}</p>
                    <p className="text-xs text-muted-foreground">{b.created_at && new Date(b.created_at).toLocaleString()} · {b.file_count} 个文件 · {b.schema_version}
                        {Object.values(b.pending_tasks).some(n=>n>0)?" · 含未决任务":""}</p>
                    {info?.desktop_mode && (
                        <p className="text-xs text-muted-foreground">
                            {b.desktop_restore_hint ?? "可在桌面托盘菜单点击「从备份恢复…」，并选择此备份目录完成一键恢复。"}
                        </p>
                    )}
                    <div className="flex flex-wrap gap-2">
                        <button className={action} onClick={()=>run(async()=> (await verifyLocalBackup(b.name)).detail)}>校验</button>
                        {!info?.desktop_mode && (
                            <button className={action} onClick={()=>run(async()=>{await navigator.clipboard.writeText(b.restore_command);return "已复制恢复命令"})}>复制恢复命令</button>
                        )}
                        <button className={action+" ml-auto text-destructive"} onClick={()=>{
                            if(window.confirm("永久删除备份 "+b.name+"？此操作无法撤销。")) void run(async()=>{
                                await deleteLocalBackup(b.name)
                                setBackups(old=>old.filter(x=>x.name!==b.name))
                                setInfo(await getSystemRuntime())
                                return "已删除备份"
                            })
                        }}>删除</button>
                    </div>
                </div>)}
            </section>
        </fieldset>}
    </div>
}
