import { QueryClient } from '@tanstack/react-query';

import { ApiError } from './errors';

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 2_000,
        refetchOnWindowFocus: true,
        // 4xx responses are deterministic: retrying only delays the error message.
        retry: (failureCount, error) =>
          failureCount < 2 && (!(error instanceof ApiError) || error.isRetryable),
      },
      mutations: {
        // Do not retry writes by default. Dock retries reuse the original request key.
        retry: false,
      },
    },
  });
}
