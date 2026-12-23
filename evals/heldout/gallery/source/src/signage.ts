import { listFeatured, requiresEscort } from "./catalog";
import type { Exhibit } from "./catalog";

export const REFRESH_SECONDS = 90;

export function makeSignage(exhibits: Exhibit[]): string[] {
  return listFeatured(exhibits).map((exhibit) =>
    requiresEscort(exhibit) ? `${exhibit.title} — escort required` : exhibit.title,
  );
}

export function fallbackMessage(): string {
  return "Ask the front desk for an exhibit list";
}
