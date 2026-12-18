import { Badge, Button, Group, Table, Text } from '@mantine/core';
import { useState } from 'react';

import { useAuth } from '@/auth/context';
import { FullPageLoader } from '@/components/FullPageLoader';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';

import { useProducts, type Product } from './api';
import { ProductEditor } from './ProductEditor';

export function ProductCatalogPage() {
  const [page, setPage] = useState(1);
  const [editor, setEditor] = useState<Product | null | undefined>(undefined);
  const { can } = useAuth();
  const manageable = can('manage_catalog');
  const products = useProducts(page);

  return (
    <>
      <PageHeader title="Product catalog" actions={manageable && <Button onClick={() => setEditor(null)}>New product</Button>} />
      {products.isPending && <FullPageLoader label="Loading products…" />}
      {products.isError && <QueryErrorAlert error={products.error} onRetry={() => void products.refetch()} />}
      {products.data && (
        <Panel title="Products">
          {products.data.results.length === 0 ? <Text c="dimmed">No products found.</Text> : (
            <Table.ScrollContainer minWidth={540}>
              <Table>
                <Table.Thead><Table.Tr>
                  <Table.Th>SKU</Table.Th><Table.Th>Name</Table.Th><Table.Th>Category</Table.Th>
                  <Table.Th>Tracks expiry</Table.Th><Table.Th>Status</Table.Th>
                  {manageable && <Table.Th>Actions</Table.Th>}
                </Table.Tr></Table.Thead>
                <Table.Tbody>{products.data.results.map((product) => (
                  <Table.Tr key={product.id}>
                    <Table.Td>{product.sku}</Table.Td><Table.Td>{product.display_name}</Table.Td>
                    <Table.Td>{product.category_code}</Table.Td><Table.Td>{product.tracks_expiry ? 'Yes' : 'No'}</Table.Td>
                    <Table.Td><Badge color={product.is_active ? 'green' : 'gray'}>{product.is_active ? 'Active' : 'Inactive'}</Badge></Table.Td>
                    {manageable && <Table.Td><Button variant="subtle" size="xs" onClick={() => setEditor(product)}>Edit {product.sku}</Button></Table.Td>}
                  </Table.Tr>
                ))}</Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )}
          {(products.data.next || products.data.previous) && (
            <Group mt="sm">
              <Button disabled={!products.data.previous} variant="default" onClick={() => setPage(page - 1)}>Previous page</Button>
              <Button disabled={!products.data.next} variant="default" onClick={() => setPage(page + 1)}>Next page</Button>
            </Group>
          )}
        </Panel>
      )}
      {manageable && editor !== undefined && <ProductEditor product={editor} onClose={() => setEditor(undefined)} />}
    </>
  );
}
