import { Button, Grid, Group, SimpleGrid, Stack, Text, TextInput } from '@mantine/core';
import { useMutation } from '@tanstack/react-query';
import { type FormEvent, useState } from 'react';
import { useNavigate } from 'react-router';

import { FullPageLoader } from '@/components/FullPageLoader';
import { PageHeader } from '@/components/PageHeader';
import { Panel } from '@/components/Panel';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';
import { WarehouseGrid } from '@/features/warehouse/components/WarehouseGrid';
import { indexByCode } from '@/features/warehouse/grid';

import { downloadWarehouseReport, useWarehouseReport, type Report, type ReportFilters } from './api';
import { MovementTrends, ReportActivity } from './ReportActivity';
import { ReportInventory } from './ReportInventory';

function CapacitySnapshot({ snapshot }: { snapshot: Report['map'] }) {
  const { capacity } = snapshot;
  const navigate = useNavigate();
  return <Panel title="Capacity and utilization">
    <SimpleGrid mb="md" cols={{ base: 2, sm: 4 }}>
      <Text>{capacity.occupied} occupied</Text>
      <Text>{capacity.free} free</Text>
      <Text>{capacity.blocked} blocked</Text>
      <Text>Utilization {capacity.utilization === null ? 'N/A' : `${capacity.utilization.toFixed(1)}%`}</Text>
    </SimpleGrid>
    <WarehouseGrid locations={indexByCode(snapshot.cells)} selectedCode={null}
      onSelect={(code) => void navigate(`/?location=${encodeURIComponent(code)}`)} />
  </Panel>;
}

export function RevisedDashboardPage() {
  const [filters, setFilters] = useState<ReportFilters>({});
  const report = useWarehouseReport(filters);
  const download = useMutation({
    mutationFn: (kind: 'inventory' | 'movements') => {
      const current = report.data;
      return current ? downloadWarehouseReport(kind, {
        ...(kind === 'inventory' ? { search: filters.search } : {
          start: current.period.start, end: current.period.end, location: current.period.location,
        }),
      }) : Promise.resolve();
    },
  });

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const value = (key: string) => String(data.get(key) ?? '').trim() || undefined;
    setFilters({ search: value('search'), start: value('start'), end: value('end'), location: value('location') });
  }

  return (
    <>
      <PageHeader title="Warehouse dashboard" description={report.data && (
        <Text size="sm">Snapshot {new Date(report.data.snapshot_at).toLocaleString()}</Text>
      )} />
      <Stack gap="md">
        <form onSubmit={apply}>
          <Group align="end">
            <TextInput name="search" label="Inventory search" maxLength={64} placeholder="SKU, lot or pallet" />
            <TextInput name="start" label="Start date (warehouse time)" type="date" />
            <TextInput name="end" label="End date (warehouse time)" type="date" />
            <TextInput name="location" label="Movement location" maxLength={2} />
            <Button type="submit">Apply filters</Button>
            <Button variant="default" onClick={() => void report.refetch()} loading={report.isFetching}>Refresh snapshot</Button>
          </Group>
        </form>
        {report.isPending && <FullPageLoader label="Loading warehouse reports…" />}
        {report.isError && <QueryErrorAlert error={report.error} onRetry={() => void report.refetch()} />}
        {report.data && <>
          <Group>
            <Button variant="light" disabled={download.isPending} onClick={() => download.mutate('inventory')}>Download inventory CSV</Button>
            <Button variant="light" disabled={download.isPending} onClick={() => download.mutate('movements')}>Download movement CSV</Button>
          </Group>
          {download.isError && <QueryErrorAlert error={download.error} title="Could not download CSV" />}
          <Grid>
            <Grid.Col span={{ base: 12, lg: 6 }}><CapacitySnapshot snapshot={report.data.map} /></Grid.Col>
            <Grid.Col span={{ base: 12, lg: 6 }}><MovementTrends trends={report.data.trends} period={report.data.period} /></Grid.Col>
          </Grid>
          <ReportInventory inventory={report.data.inventory} />
          <ReportActivity recent={report.data.recent} rejections={report.data.rejections} />
        </>}
      </Stack>
    </>
  );
}
