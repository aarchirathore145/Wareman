import { join } from 'node:path';

export const ROLES = ['admin', 'auditor', 'technician'] as const;
export type Role = (typeof ROLES)[number];

export const ROLE_LABEL: Record<Role, string> = {
  admin: 'Admin',
  auditor: 'Auditor',
  technician: 'Technician',
};

export const API_BASE_URL = (
  process.env.API_BASE_URL ||
  process.env.VITE_API_BASE_URL ||
  process.env.REACT_APP_API_BASE_URL ||
  'http://127.0.0.1:8000'
).replace(/\/+$/, '');

export function credentials(role: Role): { email: string; password: string } {
  const prefix = `EVAL_${role.toUpperCase()}`;
  const email = process.env[`${prefix}_EMAIL`] || `demo_${role}@example.test`;
  const password = process.env[`${prefix}_PASSWORD`];
  if (!password) {
    throw new Error(`${prefix}_PASSWORD is not set. See README "End-to-end tests".`);
  }
  return { email, password };
}

/** Where auth.setup.ts saves each role's signed-in browser state. */
export function storageStatePath(role: Role): string {
  return join(import.meta.dirname, '..', '.auth', `${role}.json`);
}

let counter = 0;
/** Unique, upper-case, collision-resistant suffix for test data (e.g. "MJ3K9Q2A1"). */
export function uniqueSuffix(): string {
  counter += 1;
  return `${Date.now().toString(36)}${counter}${Math.random().toString(36).slice(2, 4)}`.toUpperCase();
}
