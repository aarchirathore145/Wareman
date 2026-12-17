import { IconArrowsExchange, IconBan, IconCircleCheck, IconPackage } from '@tabler/icons-react';
import { memo, type ReactNode } from 'react';

import { cellAccessibleName, cellPalletNumber, cellState, splitPalletNumber, type GridCell } from '../grid';
import classes from './WarehouseGrid.module.css';

interface LocationCellProps {
  location: GridCell;
  selected: boolean;
  eligible?: boolean;
  onSelect: (code: string) => void;
}

/**
 * One bay. Memoised: the map re-polls every few seconds, and thanks to React
 * Query's structural sharing unchanged cells keep the same object identity,
 * so only bays whose data actually changed re-render.
 */
export const LocationCell = memo(function LocationCell({ location, selected, onSelect, eligible }: LocationCellProps) {
  const state = cellState(location);

  let icon: ReactNode;
  let caption: ReactNode;
  if (state === 'occupied') {
    icon = <IconPackage size={18} stroke={1.75} className={classes.icon} aria-hidden />;
    const { head, tail } = splitPalletNumber(cellPalletNumber(location) ?? '');
    caption = (
      <>
        <span className={classes.captionHead}>{head}</span>
        <span className={head ? classes.captionTail : undefined}>{tail}</span>
      </>
    );
  } else if (state === 'transfer') {
    icon = <IconArrowsExchange size={18} stroke={1.75} className={classes.icon} aria-hidden />;
    caption = (
      <>
        Transfer<span className={classes.captionExtra}> point</span>
      </>
    );
  } else if (state === 'blocked') {
    icon = <IconBan size={18} stroke={1.75} className={classes.icon} aria-hidden />;
    caption = 'Blocked';
  } else {
    icon = <IconCircleCheck size={18} stroke={1.75} className={classes.icon} aria-hidden />;
    caption = eligible ? 'Eligible' : 'Free';
  }

  return (
    <button
      type="button"
      className={classes.cell}
      data-state={state}
      data-selected={selected || undefined}
      data-eligible={eligible || undefined}
      data-testid={`cell-${location.code}`}
      aria-label={`${cellAccessibleName(location)}${eligible ? ', eligible rack' : ''}`}
      aria-pressed={selected}
      onClick={() => onSelect(location.code)}
    >
      <span className={classes.code}>{location.code}</span>
      {icon}
      <span className={classes.caption}>{caption}</span>
    </button>
  );
});
