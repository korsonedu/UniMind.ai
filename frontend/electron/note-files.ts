import { app, dialog, shell } from 'electron';
import { constants, copyFile, lstat, mkdir, readFile, readdir, rename, unlink, writeFile } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import path from 'node:path';

const validName = /^[^/\\:\x00-\x1f]{1,120} \[[1-9]\d*\]\.md$/u;
const maxBytes = 8 * 1024 * 1024;

export async function noteFiles(input: unknown, actor: number | undefined, source: string) {
  const { action, userId, name, text, previous } = (input ?? {}) as Record<string, unknown>;
  if (!actor || actor !== userId) throw new Error('请先同步当前账号');
  const server = createHash('sha256').update(new URL(source).origin).digest('hex').slice(0, 12);
  const folder = 'Notes-' + actor + '-' + server;
  const config = path.join(app.getPath('userData'), folder + '.json');
  const standard = path.join(app.getPath('documents'), 'UniMind', folder);
  let dir = await readFile(config, 'utf8').then(raw => JSON.parse(raw).path as string, err => {
    if (err.code !== 'ENOENT') throw err;
    return standard;
  });
  const location = () => ({ path: dir, directory: dir, isDefault: dir === standard });
  if (action === 'location') return location();
  const ensure = async (target: string) => {
    if (target === standard) {
      const parent = path.dirname(target);
      await mkdir(parent, { recursive: true, mode: 0o700 });
      if (!(await lstat(parent)).isDirectory()) throw new Error('笔记目录无效');
    }
    await mkdir(target, { recursive: true, mode: 0o700 });
    if (!(await lstat(target)).isDirectory()) throw new Error('笔记目录无效');
  };
  if (action === 'choose' || action === 'reset') {
    let target = standard;
    if (action === 'choose') {
      const picked = await dialog.showOpenDialog({ properties: ['openDirectory', 'createDirectory'], defaultPath: path.dirname(dir) });
      if (picked.canceled || !picked.filePaths.length) return location();
      const root = picked.filePaths[0];
      target = path.basename(root) === folder ? root : path.join(root, folder);
    }
    if (target === dir) return location();
    await ensure(target);
    const existing = new Set((await readdir(target)).filter(n => validName.test(n)).map(n => n.slice(n.lastIndexOf('['))));
    const entries = await readdir(dir, { withFileTypes: true }).catch(err => {
      if (err.code === 'ENOENT') return [];
      throw err;
    });
    const copied: string[] = [];
    for (const entry of entries) {
      if (!entry.isFile() || !validName.test(entry.name) || existing.has(entry.name.slice(entry.name.lastIndexOf('[')))) continue;
      const file = path.join(dir, entry.name);
      const stat = await lstat(file);
      if (stat.isFile() && stat.nlink === 1 && stat.size <= maxBytes) {
        await copyFile(file, path.join(target, entry.name), constants.COPYFILE_EXCL);
        copied.push(entry.name);
        existing.add(entry.name.slice(entry.name.lastIndexOf('[')));
      }
    }
    const tmp = config + '.' + randomUUID();
    await writeFile(tmp, JSON.stringify({ path: target }), { mode: 0o600, flag: 'wx' });
    await rename(tmp, config);
    dir = target;
    return { ...location(), copied };
  }
  if (action === 'list' || action === 'open') await ensure(dir);
  else if ((input as { directory?: string }).directory !== dir || !(await lstat(dir)).isDirectory()) throw new Error('笔记目录已更改');
  if (action === 'open') {
    const error = await shell.openPath(dir);
    if (error) throw new Error(error);
    return {};
  }
  if (action === 'list') {
    const files: Record<string, string> = {};
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      if (!validName.test(entry.name) || !entry.isFile()) continue;
      const stat = await lstat(path.join(dir, entry.name));
      files[entry.name] = [stat.ino, stat.mtimeMs, stat.size].join(':');
    }
    return { files, ...location() };
  }
  if (typeof name !== 'string' || !validName.test(name)) throw new Error('笔记文件名无效');
  const file = path.join(dir, name);
  const read = async () => {
    const stat = await lstat(file);
    if (!stat.isFile() || stat.size > maxBytes || stat.nlink !== 1) throw new Error('笔记文件不可用');
    return new TextDecoder('utf-8', { fatal: true }).decode(await readFile(file));
  };
  if (action === 'read') return { text: await read() };
  if (action !== 'write' || typeof text !== 'string' || Buffer.byteLength(text) > maxBytes) throw new Error('无法写入笔记');
  if (previous == null) {
    await writeFile(file, text, { mode: 0o600, flag: 'wx' });
  } else {
    const tmp = path.join(dir, randomUUID() + '.tmp');
    await writeFile(tmp, text, { mode: 0o600, flag: 'wx' });
    try {
      if (await read() !== previous) throw new Error('文件已更新');
      await rename(tmp, file);
    } finally { await unlink(tmp).catch(() => {}); }
  }
  return {};
}
