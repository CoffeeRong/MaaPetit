// Test stub: no backend/stdout logging.
export async function clearLogsOnBackend(): Promise<void> {}
export function logToStdout(_level: string, ..._args: unknown[]): void {}
export async function pushLogToBackend(_entry: unknown): Promise<void> {}
