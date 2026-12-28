import { Tabs } from '@mantine/core';
import { useState } from 'react';
import { useSearchParams } from 'react-router';

import { useAuth } from '@/auth/context';
import { PageHeader } from '@/components/PageHeader';

import { AuditPanel } from './AuditPanel';
import { PalletTimeline, WarehouseMovements } from './MovementPanels';

export function HistoryPage() {
  const { can } = useAuth();
  const fullHistory = can('view_warehouse_history');
  const [params] = useSearchParams();
  const [tab, setTab] = useState<string | null>('pallet');
  const active = fullHistory ? (tab ?? 'pallet') : 'pallet';
  const initialCode = params.get('code') ?? '';
  return <>
    <PageHeader title="Movement and audit history" />
    <Tabs value={active} onChange={setTab} keepMounted={false}>
      <Tabs.List>
        <Tabs.Tab value="pallet">Pallet timeline</Tabs.Tab>
        {fullHistory && <Tabs.Tab value="movements">Warehouse movements</Tabs.Tab>}
        {fullHistory && <Tabs.Tab value="audit">Audit review</Tabs.Tab>}
      </Tabs.List>
      <Tabs.Panel value="pallet" pt="md"><PalletTimeline initialCode={initialCode} canInspect={fullHistory} /></Tabs.Panel>
      {fullHistory && <Tabs.Panel value="movements" pt="md"><WarehouseMovements /></Tabs.Panel>}
      {fullHistory && <Tabs.Panel value="audit" pt="md"><AuditPanel /></Tabs.Panel>}
    </Tabs>
  </>;
}
