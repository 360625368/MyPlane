export function formatUsage(usage) {
  if (!usage) return "Token 用量：Codex 未返回统计。";
  const { input_tokens: input, cached_input_tokens: cached, output_tokens: output } = usage;
  return "Token 用量：共 " + (input + output) +
    "（输入 " + input + "，其中缓存 " + cached + "；输出 " + output + "）。";
}
