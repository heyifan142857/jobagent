const fileSessionCache = new Map<string, File>();

export function readSessionFile(key: string) {
  return fileSessionCache.get(key) ?? null;
}

export function writeSessionFile(key: string, file: File | null) {
  if (file) {
    fileSessionCache.set(key, file);
    return;
  }
  fileSessionCache.delete(key);
}

export function removeSessionFile(key: string) {
  fileSessionCache.delete(key);
}

export function clearSessionFiles() {
  fileSessionCache.clear();
}
