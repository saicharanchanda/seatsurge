import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, use, type ReactNode } from "react";
import { ApiError, api, setCsrfToken } from "@/lib/api";
import type { SessionResponse, User } from "@/lib/types";

interface AuthState {
  user: User | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);
export const ME_KEY = ["me"] as const;

async function fetchMe(): Promise<SessionResponse | null> {
  try {
    return await api<SessionResponse>("GET", "/auth/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return null;
    throw err;
  }
}

/** The session lives in an HttpOnly cookie; /me says who we are and hands back the CSRF token. */
export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const me = useQuery({ queryKey: ME_KEY, queryFn: fetchMe, staleTime: 5 * 60_000, retry: 1 });
  setCsrfToken(me.data?.csrf_token ?? null);

  const loginMutation = useMutation({
    mutationFn: (body: { email: string; password: string }) =>
      api<SessionResponse>("POST", "/auth/login", { body }),
    onSuccess: (session) => {
      setCsrfToken(session.csrf_token);
      queryClient.setQueryData(ME_KEY, session);
    },
  });

  const value: AuthState = {
    user: me.data?.user ?? null,
    loading: me.isPending,
    login: async (email, password) => (await loginMutation.mutateAsync({ email, password })).user,
    logout: async () => {
      try {
        await api<undefined>("POST", "/auth/logout");
      } finally {
        setCsrfToken(null);
        queryClient.setQueryData(ME_KEY, null);
        queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" });
      }
    },
  };
  return <AuthContext value={value}>{children}</AuthContext>;
}

export function useAuth(): AuthState {
  const ctx = use(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
