/**
 * 日志值格式化：安全序列化 + 保守脱敏。
 *
 * 纯函数模块，不依赖 Tauri / DOM，可被文件日志与诊断快照复用。
 * 目标：任何异常对象（循环引用、抛错 getter、抛错 toJSON、Proxy、BigInt…）
 * 都只能得到可读文本，绝不向业务主流程抛出异常。
 */

import { SERVER_CHAN_MAX_PRIVATE, TELEGRAM_TOKEN } from './credentialPatterns';

export interface FormatLogArgOptions {
  /** 最大展开深度，超出输出 `[MaxDepth]` */
  maxDepth?: number;
  /** 普通对象最多输出的键数量 */
  maxKeys?: number;
  /** 数组 / Map / Set 最多输出的条目数量 */
  maxArrayLength?: number;
  /** 单个字符串最多保留的字符数 */
  maxStringLength?: number;
}

interface ResolvedFormatOptions {
  maxDepth: number;
  maxKeys: number;
  maxArrayLength: number;
  maxStringLength: number;
}

const DEFAULT_OPTIONS: ResolvedFormatOptions = {
  maxDepth: 5,
  maxKeys: 50,
  maxArrayLength: 50,
  maxStringLength: 8192,
};

/**
 * 明显属于凭据的键名（归一化后：仅保留字母数字并转小写）。
 * 采用精确集合 + 后缀匹配，避免把 `compat`、`pathToken` 之类的普通字段误伤。
 */
const SENSITIVE_KEY_NAMES: Record<string, true> = {
  password: true,
  passwd: true,
  pwd: true,
  secret: true,
  token: true,
  apikey: true,
  accesskey: true,
  authorization: true,
  cookie: true,
  credential: true,
  credentials: true,
  cdk: true,
  cdkencrypted: true,
  githubpat: true,
  githubpatencrypted: true,
  privatekey: true,
  appsecret: true,
  sendkey: true,
  chatid: true,
  messagethreadid: true,
  useropenid: true,
  webhookurl: true,
  runresultwebhook: true,
  accesstoken: true,
  refreshtoken: true,
  clientsecret: true,
};

const SENSITIVE_KEY_SUFFIXES = [
  'password',
  'passwd',
  'secret',
  'token',
  'apikey',
  'accesskey',
  'privatekey',
  'credential',
  'credentials',
  'cdkencrypted',
];

function normalizeKey(key: string): string {
  return key.replace(/[^A-Za-z0-9]/g, '').toLowerCase();
}

export function isSensitiveKey(key: string): boolean {
  const normalized = normalizeKey(key);
  if (!normalized) return false;
  if (SENSITIVE_KEY_NAMES[normalized]) return true;
  return SENSITIVE_KEY_SUFFIXES.some((suffix) => normalized.endsWith(suffix));
}

const AUTHORIZATION_SCHEME_PATTERN = /\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+/gi;
// 仅处理形如 `Digest username=..., realm=...` 的认证头，避免误伤普通文本里的 digest。
const DIGEST_AUTH_PATTERN = /\b(Digest)\s+(?=[A-Za-z_-]+\s*=)[^\r\n]+/gi;
const URL_CREDENTIALS_PATTERN = /((?:https?|socks5h?):\/\/)[^\s/@:]+:[^\s/@]*@/gi;
const KNOWN_TOKEN_PATTERN =
  /\b(?:ghp_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|gho_[A-Za-z0-9_]+|sk-[A-Za-z0-9_-]{16,})\b/gi;
const KEY_VALUE_SECRET_PATTERN =
  /\b((?:password|passwd|pwd|secret|(?:bot[_-]?)?token|chat[_-]?id|message[_-]?thread[_-]?id|send[_-]?key|api[_-]?key|access[_-]?key|authorization|cookie|credential|cdk|github[_-]?pat)\b"?)(\s*[:=：]\s*)(?!(?:Bearer|Basic|Digest)\b)("[^"]*"|'[^']*'|[^\s,;，；}]+)/gi;

/**
 * 对字符串做保守脱敏：只处理明确的凭据模式，不碰普通路径、UUID、哈希与任务名。
 */
export function redactSensitiveText(text: string): string {
  if (!text) return text;
  return text
    .replace(AUTHORIZATION_SCHEME_PATTERN, '$1 ***')
    .replace(DIGEST_AUTH_PATTERN, '$1 ***')
    .replace(URL_CREDENTIALS_PATTERN, '$1***@')
    .replace(KNOWN_TOKEN_PATTERN, '***')
    .replace(TELEGRAM_TOKEN, '***')
    .replace(SERVER_CHAN_MAX_PRIVATE, '***')
    .replace(KEY_VALUE_SECRET_PATTERN, '$1$2***');
}

/**
 * 格式化本地日期时间
 * @param format 'date' → YYYY-MM-DD, 'time' → HH:mm:ss, 'datetime' → YYYY-MM-DD HH:mm:ss
 */
export function formatLocalDateTime(
  date: Date,
  format: 'date' | 'time' | 'datetime' = 'datetime',
): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  const datePart = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  if (format === 'date') return datePart;
  const timePart = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  if (format === 'time') return timePart;
  return `${datePart} ${timePart}`;
}

