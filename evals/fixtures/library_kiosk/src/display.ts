import { reserveBook } from "./reservations";

export function pickupMessage(title: string, weekend: boolean): string {
  const booking = reserveBook(title, weekend);
  return `Pick up ${booking.title} within ${booking.pickupDays} days.`;
}
