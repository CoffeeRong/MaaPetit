import { homeDir, isAbsolute, resolve } from '@tauri-apps/api/path';
import { mkdir } from '@tauri-apps/plugin-fs';
import { getDataPath, openDirectory } from './paths';

export const screenshotDirectories = new Map([
  ['AutoCook_MiracleFeastScreenshotDir', 'screenshots/cooking/miracle_feast'],
  ['CoastalFishing_RadiantScreenshotDir', 'screenshots/fishing'],
  ['InlandLakeFishing_RadiantScreenshotDir', 'screenshots/fishing'],
  ['SixFishing_RadiantScreenshotDir', 'screenshots/fishing'],
]);

export const defaultScreenshotFolders = {
  fishing: screenshotDirectories.get('CoastalFishing_RadiantScreenshotDir')!,
  feast: screenshotDirectories.get('AutoCook_MiracleFeastScreenshotDir')!,
};
export type ScreenshotSource = keyof typeof defaultScreenshotFolders;
export const panoramaDirectory = 'cache/islands/_stitches';

export const screenshotTasks = new Map<string, {
  source: ScreenshotSource;
  label: 'coastal' | 'pond' | 'sixPonds' | 'cook';
  toggle: string;
  directory: string;
}>([
  ['fishing_coastal', {
    source: 'fishing', label: 'coastal',
    toggle: 'CoastalFishing_AutoRadiantScreenshot',
    directory: 'CoastalFishing_RadiantScreenshotDir',
  }],
  ['fishing_inland_lake', {
    source: 'fishing', label: 'pond',
    toggle: 'InlandLakeFishing_AutoRadiantScreenshot',
    directory: 'InlandLakeFishing_RadiantScreenshotDir',
  }],
  ['six_fishing', {
    source: 'fishing', label: 'sixPonds',
    toggle: 'SixFishing_AutoRadiantScreenshot',
    directory: 'SixFishing_RadiantScreenshotDir',
  }],
  ['auto_cook', {
    source: 'feast', label: 'cook',
    toggle: 'AutoCook_MiracleFeastScreenshot',
    directory: 'AutoCook_MiracleFeastScreenshotDir',
  }],
]);

/** Resolve relative to the same writable data directory as the agent, without creating it. */
export async function resolveScreenshotFolder(value: string, fallback: string): Promise<string> {
  const path = value.trim() || fallback;
  const homePrefix = path.match(/^~(?:[/\\]+|$)/);
  if (homePrefix) return resolve(await homeDir(), path.slice(homePrefix[0].length));
  const base = await getDataPath();
  if (!base || base === '.') {
    // Never turn a failed desktop data-dir lookup into a working-directory path.
    if (await isAbsolute(path)) return resolve(path);
    throw new Error('PHOTO_ALBUM_FOLDER_UNAVAILABLE');
  }
  return resolve(base, path);
}

export async function openScreenshotFolder(value: string, fallback: string): Promise<void> {
  const target = await resolveScreenshotFolder(value, fallback);
  // Recursive mkdir also succeeds on existing folders, but rejects regular files.
  await mkdir(target, { recursive: true });
  await openDirectory(target);
}
