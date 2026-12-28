import { IconChartBar, IconLayoutGrid, IconRobot, IconUsers, IconListDetails, IconSearch, IconTruck, IconClipboardList, IconHistory, type Icon } from '@tabler/icons-react';

import type { Capability } from '@/api/types';

interface NavItem {
  to: string;
  label: string;
  icon: Icon;
  /** Hidden from users without this capability (the route is also guarded). */
  capability?: Capability;
}

export const NAV_ITEMS: readonly NavItem[] = [
  { to: '/', label: 'Warehouse map', icon: IconLayoutGrid },
  { to: '/shuttle', label: 'Shuttle status', icon: IconRobot },
  { to: '/dashboard', label: 'Auditor dashboard', icon: IconChartBar, capability: 'view_dashboard' },
  { to: '/catalog', label: 'Product catalog', icon: IconListDetails },
  { to: '/stock', label: 'Stock search', icon: IconSearch },
  { to: '/dock', label: 'Dock queues', icon: IconTruck },
  { to: '/stock-control', label: 'Stock control', icon: IconClipboardList },
  { to: '/history', label: 'History', icon: IconHistory },
  { to: '/users', label: 'Users', icon: IconUsers, capability: 'manage_users' },
];
