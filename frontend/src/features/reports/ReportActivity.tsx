import '@mantine/charts/styles.css';

import { BarChart } from '@mantine/charts';
import { SegmentedControl, Stack, Table, Text } from '@mantine/core';
import { useState } from 'react';

import { Panel } from '@/components/Panel';

import type { Report } from './api';

const series = [
  { name: 'receive', label: 'Receive', color: 'blue.6' },
  { name: 'load', label: 'Load', color: 'teal.6' },
  { name: 'transfer', label: 'Transfer', color: 'violet.6' },
  { name: 'unload', label: 'Unload', color: 'orange.6' },
  { name: 'return', label: 'Return to rack', color: 'cyan.6' },
  { name: 'dispatch', label: 'Dispatch', color: 'grape.6' },
] as const;

function actionLabel(action: string) {
  return series.find((item) => item.name === action)?.label ?? action;
}

export function MovementTrends({ trends, period }: Pick<Report, 'trends' | 'period'>) {
  const [view, setView] = useState('chart');
  const days = new Map<string, Record<string, number | string>>();
  for (const row of trends) {
    if (!days.has(row.day)) days.set(row.day, {
      day: row.day, receive: 0, load: 0, transfer: 0, unload: 0, return: 0, dispatch: 0,
    });
    days.get(row.day)![row.action] = row.count;
  }
  return <Panel title="Movement trends" actions={
    <SegmentedControl size="xs" value={view} onChange={setView} aria-label="Display movement trends as"
      data={[{ label: 'Chart', value: 'chart' }, { label: 'Table', value: 'table' }]} />
  }>
    <Text size="sm" mb="sm">{period.start} to {period.end}{period.location && ` · Location ${period.location}`}</Text>
    {trends.length === 0 ? <Text>No movements in this period.</Text> : view === 'chart' ? (
      <BarChart aria-label="Movement counts by day and action" h={280} data={[...days.values()]} dataKey="day"
        type="stacked" withLegend yAxisProps={{ allowDecimals: false }} series={[...series]} />
    ) : (
      <Table.ScrollContainer minWidth={320}>
        <Table>
          <Table.Thead><Table.Tr><Table.Th>Date</Table.Th><Table.Th>Action</Table.Th><Table.Th ta="right">Movements</Table.Th></Table.Tr></Table.Thead>
          <Table.Tbody>{trends.map((row) => <Table.Tr key={`${row.day}-${row.action}`}>
            <Table.Td>{row.day}</Table.Td><Table.Td>{actionLabel(row.action)}</Table.Td><Table.Td ta="right">{row.count}</Table.Td>
          </Table.Tr>)}</Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    )}
  </Panel>;
}

export function ReportActivity({ recent, rejections }: Pick<Report, 'recent' | 'rejections'>) {
  return <Stack>
    <Panel title="Recent activity">
      {recent.length === 0 ? <Text>No recorded movements.</Text> : (
        <Table.ScrollContainer minWidth={400}>
          <Table>
            <Table.Thead><Table.Tr><Table.Th>Time</Table.Th><Table.Th>Action</Table.Th><Table.Th>Pallet</Table.Th><Table.Th>Actor</Table.Th></Table.Tr></Table.Thead>
            <Table.Tbody>{recent.map((event) => <Table.Tr key={event.id}>
              <Table.Td>{new Date(event.occurred_at).toLocaleString()}</Table.Td>
              <Table.Td>{actionLabel(event.action)}</Table.Td><Table.Td>{event.code}</Table.Td><Table.Td>{event.actor}</Table.Td>
            </Table.Tr>)}</Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </Panel>
    <Panel title="Rejected operations in this period">
      {rejections.length === 0 ? <Text>No rejected operations in this period.</Text> : (
        <Table>
          <Table.Thead><Table.Tr><Table.Th>Reason</Table.Th><Table.Th ta="right">Attempts</Table.Th></Table.Tr></Table.Thead>
          <Table.Tbody>{rejections.map((row) => <Table.Tr key={row.reason_code}>
            <Table.Td>{row.reason_code.replaceAll('_', ' ')}</Table.Td><Table.Td ta="right">{row.count}</Table.Td>
          </Table.Tr>)}</Table.Tbody>
        </Table>
      )}
    </Panel>
  </Stack>;
}
