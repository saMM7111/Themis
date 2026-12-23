export type Exhibit = { title: string; visible: boolean; rooms: number };

export const MAX_HIGHLIGHTS = 4;

export function listFeatured(exhibits: Exhibit[]): Exhibit[] {
  return exhibits.filter((exhibit) => exhibit.visible).slice(0, MAX_HIGHLIGHTS);
}

export function requiresEscort(exhibit: Exhibit): boolean {
  return exhibit.rooms > 3;
}
