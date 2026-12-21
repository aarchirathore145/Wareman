import { Button, Paper, Stack, Table, Tabs, Text } from '@mantine/core';
import { useState } from 'react';

import { useAuth } from '@/auth/context';
import { FullPageLoader } from '@/components/FullPageLoader';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';
import { STATE_LABEL } from '@/features/catalog/lifecycle';

import { OutboundPalletActions } from '@/features/stockOperations/PlacementForms';
import { StockFeedback } from '@/features/stockOperations/StockFeedback';
import { useStockSubmission, type SubmitStockCommand } from '@/features/stockOperations/api';

import { DraftActions, RegisterDraftForm } from './DraftForms';
import { useDockQueue, type Queue, type QueuePallet } from './api';

function QueueCard({ pallet, editable, outbound, disabled, submit }: {
  pallet: QueuePallet; editable: boolean; outbound: boolean; disabled: boolean; submit: SubmitStockCommand;
}) {
  const [line, setLine] = useState<{ item: QueuePallet['lines'][number]; revision: string } | null>(null);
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
                    {editable && <Table.Td><Button variant="subtle" size="xs" disabled={disabled} onClick={() => setLine({ item, revision: pallet.revision })} aria-label={`Edit lot ${item.lot_code}`}>Edit</Button></Table.Td>}
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        ) : <Text c="dimmed">No item lines.</Text>}
        {editable && <DraftActions pallet={pallet} editLine={line} stopEditing={() => setLine(null)} disabled={disabled} submit={submit} />}
        {outbound && pallet.shipment_reference && (
          <OutboundPalletActions code={pallet.code} revision={pallet.revision} shipment={pallet.shipment_reference} disabled={disabled} submit={submit} />
        )}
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
  const submission = useStockSubmission();
  const { disabled, submit } = submission;

  return (
    <>
      <PageHeader title="Dock queues" />
      <Stack gap="md">
        <StockFeedback submission={submission} />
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
                <QueueCard key={pallet.code} pallet={pallet} editable={activeQueue === 'draft' && operator} outbound={activeQueue === 'outbound' && operator} disabled={disabled} submit={submit} />
              ))}
            </Stack>
          </Tabs.Panel>
        </Tabs>
      </Stack>
    </>
  );
}
