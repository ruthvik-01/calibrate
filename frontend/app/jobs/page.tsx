import { Jobs } from "@/components/jobs";

export default async function JobsPage({
  searchParams,
}: {
  searchParams: Promise<{ tab?: string }>;
}) {
  const { tab } = await searchParams;
  // Only the one tab the detail page redirects to is honoured; anything else
  // falls back to the full inventory.
  return <Jobs initialTab={tab === "matches" ? "matches" : "all"} />;
}
