import { Button, Group, Stack, TextInput, Textarea } from '@mantine/core';
import { useState, type FormEvent } from 'react';

import type { SubmitStockCommand } from './api';

interface FormProps {
  code: string;
  revision: string;
  disabled: boolean;
  submit: SubmitStockCommand;
}

function commandText(data: FormData, name: string): string {
  return String(data.get(name) ?? '').trim();
}

function RackInput({ disabled }: { disabled: boolean }) {
  return <TextInput name="destination" label="Destination rack" placeholder="B2" maxLength={2} required disabled={disabled} />;
}

export function StoredPalletActions({ code, revision, source, disabled, submit }: FormProps & { source: string }) {
  const [action, setAction] = useState<'transfer' | 'unload' | null>(null);

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const input = { code, expected_revision: revision, source };
    if (action === 'transfer') {
      if (await submit({ path: action, data: { ...input, destination: commandText(form, 'destination') } })) setAction(null);
    } else if (action === 'unload') {
      if (await submit({ path: action, data: { ...input, shipment_reference: commandText(form, 'shipment') } })) setAction(null);
    }
  }

  return (
    <Stack gap="xs">
      <Group gap="xs">
        <Button variant="light" disabled={disabled} onClick={() => setAction('transfer')}>Transfer pallet</Button>
        <Button variant="light" disabled={disabled} onClick={() => setAction('unload')}>Unload for shipment</Button>
      </Group>
      {action && (
        <form key={action} onSubmit={(event) => void confirm(event)}>
          <Stack gap="xs">
            {action === 'transfer'
              ? <RackInput disabled={disabled} />
              : <TextInput name="shipment" label="Shipment reference" maxLength={64} required disabled={disabled} />}
            <Group gap="xs">
              <Button type="submit" disabled={disabled}>{action === 'transfer' ? 'Confirm transfer' : 'Confirm unload'}</Button>
              <Button variant="default" disabled={disabled} onClick={() => setAction(null)}>Cancel</Button>
            </Group>
          </Stack>
        </form>
      )}
    </Stack>
  );
}

export function OutboundPalletActions({ code, revision, shipment, disabled, submit }: FormProps & { shipment: string }) {
  const [action, setAction] = useState<'return' | 'dispatch' | null>(null);

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const input = { code, expected_revision: revision };
    if (action === 'return') {
      if (await submit({ path: action, data: {
        ...input, destination: commandText(form, 'destination'), reason: commandText(form, 'reason'),
      } })) setAction(null);
    } else if (action === 'dispatch') {
      if (await submit({ path: action, data: { ...input, shipment_reference: commandText(form, 'shipment') } })) setAction(null);
    }
  }

  return (
    <Stack gap="xs">
      <Group gap="xs">
        <Button variant="light" disabled={disabled} onClick={() => setAction('return')}>Return to rack</Button>
        <Button variant="light" disabled={disabled} onClick={() => setAction('dispatch')}>Dispatch pallet</Button>
      </Group>
      {action && (
        <form key={action} onSubmit={(event) => void confirm(event)}>
          <Stack gap="xs">
            {action === 'return' ? (
              <>
                <RackInput disabled={disabled} />
                <Textarea name="reason" label="Return reason" maxLength={500} required disabled={disabled} />
              </>
            ) : <TextInput name="shipment" label="Confirm shipment reference" defaultValue={shipment} maxLength={64} required disabled={disabled} />}
            <Group gap="xs">
              <Button type="submit" disabled={disabled}>{action === 'return' ? 'Confirm return' : 'Confirm dispatch'}</Button>
              <Button variant="default" disabled={disabled} onClick={() => setAction(null)}>Cancel</Button>
            </Group>
          </Stack>
        </form>
      )}
    </Stack>
  );
}
