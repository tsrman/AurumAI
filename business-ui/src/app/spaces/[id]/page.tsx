"use client";

import { use } from "react";
import { SpaceView } from "@/components/aurum/spaces/SpaceView";

export default function SpacePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <SpaceView key={id} spaceId={id} />;
}