function resolveOptions(options?: FormatLogArgOptions): ResolvedFormatOptions {
  if (!options) return DEFAULT_OPTIONS;
  return {
    maxDepth: options.maxDepth ?? DEFAULT_OPTIONS.maxDepth,
    maxKeys: options.maxKeys ?? DEFAULT_OPTIONS.maxKeys,
    maxArrayLength: options.maxArrayLength ?? DEFAULT_OPTIONS.maxArrayLength,
    maxStringLength: options.maxStringLength ?? DEFAULT_OPTIONS.maxStringLength,
  };
}

function safeErrorMessage(error: unknown): string {
  try {
    let message: string;
    if (typeof error === 'string') {
      message = error;
    } else if (
      error &&
      typeof error === 'object' &&
      'message' in error &&
      typeof error.message === 'string' &&
      error.message
    ) {
      message = error.message;
    } else {
      message = String(error);
    }
    // getter / toJSON / 最外层降级都经过这里，异常消息同样需要脱敏。
    return redactSensitiveText(message);
  } catch {
    return 'unknown error';
  }
}

function getConstructorName(value: object): string {
  try {
    const proto: unknown = Object.getPrototypeOf(value);
    if (proto && typeof proto === 'object' && 'constructor' in proto) {
      const constructor = proto.constructor;
      if (typeof constructor === 'function' && constructor.name) {
        return constructor.name.slice(0, 50);
      }
    }
  } catch {
    /* ignore */
  }
  return 'Object';
}

function formatString(value: string, options: ResolvedFormatOptions): string {
  const redacted = redactSensitiveText(value);
  if (redacted.length <= options.maxStringLength) return redacted;
  return `${redacted.slice(0, options.maxStringLength)}…(truncated, ${redacted.length} chars)`;
}

function formatError(
  error: Error,
  depth: number,
  seen: WeakSet<object>,
  options: ResolvedFormatOptions,
): string {
  let name = 'Error';
  let message = '';
  let stack = '';
  try {
    const rawName = Reflect.get(error, 'name');
    if (typeof rawName === 'string' && rawName) name = rawName;
  } catch {
    /* ignore */
  }
  try {
    const rawMessage = Reflect.get(error, 'message');
    if (typeof rawMessage === 'string') message = rawMessage;
  } catch {
    /* ignore */
  }
  try {
    const rawStack = Reflect.get(error, 'stack');
    if (typeof rawStack === 'string') stack = rawStack;
  } catch {
    /* ignore */
  }

  const header = message ? `${name}: ${message}` : name;
  let text: string;
  if (stack) {
    const firstLine = stack.split('\n', 1)[0] ?? '';
    const stackHasHeader =
      firstLine.includes(name) && (message === '' || firstLine.includes(message));
    text = stackHasHeader ? stack : `${header}\n${stack}`;
  } else {
    text = header;
  }

  try {
    if ('cause' in error) {
      const cause = Reflect.get(error, 'cause');
      if (cause !== undefined) {
        text += `\nCaused by: ${formatValue(cause, depth + 1, seen, options)}`;
      }
    }
  } catch {
    /* ignore */
  }

  try {
    if ('errors' in error) {
      const errors = Reflect.get(error, 'errors');
      if (Array.isArray(errors)) {
        const nested = errors
          .slice(0, options.maxArrayLength)
          .map((item) => formatValue(item, depth + 1, seen, options))
          .join(', ');
        const suffix = errors.length > options.maxArrayLength
          ? `, …+${errors.length - options.maxArrayLength} items`
          : '';
        text += `\nErrors: [${nested}${suffix}]`;
      }
    }
  } catch {
    /* ignore */
  }

  const extraKeys: string[] = [];
  try {
    const baseKeys = new Set(['name', 'message', 'stack', 'cause', 'errors']);
    for (const key of Object.keys(error)) {
      if (!baseKeys.has(key)) extraKeys.push(key);
    }
  } catch {
    /* ignore */
  }
  if (extraKeys.length > 0) {
    const parts: string[] = [];
    for (const key of extraKeys.slice(0, options.maxKeys)) {
      try {
        const value = Reflect.get(error, key);
        parts.push(`${key}: ${isSensitiveKey(key) ? '***' : formatValue(value, depth + 1, seen, options)}`);
      } catch (readError) {
        parts.push(`${key}: [Thrown: ${safeErrorMessage(readError)}]`);
      }
    }
    if (extraKeys.length > options.maxKeys) {
      parts.push(`…+${extraKeys.length - options.maxKeys} keys`);
    }
    text += `\nProperties: { ${parts.join(', ')} }`;
  }

  return redactSensitiveText(text);
}

function formatArray(
  array: unknown[],
  depth: number,
  seen: WeakSet<object>,
  options: ResolvedFormatOptions,
): string {
  const length = array.length;
  const shown = Math.min(length, options.maxArrayLength);
  const items: string[] = [];
  for (let index = 0; index < shown; index += 1) {
    try {
      items.push(formatValue(array[index], depth + 1, seen, options));
    } catch (error) {
      items.push(`[Thrown: ${safeErrorMessage(error)}]`);
    }
  }
  if (length > shown) items.push(`…+${length - shown} items`);
  return `[${items.join(', ')}]`;
}

