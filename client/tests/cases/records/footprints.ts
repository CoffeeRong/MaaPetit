import { useFootprints } from '@/records/footprints/store';
import { ME, type RecordPages } from '../pages';

export default {
  open: () => useFootprints.getState().load(),
  changes: [[() => useFootprints.getState().change({ sort: 'gap' }), { account_key: ME, sort: 'gap' }]],
  shown: () => {
    const { accountKey, sort } = useFootprints.getState().record!;
    return { account_key: accountKey, sort };
  },
} satisfies RecordPages;
