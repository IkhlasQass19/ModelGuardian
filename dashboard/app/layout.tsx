import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import "@fontsource-variable/dm-sans/wght.css";
import "./styles.css";

export const metadata: Metadata = {
  title: "ModelGuardian · Reliability console",
  description: "Model health, recovery evidence, and controlled release decisions."
};
export const viewport: Viewport = { themeColor: "#1d1d2d" };
export default function Layout({ children }: { children: ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}
