import { useQuery } from '@tanstack/react-query';

import { api } from '@/api/client';
import type { components } from '@/api/schema.gen';
import type { Paginated } from '@/api/types';

type Schemas = components['schemas'];
export type Count = Schemas['StockCount'];
export type Adjustment = Schemas['Adjustment'];
export type LotOption = Schemas['LotLookup'];
export type ExpiryAlert = Schemas['ExpiryAlert'];

function useStockControlPage<T>(
  path: string, page: number, filters: { code?: string; sku?: string } = {}, enabled = true,
) {
  return useQuery({
    queryKey: ['stock-control', path, page, filters],
    queryFn: ({ signal }) => api.get<Paginated<T>>(`/api/v1/stock-control/${path}/`, {
      signal, query: { page, ...filters },
    }),
    enabled,
  });
}

export const useCounts = (page: number, code?: string) => useStockControlPage<Count>('counts', page, { code });
export const useAdjustments = (page: number, code?: string) => useStockControlPage<Adjustment>('adjustments', page, { code });
export const useExpiry = (page: number) => useStockControlPage<ExpiryAlert>('expiry', page);
export const useLots = (sku: string, page: number) => useStockControlPage<LotOption>('lots', page, { sku }, Boolean(sku));
