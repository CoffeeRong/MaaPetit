import { parse, ParseError, printParseErrorCode } from 'jsonc-parser';
import { loggers } from './logger';

const log = loggers.app;

/**
 * 解析 JSONC 格式的字符串（支持注释和尾逗号）
 * @param content JSON/JSONC 字符串内容
 * @param sourceName 来源名称，用于错误日志
 */
function logParseErrors(errors: ParseError[], sourceName?: string): void {
  if (errors.length === 0) return;
  const source = sourceName ? ` [${sourceName}]` : '';
  for (const error of errors) {
    log.warn(
      `JSONC 解析警告${source}: ${printParseErrorCode(error.error)} at offset ${error.offset}`,
    );
  }
}

export function parseJsonc<T>(content: string, sourceName?: string): T {
  const errors: ParseError[] = [];
  const result = parse(content, errors, {
    allowTrailingComma: true,
  });

  logParseErrors(errors, sourceName);
  return result as T;
}

/**
 * 严格 JSONC 解析：任何语法错误或空内容都返回 null。
 *
 * 用于安全边界（例如配置备份脱敏），不能像 `parseJsonc` 那样在解析失败时
 * 返回部分结果——否则调用方可能把原文当作“已解析”而继续处理。
 */
export function parseJsoncStrict<T>(content: string, sourceName?: string): T | null {
  const errors: ParseError[] = [];
  const result = parse(content, errors, {
    allowTrailingComma: true,
  });

  logParseErrors(errors, sourceName);
  if (errors.length > 0 || result === undefined) return null;
  return result as T;
}
