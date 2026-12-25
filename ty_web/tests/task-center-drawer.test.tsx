import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"
import { TaskCenterDrawer } from "@/components/task-center-drawer"

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

function setup() {
    const items = ["translation","writing","reader_parse","document_import","document_reindex","podcast"].map((domain,i)=>({
        id:domain+":"+i,domain,title:"任务"+i, status:i===0?"pending_reconcile":i===1?"failed":"queued",
        queue_position:i>=2?i-1:null,can_retry_paid:i===0,can_dismiss:i===0,is_paid:i===0,
        action_ref:{job_id:7},target_href:"/reader/9"
    }))
    const fetcher=vi.fn(async (_url:string,init?:RequestInit)=>Response.json(init?.method==="POST"?{}:{items,profile:"local",summary:{running:0,queued:4,pending_reconcile:1,failed_recent:1}}))
    vi.stubGlobal("fetch",fetcher)
    render(<TaskCenterDrawer open onClose={()=>{}} activeSpaceId={4} onTasksUpdated={()=>{}}/>)
    return ()=>fetcher.mock.calls.filter(([,init])=>init?.method==="POST")
}

it("shows queue, links and filters all six domains",async()=>{
    setup()
    await screen.findByText("任务5")
    expect(screen.getAllByRole("link")).toHaveLength(6)
    expect(screen.getByText("排队第 1 位")).toBeTruthy()
    fireEvent.click(screen.getByRole("button",{name:"失败"}))
    expect(screen.queryByText("任务0")).toBeNull()
    expect(screen.getByText("任务1")).toBeTruthy()
    fireEvent.click(screen.getByRole("button",{name:"全部"}))
    fireEvent.change(screen.getByRole("combobox"),{target:{value:"translation"}})
    expect(screen.getByRole("link").getAttribute("href")).toBe("/reader/9")
})

it.each(["核对后重试","放弃核对"])("requires confirmation for %s",async label=>{
    const posts=setup()
    const confirm=vi.spyOn(window,"confirm").mockReturnValueOnce(false).mockReturnValueOnce(true)
    const button=await screen.findByRole("button",{name:label})
    fireEvent.click(button)
    expect(confirm).toHaveBeenCalledOnce()
    expect(posts()).toHaveLength(0)
    fireEvent.click(button)
    await waitFor(()=>expect(posts()).toHaveLength(1))
    if(label==="核对后重试") expect(posts()[0][0]).toBe("/api/backend/reader/translate-jobs/7/retry?confirm_duplicate_cost=true")
    else {
        expect(posts()[0][0]).toBe("/api/backend/tasks/translation/7/dismiss")
        expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({confirm_abandon:true})
    }
})
