import { createAccountRecordStore } from '@/records/account';
import type { Journal, Order } from './index';

export const useFootprints = createAccountRecordStore<Journal, { sort: Order }>(
  'footprints', 'line', (now, { sort }) => ({ ...now, sort }),
);
