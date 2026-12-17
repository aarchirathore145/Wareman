import { Alert, Button, Group, NumberInput, Stack, TagsInput, Text, Textarea } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useState } from 'react';

import { errorMessage } from '@/api/errors';
import type { RevisedMapCell } from '@/api/types';

import { cellState } from '../grid';
import { useWarehouseLayoutChange } from '../revisedApi';
import { StateTag } from './MapLegend';

type Zone = NonNullable<RevisedMapCell['zone']>;

function MaintenanceControls({ cell }: { cell: RevisedMapCell }) {
  const [reason, setReason] = useState('');
  const mutation = useWarehouseLayoutChange();
  const blocked = cell.status === 'BLOCKED';

  function submit(event: React.FormEvent) {
    event.preventDefault();
    mutation.mutate(
      blocked ? { action: 'reopen', code: cell.code } : { action: 'block', code: cell.code, reason },
      {
        onSuccess: () => {
          setReason('');
          notifications.show({ color: 'green', message: `${cell.code} ${blocked ? 'reopened' : 'blocked'}.` });
        },
      },
    );
  }

  return (
    <form onSubmit={submit}>
      <Stack gap="xs">
        {!blocked && (
          <Textarea
            label="Maintenance reason"
            required
            value={reason}
            onChange={(event) => setReason(event.currentTarget.value)}
          />
        )}
        {mutation.isError && <Alert color="red" role="alert">{errorMessage(mutation.error)}</Alert>}
        <Button
          type="submit"
          loading={mutation.isPending}
          disabled={!blocked && !reason.trim()}
          variant={blocked ? 'light' : 'filled'}
        >
          {blocked ? 'Reopen rack' : 'Block rack'}
        </Button>
      </Stack>
    </form>
  );
}

function ZonePolicyForm({ zone, onClose }: { zone: Zone; onClose: () => void }) {
  const [original] = useState(zone);
  const [cap, setCap] = useState<number | string>(zone.occupied_slot_cap);
  const [categories, setCategories] = useState(zone.allowed_categories);
  const mutation = useWarehouseLayoutChange();
  const validCap = typeof cap === 'number' && Number.isInteger(cap) && cap >= 0 && cap <= zone.racks;
  const capChanged = cap !== original.occupied_slot_cap;
  const categoriesChanged = categories.length !== original.allowed_categories.length
    || categories.some((category) => !original.allowed_categories.includes(category));

  function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!validCap || (!capChanged && !categoriesChanged)) return;
    mutation.mutate(
      { action: 'zone', code: zone.code, policy: {
        ...(capChanged ? { occupied_slot_cap: cap } : {}),
        ...(categoriesChanged ? { allowed_categories: categories } : {}),
      } },
      {
        onSuccess: () => {
          notifications.show({ color: 'green', message: `Zone ${zone.code} updated.` });
          onClose();
        },
      },
    );
  }

  return (
    <form onSubmit={submit}>
      <Stack gap="xs">
        <NumberInput
          label="Occupied-slot cap"
          description={`${zone.occupied} occupied, ${zone.racks} racks`}
          min={0}
          max={zone.racks}
          allowDecimal={false}
          required
          value={cap}
          onChange={setCap}
        />
        <TagsInput
          label="Allowed category codes"
          description="Press Enter to add a code."
          value={categories}
          onChange={setCategories}
        />
        {mutation.isError && <Alert color="red" role="alert">{errorMessage(mutation.error)}</Alert>}
        <Group>
          <Button type="submit" loading={mutation.isPending} disabled={!validCap || (!capChanged && !categoriesChanged)}>Save zone rules</Button>
          <Button variant="default" onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
        </Group>
      </Stack>
    </form>
  );
}

export function RevisedLocationDetails({ cell, canManage }: { cell: RevisedMapCell; canManage: boolean }) {
  const [editingZone, setEditingZone] = useState(false);
  const { zone, pallet } = cell;

  return (
    <Stack gap="sm">
      <StateTag state={cellState(cell)} />
      {cell.status === 'DOCK' && <Text>A1 is the transfer point for staging. It has no rack capacity.</Text>}
      {pallet && (
        <Stack gap={4}>
          <Text fw={600}>Pallet {pallet.code}</Text>
          <Text size="sm">Category {pallet.category_code}</Text>
          {pallet.description && <Text size="sm">{pallet.description}</Text>}
        </Stack>
      )}
      {cell.maintenance_reason && <Text size="sm">Maintenance reason: {cell.maintenance_reason}</Text>}
      {zone && (
        <Stack gap={4}>
          <Text fw={600}>Zone {zone.code}</Text>
          <Text size="sm">{zone.occupied} occupied of {zone.occupied_slot_cap} allowed slots ({zone.racks} racks)</Text>
          <Text size="sm">Allowed categories: {zone.allowed_categories.join(', ') || 'None'}</Text>
          {canManage && (
            editingZone
              ? <ZonePolicyForm zone={zone} onClose={() => setEditingZone(false)} />
              : <Button variant="light" onClick={() => setEditingZone(true)}>Edit zone rules</Button>
          )}
        </Stack>
      )}
      {canManage && (cell.status === 'FREE' || cell.status === 'BLOCKED') && <MaintenanceControls cell={cell} />}
    </Stack>
  );
}
