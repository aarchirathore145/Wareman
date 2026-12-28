import { Button, Group, Stack, Text } from '@mantine/core';
import type { UseQueryResult } from '@tanstack/react-query';
import type { ReactNode } from 'react';

import type { Paginated } from '@/api/types';

import { QueryErrorAlert } from './QueryErrorAlert';

export function PagedRows<Row>({ query, page, onPage, render, empty }: {
  query: UseQueryResult<Paginated<Row>>;
  page: number;
  onPage: (page: number) => void;
  render: (rows: Row[]) => ReactNode;
  empty: string;
}) {
  if (query.isPending) return <Text role="status">Loading records…</Text>;
  if (query.isError) return <QueryErrorAlert error={query.error} onRetry={() => void query.refetch()} />;
  return (
    <Stack gap="sm">
      {query.data.results.length ? render(query.data.results) : <Text>{empty}</Text>}
      {(query.data.previous || query.data.next) && (
        <Group>
          <Button variant="default" disabled={!query.data.previous} onClick={() => onPage(page - 1)}>Previous page</Button>
          <Button variant="default" disabled={!query.data.next} onClick={() => onPage(page + 1)}>Next page</Button>
        </Group>
      )}
    </Stack>
  );
}
