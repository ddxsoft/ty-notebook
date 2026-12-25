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
