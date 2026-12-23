import { createBrowserRouter } from 'react-router';

import { RequireAuth, RequireCapability } from '@/auth/guards';
import { ShuttlePage } from '@/features/shuttle/ShuttlePage';
import { WarehouseHome } from '@/features/warehouse/WarehouseHome';
import { LoginPage } from '@/pages/LoginPage';
import { NotFoundPage } from '@/pages/NotFoundPage';
import { RouteErrorPage } from '@/pages/RouteErrorPage';

import { AppLayout } from './AppLayout';

export const router = createBrowserRouter([
  { path: '/login', element: <LoginPage />, errorElement: <RouteErrorPage /> },
  {
    element: <RequireAuth />,
    errorElement: <RouteErrorPage />,
    children: [
      {
        element: <AppLayout />,
        children: [
          { index: true, element: <WarehouseHome /> },
          { path: 'catalog', lazy: async () => ({
            Component: (await import('@/features/catalog/ProductCatalogPage')).ProductCatalogPage,
          }) },
          { path: 'stock', lazy: async () => ({
            Component: (await import('@/features/catalog/StockSearchPage')).StockSearchPage,
          }) },
          { path: 'dock', lazy: async () => ({
            Component: (await import('@/features/dock/DockPage')).DockPage,
          }) },
          { path: 'stock-control', lazy: async () => ({
            Component: (await import('@/features/stockControl/StockControlPage')).StockControlPage,
          }) },
          { path: 'history', lazy: async () => ({
            Component: (await import('@/features/history/HistoryPage')).HistoryPage,
          }) },
          { path: 'shuttle', element: <ShuttlePage /> },
          {
            element: <RequireCapability capability="view_dashboard" />,
            children: [
              {
                path: 'dashboard',
                // Code-split: the charting library is only downloaded by users who open it.
                lazy: async () => ({
                  Component: (await import('@/features/dashboard/DashboardPage')).DashboardPage,
                }),
              },
            ],
          },
          {
            element: <RequireCapability capability="manage_users" />,
            children: [
              {
                path: 'users',
                lazy: async () => ({
                  Component: (await import('@/features/users/UsersPage')).UsersPage,
                }),
              },
            ],
          },
          { path: '*', element: <NotFoundPage /> },
        ],
      },
    ],
  },
]);
