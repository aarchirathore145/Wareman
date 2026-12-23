import { Button, Group, Stack, Table, Tabs, TextInput } from '@mantine/core';
import { useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router';

import { useAuth } from '@/auth/context';
import { PageHeader } from '@/components/PageHeader';
import { PagedRows } from '@/components/PagedRows';
import { Panel } from '@/components/Panel';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';
import { usePalletContents } from '@/features/catalog/api';
import { StockFeedback } from '@/features/stockOperations/StockFeedback';
import { useStockSubmission } from '@/features/stockOperations/api';

import { AdjustmentCard, RequestAdjustmentForm } from './AdjustmentForms';
import { CountCard } from './CountCard';
import { useAdjustments, useCounts, useExpiry } from './api';

function ExpiryPanel() {
  const [page, setPage] = useState(1);
  return <PagedRows query={useExpiry(page)} page={page} onPage={setPage} empty="No expired or upcoming lots." render={(rows) => (
    <Table.ScrollContainer minWidth={560}>
      <Table>
        <Table.Thead><Table.Tr><Table.Th>Pallet</Table.Th><Table.Th>SKU</Table.Th><Table.Th>Lot</Table.Th><Table.Th>Units</Table.Th><Table.Th>Expiry</Table.Th><Table.Th>Status</Table.Th></Table.Tr></Table.Thead>
        <Table.Tbody>{rows.map((row) => (
          <Table.Tr key={`${row.code}-${row.lot_id}`}>
            <Table.Td>{row.code}</Table.Td><Table.Td>{row.sku}</Table.Td><Table.Td>{row.lot_code}</Table.Td>
            <Table.Td>{row.units}</Table.Td><Table.Td>{row.expiry_date}</Table.Td><Table.Td>{row.status}</Table.Td>
          </Table.Tr>
        ))}</Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  )} />;
}

function CountPanel({ code, operator, submission }: {
  code: string; operator: boolean; submission: ReturnType<typeof useStockSubmission>;
}) {
  const [page, setPage] = useState(1);
  return <PagedRows query={useCounts(page, code || undefined)} page={page} onPage={setPage} empty="No stock counts found." render={(rows) => (
    <Stack>{rows.map((count) => <CountCard key={count.id} count={count} canOperate={operator} disabled={submission.disabled} submit={submission.submit} />)}</Stack>
  )} />;
}

function AdjustmentPanel({ code, submission }: { code: string; submission: ReturnType<typeof useStockSubmission> }) {
  const [page, setPage] = useState(1);
  return <PagedRows query={useAdjustments(page, code || undefined)} page={page} onPage={setPage} empty="No adjustments found." render={(rows) => (
    <Stack>{rows.map((adjustment) => <AdjustmentCard key={adjustment.id} adjustment={adjustment} disabled={submission.disabled} submit={submission.submit} />)}</Stack>
  )} />;
}

export function StockControlPage() {
  const { can } = useAuth();
  const operator = can('operate_stock');
  const [tab, setTab] = useState<string | null>('counts');
  const [params] = useSearchParams();
  const [code, setCode] = useState(params.get('code') ?? '');
  const [draftCode, setDraftCode] = useState(code);
  const [request, setRequest] = useState(false);
  const pallet = usePalletContents(code, operator && Boolean(code) && tab !== 'expiry');
  const selectedPallet = pallet.data;
  const submission = useStockSubmission(() => setRequest(false));

  function find(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCode(draftCode.trim());
    setRequest(false);
  }

  return (
    <>
      <PageHeader title="Stock control" />
      <Stack>
        <StockFeedback submission={submission} />
        <Tabs value={tab} onChange={(value) => { setRequest(false); setTab(value); }}>
          <Tabs.List>
            <Tabs.Tab value="counts">Counts and discrepancies</Tabs.Tab>
            {operator && <Tabs.Tab value="adjustments">Adjustments</Tabs.Tab>}
            <Tabs.Tab value="expiry">Expiry alerts</Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value={tab ?? 'counts'} pt="md">
            <Stack>
              {tab !== 'expiry' && (
                <form onSubmit={find}><Group align="end">
                  <TextInput label="Pallet code" value={draftCode} onChange={(event) => setDraftCode(event.currentTarget.value)} maxLength={32} />
                  <Button type="submit">Search pallet</Button>
                </Group></form>
              )}
              {operator && code && tab !== 'expiry' && pallet.isError && <QueryErrorAlert error={pallet.error} onRetry={() => void pallet.refetch()} />}
              {operator && selectedPallet && tab === 'counts' && (
                <Panel title={selectedPallet.code}>
                  <Button disabled={submission.disabled} onClick={() => void submission.submit({
                    path: 'open-count', data: { code: selectedPallet.code, expected_revision: selectedPallet.revision },
                  })}>Open stock count</Button>
                </Panel>
              )}
              {operator && selectedPallet && tab === 'adjustments' && (
                <Panel title={selectedPallet.code}>
                  <Stack>
                    <Group><Button variant="light" disabled={submission.disabled} onClick={() => setRequest(!request)}>
                      {request ? 'Close adjustment form' : 'New adjustment'}
                    </Button></Group>
                    {request && <RequestAdjustmentForm code={selectedPallet.code} revision={selectedPallet.revision} disabled={submission.disabled} submit={submission.submit} />}
                  </Stack>
                </Panel>
              )}
              {tab === 'counts' && <CountPanel key={code} code={code} operator={operator} submission={submission} />}
              {tab === 'adjustments' && operator && <AdjustmentPanel key={code} code={code} submission={submission} />}
              {tab === 'expiry' && <ExpiryPanel />}
            </Stack>
          </Tabs.Panel>
        </Tabs>
      </Stack>
    </>
  );
}
