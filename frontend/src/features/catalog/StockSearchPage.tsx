import { Button, Drawer, Group, Table, Text, TextInput } from '@mantine/core';
import { useState, type FormEvent } from 'react';

import { FullPageLoader } from '@/components/FullPageLoader';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';

import { useStockSearch } from './api';
import { STATE_LABEL } from './lifecycle';
import { PalletContentsPanel } from './PalletContentsPanel';

export function StockSearchPage() {
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [pallet, setPallet] = useState<string | null>(null);
  const search = useStockSearch(query, page);

  function submit(event: FormEvent) {
    event.preventDefault();
    setPage(1);
    setQuery(text.trim());
  }

  return (
    <>
      <PageHeader title="Stock search" />
      <Panel title="Find pallet contents">
        <form onSubmit={submit}>
          <Group align="end" mb="md">
            <TextInput label="SKU, lot or pallet code" value={text} maxLength={64} onChange={(e) => setText(e.currentTarget.value)} />
            <Button type="submit">Search</Button>
          </Group>
        </form>
        {!query && <Text c="dimmed">Enter a code to find stock or historical contents.</Text>}
        {query && search.isPending && <FullPageLoader label="Searching stock…" />}
        {search.isError && <QueryErrorAlert error={search.error} onRetry={() => void search.refetch()} />}
        {search.data && (search.data.results.length === 0 ? <Text c="dimmed">No matching stock.</Text> : (
          <Table.ScrollContainer minWidth={590}>
            <Table>
              <Table.Thead><Table.Tr>
                <Table.Th>Pallet</Table.Th><Table.Th>Lifecycle</Table.Th><Table.Th>Location</Table.Th>
                <Table.Th>SKU</Table.Th><Table.Th>Lot</Table.Th><Table.Th>Units</Table.Th><Table.Th>On hand</Table.Th>
              </Table.Tr></Table.Thead>
              <Table.Tbody>{search.data.results.map((row) => (
                <Table.Tr key={JSON.stringify([row.code, row.sku, row.lot_code])}>
                  <Table.Td><Button variant="subtle" size="xs" onClick={() => setPallet(row.code)}>{row.code}</Button></Table.Td>
                  <Table.Td>{STATE_LABEL[row.state]}</Table.Td><Table.Td>{row.location_code ?? '—'}</Table.Td>
                  <Table.Td>{row.sku ?? '—'}</Table.Td><Table.Td>{row.lot_code ?? '—'}</Table.Td>
                  <Table.Td>{row.units ?? '—'}</Table.Td><Table.Td>{row.on_hand_units ?? '—'}</Table.Td>
                </Table.Tr>
              ))}</Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        ))}
        {(search.data?.next || search.data?.previous) && (
          <Group mt="sm">
            <Button variant="default" disabled={!search.data.previous} onClick={() => setPage(page - 1)}>Previous page</Button>
            <Button variant="default" disabled={!search.data.next} onClick={() => setPage(page + 1)}>Next page</Button>
          </Group>
        )}
      </Panel>
      <Drawer opened={pallet !== null} onClose={() => setPallet(null)} position="right" size="xl" title={pallet ? `Pallet ${pallet}` : 'Pallet contents'}>
        {pallet && <PalletContentsPanel key={pallet} code={pallet} />}
      </Drawer>
    </>
  );
}
