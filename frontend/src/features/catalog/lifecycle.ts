import type { PalletContents } from './api';

export const STATE_LABEL: Record<PalletContents['state'], string> = {
  DRAFT: 'Draft', VOID: 'Void', STAGED_IN: 'Inbound staging', STORED: 'In storage',
  STAGED_OUT: 'Outbound staging', DISPATCHED: 'Dispatched',
};
