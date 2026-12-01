import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "TradeEngine — Autonomous AI Crypto Trading Engine",
  description: "Zero-trust algorithmic futures trading dashboard powered by a 5-Agent AI Council.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <body className="bg-[#0c0d12] text-slate-100 min-h-screen antialiased">
        {children}
      </body>
    </html>
  );
}
