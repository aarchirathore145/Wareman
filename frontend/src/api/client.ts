import { tokenStore, type Tokens } from '@/auth/tokenStore';
import { API_BASE_URL } from '@/config';

import { ApiError } from './errors';
import type { TokenRefresh } from './types';

type Method = 'GET' | 'POST' | 'PATCH';
type Query = Record<string, string | number | boolean | null | undefined>;

interface RequestOptions {
  body?: unknown;
  query?: Query;
  signal?: AbortSignal;
  accept?: string;
  /** Send the access token and transparently refresh it on 401 (default: true). */
  auth?: boolean;
}

function buildUrl(path: string, query?: Query): string {
  const url = new URL(`${API_BASE_URL}${path}`);
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== '') url.searchParams.set(key, String(value));
  }
  return url.toString();
}

async function send(method: Method, url: string, options: RequestOptions, accessToken?: string) {
  const headers: Record<string, string> = { Accept: options.accept ?? 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  try {
    return await fetch(url, {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    throw ApiError.network();
  }
}

// --------------------------------------------------------------------------- //
// Token refresh
// --------------------------------------------------------------------------- //
let refreshInFlight: { sessionId: string; result: Promise<string | null> } | undefined;

async function rotateTokens(rejected: Tokens): Promise<string | null> {
  const current = tokenStore.readCurrent();
  if (!current || current.sessionId !== rejected.sessionId) return null;
  if (current.access !== rejected.access) return current.access;

  const response = await send('POST', buildUrl('/api/v1/auth/refresh/'), {
    body: { refresh: current.refresh },
  }).catch(() => null);
  const data = response?.ok ? (await response.json()) as TokenRefresh : null;
  const latest = tokenStore.readCurrent();
  if (!latest || latest.sessionId !== current.sessionId) return null;
  if (latest.refresh !== current.refresh) return latest.access;
  if (!response?.ok) {
    if (response?.status === 401) tokenStore.clear();
    return null;
  }
  if (!data) return null;
  tokenStore.set({ ...current, access: data.access, refresh: data.refresh ?? current.refresh });
  return data.access;
}

function refreshAccessToken(rejected: Tokens): Promise<string | null> {
  if (refreshInFlight?.sessionId === rejected.sessionId) return refreshInFlight.result;

  // Web Locks also coordinate tabs sharing the same rotating refresh credential.
  const rotation = navigator.locks
    ? navigator.locks.request(`wms.refresh.${rejected.sessionId}`, () => rotateTokens(rejected))
    : rotateTokens(rejected);
  const result = Promise.resolve(rotation).finally(() => {
    if (refreshInFlight?.result === result) refreshInFlight = undefined;
  });
  refreshInFlight = { sessionId: rejected.sessionId, result };
  return result;
}

async function request<T>(
  method: Method,
  path: string,
  options: RequestOptions = {},
  decode: (response: Response) => Promise<unknown> = (response) => response.json(),
): Promise<T> {
  const url = buildUrl(path, options.query);
  const useAuth = options.auth ?? true;
  const session = useAuth ? tokenStore.getSnapshot() : null;

  let response = await send(method, url, options, session?.access);

  if (response.status === 401 && session) {
    const renewed = await refreshAccessToken(session);
    if (renewed && tokenStore.getSnapshot()?.sessionId === session.sessionId) {
      response = await send(method, url, options, renewed);
      if (response.status === 401 && tokenStore.readCurrent()?.access === renewed) tokenStore.clear();
    }
  }

  if (!response.ok) throw await ApiError.fromResponse(response);
  const data = response.status === 204 ? undefined : await decode(response);
  if (session && tokenStore.readCurrent()?.sessionId !== session.sessionId) {
    throw new DOMException('The session changed before the request completed.', 'AbortError');
  }
  return data as T;
}

export const api = {
  getCsv: (path: string, options?: Omit<RequestOptions, 'body'>) =>
    request<Blob>('GET', path, { ...options, accept: 'text/csv' }, (response) => response.blob()),
  get: <T>(path: string, options?: Omit<RequestOptions, 'body'>) => request<T>('GET', path, options),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>('POST', path, { ...options, body }),
  patch: <T>(path: string, body: unknown, options?: RequestOptions) =>
    request<T>('PATCH', path, { ...options, body }),
};
