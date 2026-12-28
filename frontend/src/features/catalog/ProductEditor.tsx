import { Alert, Button, Checkbox, Group, Modal, Stack, TextInput } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useState, type FormEvent } from 'react';

import { errorMessage } from '@/api/errors';

import { useSaveProduct, type Product } from './api';

export function ProductEditor({ product, onClose }: { product: Product | null; onClose: () => void }) {
  const [sku, setSku] = useState(product?.sku ?? '');
  const [name, setName] = useState(product?.display_name ?? '');
  const [category, setCategory] = useState(product?.category_code ?? '');
  const [expiry, setExpiry] = useState(product?.tracks_expiry ?? false);
  const [active, setActive] = useState(product?.is_active ?? true);
  const mutation = useSaveProduct(product);
  const changes = product ? {
    ...(name.trim() !== product.display_name ? { display_name: name } : {}),
    ...(product.is_active && !active ? { is_active: false } : {}),
  } : null;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (changes && !Object.keys(changes).length) return;
    mutation.mutate(changes ?? {
      sku, display_name: name, category_code: category, tracks_expiry: expiry, is_active: active,
    }, {
      onSuccess: () => {
        notifications.show({ color: 'green', message: product ? 'Product updated.' : 'Product created.' });
        onClose();
      },
    });
  }

  return (
    <Modal opened onClose={onClose} title={product ? `Edit ${product.sku}` : 'Create product'}>
      <form onSubmit={submit}>
        <Stack gap="sm">
          <TextInput label="SKU" value={sku} onChange={(e) => setSku(e.currentTarget.value)} required maxLength={64} readOnly={!!product} />
          <TextInput label="Product name" value={name} onChange={(e) => setName(e.currentTarget.value)} required maxLength={120} />
          <TextInput label="Category code" value={category} onChange={(e) => setCategory(e.currentTarget.value)} required maxLength={32} readOnly={!!product} />
          <Checkbox label="Tracks expiry" checked={expiry} onChange={(e) => setExpiry(e.currentTarget.checked)} disabled={!!product} />
          <Checkbox label="Active for new receipts" checked={active} onChange={(e) => setActive(e.currentTarget.checked)} disabled={product?.is_active === false} />
          {mutation.isError && <Alert color="red" role="alert">{errorMessage(mutation.error)}</Alert>}
          <Group justify="flex-end">
            <Button variant="default" type="button" onClick={onClose}>Cancel</Button>
            <Button type="submit" loading={mutation.isPending} disabled={changes !== null && !Object.keys(changes).length}>
              {product ? 'Save product' : 'Create product'}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
