import { Button, Drawer, Group, Stack, Table, Text, TextInput } from '@mantine/core';
import { useState, type FormEvent } from 'react';

import { PagedRows } from '@/components/PagedRows';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';

import { HistoryFilters } from './HistoryFilters';
import { useMovementDetail, useMovements, useTimeline, type Filters, type MovementEvent } from './api';

const actions = {
  receive: 'Receive', load: 'Load', transfer: 'Transfer', unload: 'Unload',
  return: 'Return to rack', dispatch: 'Dispatch',
} satisfies Record<MovementEvent['action'], string>;

function MovementRows({ rows, inspect }: { rows: MovementEvent[]; inspect?: (id: string) => void }) {
  return (
    <Table.ScrollContainer minWidth={660}>
      <Table>
        <Table.Thead><Table.Tr>
          <Table.Th>Time</Table.Th><Table.Th>Pallet</Table.Th><Table.Th>Action</Table.Th><Table.Th>Actor</Table.Th>
          <Table.Th>Source</Table.Th><Table.Th>Destination</Table.Th>
          {inspect && <Table.Th>Details</Table.Th>}
        </Table.Tr></Table.Thead>
        <Table.Tbody>{rows.map((event) => (
          <Table.Tr key={event.id}>
            <Table.Td>{new Date(event.occurred_at).toLocaleString()}</Table.Td>
            <Table.Td>{event.code}</Table.Td><Table.Td>{actions[event.action]}</Table.Td>
            <Table.Td>{event.actor}</Table.Td><Table.Td>{event.source ?? 'External'}</Table.Td>
            <Table.Td>{event.destination ?? 'External'}</Table.Td>
            {inspect && <Table.Td><Button variant="subtle" onClick={() => inspect(event.id)} aria-label={`Inspect movement ${event.id}`}>Inspect</Button></Table.Td>}
          </Table.Tr>
        ))}</Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

function MovementDetails({ id, onClose }: { id: string; onClose: () => void }) {
  const query = useMovementDetail(id);
  const event = query.data;
  return (
    <Drawer opened={Boolean(id)} onClose={onClose} title={event ? `Movement ${event.id}` : 'Movement details'} position="right">
      {query.isPending && <Text role="status">Loading movement…</Text>}
      {query.isError && <QueryErrorAlert error={query.error} onRetry={() => void query.refetch()} />}
      {event && <Stack gap="xs">
        <Text fw={600}>{actions[event.action]} · {event.code}</Text>
        <Text>{new Date(event.occurred_at).toLocaleString()}</Text>
        <Text>Actor {event.actor} ({event.actor_id})</Text>
        <Text>Source {event.source ?? 'External'}</Text>
        <Text>Destination {event.destination ?? 'External'}</Text>
        {event.receipt_reference && <Text>Receipt {event.receipt_reference}</Text>}
        {event.shipment_reference && <Text>Shipment {event.shipment_reference}</Text>}
      </Stack>}
    </Drawer>
  );
}

function cursorFrom(link?: string | null) {
  return link ? new URL(link).searchParams.get('cursor') ?? '' : '';
}

export function PalletTimeline({ initialCode, canInspect }: { initialCode: string; canInspect: boolean }) {
  const [input, setInput] = useState(initialCode);
  const [code, setCode] = useState(initialCode);
  const [cursor, setCursor] = useState('');
  const [detail, setDetail] = useState('');
  const query = useTimeline(code, cursor);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCode(input.trim());
    setCursor('');
  }

  return (
    <Stack>
      <form onSubmit={search}><Group align="end">
        <TextInput label="Pallet code" maxLength={32} value={input} onChange={(event) => setInput(event.currentTarget.value)} required />
        <Button type="submit">Show timeline</Button>
      </Group></form>
      {code && query.isPending && <Text role="status">Loading timeline…</Text>}
      {query.isError && <QueryErrorAlert error={query.error} onRetry={() => void query.refetch()} />}
      {query.data && (query.data.results.length
        ? <MovementRows rows={query.data.results} inspect={canInspect ? setDetail : undefined} />
        : <Text>No movements are visible for this pallet.</Text>)}
      {(query.data?.previous || query.data?.next) && <Group>
        <Button variant="default" disabled={!query.data.previous} onClick={() => setCursor(cursorFrom(query.data.previous))}>Previous page</Button>
        <Button variant="default" disabled={!query.data.next} onClick={() => setCursor(cursorFrom(query.data.next))}>Next page</Button>
      </Group>}
      {detail && <MovementDetails id={detail} onClose={() => setDetail('')} />}
    </Stack>
  );
}

export function WarehouseMovements() {
  const [filters, setFilters] = useState<Filters>({});
  const [page, setPage] = useState(1);
  const [detail, setDetail] = useState('');
  return (
    <Stack>
      <HistoryFilters fields={[
        { key: 'code', label: 'Pallet code' }, { key: 'location', label: 'Location' },
        { key: 'actor', label: 'Actor ID', type: 'number' },
        { key: 'action', label: 'Movement action', options: Object.entries(actions).map(([value, label]) => ({ value, label })) },
      ]} apply={(values) => { setFilters(values); setPage(1); }} />
      <PagedRows query={useMovements(page, filters)} page={page} onPage={setPage} empty="No movements match these filters." render={(rows) => <MovementRows rows={rows} inspect={setDetail} />} />
      {detail && <MovementDetails id={detail} onClose={() => setDetail('')} />}
    </Stack>
  );
}
