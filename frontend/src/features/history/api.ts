import { useQuery } from '@tanstack/react-query';

import { api } from '@/api/client';
import type { components } from '@/api/schema.gen';
import type { Paginated } from '@/api/types';

type Schemas = components['schemas'];
export type MovementEvent = Schemas['MovementHistory'];
export type AuditEvent = Schemas['AuditEvent'];
export type Filters = Record<string, string>;
export type Trace = { type: 'counts' | 'adjustments'; id: string };

function useHistoryRead<T>(path: string, query: Filters = {}, enabled = true) {
  return useQuery({
    queryKey: ['history', path, query],
    queryFn: ({ signal }) => api.get<T>(`/api/v1/history/${path}/`, { signal, query }),
    enabled,
  });
}

export function useTimeline(code: string, cursor: string) {
  return useHistoryRead<Schemas['PaginatedTimelineEventList']>('pallet', { code, cursor }, Boolean(code));
}

export const useMovements = (page: number, filters: Filters) =>
  useHistoryRead<Paginated<MovementEvent>>('movements', { ...filters, page: String(page) });

export const useAudit = (page: number, filters: Filters) =>
  useHistoryRead<Paginated<AuditEvent>>('audit', { ...filters, page: String(page) });

export const useMovementDetail = (id: string) => useHistoryRead<MovementEvent>(`movements/${id}`, {}, Boolean(id));
export const useAuditDetail = (id: string) => useHistoryRead<AuditEvent>(`audit/${id}`, {}, Boolean(id));
export const useTrace = (trace: Trace, page: number) =>
  useHistoryRead<Paginated<AuditEvent>>(`audit/${trace.type}/${trace.id}`, { page: String(page) });
