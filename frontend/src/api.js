/** 访问后端。失败时抛出页面能直接显示的中文原因。 */

function friendlyError(status, detail) {
  const text = typeof detail === "string" ? detail.trim() : "";
  if (text && !/^(not\s*found|internal\s*server\s*error|bad\s*request|unauthorized|forbidden)$/i.test(text)) {
    return text;
  }
  if (status === 404) return "没有找到这个功能或数据，请确认服务已重新启动。";
  if (status === 400) return text || "请求不对，请检查填写内容。";
  if (status === 401 || status === 403) return "没有权限做这件事。";
  if (status >= 500) return "服务出了点问题，请稍后再试。";
  return text || "请求失败，请稍后再试。";
}

export async function api(path, options = {}) {
  const response = await fetch(path, {
    method: options.method || "GET",
    headers: { "Content-Type": "application/json" },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(friendlyError(response.status, data.detail));
  }
  return data;
}

/** 自动优化会持续返回进度，直到结束或出错。 */
export async function stream(path, body, onEvent) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(friendlyError(response.status, data.detail));
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const chunks = buffer.split("\n\n");
    buffer = chunks.pop() || "";
    for (const chunk of chunks) {
      const line = chunk.split("\n").find((item) => item.startsWith("data:"));
      if (!line) continue;
      onEvent(JSON.parse(line.slice(5).trim()));
    }
  }
}
