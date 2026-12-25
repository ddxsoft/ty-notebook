import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, it, expect, vi } from "vitest"
import { WorkspaceSettingsModal } from "@/components/settings-modal"

const capabilities = vi.hoisted(() => ({ features: {settings_editable:true, maintenance_actions:true} }))
vi.mock("@/components/capabilities", () => ({useCapabilities:()=>capabilities}))
vi.mock("@/components/zenkb-space-settings", () => ({ZenKBSpaceSettings:()=>null}))
afterEach(()=>{ vi.unstubAllGlobals(); vi.restoreAllMocks() })

function setup(editable:boolean) {
    capabilities.features={settings_editable:editable,maintenance_actions:editable}
    const profile=editable?"local":"server"
    let saves=0
    const backup={name:"backup-20261225-000000",restore_command:"restore.ps1 -BackupDir test",total_bytes:100,pending_tasks:{}}
    const calls=vi.fn(async (url:string,init?:RequestInit)=>{
        if(url.endsWith("/settings/test")) throw new Error("timeout")
        if(url.endsWith("/settings")){
            if(init?.method==="PUT" && ++saves===1) return new Response(null,{status:422})
            return Response.json({profile,editable,revision:1+saves,warnings:[],groups:{
                llm:{LLM_MODEL:{value:"alpha"},LLM_API_KEY:{configured:true,masked:editable?"sk-****1234":undefined},LLM_PROVIDER:{value:"auto"}},
                translation:{TRANSLATION_ENABLED:{value:true}},writing:{},agent:{},zenkb:{},speech:{}
            }})
        }
        if(url.endsWith("/runtime")) return Response.json({profile,version:"0.6.0",search_mode:"fts",runner:editable?{status:"idle"}:undefined})
        if(url.endsWith("/backups")) return Response.json(init?.method==="POST"?backup:{backups:[backup]})
        if(url.endsWith("/verify")) return Response.json({ok:true,detail:"备份校验通过"})
        if(url.includes("index-")) return Response.json({mode:"fts",pending_repairs:0,total:4})
        return Response.json({enabled:false})
    })
    vi.stubGlobal("fetch",calls)
    render(<WorkspaceSettingsModal open onClose={vi.fn()} searchSpaces={[]} activeSpaceId={1} onSelectSpace={vi.fn()} onCreateSpace={vi.fn()} activeTheme="paper" onSelectTheme={vi.fn()}/>)
    fireEvent.click(screen.getByText("模型与开关"))
    return calls
}

it("keeps drafts on errors and sends only changed settings",async()=>{
    const calls=setup(true)
    const key=await screen.findByPlaceholderText("sk-****1234")
    fireEvent.change(key,{target:{value:"private-draft"}})
    fireEvent.change(screen.getByDisplayValue("alpha"),{target:{value:"beta"}})
    fireEvent.click(screen.getAllByText("测试连通性")[0])
    await screen.findByRole("alert")
    expect(key).toHaveValue("private-draft")
    fireEvent.click(screen.getByText("保存配置"))
    await waitFor(()=>expect(screen.getByText("保存配置")).toBeEnabled())
    expect(key).toHaveValue("private-draft")
    fireEvent.click(screen.getByText("保存配置"))
    await screen.findByText(/版本 3/)
    const writes=calls.mock.calls.filter(([,i])=>i?.method==="PUT")
    expect(JSON.parse(String(writes[1][1]?.body))).toMatchObject({values:{LLM_MODEL:"beta"},secrets:{LLM_API_KEY:"private-draft"}})
    expect(JSON.stringify([localStorage,sessionStorage])).not.toContain("private-draft")
    fireEvent.change(screen.getByLabelText("LLM_API_KEY 处理方式"),{target:{value:"unset"}})
    fireEvent.click(screen.getByText("保存配置"))
    await screen.findByText(/版本 4/)
    expect(JSON.parse(String(calls.mock.calls.at(-1)?.[1]?.body)).secrets.LLM_API_KEY).toEqual({action:"unset"})
})

it("checks and rebuilds the index, creates, verifies and copies a restore command",async()=>{
    const calls=setup(true)
    vi.spyOn(window,"confirm").mockReturnValue(true)
    const writeText=vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator,"clipboard",{value:{writeText},configurable:true})
    fireEvent.click(screen.getByText("运行与维护"))
    fireEvent.click(await screen.findByText("检查索引"))
    await screen.findByText(/待修复 0/)
    for(const label of ["重建索引","创建备份","校验","复制恢复命令"]){
        await waitFor(()=>expect(screen.getByText(label)).toBeEnabled())
        fireEvent.click(screen.getByText(label))
    }
    await waitFor(()=>expect(writeText).toHaveBeenCalledWith("restore.ps1 -BackupDir test"))
    expect(calls.mock.calls.some(([url])=>url.endsWith("index-rebuild"))).toBe(true)
    expect(calls.mock.calls.some(([url])=>url.endsWith("/verify"))).toBe(true)
})

it("keeps Server read-only",async()=>{
    const calls=setup(false)
    await screen.findByText("alpha")
    expect(screen.queryByText("保存配置")).toBeNull()
    expect(screen.queryByText("测试连通性")).toBeNull()
    fireEvent.click(screen.getByText("运行与维护"))
    await screen.findByText(/0.6.0/)
    expect(screen.queryByText("创建备份")).toBeNull()
    expect(screen.queryByText("重建索引")).toBeNull()
    expect(calls.mock.calls.some(([url])=>url.includes("/local/"))).toBe(false)
})

