import { Alert, Button, Group, Stack, Table, Text, Textarea } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useState, type FormEvent } from 'react';
import { Link } from 'react-router';

import { errorMessage } from '@/api/errors';
import { useAuth } from '@/auth/context';
import { FullPageLoader } from '@/components/FullPageLoader';
import { QueryErrorAlert } from '@/components/QueryErrorAlert';

import { usePalletContents, useSaveMetadata, type PalletContents } from './api';

import { STATE_LABEL } from './lifecycle';

function MetadataForm({ pallet, onClose }: { pallet: PalletContents; onClose: () => void }) {
  const [original] = useState(pallet);
  const [description, setDescription] = useState(pallet.display_description);
  const [notes, setNotes] = useState(pallet.handling_notes);
  const save = useSaveMetadata(pallet.code);
  const changes = {
    ...(description.trim() !== original.display_description ? { display_description: description } : {}),
    ...(notes.trim() !== original.handling_notes ? { handling_notes: notes } : {}),
  };

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!Object.keys(changes).length) return;
    save.mutate(changes, {
      onSuccess: () => {
        notifications.show({ color: 'green', message: 'Pallet metadata updated.' });
        onClose();
      },
    });
  }

  return (
    <form onSubmit={submit}>
      <Stack gap="xs">
        <Textarea label="Display description" value={description} onChange={(e) => setDescription(e.currentTarget.value)} />
        <Textarea label="Handling notes" value={notes} onChange={(e) => setNotes(e.currentTarget.value)} />
        {save.isError && <Alert role="alert" color="red">{errorMessage(save.error)}</Alert>}
        <Group>
          <Button type="submit" loading={save.isPending} disabled={!Object.keys(changes).length}>Save metadata</Button>
          <Button type="button" variant="default" onClick={onClose}>Cancel</Button>
        </Group>
      </Stack>
    </form>
  );
}

export function PalletContentsPanel({ code }: { code: string }) {
  const detail = usePalletContents(code);
  const { can } = useAuth();
  const [editing, setEditing] = useState(false);
  if (detail.isPending) return <FullPageLoader label="Loading pallet contents…" />;
  if (detail.isError) return <QueryErrorAlert error={detail.error} onRetry={() => void detail.refetch()} />;
  const pallet = detail.data;
  const historical = pallet.state === 'DISPATCHED';

  return (
    <Stack>
      <Group gap="md">
        <Text fw={600}>{STATE_LABEL[pallet.state]}</Text>
        <Text>{pallet.location_code ?? 'No current location'}</Text>
        <Text>{pallet.category_code ?? 'No category'}</Text>
      </Group>
      <Group gap="xs">
        <Button component={Link} variant="subtle" to={`/history?${new URLSearchParams({ code: pallet.code })}`}>Movement timeline</Button>
        {can('operate_stock') && !historical && pallet.state !== 'DRAFT' && pallet.state !== 'VOID' && (
          <Button component={Link} variant="subtle" to={`/stock-control?${new URLSearchParams({ code: pallet.code })}`}>Stock control</Button>
        )}
      </Group>
      <Text size="sm">Receipt {pallet.receipt_reference}</Text>
      {pallet.shipment_reference && <Text size="sm">Shipment {pallet.shipment_reference}</Text>}
      {editing && can('manage_catalog') ? (
        <MetadataForm pallet={pallet} onClose={() => setEditing(false)} />
      ) : (
        <>
          <Text>{pallet.display_description || 'No description'}</Text>
          <Text>{pallet.handling_notes || 'No handling notes'}</Text>
          {can('manage_catalog') && <Button variant="light" onClick={() => setEditing(true)}>Edit metadata</Button>}
        </>
      )}
      {historical && <Alert>Final dispatched contents. These units are outside on-hand stock.</Alert>}
      {pallet.lines.length ? (
        <Table.ScrollContainer minWidth={560}>
          <Table>
            <Table.Thead><Table.Tr>
              <Table.Th>SKU</Table.Th><Table.Th>Product</Table.Th><Table.Th>Lot</Table.Th>
              <Table.Th>Expiry</Table.Th><Table.Th>Units</Table.Th><Table.Th>On hand</Table.Th>
            </Table.Tr></Table.Thead>
            <Table.Tbody>{pallet.lines.map((line) => (
              <Table.Tr key={JSON.stringify([line.sku, line.lot_code])}>
                <Table.Td>{line.sku}</Table.Td><Table.Td>{line.product_name}</Table.Td>
                <Table.Td>{line.lot_code}</Table.Td><Table.Td>{line.expiry_date ?? '—'}</Table.Td>
                <Table.Td>{line.units}</Table.Td><Table.Td>{line.on_hand_units}</Table.Td>
              </Table.Tr>
            ))}</Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      ) : <Text c="dimmed">This pallet has no itemized contents.</Text>}
    </Stack>
  );
}
