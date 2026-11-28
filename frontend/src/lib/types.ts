// Shapes of the SeatSurge APIs (mirrors the Pydantic response models).

export type Role = "user" | "admin";
export interface User {
  id: string;
  email: string;
  role: Role;
}
export interface SessionResponse {
  user: User;
  csrf_token: string;
}

export type EventCategory = "movie" | "comedy" | "concert" | "sports";
export const EVENT_CATEGORIES: EventCategory[] = ["movie", "comedy", "concert", "sports"];

export interface EventSummary {
  id: string;
  title: string;
  category: EventCategory;
  language: string;
  duration_min: number;
  next_show_at: string;
}
export interface Page<T> {
  items: T[];
  page: number;
  size: number;
  total: number;
}
export interface Venue {
  id: string;
  name: string;
  city: string;
  address: string;
}
export interface VenueWithSeats extends Venue {
  seat_count: number;
  categories: string[];
}
export interface ShowSummary {
  id: string;
  starts_at: string;
  status: "scheduled" | "cancelled";
  price_by_category: Record<string, number>;
  venue: Venue;
}
export interface EventDetail {
  id: string;
  title: string;
  category: EventCategory;
  description: string;
  language: string;
  duration_min: number;
  upcoming_shows: ShowSummary[];
}
export interface Seat {
  id: string;
  section: string;
  row: string;
  number: number;
  category: string;
}
export interface ShowDetail {
  id: string;
  starts_at: string;
  status: "scheduled" | "cancelled";
  price_by_category: Record<string, number>;
  event: { id: string; title: string; category: EventCategory; language: string; duration_min: number };
  venue: Venue;
  seat_count: number;
  seats: Seat[];
}

export interface Availability {
  show_id: string;
  booked: string[];
  held: string[];
}
export interface Hold {
  hold_id: string;
  show_id: string;
  seat_ids: string[];
  expires_at: string;
}
export type BookingStatus = "PENDING_PAYMENT" | "CONFIRMED" | "FAILED" | "EXPIRED";
export interface Booking {
  id: string;
  user_id: string;
  show_id: string;
  status: BookingStatus;
  amount_paise: number;
  seats: { seat_id: string; category: string; label: string; price_paise: number }[];
  ticket: { code: string; qr_payload: string; issued_at: string } | null;
  created_at: string;
  updated_at: string;
}