it("renders speech cloud TTS fields and sends TTS_API_KEY secret patch cleanly",async()=>{
    capabilities.features={settings_editable:true,maintenance_actions:true}
    let rev=1
    const calls=vi.fn(async (url:string,init?:RequestInit)=>{
        if(url.endsWith("/settings")){
            if(init?.method==="PUT") rev+=1
            return Response.json({profile:"local",editable:true,revision:rev,warnings:[],groups:{
                llm:{},translation:{},writing:{},agent:{},zenkb:{},
                speech:{
                    TTS_SERVICE:{value:"openai/tts-1",source:"default"},
                    TTS_BASE_URL:{value:"https://api.openai.com/v1",source:"default"},
                    TTS_API_KEY:{configured:false,masked:null,source:"default"},
                    STT_SERVICE:{value:"",source:"default"},
                },
            }})
        }
        return Response.json({enabled:false})
    })
    vi.stubGlobal("fetch",calls)
    render(<WorkspaceSettingsModal open initialTab="模型与开关" onClose={vi.fn()} searchSpaces={[]} activeSpaceId={1} onSelectSpace={vi.fn()} onCreateSpace={vi.fn()} activeTheme="paper" onSelectTheme={vi.fn()}/>)
    const baseUrl=await screen.findByLabelText(/语音合成服务地址/)
    const apiKey=screen.getByLabelText(/语音合成密钥/)
    fireEvent.change(baseUrl,{target:{value:"https://tts.example.com/v1"}})
    fireEvent.change(apiKey,{target:{value:"sk-tts-live-secret"}})
    fireEvent.click(screen.getByText("保存配置"))
    await screen.findByText(/版本 2/)
    const putCall=calls.mock.calls.find(([,i])=>i?.method==="PUT")
    expect(JSON.parse(String(putCall?.[1]?.body))).toMatchObject({
        values:{TTS_BASE_URL:"https://tts.example.com/v1"},
        secrets:{TTS_API_KEY:"sk-tts-live-secret"},
    })
})

it("renders optional capabilities card, installs and removes managed FFmpeg, and shows desktop restore hint",async()=>{
    capabilities.features={settings_editable:true,maintenance_actions:true}
    let ffmpegInstalled=false
    const backup={
        name:"backup-20261225-000000",
        created_at:"2026-12-25T00:00:00Z",
        file_count:2,
        schema_version:"0006_reader_annotations",
        restore_command:"restore.ps1 -BackupDir test",
        desktop_restore_hint:"可在桌面托盘菜单点击「从备份恢复…」，并选择此备份目录完成一键恢复。",
        total_bytes:100,
        pending_tasks:{},
    }
    const calls=vi.fn(async (url:string,init?:RequestInit)=>{
        if(url.endsWith("/tools/ffmpeg/install") && init?.method==="POST"){
            ffmpegInstalled=true
            return Response.json({available:true,source:"data_dir",version:"ffmpeg version 7.1"})
        }
        if(url.endsWith("/tools/ffmpeg") && init?.method==="DELETE"){
            ffmpegInstalled=false
            return Response.json({removed:true})
        }
        if(url.endsWith("/runtime")){
            return Response.json({
                profile:"local",
                version:"0.8.0",
                desktop_mode:true,
                search_mode:"fts",
                features:{},
                runner:{alive:true,status:"idle"},
                optional_capabilities:{
                    pdf_export:{available:true,provider:"edge"},
                    docx_export:{available:true},
                    ffmpeg:{available:ffmpegInstalled,source:ffmpegInstalled?"data_dir":"none",managed:ffmpegInstalled},
                    tts:{service:"openai/tts-1",mode:"cloud",ready:true,output_format:ffmpegInstalled?"mp3":"wav"},
                    local_ml:{available:false},
                },
            })
        }
        if(url.endsWith("/backups")) return Response.json({backups:[backup]})
        return Response.json({enabled:false})
    })
    vi.stubGlobal("fetch",calls)
    vi.spyOn(window,"confirm").mockReturnValue(true)

    render(<WorkspaceSettingsModal open initialTab="运行与维护" onClose={vi.fn()} searchSpaces={[]} activeSpaceId={1} onSelectSpace={vi.fn()} onCreateSpace={vi.fn()} activeTheme="paper" onSelectTheme={vi.fn()}/>)
    await screen.findByText(/本机可选能力与工具/)
    expect(screen.queryByText("复制恢复命令")).toBeNull()
    expect(screen.getByText(/完成一键恢复/)).toBeInTheDocument()

    fireEvent.click(screen.getByText("自定义镜像地址"))
    fireEvent.change(screen.getByLabelText("FFmpeg 自定义下载地址"),{target:{value:"https://mirror.example.com/ffmpeg.zip"}})
    fireEvent.click(screen.getByText("一键下载 FFmpeg"))

    await screen.findByText("移除托管 FFmpeg")
    const installCall=calls.mock.calls.find(([u,i])=>u.endsWith("/tools/ffmpeg/install") && i?.method==="POST")
    expect(JSON.parse(String(installCall?.[1]?.body))).toEqual({download_url:"https://mirror.example.com/ffmpeg.zip"})

    fireEvent.click(screen.getByText("移除托管 FFmpeg"))
    await screen.findByText("一键下载 FFmpeg")
})
