import { useQuery } from '@tanstack/react-query';

import { api } from '@/api/client';
import type { components } from '@/api/schema.gen';

export type Report = components['schemas']['Dashboard'];
export type ReportFilters = {
  start?: string;
  end?: string;
  location?: string;
  search?: string;
};

export const warehouseReportKey = ['warehouse-report'] as const;

export function useWarehouseReport(filters: ReportFilters) {
  return useQuery({
    queryKey: [...warehouseReportKey, filters],
    queryFn: ({ signal }) => api.get<Report>('/api/v1/reports/dashboard/', { signal, query: filters }),
  });
}

export async function downloadWarehouseReport(
  report: 'inventory' | 'movements', filters: ReportFilters,
) {
  const blob = await api.getCsv(`/api/v1/reports/${report}.csv`, { query: filters });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `wareman-${report}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}
