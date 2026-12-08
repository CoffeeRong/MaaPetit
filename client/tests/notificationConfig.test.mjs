// 外部通知配置层断言测试（加载 / 迁移 / 混淆往返 / 类型校验）。
//
// 运行方式（需先在 client 目录完成 pnpm install）：
//   node client/tests/notificationConfig.test.mjs
//
// 用 esbuild 打包真实的 src/utils/notificationConfig.ts 后在 Node 中执行断言，
// 覆盖方案 §4.3 的迁移行为定义与 §5 的 qqBot 字段规则。任一断言失败以非零码退出。
import assert from 'node:assert';
import { createRequire } from 'node:module';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const clientDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function loadEsbuild() {
  const requireFromClient = createRequire(path.join(clientDir, 'package.json'));
  try {
    return requireFromClient('esbuild');
  } catch {
    // pnpm 布局下 esbuild 是 vite 的依赖，顶层未必有链接，经 vite 解析
    const vitePkg = requireFromClient.resolve('vite/package.json');
    return createRequire(vitePkg)('esbuild');
  }
}

const { build } = loadEsbuild();
const outDir = mkdtempSync(path.join(tmpdir(), 'maapetit-notif-test-'));
const outfile = path.join(outDir, 'notificationConfig.bundle.mjs');
await build({
  entryPoints: [path.join(clientDir, 'src/utils/notificationConfig.ts')],
  bundle: true,
  format: 'esm',
  platform: 'node',
  outfile,
  alias: { '@': path.join(clientDir, 'src') },
  logLevel: 'silent',
});

const { loadExternalNotificationSettings, serializeExternalNotificationSettings } =
  await import(pathToFileURL(outfile).href);

let passed = 0;
function ok(condition, message) {
  assert.ok(condition, message);
  passed += 1;
  console.log(`ok ${passed} - ${message}`);
}

// ---- 旧配置迁移 ----
{
  const s = loadExternalNotificationSettings({ runResultWebhook: 'https://hook.example/{title}' });
  ok(s.configs.length === 1 && s.configs[0].type === 'legacyWebhook', '旧 runResultWebhook 迁为 legacyWebhook');
  ok(s.delivery.enable === true, '迁移时总开关默认开启（保持老行为）');
}
{
  const s = loadExternalNotificationSettings({});
  ok(s.configs.length === 0 && s.delivery.enable === false, '无任何配置时为默认关闭 + 空渠道');
}
{
  const s = loadExternalNotificationSettings({
    runResultWebhook: 'https://legacy.example/',
    externalNotification: {
      delivery: { enable: true, sendWhenComplete: true, sendWhenError: true },
      configs: [{ id: 'c1', type: 'customWebhook', url: 'https://a.example/', headers: '', body: '{}' }],
    },
  });
  ok(s.configs.length === 1 && s.configs[0].type === 'customWebhook', '完好的 externalNotification 优先于旧字段');
}
{
  // 迁移幂等：加载→保存→再加载，仍只有一条 legacy 配置
  const once = loadExternalNotificationSettings({ runResultWebhook: 'https://hook.example/' });
  const saved = serializeExternalNotificationSettings(once);
  const twice = loadExternalNotificationSettings({ externalNotification: saved });
  ok(twice.configs.length === 1 && twice.configs[0].type === 'legacyWebhook', '迁移幂等：重复加载不重复迁移');
  // 删除后不复活：保存只写 externalNotification，删掉渠道后旧字段不再产生配置
  const emptied = serializeExternalNotificationSettings({ delivery: once.delivery, configs: [] });
  const reloaded = loadExternalNotificationSettings({
    runResultWebhook: 'https://hook.example/',
    externalNotification: emptied,
  });
  ok(reloaded.configs.length === 0, '删除迁移出的渠道后不复活');
}
{
  const s = loadExternalNotificationSettings({
    runResultWebhook: 'https://hook.example/',
    externalNotification: { configs: 'not-an-array' },
  });
  ok(s.configs.length === 1 && s.configs[0].type === 'legacyWebhook', 'externalNotification 结构损坏时回退旧字段迁移');
  const s2 = loadExternalNotificationSettings({ externalNotification: { configs: 42 } });
  ok(s2.configs.length === 0, '结构损坏且无旧字段时回落默认');
}
{
  const s = loadExternalNotificationSettings({
    externalNotification: {
      configs: [
        { id: 'x1', type: 'serverChan', sendKey: 'k' },
        { id: 'x2', type: 'legacyWebhook', url: 'https://a.example/' },
      ],
    },
  });
  ok(s.configs.length === 1 && s.configs[0].id === 'x2', '未知 type 的渠道被过滤，其余保留');
}

