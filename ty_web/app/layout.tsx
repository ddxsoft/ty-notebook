import { CapabilitiesProvider } from "@/components/capabilities";
import { LocalSessionGate } from "@/components/local-session-gate";
import type { Metadata } from "next";
import "katex/dist/katex.min.css";
import "./globals.css";
export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "TyWeb - AI 笔记本",
  description: "AI 驱动的笔记本界面",
};

const THEME_INIT_SCRIPT = `(function(){try{var t=localStorage.getItem("ty:app-theme");if(t!=="paper"&&t!=="celadon"&&t!=="ink"){t="paper";}var r=document.documentElement;r.dataset.theme=t;r.classList.toggle("dark",t==="ink");r.style.colorScheme=t==="ink"?"dark":"light";}catch(e){}})();`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="zh-CN"
      data-theme="paper"
      suppressHydrationWarning
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body
        className="min-h-screen bg-background font-sans antialiased"
      >
        <LocalSessionGate instance={process.env.APP_PROFILE === "local" ? process.env.LOCAL_INSTANCE_ID || "" : null}>
          <CapabilitiesProvider>{children}</CapabilitiesProvider>
        </LocalSessionGate>
      </body>
    </html>
  );
}
