import { Button, Group, Stack, TextInput, Textarea } from '@mantine/core';
import { useState, type FormEvent } from 'react';

import type { SubmitStockCommand } from '@/features/stockOperations/api';

import type { QueuePallet } from './api';

interface SubmissionProps {
  disabled: boolean;
  submit: SubmitStockCommand;
}

function formText(data: FormData, field: string): string {
  return String(data.get(field) ?? '').trim();
}

export function RegisterDraftForm({ disabled, submit }: SubmissionProps) {
  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    if (await submit({ path: 'drafts', data: {
      code: formText(data, 'code'), receipt_reference: formText(data, 'receipt'), category_code: formText(data, 'category'),
    } })) form.reset();
  }

  return (
    <form onSubmit={(event) => void register(event)}>
      <Stack gap="xs">
        <TextInput name="code" label="Pallet code" maxLength={32} required disabled={disabled} />
        <TextInput name="receipt" label="Inbound reference" maxLength={64} required disabled={disabled} />
        <TextInput name="category" label="Category code" maxLength={32} required disabled={disabled} />
        <Button type="submit" disabled={disabled} w="fit-content">Register draft</Button>
      </Stack>
    </form>
  );
}

interface DraftActionsProps extends SubmissionProps {
  pallet: QueuePallet;
  editLine: { item: QueuePallet['lines'][number]; revision: string } | null;
  stopEditing: () => void;
}

export function DraftActions({ pallet, editLine, stopEditing, disabled, submit }: DraftActionsProps) {
  const [voidRevision, setVoidRevision] = useState<string | null>(null);
  const [receiveRevision, setReceiveRevision] = useState<string | null>(null);

  async function saveLine(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    if (await submit({ path: 'draft-lines', data: {
      code: pallet.code, expected_revision: editLine?.revision ?? pallet.revision, sku: formText(data, 'sku'), lot_code: formText(data, 'lot'),
      units: formText(data, 'units'), expiry_date: formText(data, 'expiry') || null,
      line_id: editLine?.item.line_id,
    } })) {
      form.reset();
      stopEditing();
    }
  }

  async function confirmReceipt(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (receiveRevision === null) return;
    const data = new FormData(event.currentTarget);
    if (await submit({
      path: 'receive', data: { code: pallet.code, expected_revision: receiveRevision, receipt_reference: formText(data, 'reference') },
    })) setReceiveRevision(null);
  }

  async function voidDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (voidRevision === null) return;
    const data = new FormData(event.currentTarget);
    if (await submit({ path: 'void', data: { code: pallet.code, expected_revision: voidRevision, reason: formText(data, 'reason') } })) {
      setVoidRevision(null);
    }
  }

  return (
    <Stack gap="md">
      <form key={editLine?.item.line_id ?? 'new'} onSubmit={(event) => void saveLine(event)}>
        <Stack gap="xs">
          <TextInput name="sku" label="SKU" defaultValue={editLine?.item.sku ?? ''} maxLength={64} required disabled={disabled} />
          <TextInput name="lot" label="Lot code" defaultValue={editLine?.item.lot_code ?? ''} maxLength={64} required disabled={disabled} />
          <TextInput name="units" label="Quantity" defaultValue={editLine?.item.units ?? ''} inputMode="numeric" pattern="[0-9]+" maxLength={19} required disabled={disabled} />
          <TextInput name="expiry" label="Expiry date" type="date" defaultValue={editLine?.item.expiry_date ?? ''} disabled={disabled} />
          <Group gap="xs">
            <Button type="submit" disabled={disabled}>{editLine ? 'Save line' : 'Add line'}</Button>
            {editLine && <Button variant="default" disabled={disabled} onClick={stopEditing}>Cancel edit</Button>}
          </Group>
        </Stack>
      </form>
      <Group gap="xs">
        <Button variant="light" disabled={disabled} onClick={() => { setReceiveRevision(receiveRevision === null ? pallet.revision : null); setVoidRevision(null); }}>
          Receive pallet
        </Button>
        <Button variant="subtle" color="red" disabled={disabled} onClick={() => { setVoidRevision(voidRevision === null ? pallet.revision : null); setReceiveRevision(null); }}>
          Void draft
        </Button>
      </Group>
      {receiveRevision !== null && (
        <form onSubmit={(event) => void confirmReceipt(event)}>
          <Group align="end">
            <TextInput name="reference" label="Confirm inbound reference" defaultValue={pallet.receipt_reference} maxLength={64} required disabled={disabled} />
            <Button type="submit" disabled={disabled}>Confirm receipt</Button>
          </Group>
        </form>
      )}
      {voidRevision !== null && (
        <form onSubmit={(event) => void voidDraft(event)}>
          <Group align="end">
            <Textarea name="reason" label="Void reason" maxLength={500} required disabled={disabled} />
            <Button type="submit" color="red" disabled={disabled}>Confirm void</Button>
          </Group>
        </form>
      )}
    </Stack>
  );
}
