export type AppTheme = "paper" | "celadon" | "ink"

export const THEME_STORAGE_KEY = "ty:app-theme"
export const DEFAULT_THEME: AppTheme = "paper"

export interface ThemeOption {
    id: AppTheme
    name: string
    description: string
    swatches: {
        background: string
        card: string
        primary: string
        accent: string
    }
}

export const THEME_OPTIONS: ThemeOption[] = [
    {
        id: "paper",
        name: "宣纸暖白",
        description: "温润纸感与黛绿点缀，适合日常阅读与写作",
        swatches: {
            background: "#f5efe6",
            card: "#fff9f2",
            primary: "#0e6b65",
            accent: "#f0d3a6",
        },
    },
    {
        id: "celadon",
        name: "青瓷护眼",
        description: "低眩光淡青底色，柔和护眼适合长文精读",
        swatches: {
            background: "#eaf2ec",
            card: "#f7fbf8",
            primary: "#1a6859",
            accent: "#cce4d4",
        },
    },
    {
        id: "ink",
        name: "墨玉深色",
        description: "深沉暖墨与玉青高光，夜间专注不刺眼",
        swatches: {
            background: "#161412",
            card: "#1f1c18",
            primary: "#8ed0c8",
            accent: "#3d3124",
        },
    },
]

export function isAppTheme(value: string | null | undefined): value is AppTheme {
    return value === "paper" || value === "celadon" || value === "ink"
}

export function getStoredTheme(): AppTheme {
    if (typeof window === "undefined") return DEFAULT_THEME
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY)
    return isAppTheme(saved) ? saved : DEFAULT_THEME
}

export function applyTheme(theme: AppTheme): void {
    if (typeof document !== "undefined") {
        const root = document.documentElement
        root.dataset.theme = theme
        root.classList.toggle("dark", theme === "ink")
        root.style.colorScheme = theme === "ink" ? "dark" : "light"
    }
    if (typeof window !== "undefined") {
        window.localStorage.setItem(THEME_STORAGE_KEY, theme)
    }
}
