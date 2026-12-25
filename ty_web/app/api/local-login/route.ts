import { backendApiBase } from "@/lib/server/backend-url"

export async function POST(request: Request) {
    if (process.env.APP_PROFILE !== "local") return new Response(null, {status: 404})
    if (request.headers.get("origin") !== process.env.NEXT_FRONTEND_URL ||
        request.headers.get("host") !== new URL(process.env.NEXT_FRONTEND_URL!).host)
        return new Response(null, {status: 403})
    const response = await fetch(new URL("/auth/jwt/login", backendApiBase()), {
        method: "POST", redirect: "manual", cache: "no-store",
        headers: {"Content-Type":"application/x-www-form-urlencoded"},
        body: await request.text(),
    })
    if (!response.ok) return new Response(null, {status:401})
    return new Response(response.body, {headers:{"Cache-Control":"no-store","Content-Type":"application/json"}})
}
