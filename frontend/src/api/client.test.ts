import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { tokenStore, type Tokens } from '@/auth/tokenStore';

import { api } from './client';

vi.mock('@/auth/tokenStore', () => {
  let current: Tokens | null = null;
  return {
    tokenStore: {
      getSnapshot: () => current,
      readCurrent: () => current,
      set: (tokens: Tokens) => { current = tokens; },
      clear: () => { current = null; },
    },
  };
});

const first = { sessionId: 'first-session', access: 'first-access', refresh: 'first-refresh' };
const next = { sessionId: 'next-session', access: 'next-access', refresh: 'next-refresh' };
const profile = '/api/v1/auth/me/';
const unauthorized = () => new Response(null, { status: 401 });
const rotated = () => Response.json({ access: 'rotated-access', refresh: 'rotated-refresh' });
const fetchMock = vi.fn();

beforeEach(() => {
  tokenStore.set(first);
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => vi.unstubAllGlobals());

it('uses a single refresh when concurrent requests reject the same access token', async () => {
  fetchMock.mockImplementation((url: string, { headers }: { headers: Record<string, string> }) => {
    if (url.endsWith('/auth/refresh/')) return Promise.resolve(rotated());
    return Promise.resolve(headers.Authorization === 'Bearer rotated-access'
      ? Response.json({ id: 1 })
      : unauthorized());
  });

  await expect(Promise.all([api.get(profile), api.get(profile)]))
    .resolves.toEqual([{ id: 1 }, { id: 1 }]);
  expect(fetchMock.mock.calls.filter(([url]) => url.endsWith('/auth/refresh/'))).toHaveLength(1);
  expect(tokenStore.getSnapshot()).toEqual({
    sessionId: first.sessionId, access: 'rotated-access', refresh: 'rotated-refresh',
  });
});

it('does not replace a new session or retry a previous write when refresh completes late', async () => {
  let finishRefresh!: (response: Response) => void;
  const refresh = new Promise<Response>((resolve) => { finishRefresh = resolve; });
  fetchMock.mockResolvedValueOnce(unauthorized()).mockReturnValueOnce(refresh);
  const response = api.patch('/api/v1/users/1/', { is_active: false });
  const result = expect(response).rejects.toMatchObject({ status: 401 });

  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  tokenStore.set(next);
  finishRefresh(rotated());

  await result;
  expect(tokenStore.getSnapshot()).toEqual(next);
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it('drops a successful response from a previous session after another user signs in', async () => {
  let finishRequest!: (response: Response) => void;
  fetchMock.mockReturnValueOnce(new Promise<Response>((resolve) => { finishRequest = resolve; }));
  const response = api.get(profile);
  tokenStore.set(next);
  finishRequest(Response.json({ id: 1 }));

  await expect(response).rejects.toMatchObject({ name: 'AbortError' });
  expect(tokenStore.getSnapshot()).toEqual(next);
});

it('clears only the session whose refresh was rejected', async () => {
  fetchMock.mockResolvedValueOnce(unauthorized()).mockResolvedValueOnce(unauthorized());

  await expect(api.get(profile)).rejects.toMatchObject({ status: 401 });
  expect(tokenStore.getSnapshot()).toBeNull();
});