function formatPlainObject(
  value: object,
  depth: number,
  seen: WeakSet<object>,
  options: ResolvedFormatOptions,
): string {
  const constructorName = getConstructorName(value);
  let keys: string[];
  try {
    keys = Object.keys(value);
  } catch (error) {
    return `[Unserializable ${constructorName}: ${safeErrorMessage(error)}]`;
  }

  const parts: string[] = [];
  for (const key of keys.slice(0, options.maxKeys)) {
    try {
      const child = Reflect.get(value, key);
      parts.push(`${key}: ${isSensitiveKey(key) ? '***' : formatValue(child, depth + 1, seen, options)}`);
    } catch (error) {
      parts.push(`${key}: [Thrown: ${safeErrorMessage(error)}]`);
    }
  }
  if (keys.length > options.maxKeys) {
    parts.push(`…+${keys.length - options.maxKeys} keys`);
  }
  const body = `{ ${parts.join(', ')} }`;
  return constructorName === 'Object' ? body : `${constructorName} ${body}`;
}

function formatValue(
  value: unknown,
  depth: number,
  seen: WeakSet<object>,
  options: ResolvedFormatOptions,
): string {
  if (value === null) return 'null';

  switch (typeof value) {
    case 'undefined':
      return 'undefined';
    case 'string':
      return formatString(value, options);
    case 'number':
      return String(value);
    case 'boolean':
      return String(value);
    case 'bigint':
      return `${value}n`;
    case 'symbol':
      return String(value);
    case 'function':
      return `[Function: ${value.name || 'anonymous'}]`;
    default:
      break;
  }

  if (depth > options.maxDepth) return '[MaxDepth]';

  const object = value as object;
  if (seen.has(object)) return '[Circular]';
  seen.add(object);

  try {
    try {
      if (object instanceof Error) return formatError(object, depth, seen, options);
      if (object instanceof Date) {
        return Number.isNaN(object.getTime()) ? 'Invalid Date' : object.toISOString();
      }
      if (object instanceof RegExp) return String(object);
      if (object instanceof Map) {
        const parts: string[] = [];
        let index = 0;
        for (const [mapKey, mapValue] of object) {
          if (index >= options.maxArrayLength) {
            parts.push(`…+${object.size - options.maxArrayLength} entries`);
            break;
          }
          parts.push(
            `${formatValue(mapKey, depth + 1, seen, options)} => ${formatValue(mapValue, depth + 1, seen, options)}`,
          );
          index += 1;
        }
        return `Map(${object.size}) { ${parts.join(', ')} }`;
      }
      if (object instanceof Set) {
        const parts: string[] = [];
        let index = 0;
        for (const item of object) {
          if (index >= options.maxArrayLength) {
            parts.push(`…+${object.size - options.maxArrayLength} items`);
            break;
          }
          parts.push(formatValue(item, depth + 1, seen, options));
          index += 1;
        }
        return `Set(${object.size}) { ${parts.join(', ')} }`;
      }
      if (object instanceof ArrayBuffer) {
        return `ArrayBuffer(${object.byteLength} bytes)`;
      }
      if (ArrayBuffer.isView(object)) {
        return `${getConstructorName(object)}(${object.byteLength} bytes)`;
      }
      if (Array.isArray(object)) return formatArray(object, depth, seen, options);
    } catch {
      /* 内置类型探测失败时继续走安全属性遍历 */
    }

    try {
      const toJSON = Reflect.get(object, 'toJSON');
      if (typeof toJSON === 'function') {
        const result = toJSON.call(object);
        if (result !== object) {
          return formatValue(result, depth + 1, seen, options);
        }
      }
    } catch (error) {
      return `[Unserializable ${getConstructorName(object)}: ${safeErrorMessage(error)}]`;
    }

    return formatPlainObject(object, depth, seen, options);
  } finally {
    seen.delete(object);
  }
}

/**
 * 安全格式化单个日志参数。任何对象都不会让调用方抛错。
 */
export function formatLogArg(arg: unknown, options?: FormatLogArgOptions): string {
  const resolved = resolveOptions(options);
  try {
    return formatValue(arg, 0, new WeakSet<object>(), resolved);
  } catch (error) {
    return `[Unserializable: ${safeErrorMessage(error)}]`;
  }
}

/**
 * 生成单行文件日志：
 * `YYYY-MM-DD HH:mm:ss LEVEL [Module] message`
 */
export function formatLogLine(
  date: Date,
  methodName: string,
  loggerName: string | symbol | undefined,
  args: unknown[],
): string {
  const parts = [formatLocalDateTime(date), methodName.toUpperCase().padEnd(5)];
  const moduleName = loggerName === undefined ? '' : String(loggerName);
  if (moduleName) parts.push(`[${moduleName}]`);
  parts.push(args.map((arg) => formatLogArg(arg)).join(' '));
  return parts.join(' ').trimEnd();
}
