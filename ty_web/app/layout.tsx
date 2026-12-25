import { CapabilitiesProvider } from "@/components/capabilities";
import { LocalSessionGate } from "@/components/local-session-gate";
import type { Metadata } from "next";
import "katex/dist/katex.min.css";
import "./globals.css";
import { Atkinson_Hyperlegible, Fraunces } from "next/font/google";
import { cn } from "@/lib/utils";

const display = Fraunces({
  subsets: ["latin"],
  variable: "--font-display",
  weight: ["400", "600", "700"],
});
const body = Atkinson_Hyperlegible({
  subsets: ["latin"],
  variable: "--font-body",
  weight: ["400", "700"],
});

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
      className={cn(display.variable, body.variable)}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body
        className={cn("min-h-screen bg-background font-sans antialiased")}
      >
        <LocalSessionGate instance={process.env.APP_PROFILE === "local" ? process.env.LOCAL_INSTANCE_ID || "" : null}>
          <CapabilitiesProvider>{children}</CapabilitiesProvider>
        </LocalSessionGate>
      </body>
    </html>
  );
}
