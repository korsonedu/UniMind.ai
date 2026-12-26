import { app, dialog, shell, type BrowserWindow } from 'electron';
import { createHash, randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { link, lstat, mkdir, open, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';

const sourceExtensions = new Set(['.pdf', '.docx', '.pptx', '.md', '.txt', '.png', '.jpg', '.jpeg', '.webp']);
const mediaExtensions = new Set(['.mp4', '.mov', '.webm', '.mp3', '.m4a', '.wav']);
const maxMediaBytes = 500 * 1024 * 1024;
const maxSourceBytes = 50 * 1024 * 1024;
const maxEntries = 5000;
const maxTextBytes = 512 * 1024;
type Binding = { id: string; root: string };
type Entry = { path: string; kind: 'file' | 'directory'; key?: string; revision?: string; media?: boolean };
type JsonRequest = (route: string, body?: unknown) => Promise<unknown>;
type FileCommand = {
  action: 'list' | 'search' | 'read' | 'create' | 'edit';
  path?: string;
  query?: string;
  offset?: number;
  content?: string;
  revision?: string;
  old_text?: string;
  new_text?: string;
  docx?: string;
};

function fingerprint(value: string | Buffer) {
  return createHash('sha256').update(value).digest('hex');
}

function validPathSegment(segment: string) {
  return Boolean(segment) && segment !== '.' && segment !== '..'
    && !/[\\:]/.test(segment)
    && !Array.from(segment).some(character => character.charCodeAt(0) < 32);
}

function relativeParts(value: unknown) {
  if (typeof value !== 'string' || value.length > 2048) throw new Error('无效的项目文件路径');
  const parts = value.split('/');
  if (!parts.every(validPathSegment)) {
    throw new Error('无效的项目文件路径');
  }
  return parts;
}

async function filePath(binding: Binding, relative: unknown) {
  const parts = relativeParts(relative);
  const candidate = path.join(binding.root, ...parts);
  const parent = await realpath(path.dirname(candidate));
  if (parent !== path.dirname(candidate) || await realpath(binding.root) !== binding.root) {
    throw new Error('该文件不在关联文件夹内');
  }
  return candidate;
}

async function readProjectFile(file: string, limit: number, requireComplete = true) {
  const handle = await open(file, constants.O_RDONLY | (constants.O_NOFOLLOW ?? 0) | (constants.O_NONBLOCK ?? 0));
  try {
    const info = await handle.stat();
    if (!info.isFile() || (requireComplete && info.size > limit)) throw new Error('文件无法读取或超过大小限制');
    const buffer = Buffer.alloc(Math.min(limit + 1, info.size));
    let offset = 0;
    while (offset < buffer.length) {
      const { bytesRead } = await handle.read(buffer, offset, buffer.length - offset, offset);
      if (!bytesRead) break;
      offset += bytesRead;
    }
    const after = await handle.stat();
    if (info.size !== after.size || info.mtimeMs !== after.mtimeMs) throw new Error('文件已变更，请重试');
    return { bytes: buffer.subarray(0, offset), info };
  } finally { await handle.close(); }
}

function sourceRevision(info: { size: number; mtimeMs: number; ctimeMs: number }) {
  return fingerprint(`${info.size}:${info.mtimeMs}:${info.ctimeMs}`);
}

async function contents(binding: Binding) {
  if (await realpath(binding.root) !== binding.root) throw new Error('关联文件夹位置已变更');
  const entries: Entry[] = [];
  async function scan(prefix: string, directory: string) {
    if (await realpath(directory) !== directory) throw new Error('关联文件夹位置已变更');
    for (const item of await readdir(directory, { withFileTypes: true })) {
      if (item.name.startsWith('.') || !validPathSegment(item.name)) continue;
      const relative = prefix + item.name;
      const absolute = path.join(directory, item.name);
      if (entries.length >= maxEntries) throw new Error('关联文件夹条目过多，请选择范围更小的文件夹');
      if (item.isDirectory()) {
        entries.push({ path: relative, kind: 'directory' });
        await scan(relative + '/', absolute);
      } else if (item.isFile()) {
        const info = await lstat(absolute);
        if (!info.isFile()) continue;
        const ext = path.extname(relative).toLowerCase();
        const media = mediaExtensions.has(ext);
        const indexable = (media || sourceExtensions.has(ext)) && info.size > 0 && info.size <= (media ? maxMediaBytes : maxSourceBytes);
        entries.push({ path: relative, kind: 'file', key: fingerprint(relative), media, revision: indexable ? sourceRevision(info) : undefined });
      }
    }
  }
  await scan('', binding.root);
  return { id: binding.id, name: path.basename(binding.root) || '本地文件夹', entries };
}

async function executeFileCommand(binding: Binding, command: FileCommand, expiresAt: number) {
  const checkExpiry = () => {
    if (!Number.isFinite(expiresAt) || Date.now() >= expiresAt * 1000) throw new Error('文件操作已超时');
  };
  checkExpiry();
  if (command.action === 'list') {
    const selected = command.path ? await filePath(binding, command.path) : binding.root;
    if (await realpath(selected) !== selected || !(await lstat(selected)).isDirectory()) throw new Error('未找到该目录');
    const items = (await readdir(selected, { withFileTypes: true })).filter(item =>
      !item.name.startsWith('.') && (item.isDirectory() || item.isFile()));
    return { entries: items.slice(0, 180).map(item => ({
      path: [command.path, item.name].filter(Boolean).join('/'), kind: item.isDirectory() ? 'directory' : 'file',
    })), truncated: items.length > 180 };
  }
  if (command.action === 'search') {
    if (!command.query?.trim()) throw new Error('请提供要查找的文件名');
    const query = command.query.toLowerCase();
    const result = (await contents(binding)).entries.filter(entry => entry.path.toLowerCase().includes(query));
    return { entries: result.slice(0, 100).map(({ path, kind }) => ({ path, kind })), truncated: result.length > 100 };
  }
  const file = await filePath(binding, command.path);
  const relative = command.path!;
  const extension = path.extname(file).toLowerCase();
  const textFile = extension === '.md' || extension === '.txt';
  if (command.action === 'read' || command.action === 'edit') {
    if (!textFile) throw new Error('可通过项目资料工具读取已解析的 PDF、Word 等文件');
    const { bytes, info } = await readProjectFile(file, maxTextBytes);
    const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    const revision = fingerprint(bytes);
    if (command.action === 'read') {
      const offset = command.offset ?? 0;
      const content = text.slice(offset, offset + 14000);
      return { path: relative, content, revision, next_offset: offset + content.length < text.length ? offset + content.length : null };
    }
    const { old_text: oldText, new_text: newText } = command;
    if (revision !== command.revision) throw new Error('文件内容已变更，请重新读取后编辑');
    if (!oldText || typeof newText !== 'string') throw new Error('请提供原文和替换内容');
    const start = text.indexOf(oldText);
    if (start < 0 || text.indexOf(oldText, start + 1) >= 0) throw new Error('待替换原文无法唯一定位');
    const updated = text.slice(0, start) + newText + text.slice(start + oldText.length);
    if (Buffer.byteLength(updated) > maxTextBytes) throw new Error('修改后的文件超过大小限制');
    const temporary = path.join(path.dirname(file), `.unimind-${randomUUID()}.tmp`);
    try {
      await writeFile(temporary, updated, { flag: 'wx', mode: info.mode & 0o777 });
      if (fingerprint((await readProjectFile(file, maxTextBytes)).bytes) !== revision) throw new Error('文件内容已变更，请重新读取后编辑');
      checkExpiry();
      await rename(temporary, file);
    } finally { await rm(temporary, { force: true }); }
    return { saved: true, path: relative };
  }
  if (command.action !== 'create') throw new Error('无效的项目文件操作');
  const content = extension === '.docx' && command.docx ? Buffer.from(command.docx, 'base64')
    : textFile && typeof command.content === 'string' ? Buffer.from(command.content) : null;
  if (!content || content.length > 2 * 1024 * 1024) throw new Error('无法创建该格式的文件或文件超过大小限制');
  const temporary = path.join(path.dirname(file), `.unimind-${randomUUID()}.tmp`);
  const base = path.basename(file, path.extname(file));
  try {
    await writeFile(temporary, content, { flag: 'wx', mode: 0o600 });
    for (let index = 1; index <= 100; index++) {
      const name = index === 1 ? path.basename(file) : `${base} (${index})${extension}`;
      checkExpiry();
      try {
        await link(temporary, path.join(path.dirname(file), name));
        return { saved: true, path: [...relativeParts(relative).slice(0, -1), name].join('/') };
      } catch (error) {
        if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
      }
    }
    throw new Error('同名文件过多，请另选文件名');
  } finally { await rm(temporary, { force: true }); }
}

const selections = new WeakMap<BrowserWindow, { record: string; previous?: string; next: Binding }>();

export async function projectFiles(window: BrowserWindow, origin: string, request: JsonRequest, payload: unknown, droppedFolder?: string) {
  const input = payload as { action?: unknown; projectId?: number; path?: unknown; folderId?: string | null; revision?: string; operationId?: string };
  if (!input || !Number.isSafeInteger(input.projectId) || input.projectId! <= 0) throw new Error('无效的项目');
  const user = await request('/api/users/me/') as { id?: number };
  if (!Number.isSafeInteger(user.id) || user.id! <= 0) throw new Error('请先登录');
  const directory = path.join(app.getPath('userData'), 'project-folders', fingerprint(origin + ':' + user.id));
  const record = path.join(directory, input.projectId + '.json');
  const route = `/api/ai/projects/${input.projectId}/local-folder/`;
  const binding = await readFile(record, 'utf8').then(data => JSON.parse(data) as Binding).catch((error: NodeJS.ErrnoException) => {
    if (error.code !== 'ENOENT') throw error;
    return null;
  });

  if (input.action === 'apply' || input.action === 'choose' || input.action === 'preview') {
    let next: Binding;
    if (input.action === 'apply') {
      const draft = selections.get(window);
      if (!draft || draft.record !== record || draft.previous !== binding?.id || draft.next.id !== input.folderId)
        throw new Error('关联文件夹已变更，请重新选择');
      next = draft.next;
    } else {
      let selected: string;
      if (droppedFolder !== undefined) {
        if (typeof droppedFolder !== 'string' || !path.isAbsolute(droppedFolder)
          || !(await lstat(droppedFolder)).isDirectory()) throw new Error('请选择本地文件夹');
        if (input.folderId !== (binding?.id ?? null)) throw new Error('关联文件夹已变更，请重试');
        selected = droppedFolder;
      } else {
        const picked = await dialog.showOpenDialog(window, { properties: ['openDirectory'] });
        if (picked.canceled) return null;
        selected = picked.filePaths[0];
      }
      const current = await request('/api/users/me/') as { id?: number };
      if (current.id !== user.id) throw new Error('账号已变更，请重试');
      const root = await realpath(selected);
      next = binding?.root === root ? binding : { id: randomUUID(), root };
    }
    const snapshot = await contents(next);
    if (input.action === 'preview') {
      selections.set(window, { record, previous: binding?.id, next });
      return snapshot;
    }
    if (next.id === binding?.id) {
      await request(route, { action: 'link', folder_id: next.id });
      return snapshot;
    }
    await mkdir(directory, { recursive: true, mode: 0o700 });
    const temporary = record + '.' + next.id;
    await writeFile(temporary, JSON.stringify(next), { mode: 0o600 });
    try {
      await request(route, { action: 'link', folder_id: next.id });
      await rename(temporary, record);
    } finally { await rm(temporary, { force: true }); }
    return snapshot;
  }
  if (!binding) {
    if (input.action === 'list' || input.action === 'unlink') return null;
    throw new Error('请先在项目设置中关联本地文件夹');
  }
  if (input.action === 'list') {
    try { return await contents(binding); }
    catch { return { id: binding.id, name: path.basename(binding.root) || '本地文件夹', entries: [], unavailable: true }; }
  }
  if (input.folderId !== binding.id) throw new Error('关联文件夹已变更，请重试');
  if (input.action === 'unlink') {
    await request(route, { action: 'unlink', folder_id: binding.id });
    await rm(record, { force: true });
    return null;
  }
  if (input.action === 'execute') {
    if (typeof input.operationId !== 'string' || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(input.operationId)) {
      throw new Error('无效的文件操作标识');
    }
    const operationRoute = route + `operations/${input.operationId}/`;
    const operation = await request(operationRoute, { action: 'claim' }) as {
      command: FileCommand; expires_at: number; folder_id: string;
    };
    let result;
    try {
      const current = JSON.parse(await readFile(record, 'utf8')) as Binding;
      if (operation.folder_id !== current.id || current.id !== binding.id) throw new Error('关联文件夹已变更');
      result = await executeFileCommand(binding, operation.command, operation.expires_at);
    } catch (error) {
      result = { error: error instanceof Error && !('code' in error) ? error.message : '无法访问本地项目文件' };
    }
    await request(operationRoute, { action: 'result', result });
    return 'saved' in result && result.saved ? { path: result.path } : null;
  }
  const file = await filePath(binding, input.path);
  if (input.action === 'reveal') {
    if (!(await lstat(file)).isFile()) throw new Error('未找到该文件');
    shell.showItemInFolder(file);
    return null;
  }
  if (input.action === 'open') {
    if (!sourceExtensions.has(path.extname(file).toLowerCase()) || !(await lstat(file)).isFile()) throw new Error('无法打开该文件');
    if (await shell.openPath(file)) throw new Error('无法打开该文件');
    return null;
  }
  const ext = path.extname(file).toLowerCase();
  if (input.action === 'readForSync' && (sourceExtensions.has(ext) || mediaExtensions.has(ext))) {
    const { bytes, info } = await readProjectFile(file, mediaExtensions.has(ext) ? maxMediaBytes : maxSourceBytes);
    if (!bytes.length || sourceRevision(info) !== input.revision) throw new Error('文件已变更，请重新同步');
    return Uint8Array.from(bytes);
  }
  throw new Error('无效的项目文件操作');
}
