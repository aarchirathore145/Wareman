import { Button, Group, Paper, Stack, Text, TextInput, Textarea } from '@mantine/core';
import { useState, type FormEvent } from 'react';

import { useAuth } from '@/auth/context';
import type { SubmitStockCommand } from '@/features/stockOperations/api';

import { LotPicker } from './LotPicker';
import type { Adjustment, LotOption } from './api';

export function RequestAdjustmentForm({ code, revision, disabled, submit }: {
  code: string; revision: string; disabled: boolean; submit: SubmitStockCommand;
}) {
  const [lots, setLots] = useState<LotOption[]>([]);
  const [expectedRevision] = useState(revision);

  async function request(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    if (await submit({
      path: 'request-adjustment',
      data: {
        code, expected_revision: expectedRevision, reason: String(data.get('reason') ?? ''),
        count_id: String(data.get('count') ?? '').trim() || undefined,
        lines: lots.map((lot) => ({ lot_id: lot.id, units: String(data.get(lot.id) ?? '') })),
      },
    })) {
      form.reset();
      setLots([]);
    }
  }

  return (
    <Stack>
      <LotPicker excluded={lots.map((lot) => lot.id)} add={(lot) => setLots([...lots, lot])} />
      <form onSubmit={(event) => void request(event)}>
        <Stack gap="xs">
          {lots.map((lot) => (
            <Group key={lot.id} align="end">
              <TextInput name={lot.id} label={`Signed change for ${lot.sku} / ${lot.lot_code}`} required pattern="-?[0-9]+" maxLength={20} />
              <Button variant="subtle" onClick={() => setLots(lots.filter((item) => item.id !== lot.id))}>Remove {lot.lot_code}</Button>
            </Group>
          ))}
          <TextInput name="count" label="Linked count ID (optional)" inputMode="numeric" pattern="[0-9]+" maxLength={19} />
          <Textarea name="reason" label="Adjustment reason" required maxLength={500} />
          <Button type="submit" disabled={disabled || !lots.length} w="fit-content">Request adjustment</Button>
        </Stack>
      </form>
    </Stack>
  );
}

export function AdjustmentCard({ adjustment, disabled, submit }: {
  adjustment: Adjustment; disabled: boolean; submit: SubmitStockCommand;
}) {
  const { can, user } = useAuth();
  const [reject, setReject] = useState(false);
  const data = { code: adjustment.code, adjustment_id: adjustment.id };

  function rejectRequest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const reason = String(new FormData(event.currentTarget).get('reason') ?? '');
    void submit({ path: 'reject-adjustment', data: { ...data, reason } });
  }

  return (
    <Paper p="sm" withBorder component="article" aria-label={`Adjustment ${adjustment.id}`}>
      <Stack gap="xs">
        <Text fw={600}>Adjustment {adjustment.id} · {adjustment.code} · {adjustment.status}</Text>
        <Text size="sm">Requested by {adjustment.requester} · {adjustment.request_reason}</Text>
        {adjustment.count_id && <Text size="sm">Count {adjustment.count_id}</Text>}
        {adjustment.lines.map((line) => <Text key={line.lot_id} size="sm">{line.sku} / {line.lot_code} · {line.units_delta}</Text>)}
        {adjustment.reviewer && <Text size="sm">Reviewed by {adjustment.reviewer}{adjustment.review_reason && ` · ${adjustment.review_reason}`}</Text>}
        {can('review_adjustments') && adjustment.status === 'pending' && (
          <>
            <Group>
              {String(user?.id) !== adjustment.requester_id && <Button disabled={disabled} onClick={() => void submit({ path: 'approve-adjustment', data })}>Approve adjustment</Button>}
              <Button variant="light" disabled={disabled} onClick={() => setReject(!reject)}>Reject adjustment</Button>
            </Group>
            {reject && <form onSubmit={rejectRequest}><Group align="end">
              <Textarea name="reason" label="Rejection reason" required maxLength={500} />
              <Button type="submit" color="red" disabled={disabled}>Confirm rejection</Button>
            </Group></form>}
          </>
        )}
      </Stack>
    </Paper>
  );
}
