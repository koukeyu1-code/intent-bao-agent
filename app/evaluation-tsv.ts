import type { GoldenIntentRecord } from "./api-client";

export function formatGoldenRecord(record: GoldenIntentRecord): string {
  return [record.quote, record.technology_id, record.function_id, record.attitude_level, record.adoption_stage]
    .map((value) => {
      const text = String(value ?? "");
      return /["\t\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
    }).join("\t");
}

export function parseGoldenRecords(text: string): GoldenIntentRecord[] {
  const records: GoldenIntentRecord[] = [];
  let fields: string[] = [];
  let value = "";
  let quoted = false;
  let closed = false;
  const rowError = (detail: string) => new Error(`第 ${records.length + 1} 条金标准：${detail}`);
  const finishRow = () => {
    fields.push(value);
    if (fields.length > 1 || value.trim()) {
      const [quote, technology = "", role = "", rawAttitude = "", stage = ""] = fields;
      if (fields.length > 5) throw rowError("超过五列。含 Tab 或换行的原文请用双引号括起");
      if (!quote.trim()) throw rowError("请补充第一列原文引用");
      const attitude = rawAttitude.trim();
      if (attitude && !/^[1-5]$/.test(attitude)) throw rowError("态度档位须为 1–5 或留空");
      records.push({ quote, technology_id: technology.trim() || null, function_id: role.trim() || null,
        attitude_level: attitude ? Number(attitude) : null, adoption_stage: stage.trim() || null });
    }
    fields = [];
    value = "";
    closed = false;
  };
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (quoted) {
      if (char !== '"') value += char;
      else if (text[i + 1] === '"') { value += '"'; i++; }
      else { quoted = false; closed = true; }
    } else if (char === "\t") {
      fields.push(value);
      value = "";
      closed = false;
    } else if (char === "\r" || char === "\n") {
      if (char === "\r" && text[i + 1] === "\n") i++;
      finishRow();
    } else if (closed) {
      throw rowError("结束引号后应为 Tab 或换行");
    } else if (char === '"' && value === "") {
      quoted = true;
    } else {
      value += char;
    }
  }
  if (quoted) throw rowError("原文双引号未闭合");
  finishRow();
  return records;
}
