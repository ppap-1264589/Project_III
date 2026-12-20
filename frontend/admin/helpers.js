export const byId = (id) => document.getElementById(id);
export const saveSuccessMessage = "Đã kiểm tra và lưu thành công dữ liệu vào cơ sở dữ liệu.";
export const formatTeacherLabel = (id, name) =>
  name && name !== id ? `${name} (${id})` : String(id ?? "");
export const hasId = (value) => String(value || "").trim() !== "";
export const compareByGradeAndName = (a, b) =>
  (Number(a.grade) - Number(b.grade))
  || String(a.name || a.class_id).localeCompare(String(b.name || b.class_id), "vi", { numeric: true });
export const compareByTeacherId = (a, b) =>
  String(a.teacher_id).localeCompare(String(b.teacher_id), "vi", { numeric: true });
export const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
  "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;",
}[char]));
export const vnDate = (iso) => String(iso ?? "").split("-").reverse().join("/");

const gatewayStatuses = new Set([502, 503, 504]);
const retryableStatuses = new Set([408, 429, 502, 503, 504]);
export const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function readResponse(response) {
  const body = await response.text();
  try {
    return JSON.parse(body);
  } catch {
    if (gatewayStatuses.has(response.status)) {
      throw new Error(
        `Máy chủ hoặc đường truyền tạm thời không phản hồi (HTTP ${response.status}). Hãy thử tải lại sau vài giây.`,
      );
    }
    const detail = body.trim().replace(/\s+/g, " ").slice(0, 180);
    throw new Error("Máy chủ trả phản hồi không phải JSON (HTTP " + response.status + "). " + detail);
  }
}

export async function fetchJsonWithRetry(url, { retries = 3, timeoutMs = 20_000, onRetry, ...init } = {}) {
  let lastError;
  for (let attempt = 0; attempt <= retries; attempt++) {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
    try {
      const response = await fetch(url, {
        cache: "no-store",
        ...init,
        signal: controller?.signal,
      });
      if (retryableStatuses.has(response.status)) {
        lastError = new Error(
          `Máy chủ hoặc đường truyền tạm thời không phản hồi (HTTP ${response.status}). Hãy thử tải lại sau vài giây.`,
        );
      } else {
        const result = await readResponse(response);
        return { response, result };
      }
    } catch (error) {
      lastError = error?.name === "AbortError"
        ? new Error("Quá thời gian chờ phản hồi từ máy chủ. Hãy kiểm tra kết nối rồi thử lại.")
        : error;
    } finally {
      if (timer !== null) clearTimeout(timer);
    }
    if (attempt < retries) {
      onRetry?.(attempt + 2, retries + 1);
      await wait(1000 * (attempt + 1));
    }
  }
  throw lastError;
}

export async function sendJson(url, method, payload, fallbackError) {
  const response = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const result = await readResponse(response);
  if (!response.ok) throw new Error(errorText(result, fallbackError));
  return result;
}

export function errorText(result, fallback) {
  return typeof result?.detail === "string" ? result.detail : fallback;
}

export function showStatus(element, text, style = "") {
  element.className = style ? "status " + style : "status";
  element.textContent = text;
}
