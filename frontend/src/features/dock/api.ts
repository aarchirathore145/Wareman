import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/api/client';
import { ApiError } from '@/api/errors';
import type { components, paths } from '@/api/schema.gen';
import { LIVE_POLL_INTERVAL_MS } from '@/config';

type Schemas = components['schemas'];
export type Queue = paths['/api/v1/dock/queues/']['get']['parameters']['query']['queue'];
export type QueuePallet = Schemas['QueuePallet'];
export type StockResult = Schemas['StockResult'];

export type DockCommand =
  | { path: 'drafts'; data: Omit<Schemas['RegisterDraftRequest'], 'request_key'> }
  | { path: 'draft-lines'; data: Omit<Schemas['EditDraftLineRequest'], 'request_key'> }
  | { path: 'receive'; data: Omit<Schemas['ReceiveRequest'], 'request_key'> }
  | { path: 'void'; data: Omit<Schemas['VoidDraftRequest'], 'request_key'> };

export type DockSubmission = DockCommand & { requestKey: string };

const dockKey = ['dock-queues'] as const;

export function useDockQueue(queue: Queue, enabled = true) {
  return useQuery({
    queryKey: [...dockKey, queue],
    queryFn: ({ signal }) => api.get<QueuePallet[]>('/api/v1/dock/queues/', { signal, query: { queue } }),
    enabled,
    refetchInterval: LIVE_POLL_INTERVAL_MS,
  });
}

export function useDockCommand() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (command: DockSubmission) => api.post<StockResult>(
      `/api/v1/dock/${command.path}/`, { ...command.data, request_key: command.requestKey },
    ),
    onSuccess: () => Promise.all([
      dockKey, ['revised-warehouse-map'], ['warehouse-placement-pallets'], ['stock-search'], ['pallet-contents'],
    ].map((queryKey) => client.invalidateQueries({ queryKey }))),
    onError: (error) => {
      if (error instanceof ApiError && error.reference) {
        return client.invalidateQueries({ queryKey: dockKey });
      }
      return undefined;
    },
  });
}
