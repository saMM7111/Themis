export type Reservation = { title: string; pickupDays: number };

export function reserveBook(title: string, weekend: boolean): Reservation {
  const pickupDays = weekend ? 3 : 2;
  return { title, pickupDays };
}
