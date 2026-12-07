// Test stub: telemetry toggles are no-ops.
export function isTelemetryBlockedByBuild(_pi?: unknown): boolean {
  return false;
}

export async function setTelemetryEnabled(_enabled: boolean, _route?: boolean): Promise<void> {}
