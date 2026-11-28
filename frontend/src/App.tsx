import { lazy, Suspense } from "react";
import { BrowserRouter, Link, Route, Routes } from "react-router";
import { Layout, PageTitle, RequireAuth } from "@/components/Layout";
import { Spinner } from "@/components/ui/feedback";
import { LoginPage, SignupPage } from "@/pages/AuthPages";
import { BookingPage, CheckoutPage, MyBookingsPage, ShowPage } from "@/pages/BookingPages";
import { EventPage, EventsPage } from "@/pages/EventPages";

// Admin forms are only for admins: keep them out of the main bundle.
const AdminPage = lazy(() => import("@/pages/AdminPage").then((m) => ({ default: m.AdminPage })));

function NotFound() {
  return (
    <div className="py-16 text-center">
      <PageTitle title="Page not found" />
      <Link to="/" className="text-primary hover:underline">
        Back to events
      </Link>
    </div>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<EventsPage />} />
        <Route path="events/:eventId" element={<EventPage />} />
        <Route path="shows/:showId" element={<ShowPage />} />
        <Route path="login" element={<LoginPage />} />
        <Route path="signup" element={<SignupPage />} />
        <Route
          path="checkout/:holdId"
          element={
            <RequireAuth>
              <CheckoutPage />
            </RequireAuth>
          }
        />
        <Route
          path="bookings"
          element={
            <RequireAuth>
              <MyBookingsPage />
            </RequireAuth>
          }
        />
        <Route
          path="bookings/:bookingId"
          element={
            <RequireAuth>
              <BookingPage />
            </RequireAuth>
          }
        />
        <Route
          path="admin"
          element={
            <RequireAuth role="admin">
              <Suspense fallback={<Spinner />}>
                <AdminPage />
              </Suspense>
            </RequireAuth>
          }
        />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}
