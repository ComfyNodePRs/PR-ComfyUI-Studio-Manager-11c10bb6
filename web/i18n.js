import chinese from "./locales/zh-CN.js";

const language = navigator.languages.find(locale => /^(zh|en)(-|$)/i.test(locale));
const translations = /^zh(-|$)/i.test(language || "") ? chinese : {};

export const locale = translations === chinese ? "zh-CN" : "en";

export function t(key, values) {
  const text = Object.hasOwn(translations, key) ? translations[key] : key;
  if (!values) return text;
  return text.replace(/{{(\w+)}}/g, (placeholder, name) => values[name] ?? placeholder);
}

const messagePatterns = Object.keys(translations).flatMap(template => {
  const parts = template.split(/{{(\w+)}}/);
  if (parts.length === 1) return [];
  const names = parts.filter((_, index) => index % 2 === 1);
  const pattern = parts.map((part, index) => index % 2 === 1
    ? "([\\s\\S]*?)"
    : part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("");
  return [{ template, names, pattern: new RegExp("^" + pattern + "$") }];
});

export function localizeMessage(text) {
  if (Object.hasOwn(translations, text)) return t(text);
  for (const { template, names, pattern } of messagePatterns) {
    const match = pattern.exec(text);
    if (match) return t(template, Object.fromEntries(names.map((name, index) => [name, match[index + 1]])));
  }
  return text;
}
