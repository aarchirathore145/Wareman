import { Button, Drawer, Grid, Group, Select, Stack, Text } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { useState } from 'react';
import { useSearchParams } from 'react-router';

import { useAuth } from '@/auth/context';
import { FullPageLoader } from '@/components/FullPageLoader';
import { LiveIndicator } from '@/components/LiveIndicator';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';
import { LIVE_POLL_INTERVAL_MS } from '@/config';
import { StoredPalletActions } from '@/features/stockOperations/PlacementForms';
import { StockFeedback } from '@/features/stockOperations/StockFeedback';
import { useStockSubmission } from '@/features/stockOperations/api';

import { MapLegend } from './components/MapLegend';
import { RevisedLocationDetails } from './components/RevisedLocationDetails';
import { WarehouseGrid } from './components/WarehouseGrid';
import { indexByCode, locationTitle, parseLocationCode } from './grid';
import { usePlacementPallets, useRevisedWarehouseMap } from './revisedApi';

export function RevisedWarehousePage() {
  const { can } = useAuth();
  const canFilter = can('operate_stock');
  const canManage = can('manage_warehouse');
  const compact = useMediaQuery('(max-width: 62em)');
  const [pallet, setPallet] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();

  const selectedPallet = canFilter ? pallet : null;
  const filtered = useRevisedWarehouseMap(selectedPallet, selectedPallet !== null);
  const unfiltered = useRevisedWarehouseMap(null, !selectedPallet || filtered.isError);
  const map = selectedPallet && filtered.isSuccess ? filtered : unfiltered;
  const choices = usePlacementPallets(canFilter);
  const snapshot = map.data;
  const cells = indexByCode(snapshot?.cells ?? []);
  const selectedCode = parseLocationCode(params.get('location'));
  const selected = selectedCode ? cells.get(selectedCode) : undefined;
  const eligible = selectedPallet && filtered.isSuccess ? filtered.data.eligible_racks : null;
  const capacity = snapshot?.capacity;
  const inbound = choices.data?.find((choice) => choice.code === selectedPallet);
  const submission = useStockSubmission((command) => {
    if (command.path === 'load') setPallet(null);
  });

  function select(code: string | null) {
    setParams((current) => {
      if (code) current.set('location', code);
      else current.delete('location');
      return current;
    });
  }
  const details = selected
    ? (
      <Stack gap="sm" key={selected.code}>
        <RevisedLocationDetails cell={selected} canManage={canManage} />
        {canFilter && selected.pallet && (
          <StoredPalletActions key={selected.pallet.code} code={selected.pallet.code} revision={selected.pallet.revision}
            source={selected.code} disabled={submission.disabled} submit={submission.submit} />
        )}
        {inbound && eligible?.includes(selected.code) && (
          <Button disabled={submission.disabled} onClick={() => void submission.submit({
            path: 'load',
            data: { code: inbound.code, expected_revision: inbound.revision, destination: selected.code },
          })}>
            Load {inbound.code} into {selected.code}
          </Button>
        )}
      </Stack>
    )
    : <Text c="dimmed">Select a location to inspect it.</Text>;

  return (
    <>
      <PageHeader
        title="Warehouse map"
        description={<LiveIndicator updatedAt={map.dataUpdatedAt} isError={map.isError} intervalMs={LIVE_POLL_INTERVAL_MS} />}
      />
      <StockFeedback submission={submission} />
      {canFilter && (
        <Stack gap="xs" mb="md">
          <Select
            label="Pallet for eligibility"
            description="Current eligibility is a snapshot. It does not reserve a rack."
            placeholder={choices.isPending ? 'Loading pallets…' : 'Choose an inbound-staged pallet'}
            data={(choices.data ?? []).map(({ code, category_code }) => ({ value: code, label: `${code} · ${category_code}` }))}
            value={pallet}
            onChange={setPallet}
            searchable
            clearable
            nothingFoundMessage="No matching staged pallets"
          />
          {choices.isError && <QueryErrorAlert error={choices.error} onRetry={() => void choices.refetch()} />}
          {choices.data?.length === 0 && <Text size="sm" c="dimmed">No inbound-staged pallets.</Text>}
          {selectedPallet && filtered.isPending && (
            <Text size="sm" role="status">Checking eligible racks…</Text>
          )}
          {selectedPallet && filtered.isError && (
            <QueryErrorAlert title="Could not check eligible racks" error={filtered.error} onRetry={() => void filtered.refetch()} />
          )}
          {eligible && (
            <Stack gap={4} aria-label="Eligible racks">
              {eligible.length === 0
                ? <Text role="status">No eligible racks for this pallet.</Text>
                : (
                    <>
                      <Text role="status">{eligible.length} eligible {eligible.length === 1 ? 'rack' : 'racks'}</Text>
                      <Group gap="xs">
                        {eligible.map((code) => <Button size="xs" variant="light" key={code} onClick={() => select(code)}>{code}</Button>)}
                      </Group>
                    </>
                  )}
            </Stack>
          )}
        </Stack>
      )}
      {map.isError && (
        <QueryErrorAlert
          title="Could not load the current map"
          error={map.error}
          onRetry={() => void map.refetch()}
        />
      )}
      {map.isPending && !snapshot && <FullPageLoader label="Loading warehouse map…" />}
      {capacity && (
        <Grid gutter="md">
          <Grid.Col span={{ base: 12, md: 7 }}>
            <Panel title="Floor plan">
              <Stack gap="md">
                <Group gap="md" data-testid="revised-capacity" aria-label="Rack capacity">
                  <Text size="sm">{capacity.occupied} occupied</Text>
                  <Text size="sm">{capacity.free} free</Text>
                  <Text size="sm">{capacity.blocked} blocked</Text>
                  <Text size="sm">{capacity.usable} usable of {capacity.racks}</Text>
                  <Text size="sm">Utilization {capacity.utilization == null ? 'N/A' : `${capacity.utilization.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`}</Text>
                </Group>
                <WarehouseGrid locations={cells} selectedCode={selectedCode} eligibleCodes={map.isError ? undefined : new Set(eligible ?? [])} onSelect={select} />
                <MapLegend revised />
              </Stack>
            </Panel>
          </Grid.Col>
          {!compact && (
            <Grid.Col span={{ base: 12, md: 5 }}>
              <Panel title={locationTitle(selected)}>{details}</Panel>
            </Grid.Col>
          )}
        </Grid>
      )}
      {compact && (
        <Drawer opened={selected !== undefined} onClose={() => select(null)} position="bottom" title={locationTitle(selected)} styles={{ content: { height: 'auto', maxHeight: '80dvh' } }}>
          {details}
        </Drawer>
      )}
    </>
  );
}
