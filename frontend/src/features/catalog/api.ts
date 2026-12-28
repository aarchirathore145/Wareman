import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api } from '@/api/client';
import type { Paginated } from '@/api/types';
import type { components } from '@/api/schema.gen';

type Schemas = components['schemas'];
export type Product = Schemas['Product'];
export type CreateProduct = Schemas['CreateProductRequest'];
export type UpdateProduct = Schemas['PatchedUpdateProductRequest'];
export type StockRow = Schemas['StockSearchResult'];
export type PalletContents = Schemas['CatalogPalletDetail'];
export type Metadata = Schemas['PatchedUpdatePalletMetadataRequest'];

const base = '/api/v1/catalog';
const products = ['catalog-products'] as const;

export function useProducts(page: number) {
  return useQuery({
    queryKey: [...products, page],
    queryFn: ({ signal }) => api.get<Paginated<Product>>(`${base}/products/`, { signal, query: { page } }),
  });
}

export function useSaveProduct(product: Product | null) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (values: CreateProduct | UpdateProduct) => product
      ? api.patch<Product>(`${base}/products/${product.id}/`, values)
      : api.post<Product>(`${base}/products/`, values),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: products });
      await client.invalidateQueries({ queryKey: ['stock-search'] });
      await client.invalidateQueries({ queryKey: ['pallet-contents'] });
    },
  });
}

export function useStockSearch(q: string, page: number) {
  return useQuery({
    queryKey: ['stock-search', q, page],
    queryFn: ({ signal }) => api.get<Paginated<StockRow>>(`${base}/stock/`, { signal, query: { q, page } }),
    enabled: q.length > 0,
  });
}

export function usePalletContents(code: string, enabled = true) {
  return useQuery({
    queryKey: ['pallet-contents', code],
    enabled,
    queryFn: ({ signal }) => api.get<PalletContents>(`${base}/stock/pallet/`, { signal, query: { code } }),
  });
}

export function useSaveMetadata(code: string) {
  const client = useQueryClient();
  const url = new URLSearchParams({ code });
  return useMutation({
    mutationFn: (values: Metadata) => api.patch<void>(`${base}/stock/pallet/?${url}`, values),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['pallet-contents', code] });
      await client.invalidateQueries({ queryKey: ['stock-search'] });
      await client.invalidateQueries({ queryKey: ['revised-warehouse-map'] });
    },
  });
}
