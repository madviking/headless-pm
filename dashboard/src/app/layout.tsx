import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "@/lib/providers";
import { LegacyAccess } from "@/components/layout/legacy-access";
import { localLegacyReadConfig } from "@/legacy/local-read-config";

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: "Headless PM Dashboard",
  description: "Real-time project management dashboard for LLM agents",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="font-sans" suppressHydrationWarning>
        {process.env.DASHBOARD_MODE === 'v2' ? children : (
          <LegacyAccess tryLocalReads={Boolean(localLegacyReadConfig())}>
            <Providers>{children}</Providers>
          </LegacyAccess>
        )}
      </body>
    </html>
  );
}
