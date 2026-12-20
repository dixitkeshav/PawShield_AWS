import type { Metadata } from "next";
import Script from "next/script";
import "./globals.css";

export const metadata: Metadata = {
  title: "PawShield AI",
  description: "Winter welfare coordination for community animals.",
};

export default function RootLayout({children}: Readonly<{children: React.ReactNode}>) {
  return <html lang="en"><body>
    <Script src="/config.js" strategy="beforeInteractive" />
    {children}
  </body></html>;
}
