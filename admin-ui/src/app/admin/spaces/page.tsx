"use client";

import { SpacesAdmin } from "@/components/spaces/SpacesAdmin";
import { AdminGate } from "@/components/ui";

export default function AdminSpacesPage() {
  return <AdminGate>{({ canWrite }) => <SpacesAdmin canWrite={canWrite} />}</AdminGate>;
}
