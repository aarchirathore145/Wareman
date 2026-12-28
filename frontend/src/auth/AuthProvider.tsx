import { useQuery, useQueryClient } from '@tanstack/react-query';
import { notifications } from '@mantine/notifications';
import { type PropsWithChildren, useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from 'react';

import { api } from '@/api/client';
import { errorMessage } from '@/api/errors';
import { queryKeys } from '@/api/queryKeys';
import { waitForServer } from '@/api/serverWake';
import type { Capability, CurrentUser, LoginRequest, TokenPairResponse } from '@/api/types';

import { AuthContext, type AuthContextValue, type AuthStatus } from './context';
import { tokenStore } from './tokenStore';

export function AuthProvider({ children }: PropsWithChildren) {
  const queryClient = useQueryClient();
  const tokens = useSyncExternalStore(tokenStore.subscribe, tokenStore.getSnapshot);
  const isLoggedIn = tokens !== null;
  const sessionId = tokens?.sessionId;
  const previousSession = useRef(sessionId);

  const me = useQuery({
    queryKey: [...queryKeys.me, sessionId],
    queryFn: async ({ signal }) => {
      // Restoring a saved session (e.g. the next morning): let a sleeping server start first.
      if (!queryClient.getQueryData([...queryKeys.me, sessionId])) await waitForServer();
      return api.get<CurrentUser>('/api/v1/auth/me/', { signal });
    },
    enabled: isLoggedIn,
    staleTime: 30_000,
    // Picks up role changes or deactivation made by an admin in another session.
    refetchInterval: 30_000,
    refetchOnWindowFocus: 'always',
  });

  // The session ended (logout here or in another tab, or revoked tokens):
  // drop every cached response so the next user never sees stale data.
  useEffect(() => {
    if (previousSession.current && previousSession.current !== sessionId) {
      const currentProfileKey = [...queryKeys.me, sessionId];
      queryClient.removeQueries({
        predicate: ({ queryKey }) =>
          queryKey.length !== currentProfileKey.length ||
          !currentProfileKey.every((part, index) => queryKey[index] === part),
      });
    }
    previousSession.current = sessionId;
  }, [sessionId, queryClient]);

  const login = useCallback(
    async (credentials: LoginRequest) => {
      const data = await api.post<TokenPairResponse>('/api/v1/auth/login/', credentials, {
        auth: false,
      });
      // Seed the cache first so the app renders immediately, without a /me round trip.
      queryClient.setQueryData([...queryKeys.me, data.session_id], data.user);
      tokenStore.set({ access: data.access, refresh: data.refresh, sessionId: data.session_id });
      return data.user;
    },
    [queryClient],
  );

  const logout = useCallback(async () => {
    const session = tokenStore.readCurrent();
    if (!session) return;
    try {
      await api.post('/api/v1/auth/logout/', { refresh: session.refresh }, { auth: false });
      if (tokenStore.readCurrent()?.sessionId === session.sessionId) tokenStore.clear();
    } catch (error) {
      notifications.show({ color: 'red', title: 'Could not sign out', message: errorMessage(error) });
    }
  }, []);

  const user = isLoggedIn ? (me.data ?? null) : null;
  const status: AuthStatus = !isLoggedIn
    ? 'anonymous'
    : user
      ? 'authenticated'
      : me.isError
        ? 'error'
        : 'loading';

  const can = useCallback(
    (capability: Capability) => user?.capabilities.includes(capability) ?? false,
    [user],
  );

  const { refetch } = me;
  const value = useMemo<AuthContextValue>(
    () => ({ status, user, can, login, logout, retry: () => void refetch() }),
    [status, user, can, login, logout, refetch],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
