import { isTauri } from '@/utils/paths';

type Extension = 'txt' | 'json';

function filters(ext: Extension) {
  return [{ name: ext === 'txt' ? 'Text' : 'JSON', extensions: [ext] }];
}

function downloadTextFile(fileName: string, content: string): void {
  const blob = new Blob([content], { type: fileName.endsWith('.json') ? 'application/json' : 'text/plain;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(url);
}

// Explicit file transfer only. No app settings or local records are written here.
export async function exportTextFile(stem: string, content: string, ext: Extension): Promise<boolean> {
  const fileName = `${stem}.${ext}`;
  if (isTauri()) {
    const { save } = await import('@tauri-apps/plugin-dialog');
    const selected = await save({
      defaultPath: fileName,
      filters: filters(ext),
    });
    if (!selected) return false;

    const { writeTextFile } = await import('@tauri-apps/plugin-fs');
    await writeTextFile(selected, content);
    return true;
  }

  downloadTextFile(fileName, content);
  return true;
}

function readTextFileFromBrowser(ext: Extension): Promise<string | null> {
  return new Promise((resolve, reject) => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = ext === 'txt' ? '.txt,text/plain' : '.json,application/json';
    input.oncancel = () => resolve(null);
    input.onchange = () => {
      const file = input.files?.[0];
      if (!file) {
        resolve(null);
        return;
      }
      file.text().then(resolve, reject);
    };
    input.click();
  });
}

export async function importTextFile(ext: Extension): Promise<string | null> {
  if (isTauri()) {
    const { open } = await import('@tauri-apps/plugin-dialog');
    const selected = await open({
      multiple: false,
      filters: filters(ext),
    });
    if (!selected || Array.isArray(selected)) return null;

    const { readTextFile } = await import('@tauri-apps/plugin-fs');
    return readTextFile(selected);
  }
  return readTextFileFromBrowser(ext);
}
