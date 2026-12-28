import { warehouseReportKey } from '@/features/reports/api';
import { useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { api } from '@/api/client';
import { ApiError } from '@/api/errors';
import type { components } from '@/api/schema.gen';

type Schemas = components['schemas'];
type StockResult = Schemas['StockResult'];
type Command<Path, Body> = { path: Path; data: Omit<Body, 'request_key'> };

type DockCommand =
  | Command<'drafts', Schemas['RegisterDraftRequest']>
  | Command<'draft-lines', Schemas['EditDraftLineRequest']>
  | Command<'receive', Schemas['ReceiveRequest']>
  | Command<'void', Schemas['VoidDraftRequest']>;
type PlacementCommand =
  | Command<'load', Schemas['LoadRequest']>
  | Command<'transfer', Schemas['TransferRequest']>
  | Command<'unload', Schemas['UnloadRequest']>
  | Command<'return', Schemas['ReturnRequest']>
  | Command<'dispatch', Schemas['DispatchRequest']>;
type StockControlCommand =
  | Command<'open-count', Schemas['PalletCommandRequest']>
  | Command<'submit-count', Schemas['SubmitCountInputRequest']>
  | Command<'request-adjustment', Schemas['RequestAdjustmentInputRequest']>
  | Command<'approve-adjustment', Schemas['ReviewAdjustmentInputRequest']>
  | Command<'reject-adjustment', Schemas['RejectAdjustmentInputRequest']>;
type StockCommand = DockCommand | PlacementCommand | StockControlCommand;
type Submission = StockCommand & { requestKey: string };
export type SubmitStockCommand = (command: StockCommand) => Promise<boolean>;

const dockPaths = new Set<StockCommand['path']>(['drafts', 'draft-lines', 'receive', 'void']);
const controlPaths = new Set<StockCommand['path']>(['open-count', 'submit-count', 'request-adjustment', 'approve-adjustment', 'reject-adjustment']);
const inventoryQueries = [
  warehouseReportKey, ['stock-control'], ['history'],
  ['dock-queues'], ['revised-warehouse-map'], ['warehouse-placement-pallets'], ['stock-search'], ['pallet-contents'],
];

export function useStockSubmission(onSuccess?: (command: StockCommand) => void) {
  const client = useQueryClient();
  const running = useRef(false);
  const [retry, setRetry] = useState<Submission | null>(null);
  const refreshInventory = () => Promise.all(inventoryQueries.map(
    (queryKey) => client.invalidateQueries({ queryKey }),
  ));
  const mutation = useMutation({
    mutationFn: (command: Submission) => {
      const group = dockPaths.has(command.path) ? 'dock' : controlPaths.has(command.path) ? 'stock-control' : 'stock';
      return api.post<StockResult>(
        `/api/v1/${group}/${command.path}/`, { ...command.data, request_key: command.requestKey },
      );
    },
    onSuccess: (_outcome, command) => {
      onSuccess?.(command);
      return refreshInventory();
    },
    onError: (error) => {
      if (error instanceof ApiError && error.reference) return refreshInventory();
      return undefined;
    },
  });

  async function send(command: Submission) {
    if (running.current) return false;
    running.current = true;
    try {
      await mutation.mutateAsync(command);
      setRetry(null);
      return true;
    } catch (error) {
      setRetry(error instanceof ApiError && error.isRetryable ? command : null);
      return false;
    } finally {
      running.current = false;
    }
  }

  const submit: SubmitStockCommand = (command) => send({ ...command, requestKey: crypto.randomUUID() });
  return {
    submit,
    reference: mutation.data?.reference,
    error: mutation.error,
    pending: mutation.isPending,
    disabled: mutation.isPending || retry !== null,
    retry: retry ? () => send(retry) : undefined,
  };
}
