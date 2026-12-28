import { RevisedWarehousePage } from './RevisedWarehousePage';
import { useWarehouseMode } from './revisedApi';
import { WarehousePage } from './WarehousePage';

export function WarehouseHome() {
  const { data } = useWarehouseMode();
  if (!data) return null;
  return data.mode === 'revised' ? <RevisedWarehousePage /> : <WarehousePage />;
}
