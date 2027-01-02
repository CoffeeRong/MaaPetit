import { startFootprintScan } from '@/flows/footprintScan';
import { useFootprints } from '@/records/footprints/store';
import type { TaskPage } from '../pages';

export default { open: () => useFootprints.getState().load(), start: startFootprintScan } satisfies TaskPage;
