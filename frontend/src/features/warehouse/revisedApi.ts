import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/api/client';
import type { PlacementPallet, WarehouseMode, WarehouseSnapshot, ZonePolicyRequest } from '@/api/types';
import { LIVE_POLL_INTERVAL_MS } from '@/config';
import { warehouseReportKey } from '@/features/reports/api';

const revisedMapKey = ['revised-warehouse-map'] as const;

export function useWarehouseMode() {
  return useQuery({
    queryKey: ['warehouse-mode'],
    queryFn: ({ signal }) => api.get<{ mode: WarehouseMode }>('/api/v1/warehouse/mode/', { signal }),
    staleTime: Infinity,
  });
}

export function useRevisedWarehouseMap(pallet: string | null, enabled = true) {
  return useQuery({
    queryKey: [...revisedMapKey, pallet],
    queryFn: ({ signal }) => api.get<WarehouseSnapshot>('/api/v1/warehouse/map/', {
      signal, query: { pallet },
    }),
    refetchInterval: LIVE_POLL_INTERVAL_MS,
    enabled,
  });
}

export function usePlacementPallets(enabled: boolean) {
  return useQuery({
    queryKey: ['warehouse-placement-pallets'],
    queryFn: ({ signal }) => api.get<PlacementPallet[]>('/api/v1/warehouse/placement-pallets/', { signal }),
    enabled,
    refetchInterval: LIVE_POLL_INTERVAL_MS,
  });
}

type LayoutChange =
  | { action: 'block'; code: string; reason: string }
  | { action: 'reopen'; code: string }
  | { action: 'zone'; code: string; policy: ZonePolicyRequest };

export function useWarehouseLayoutChange() {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (change: LayoutChange) => {
      const code = encodeURIComponent(change.code);
      if (change.action === 'zone') return api.patch<void>(`/api/v1/warehouse/zones/${code}/`, change.policy);
      return api.post<void>(
        `/api/v1/warehouse/location/${code}/${change.action}/`,
        change.action === 'block' ? { reason: change.reason } : undefined,
      );
    },
    onSettled: () => Promise.all([
      queries.invalidateQueries({ queryKey: revisedMapKey }),
      queries.invalidateQueries({ queryKey: warehouseReportKey }),
    ]),
  });
}
