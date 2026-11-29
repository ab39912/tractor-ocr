import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Tractor Support Assistant",
  description: "Answers from Mahindra tractor operator manuals, with page references.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
