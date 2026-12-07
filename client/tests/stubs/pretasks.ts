// Test stub: pretask pseudo-tasks are absent in this harness.
export function getPretaskItems(_pi?: unknown): any[] {
  return [];
}
export function buildPretaskDef(..._args: unknown[]): any {
  return {};
}
export function pretaskName(item: any): string {
  return String(item?.name ?? item ?? '');
}
export function isPretaskName(_name: string): boolean {
  return false;
}
export function getPretaskItem(_pi: unknown, _name: string): any {
  return undefined;
}
export function resolveCompatTaskDef(def?: unknown): unknown {
  return def;
}
