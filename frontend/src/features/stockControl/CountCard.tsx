import { Button, Group, Paper, Stack, Table, Text, TextInput } from '@mantine/core';
import { useState, type FormEvent } from 'react';

import type { SubmitStockCommand } from '@/features/stockOperations/api';

import { LotPicker } from './LotPicker';
import type { Count, LotOption } from './api';

function CountObservations({ count, disabled, submit }: { count: Count; disabled: boolean; submit: SubmitStockCommand }) {
  const [extras, setExtras] = useState<LotOption[]>([]);
  const rows = [
    ...count.lines.map((line) => ({ id: line.lot_id, sku: line.sku, lot_code: line.lot_code })),
    ...extras,
  ];

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    void submit({
      path: 'submit-count',
      data: { code: count.code, count_id: count.id, lines: rows.map((lot) => ({
        lot_id: lot.id, units: String(data.get(lot.id) ?? ''),
      })) },
    });
  }

  return (
    <Stack gap="xs">
      <LotPicker excluded={rows.map((row) => row.id)} add={(lot) => setExtras([...extras, lot])} />
      <form onSubmit={save}>
        <Stack gap="xs">
          {rows.map((lot) => <TextInput key={lot.id} name={lot.id} required inputMode="numeric" pattern="[0-9]+" maxLength={19} label={`Observed ${lot.sku} / ${lot.lot_code}`} />)}
          <Button type="submit" disabled={disabled || !rows.length} w="fit-content">Submit count</Button>
        </Stack>
      </form>
    </Stack>
  );
}

export function CountCard({ count, canOperate, disabled, submit }: {
  count: Count; canOperate: boolean; disabled: boolean; submit: SubmitStockCommand;
}) {
  const [edit, setEdit] = useState(false);
  return (
    <Paper withBorder p="sm" component="article" aria-label={`Count ${count.id}`}>
      <Stack gap="xs">
        <Text fw={600}>Count {count.id} · {count.code} · {count.status}</Text>
        <Text size="sm">Opened by {count.opened_by} at revision {count.pallet_revision}</Text>
        <Table.ScrollContainer minWidth={420}>
          <Table>
            <Table.Thead><Table.Tr><Table.Th>SKU</Table.Th><Table.Th>Lot</Table.Th><Table.Th>Expected</Table.Th><Table.Th>Observed</Table.Th><Table.Th>Variance</Table.Th></Table.Tr></Table.Thead>
            <Table.Tbody>{count.lines.map((line) => (
              <Table.Tr key={line.lot_id}>
                <Table.Td>{line.sku}</Table.Td><Table.Td>{line.lot_code}</Table.Td>
                <Table.Td>{line.expected_units}</Table.Td><Table.Td>{line.observed_units ?? '—'}</Table.Td><Table.Td>{line.variance ?? '—'}</Table.Td>
              </Table.Tr>
            ))}</Table.Tbody>
          </Table>
        </Table.ScrollContainer>
        {canOperate && count.status === 'open' && (
          <>
            <Group><Button variant="light" disabled={disabled} onClick={() => setEdit(!edit)}>
              {edit ? 'Close observations' : 'Record observations'}
            </Button></Group>
            {edit && <CountObservations count={count} disabled={disabled} submit={submit} />}
          </>
        )}
      </Stack>
    </Paper>
  );
}
