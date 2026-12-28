import { Button, Group, Stack, TextInput } from '@mantine/core';
import { useState, type FormEvent } from 'react';

import { PagedRows } from '@/components/PagedRows';

import { useLots, type LotOption } from './api';

export function LotPicker({ add, excluded }: { add: (lot: LotOption) => void; excluded: readonly string[] }) {
  const [input, setInput] = useState('');
  const [sku, setSku] = useState('');
  const [page, setPage] = useState(1);
  const query = useLots(sku, page);

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSku(input.trim());
    setPage(1);
  }

  return (
    <Stack gap="xs">
      <form onSubmit={search}>
        <Group align="end" gap="xs">
          <TextInput label="Find lots by SKU" required value={input} onChange={(event) => setInput(event.currentTarget.value)} />
          <Button type="submit" variant="light">Find lots</Button>
        </Group>
      </form>
      {sku && <PagedRows query={query} page={page} onPage={setPage} empty="No lots match this SKU." render={(rows) => (
        <Group gap="xs">
          {rows.map((lot) => <Button key={lot.id} variant="default" disabled={excluded.includes(lot.id)} onClick={() => add(lot)}>
            Add {lot.lot_code}
          </Button>)}
        </Group>
      )} />}
    </Stack>
  );
}
