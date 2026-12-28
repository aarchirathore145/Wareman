import { SegmentedControl, Table, Text } from '@mantine/core';
import { useState } from 'react';

import { Panel } from '@/components/Panel';
import { formatNumber } from '@/lib/format';

import type { Report } from './api';

const formatUnits = (units: string) => formatNumber(BigInt(units));

export function ReportInventory({ inventory }: { inventory: Report['inventory'] }) {
  const [group, setGroup] = useState('lot');
  const byLot = group === 'lot';
  const rows = byLot ? inventory.lots : inventory.products;
  return (
    <Panel title="On-hand inventory" actions={
      <SegmentedControl size="xs" aria-label="Group inventory by" value={group} onChange={setGroup}
        data={[{ label: 'SKU and lot', value: 'lot' }, { label: 'SKU', value: 'sku' }]} />
    }>
      {rows.length === 0 ? <Text>No on-hand inventory matches the search.</Text> : (
        <Table.ScrollContainer minWidth={640}>
          <Table>
            <Table.Thead><Table.Tr>
              <Table.Th>SKU</Table.Th><Table.Th>Product</Table.Th>{byLot && <Table.Th>Lot</Table.Th>}
              <Table.Th ta="right">Rack units</Table.Th><Table.Th ta="right">Dock units</Table.Th>
              <Table.Th ta="right">Total units</Table.Th><Table.Th ta="right">Pallets</Table.Th>
            </Table.Tr></Table.Thead>
            <Table.Tbody>{rows.map((row) => {
              const lot = 'lot_code' in row && typeof row.lot_code === 'string' ? row.lot_code : null;
              return <Table.Tr key={JSON.stringify([row.sku, lot])}>
                <Table.Td>{row.sku}</Table.Td><Table.Td>{row.product_name}</Table.Td>
                {byLot && <Table.Td>{lot}</Table.Td>}
                <Table.Td ta="right">{formatUnits(row.rack_units)}</Table.Td><Table.Td ta="right">{formatUnits(row.dock_units)}</Table.Td>
                <Table.Td ta="right">{formatUnits(row.units)}</Table.Td><Table.Td ta="right">{row.pallet_count}</Table.Td>
              </Table.Tr>;
            })}</Table.Tbody>
            <Table.Tfoot><Table.Tr>
              <Table.Th colSpan={byLot ? 3 : 2}>Total</Table.Th>
              <Table.Td ta="right">{formatUnits(inventory.total.rack_units)}</Table.Td>
              <Table.Td ta="right">{formatUnits(inventory.total.dock_units)}</Table.Td>
              <Table.Td ta="right">{formatUnits(inventory.total.units)}</Table.Td>
              <Table.Td ta="right">{inventory.total.pallet_count}</Table.Td>
            </Table.Tr></Table.Tfoot>
          </Table>
        </Table.ScrollContainer>
      )}
    </Panel>
  );
}
