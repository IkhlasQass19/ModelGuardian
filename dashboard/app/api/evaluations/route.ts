import { upstream } from "@/lib/upstream";

export const dynamic = "force-dynamic";
export function GET() { return upstream("/v1/rag/evaluations"); }
