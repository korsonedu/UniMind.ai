import assert from 'node:assert/strict';
import test from 'node:test';
import { createServer } from 'vite';

globalThis.sessionStorage = { getItem: () => null };
globalThis.localStorage = { getItem: () => 'zh-CN' };
globalThis.document = {
  querySelectorAll: () => [], querySelector: () => null, documentElement: {},
  head: { appendChild() {} }, createElement: () => ({ appendChild() {} }), createTextNode() {},
};
globalThis.location = new URL('http://localhost/');
globalThis.window = { location, addEventListener() {} };

const server = await createServer({ server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
try {
  const { default: api } = await server.ssrLoadModule('/src/lib/api.ts');
  const {
    alignTreeSource, createTreeSource, deleteSourceAlignment, deleteTreeSource, updateSourceAlignment,
  } = await server.ssrLoadModule('/src/lib/knowledgeBuilderApi.ts');
  document.cookie = 'csrftoken=test-token';
  const buildId = 'f2440e47-8523-4b4a-a905-3fd5aca70e53';
  const sourceId = 'c458eab5-e136-4391-a8ae-6794d30e4975';
  const sourcesPath = `/knowledge-builder/${buildId}/sources/`;
  const requests = [];
  api.defaults.adapter = async config => {
    requests.push(config);
    return { data: {}, status: 200, statusText: 'OK', headers: {}, config };
  };

  await test('已有资料使用 project_source_id 绑定，无需提供类型或重新上传', async () => {
    await createTreeSource(buildId, { project_source_id: sourceId, is_primary: true, auto_align: false });
    const request = requests.shift();
    assert.equal(request.method, 'post');
    assert.equal(request.url, sourcesPath);
    assert.deepEqual(JSON.parse(request.data), { project_source_id: sourceId, is_primary: true, auto_align: false });
  });

  await test('文档上传保留文件类型、名称与自动对齐选项', async () => {
    for (const kind of ['pdf', 'pptx', 'docx', 'markdown', 'text']) {
      const file = new File(['示例资料'], `lesson.${kind}`);
      await createTreeSource(buildId, {
        source_kind: kind, file, title: '复习资料', is_primary: false, auto_align: true,
      });
      const request = requests.shift();
      assert.equal(request.method, 'post');
      assert.equal(request.url, sourcesPath);
      assert.equal(request.headers.getContentType(), 'multipart/form-data');
      assert.deepEqual(Object.fromEntries(request.data), {
        file, source_kind: kind, title: '复习资料', is_primary: 'false', auto_align: 'true',
      });
    }
  });

  await test('对齐、核对和解绑请求使用完整的来源 UUID', async () => {
    await alignTreeSource(buildId, sourceId);
    await updateSourceAlignment(buildId, sourceId, 37, true);
    await deleteSourceAlignment(buildId, sourceId, 37);
    await deleteTreeSource(buildId, sourceId);
    const sourcePath = `${sourcesPath}${sourceId}/`;
    const alignmentPath = `${sourcePath}alignments/37/`;
    assert.deepEqual(requests.map(({ method, url }) => [method, url]), [
      ['post', `${sourcePath}align/`],
      ['patch', alignmentPath],
      ['delete', alignmentPath],
      ['delete', sourcePath],
    ]);
    assert.deepEqual(JSON.parse(requests[1].data), { is_verified: true });
  });
} finally {
  await server.close();
}
