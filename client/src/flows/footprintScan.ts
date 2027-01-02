/** 扫描只提交观察结果，进度由主机按账号保存。 */
import { create } from 'zustand';
import { createScanRun, type RunProgress } from '@/runs';

export const useFootprintScan = create<RunProgress>(() => ({ busy: false, stopping: false, lines: [] }));

const scan = createScanRun({
  instanceId: 'maapetit-footprint-scan',
  taskName: 'footprint_scan',
  entry: 'MaaPetit_FootprintScan',
  texts: 'footprints.scan',
  store: useFootprintScan,
  report: 'footprint-scan',
});

export const startFootprintScan = (): Promise<void> => scan.start();
/** 页面打开时：扫描还没完，就接着显示 */
export const resumeFootprintScan = scan.resume;
export const stopFootprintScan = scan.stop;
