import { localizeMessage, t } from "./i18n.js";
import { button, element, formDialog, notice } from "./components.js";

const statuses = { ready: t("To be created"), exists: t("Exists"), created: t("Created"), invalid: t("Modified"), failed: t("Failed to create") };

function previewTable(rows) {
  const table = element("table", "sm-link-table");
  const head = element("tr");
  for (const label of [t("Line"), t("Source File"), t("Destination Path"), t("Status")]) {
    const cell = element("th", "", label);
    cell.scope = "col";
    head.append(cell);
  }
  const body = element("tbody");
  for (const row of rows) {
    const status = element("td", "sm-link-status " + row.status, element("strong", "", statuses[row.status]));
    const message = row.message && localizeMessage(row.message);
    if (message && message !== statuses[row.status]) status.append(element("small", "", message));
    body.append(element("tr", "", element("td", "", String(row.line)), element("td", "", row.source || "—"),
      element("td", "", row.target || "—"), status));
  }
  table.append(element("caption", "", t("Results · ") + rows.length + t(" lines")), element("thead", "", head), body);
  return element("div", "sm-link-preview", table);
}

export function openBatchLinks(post, onSaved) {
  const ui = formDialog(t("Symbolic links"), t("Create links"), false, "Link");
  ui.dialog.classList.add("sm-links-dialog");
  const input = element("textarea", "sm-input sm-link-commands");
  input.rows = 4;
  input.spellcheck = false;
  input.placeholder = 'ln -s "/mnt/Shared Models/model.safetensors" /opt/ComfyUI/models/checkpoints/model.safetensors';
  input.setAttribute("autocapitalize", "off");
  const results = element("div", "sm-link-results");
  results.setAttribute("aria-live", "polite");
  const preview = button(t("Check commands"), "Files", parse, "sm-secondary");
  let revision = 0;
  let checked = null;
  const canSubmit = () => checked !== null && checked === input.value;

  input.addEventListener("input", () => {
    revision++;
    checked = null;
    ui.submit.disabled = true;
    preview.disabled = !input.value.trim();
    results.replaceChildren();
  });
  async function parse() {
    const current = ++revision;
    const commands = input.value;
    preview.disabled = ui.submit.disabled = true;
    checked = null;
    results.replaceChildren(element("p", "sm-hint", t("Checking path…")));
    try {
      const { rows } = await post("/symlinks/preview", { commands });
      if (revision !== current || !ui.dialog.open) return;
      results.replaceChildren(previewTable(rows));
      if (rows.length && rows.every(row => row.status === "ready" || row.status === "exists")) {
        checked = commands;
        ui.submit.disabled = false;
      }
    } catch (err) {
      if (revision === current) results.replaceChildren(notice(err.message, true));
    } finally {
      if (revision === current) preview.disabled = !input.value.trim();
    }
  }
  ui.body.append(element("label", "sm-field", element("span", "", t("Soft Link Command")), input),
    element("div", "sm-link-parse", element("p", "sm-hint", t("Enter one ln -s command per line. Quote paths that contain spaces.")), preview), results);
  preview.disabled = ui.submit.disabled = true;
  ui.show(async () => {
    const { rows, executed } = await post("/symlinks/execute", { commands: checked });
    if (!executed || rows.some(row => row.status === "invalid" || row.status === "failed")) {
      checked = null;
      results.replaceChildren(previewTable(rows));
      throw new Error(t("Review the messages in the table and check the commands again."));
    }
    const created = rows.filter(row => row.status === "created").length;
    const existing = rows.filter(row => row.status === "exists").length;
    onSaved(existing ? t("Created {{created}} links. {{existing}} already existed.", { created, existing }) : t("Created {{created}} links.", { created }));
  }, canSubmit);
  return ui.dialog;
}
