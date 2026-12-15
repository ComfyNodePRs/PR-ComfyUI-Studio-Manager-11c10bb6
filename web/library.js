import { request } from "./client.js";
import { locale, t } from "./i18n.js";

const nameOrder = new Intl.Collator(locale, { numeric: true });

export function compareEntries(a, b) {
  return Number(b.kind === "directory") - Number(a.kind === "directory") || nameOrder.compare(a.name, b.name);
}

function modelLocations(roots) {
  const locations = [];
  const groups = new Map();
  for (const root of roots) {
    if (!root.group) {
      locations.push(root);
      continue;
    }
    let group = groups.get(root.group.path);
    if (!group) {
      group = { ...root.group, id: root.group.path, kind: root.kind, writable: false, children: [] };
      groups.set(group.id, group);
      locations.push(group);
    }
    group.children.push(root);
    group.writable ||= root.writable;
  }
  return locations;
}

// Each category under a grouped location has its own storage root.
export function storageFolder(location, path) {
  if (!location.children) return { root: location.id, path };
  if (!path) return null;
  const [name, ...parts] = path.split("/");
  const child = location.children.find(item => item.label === name);
  if (!child) throw new Error(t("Could not find this folder. Select it again."));
  return { root: child.id, path: parts.join("/") };
}

// Present grouped model folders as one location without changing their storage IDs.
export class ModelLibrary {
  constructor(roots = []) {
    this.roots = roots;
    this.locations = modelLocations(roots);
    this.shared = this.locations.filter(item => item.kind === "shared");
    this.managed = this.locations.filter(item => item.kind !== "shared");
    this.canWrite = this.locations.some(item => item.writable);
  }

  location(id) {
    return this.locations.find(item => item.id === id);
  }

  async listFiles(id, path) {
    const location = this.location(id);
    const folder = storageFolder(location, path);
    if (!folder) {
      const entries = location.children.map(child => ({
        name: child.label, path: child.label, kind: "directory", writable: false,
      })).sort(compareEntries);
      return { entries, writable: false };
    }
    const listing = await request("/files?" + new URLSearchParams(folder));
    if (location.children) {
      const category = path.split("/")[0];
      for (const entry of listing.entries) entry.path = category + "/" + entry.path;
    }
    return listing;
  }
}