// ---- 混淆往返 ----
{
  const runtime = loadExternalNotificationSettings({
    externalNotification: {
      configs: [
        { id: 'c1', type: 'customWebhook', url: 'https://a.example/token', headers: 'Authorization: Bearer abc', body: '{"k":"{title}"}' },
      ],
    },
  });
  const saved = serializeExternalNotificationSettings(runtime);
  ok(saved.configs[0].url.startsWith('enc:v1:'), 'customWebhook url 落盘混淆');
  ok(saved.configs[0].headers.startsWith('enc:v1:'), 'customWebhook headers 落盘混淆');
  ok(saved.configs[0].body.startsWith('enc:v1:'), 'customWebhook body 落盘混淆（可能内嵌凭据）');
  const back = loadExternalNotificationSettings({ externalNotification: saved });
  ok(
    back.configs[0].url === 'https://a.example/token' &&
      back.configs[0].headers === 'Authorization: Bearer abc' &&
      back.configs[0].body === '{"k":"{title}"}',
    'customWebhook 混淆往返一致',
  );
}
{
  const s = loadExternalNotificationSettings({
    externalNotification: {
      configs: [{ id: 'c1', type: 'customWebhook', url: 'https://a.example/', headers: '', body: 'plain-body' }],
    },
  });
  ok(s.configs[0].body === 'plain-body', '无前缀的明文字段按明文兼容读入');
}
{
  const s = loadExternalNotificationSettings({
    externalNotification: {
      configs: [{ id: 'c1', type: 'customWebhook', url: 'enc:v1:%%%invalid%%%', headers: '', body: '' }],
    },
  });
  ok(s.configs[0].url === '%%%invalid%%%', '解密失败的字段保留原始值，不静默清空');
}

// ---- qqBot 字段规则 ----
{
  const runtime = loadExternalNotificationSettings({
    externalNotification: {
      configs: [{ id: 'q1', type: 'qqBot', appId: '1024', appSecret: 'plain-secret', userOpenid: 'OPENID_X' }],
    },
  });
  ok(runtime.configs.length === 1 && runtime.configs[0].type === 'qqBot', 'qqBot 配置被加载');
  const saved = serializeExternalNotificationSettings(runtime);
  ok(saved.configs[0].appSecret.startsWith('enc:v1:'), 'qqBot appSecret 落盘混淆');
  ok(saved.configs[0].appId === '1024' && saved.configs[0].userOpenid === 'OPENID_X', 'qqBot appId / openid 明文保存');
  const back = loadExternalNotificationSettings({ externalNotification: saved });
  ok(back.configs[0].appSecret === 'plain-secret', 'qqBot appSecret 往返一致');
}

// ---- 默认值与类型校验 ----
{
  const s = loadExternalNotificationSettings({
    externalNotification: { delivery: { enable: true }, configs: [{ id: 'c1', type: 'customWebhook' }] },
  });
  ok(s.delivery.sendWhenComplete === true && s.delivery.sendWhenError === true, '缺失的 delivery 字段补默认值');
  ok(s.configs[0].url === '' && s.configs[0].body === '', '缺失的字符串字段补空字符串');
}
{
  const s = loadExternalNotificationSettings({
    externalNotification: {
      configs: [
        { id: 123, type: 'customWebhook', url: 456, headers: true, body: null },
        { id: 'q1', type: 'qqBot', appId: 999, appSecret: 's', userOpenid: 'o' },
      ],
    },
  });
  ok(typeof s.configs[0].id === 'string' && s.configs[0].id !== '123', '非字符串 id 被重新生成');
  ok(s.configs[0].url === '' && s.configs[0].headers === '' && s.configs[0].body === '', '错误类型的字段按空字符串隔离');
  ok(s.configs[1].appId === '' && s.configs[1].appSecret === 's', 'qqBot 错误类型字段同样被隔离，其余字段不受影响');
}

rmSync(outDir, { recursive: true, force: true });
console.log(`\n${passed} assertions passed`);
