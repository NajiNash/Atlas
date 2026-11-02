import type { Metadata } from "next";
import { AuthenticatedWorkspace } from "@/components/authenticated-workspace";
export const metadata: Metadata = { title: "Workspace — Atlas" };
export default function WorkspacePage() {
  return <AuthenticatedWorkspace />;
}
