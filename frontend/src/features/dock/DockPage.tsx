import { Alert, Button, Group, List, Paper, Stack, Table, Tabs, Text } from '@mantine/core';
import { useRef, useState } from 'react';

import { ApiError, errorMessage } from '@/api/errors';
import { useAuth } from '@/auth/context';
import { FullPageLoader } from '@/components/FullPageLoader';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';
import { STATE_LABEL } from '@/features/catalog/lifecycle';

import { DraftActions, RegisterDraftForm, type SubmitDockCommand } from './DraftForms';
import { useDockCommand, useDockQueue, type DockSubmission, type Queue, type QueuePallet } from './api';

function QueueCard({ pallet, editable, disabled, submit }: {
  pallet: QueuePallet; editable: boolean; disabled: boolean; submit: SubmitDockCommand;
}) {
  const [line, setLine] = useState<QueuePallet['lines'][number] | null>(null);
  return (
    <Paper component="article" aria-label={pallet.code} withBorder p="sm">
      <Stack gap="xs">
        <Text component="h2" fw={600}>{pallet.code} · {STATE_LABEL[pallet.state]}</Text>
        <Text size="sm">
          {pallet.shipment_reference ? `Shipment ${pallet.shipment_reference}` : `Receipt ${pallet.receipt_reference}`}
          {pallet.category_code && ` · ${pallet.category_code}`}
        </Text>
        {pallet.lines.length ? (
          <Table.ScrollContainer minWidth={360}>
            <Table>
              <Table.Thead><Table.Tr>
                <Table.Th>SKU</Table.Th><Table.Th>Lot</Table.Th><Table.Th>Units</Table.Th><Table.Th>Expiry</Table.Th>
                {editable && <Table.Th>Actions</Table.Th>}
              </Table.Tr></Table.Thead>
              <Table.Tbody>
                {pallet.lines.map((item) => (
                  <Table.Tr key={item.line_id}>
                    <Table.Td>{item.sku}</Table.Td><Table.Td>{item.lot_code}</Table.Td>
                    <Table.Td>{item.units}</Table.Td><Table.Td>{item.expiry_date ?? '—'}</Table.Td>
                    {editable && <Table.Td><Button variant="subtle" size="xs" disabled={disabled} onClick={() => setLine(item)} aria-label={`Edit lot ${item.lot_code}`}>Edit</Button></Table.Td>}
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        ) : <Text c="dimmed">No item lines.</Text>}
        {editable && <DraftActions pallet={pallet} editLine={line} stopEditing={() => setLine(null)} disabled={disabled} submit={submit} />}
      </Stack>
    </Paper>
  );
}

export function DockPage() {
  const { can } = useAuth();
  const operator = can('operate_stock');
  const [queue, setQueue] = useState<Queue>(operator ? 'draft' : 'inbound');
  const activeQueue = queue === 'draft' && !operator ? 'inbound' : queue;
  const results = useDockQueue(activeQueue);
  const mutation = useDockCommand();
  const running = useRef(false);
  const [retry, setRetry] = useState<DockSubmission | null>(null);
  const disabled = mutation.isPending || retry !== null;

  async function send(submission: DockSubmission) {
    if (running.current) return false;
    running.current = true;
    try {
      await mutation.mutateAsync(submission);
      setRetry(null);
      return true;
    } catch (error) {
      setRetry(error instanceof ApiError && error.isRetryable ? submission : null);
      return false;
    } finally {
      running.current = false;
    }
  }

  const submit: SubmitDockCommand = (command) => send({ ...command, requestKey: crypto.randomUUID() });
  const apiError = mutation.error instanceof ApiError ? mutation.error : null;
  const fieldErrors = Object.entries(apiError?.fields ?? {});

  return (
    <>
      <PageHeader title="Dock queues" />
      <Stack gap="md">
        {mutation.data && <Alert color="green" role="status">Operation reference: {mutation.data.reference}</Alert>}
        {mutation.isError && <Alert color="red" role="alert">
          <Stack gap="xs">
            <Text>{fieldErrors.length ? 'Check the values below.' : errorMessage(mutation.error)}</Text>
            {fieldErrors.length > 0 && (
              <List size="sm">
                {fieldErrors.map(([field, messages]) => (
                  <List.Item key={field}>{field.replaceAll('_', ' ')}: {messages.join(' ')}</List.Item>
                ))}
              </List>
            )}
            {apiError?.reference && <Text>Rejection reference: {apiError.reference}</Text>}
            {retry && <Group><Button onClick={() => void send(retry)} loading={mutation.isPending}>Retry submission</Button></Group>}
          </Stack>
        </Alert>}
        <Tabs value={activeQueue} onChange={(value) => { if (value) setQueue(value as Queue); }}>
          <Tabs.List>
            {operator && <Tabs.Tab value="draft">Drafts</Tabs.Tab>}
            <Tabs.Tab value="inbound">Inbound</Tabs.Tab>
            <Tabs.Tab value="outbound">Outbound</Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value={activeQueue} pt="md">
            <Stack gap="md">
              {activeQueue === 'draft' && operator && (
                <Panel title="Register a draft"><RegisterDraftForm submit={submit} disabled={disabled} /></Panel>
              )}
              {results.isPending && <FullPageLoader label="Loading dock queue…" />}
              {results.isError && <QueryErrorAlert error={results.error} onRetry={() => void results.refetch()} />}
              {results.data?.length === 0 && <Text c="dimmed">This queue is empty.</Text>}
              {results.data?.map((pallet) => (
                <QueueCard key={pallet.code} pallet={pallet} editable={activeQueue === 'draft' && operator} disabled={disabled} submit={submit} />
              ))}
            </Stack>
          </Tabs.Panel>
        </Tabs>
      </Stack>
    </>
  );
}
