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

export const metadata: Metadata = {
  title: "TyWeb - AI 笔记本",
  description: "AI 驱动的笔记本界面",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={cn(display.variable, body.variable)}>
      <body
        className={cn("min-h-screen bg-background font-sans antialiased")}
      >
        {children}
      </body>
    </html>
  );
}
