import { api } from "../../scripts/api.js";
import { localizeMessage, t } from "./i18n.js";

export async function request(route, options) {
  let response;
  try {
    response = await api.fetchApi("/studio-manager" + route, options);
  } catch {
    throw new Error(t("Could not connect to ComfyUI. Check the connection and try again."));
  }
  let result;
  try {
    result = await response.json();
  } catch {
    throw new Error(t("The service is unavailable. Try again shortly."));
  }
  if (!response.ok) throw new Error(result.error ? localizeMessage(result.error) : t("The action failed. Try again."));
  return result;
}

export function post(route, body = {}) {
  return request(route, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}
