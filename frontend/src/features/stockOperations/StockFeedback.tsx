import { Alert, Button, Group, List, Stack, Text } from '@mantine/core';

import { ApiError, errorMessage } from '@/api/errors';

import type { useStockSubmission } from './api';

export function StockFeedback({ submission }: { submission: ReturnType<typeof useStockSubmission> }) {
  const { reference, error, pending, retry } = submission;
  const apiError = error instanceof ApiError ? error : null;
  const fieldErrors = Object.entries(apiError?.fields ?? {});
  if (reference) return <Alert color="green" role="status">Operation reference: {reference}</Alert>;
  if (pending && retry) return <Alert role="status">Retrying submission…</Alert>;
  if (!error && !retry) return null;

  return (
    <Alert color="red" role="alert">
      <Stack gap="xs">
        <Text>{fieldErrors.length ? 'Check the values below.' : errorMessage(error)}</Text>
        {fieldErrors.length > 0 && (
          <List size="sm">
            {fieldErrors.map(([field, messages]) => (
              <List.Item key={field}>{field.replaceAll('_', ' ')}: {messages.join(' ')}</List.Item>
            ))}
          </List>
        )}
        {apiError?.reference && <Text>Rejection reference: {apiError.reference}</Text>}
        {retry && <Group><Button onClick={() => void retry()} loading={pending}>Retry submission</Button></Group>}
      </Stack>
    </Alert>
  );
}
