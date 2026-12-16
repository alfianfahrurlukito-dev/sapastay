import type { Metadata } from "next";
import { Fraunces, Inter, Manrope, Plus_Jakarta_Sans } from "next/font/google";
import "./globals.css";
import { AppShell } from "@/components/app-shell";
import { ToastProvider } from "@/components/toast";
import { LanguageProvider } from "@/lib/i18n";
import { ThemeProvider } from "@/lib/theme";
import { THEME_INIT_SCRIPT } from "@/lib/theme-script";

// Two families, as the stylesheet has always asked for: Inter carries the
// interface text, where it stays legible down to the smallest label, and Manrope
// carries headings and the wordmark. Both are loaded as variable fonts so the
// weight range costs a single file each.
const inter = Inter({ subsets: ["latin"], variable: "--font-inter", display: "swap" });
const manrope = Manrope({ subsets: ["latin"], variable: "--font-manrope", display: "swap" });
// SapaStay brand families, scoped to the agency shell in globals.css so the
// client portal keeps its current typefaces.
const fraunces = Fraunces({ subsets: ["latin"], variable: "--font-fraunces", display: "swap" });
const jakarta = Plus_Jakarta_Sans({ subsets: ["latin"], variable: "--font-jakarta", display: "swap" });

export const metadata: Metadata = {
  title: "SapaStay — AI agents for your agency",
  description: "AI agents for hotels and villas, under your agency's brand.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  // The theme bootstrap is a plain inline script, first thing in <body>, so it
  // runs during HTML parsing before any content paints (next/script's
  // beforeInteractive lands after the first markup in the app router, which is
  // late enough to flash). suppressHydrationWarning: the data-theme attribute
  // it stamps on <html> is meant to differ from the server markup.
  return (
    <html lang="en" suppressHydrationWarning>
      <body className={`${inter.variable} ${manrope.variable} ${fraunces.variable} ${jakarta.variable}`}>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
        <ThemeProvider>
          <LanguageProvider>
            <ToastProvider>
              <AppShell>{children}</AppShell>
            </ToastProvider>
          </LanguageProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
