import { Button, Group, Select, TextInput } from '@mantine/core';
import type { FormEvent } from 'react';

import type { Filters } from './api';

export interface FilterField {
  key: string;
  label: string;
  type?: string;
  options?: { value: string; label: string }[];
}

const dates: FilterField[] = [
  { key: 'start', label: 'Start date', type: 'date' },
  { key: 'end', label: 'End date', type: 'date' },
];

export function HistoryFilters({ fields, apply }: { fields: FilterField[]; apply: (filters: Filters) => void }) {
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    apply(Object.fromEntries(
      Array.from(new FormData(event.currentTarget))
        .map(([key, value]) => [key, String(value).trim()])
        .filter(([, value]) => value),
    ));
  }

  return (
    <form onSubmit={submit}>
      <Group align="end" mb="sm">
        {[...fields, ...dates].map((field) => field.options
          ? <Select key={field.key} name={field.key} label={field.label} data={field.options} clearable />
          : <TextInput key={field.key} name={field.key} label={field.label} type={field.type} />)}
        <Button type="submit">Apply filters</Button>
      </Group>
    </form>
  );
}
