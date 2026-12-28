import { Button, Code, Drawer, Stack, Table, Text } from '@mantine/core';
import { useState } from 'react';

import { PagedRows } from '@/components/PagedRows';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';

import { HistoryFilters } from './HistoryFilters';
import { useAudit, useAuditDetail, useTrace, type AuditEvent, type Filters, type Trace } from './api';

function AuditRows({ rows, inspect }: { rows: AuditEvent[]; inspect: (id: string) => void }) {
  return (
    <Table.ScrollContainer minWidth={680}>
      <Table>
        <Table.Thead><Table.Tr>
          <Table.Th>Time</Table.Th><Table.Th>Actor</Table.Th><Table.Th>Entity</Table.Th>
          <Table.Th>Action</Table.Th><Table.Th>Outcome</Table.Th><Table.Th>Details</Table.Th>
        </Table.Tr></Table.Thead>
        <Table.Tbody>{rows.map((event) => <Table.Tr key={event.id}>
          <Table.Td>{new Date(event.recorded_at).toLocaleString()}</Table.Td>
          <Table.Td>{event.actor} ({event.actor_id})</Table.Td>
          <Table.Td>{event.subject_type} {event.subject_id}</Table.Td>
          <Table.Td>{event.action.replaceAll('_', ' ')}</Table.Td><Table.Td>{event.outcome}</Table.Td>
          <Table.Td><Button variant="subtle" onClick={() => inspect(event.id)} aria-label={`Inspect audit event ${event.id}`}>Inspect</Button></Table.Td>
        </Table.Tr>)}</Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

function TracePanel({ trace, inspect }: { trace: Trace; inspect: (id: string) => void }) {
  const [page, setPage] = useState(1);
  return <Stack>
    <Text fw={600}>{trace.type === 'counts' ? 'Count' : 'Adjustment'} {trace.id} history</Text>
    <PagedRows query={useTrace(trace, page)} page={page} onPage={setPage} empty="No activity for this record." render={(rows) => <AuditRows rows={rows} inspect={inspect} />} />
  </Stack>;
}

function AuditDetails({ id, onClose, onTrace }: { id: string; onClose: () => void; onTrace: (trace: Trace) => void }) {
  const query = useAuditDetail(id);
  const event = query.data;
  const type = event?.subject_type === 'stockcount' ? 'counts' : event?.subject_type === 'adjustment' ? 'adjustments' : undefined;
  return <Drawer position="right" opened={Boolean(id)} onClose={onClose} title={event ? `Audit event ${event.id}` : 'Audit details'}>
    {query.isPending && <Text role="status">Loading audit event…</Text>}
    {query.isError && <QueryErrorAlert error={query.error} onRetry={() => void query.refetch()} />}
    {event && <Stack gap="sm">
      <Text fw={600}>{event.action.replaceAll('_', ' ')} · {event.outcome}</Text>
      <Text>{event.actor} ({event.actor_id}) · {new Date(event.recorded_at).toLocaleString()}</Text>
      <Text>{event.subject_type} {event.subject_id}</Text>
      {event.reference && <Text>Reference {event.reference}</Text>}
      {event.reason && <Text>{event.reason}</Text>}
      {event.before && <Stack gap={4}><Text>Before</Text><Code block>{JSON.stringify(event.before, null, 2)}</Code></Stack>}
      {event.after && <Stack gap={4}><Text>After</Text><Code block>{JSON.stringify(event.after, null, 2)}</Code></Stack>}
      {type && <Button variant="light" onClick={() => onTrace({ type, id: event.subject_id })}>View related history</Button>}
    </Stack>}
  </Drawer>;
}

export function AuditPanel() {
  const [filters, setFilters] = useState<Filters>({});
  const [page, setPage] = useState(1);
  const [detail, setDetail] = useState('');
  const [trace, setTrace] = useState<Trace | null>(null);
  const query = useAudit(page, filters);
  return <Stack>
    {trace ? <>
      <Button w="fit-content" variant="subtle" onClick={() => setTrace(null)}>Back to audit results</Button>
      <TracePanel key={`${trace.type}-${trace.id}`} trace={trace} inspect={setDetail} />
    </> : <>
      <HistoryFilters fields={[
        { key: 'actor', label: 'Actor ID', type: 'number' },
        { key: 'entity', label: 'Entity', options: [
          { value: 'account', label: 'Account' }, { value: 'product', label: 'Product' },
          { value: 'revisedpallet', label: 'Pallet' }, { value: 'location', label: 'Location' },
          { value: 'zone', label: 'Zone' }, { value: 'stockcount', label: 'Stock count' },
          { value: 'adjustment', label: 'Adjustment' },
        ] },
        { key: 'subject', label: 'Entity ID', type: 'number' },
        { key: 'action', label: 'Audit action' },
        { key: 'outcome', label: 'Outcome', options: [
          { value: 'succeeded', label: 'Succeeded' }, { value: 'rejected', label: 'Rejected' },
        ] },
        { key: 'reference', label: 'Rejection reference' },
      ]} apply={(values) => { setFilters(values); setPage(1); }} />
      <PagedRows query={query} page={page} onPage={setPage} empty="No audit events match these filters." render={(rows) => <AuditRows rows={rows} inspect={setDetail} />} />
    </>}
    {detail && <AuditDetails id={detail} onClose={() => setDetail('')} onTrace={(value) => { setDetail(''); setTrace(value); }} />}
  </Stack>;
}
