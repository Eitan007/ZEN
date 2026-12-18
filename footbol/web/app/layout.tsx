import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ZEN",
  description: "A quiet record of rule-based football selections.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
