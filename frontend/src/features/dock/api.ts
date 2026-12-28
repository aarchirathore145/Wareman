import { useQuery } from '@tanstack/react-query';

import { api } from '@/api/client';
import type { components, paths } from '@/api/schema.gen';
import { LIVE_POLL_INTERVAL_MS } from '@/config';

type Schemas = components['schemas'];
export type Queue = paths['/api/v1/dock/queues/']['get']['parameters']['query']['queue'];
export type QueuePallet = Schemas['QueuePallet'];
const dockKey = ['dock-queues'] as const;

export function useDockQueue(queue: Queue, enabled = true) {
  return useQuery({
    queryKey: [...dockKey, queue],
    queryFn: ({ signal }) => api.get<QueuePallet[]>('/api/v1/dock/queues/', { signal, query: { queue } }),
    enabled,
    refetchInterval: LIVE_POLL_INTERVAL_MS,
  });
}
