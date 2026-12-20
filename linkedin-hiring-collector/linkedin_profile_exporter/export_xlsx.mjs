import fs from "node:fs/promises";
import { FileBlob, SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const [jsonPath, xlsxPath, summaryPath] = process.argv.slice(2);
if (!jsonPath || !xlsxPath || !summaryPath) {
  throw new Error("Usage: node export_xlsx.mjs profiles.json output.xlsx summary.json");
}

const profiles = JSON.parse(await fs.readFile(jsonPath, "utf8"));
const summary = JSON.parse(await fs.readFile(summaryPath, "utf8"));
const workbook = Workbook.create({ defaultFont: "Helvetica Neue" });
const profilesSheet = workbook.worksheets.add("Profiles");
const summarySheet = workbook.worksheets.add("Summary");
const fontFamily = "Helvetica Neue";

const columns = [
  ["Profile URL", "profile_url"],
  ["Name", "name"],
  ["Headline", "headline"],
  ["Location", "location"],
  ["Intro", "intro_text"],
  ["About", "about"],
  ["Experience", "experience"],
  ["Education", "education"],
  ["Skills", "skills"],
  ["Contact info", "contact_info"],
  ["Email candidates", "email_candidates"],
  ["Connections", "connections"],
  ["Followers", "followers"],
  ["Search query", "search_query"],
  ["Collected at", "collected_at"],
  ["Scrape status", "scrape_status"],
  ["Scrape error", "scrape_error"],
  ["Profile text", "profile_text"],
  ["Profile sections JSON", "profile_sections_json"],
  ["Search card text", "search_card_text"],
];

const header = columns.map(([label]) => label);
const rows = profiles.map((profile) => columns.map(([, key]) => {
  const value = profile[key];
  if (Array.isArray(value)) return value.join("; ");
  return value ?? "";
}));
const profileMatrix = [header, ...rows];
const lastProfileRow = Math.max(1, profileMatrix.length);
const lastProfileCol = String.fromCharCode(64 + columns.length);
profilesSheet.getRange(`A1:${lastProfileCol}${lastProfileRow}`).values = profileMatrix;
profilesSheet.showGridLines = true;
profilesSheet.freezePanes.freezeRows(1);
profilesSheet.getRange(`A1:${lastProfileCol}${lastProfileRow}`).format.font = {
  name: fontFamily,
  size: 10,
};
profilesSheet.getRange(`A1:${lastProfileCol}1`).format = {
  fill: "#1F4E78",
  font: { name: fontFamily, size: 10, bold: true, color: "#FFFFFF" },
  horizontalAlignment: "center",
  verticalAlignment: "center",
  wrapText: true,
};
if (rows.length > 0) {
  profilesSheet.getRange(`A2:${lastProfileCol}${lastProfileRow}`).format = {
    verticalAlignment: "top",
    wrapText: true,
  };
}
const table = profilesSheet.tables.add(
  `A1:${lastProfileCol}${lastProfileRow}`,
  true,
  "LinkedInProfilesTable",
);
table.showFilterButton = true;
try { table.style = "TableStyleMedium2"; } catch (_) {}

const widths = [34, 24, 34, 22, 34, 42, 46, 42, 34, 32, 28, 14, 14, 30, 22, 16, 34, 60, 60, 44];
for (let index = 0; index < widths.length; index += 1) {
  const col = String.fromCharCode(65 + index);
  profilesSheet.getRange(`${col}:${col}`).format.columnWidth = widths[index];
}
profilesSheet.getRange(`A1:${lastProfileCol}${lastProfileRow}`).format.rowHeight = 30;
profilesSheet.getRange("A1").format.rowHeight = 34;

const summaryRows = [
  ["Metric", "Value"],
  ["Run ID", summary.run_id ?? ""],
  ["Status", summary.status ?? ""],
  ["Started at", summary.started_at ?? ""],
  ["Finished at", summary.finished_at ?? ""],
  ["Search queries", (summary.queries ?? []).join("\n")],
  ["Profiles discovered", summary.profiles_discovered ?? 0],
  ["Profiles scraped", summary.profiles_scraped ?? 0],
  ["Profiles scraped successfully", summary.profiles_ok ?? 0],
  ["Profiles failed", summary.profiles_failed ?? 0],
  ["Workbook sheet", "Profiles"],
];
summarySheet.getRange(`A1:B${summaryRows.length}`).values = summaryRows;
summarySheet.showGridLines = false;
summarySheet.getRange(`A1:B${summaryRows.length}`).format.font = { name: fontFamily, size: 10 };
summarySheet.getRange("A1:B1").format = {
  fill: "#1F4E78",
  font: { name: fontFamily, size: 10, bold: true, color: "#FFFFFF" },
  horizontalAlignment: "center",
  verticalAlignment: "center",
};
summarySheet.getRange(`A2:A${summaryRows.length}`).format.font = { name: fontFamily, size: 10, bold: true };
summarySheet.getRange(`A1:B${summaryRows.length}`).format.wrapText = true;
summarySheet.getRange("A:A").format.columnWidth = 30;
summarySheet.getRange("B:B").format.columnWidth = 70;
summarySheet.getRange(`A1:B${summaryRows.length}`).format.rowHeight = 24;
summarySheet.getRange("A1:B1").format.rowHeight = 30;

workbook.worksheets.setActiveWorksheet("Profiles");
workbook.recalculate();

const outputDir = xlsxPath.replace(/[\\/][^\\/]+$/, "");
await fs.mkdir(outputDir, { recursive: true });
if (process.env.PROFILE_EXPORT_PREVIEW !== "0") {
  const profilePreview = await workbook.render({ sheetName: "Profiles", autoCrop: "all", scale: 0.5, format: "png" });
  await fs.writeFile(`${outputDir}/profiles_preview.png`, new Uint8Array(await profilePreview.arrayBuffer()));
  const summaryPreview = await workbook.render({ sheetName: "Summary", autoCrop: "all", scale: 1, format: "png" });
  await fs.writeFile(`${outputDir}/summary_preview.png`, new Uint8Array(await summaryPreview.arrayBuffer()));
}
const output = await SpreadsheetFile.exportXlsx(workbook);
await output.save(xlsxPath);

if (process.env.PROFILE_EXPORT_VERIFY !== "0") {
  const reopened = await SpreadsheetFile.importXlsx(await FileBlob.load(xlsxPath));
  const verification = {
    sheets: (await reopened.inspect({ kind: "sheet", include: "id,name" })).ndjson,
    profiles: (await reopened.inspect({ kind: "table", sheetId: "Profiles", range: `A1:${lastProfileCol}${Math.min(lastProfileRow, 5)}`, tableMaxRows: 5, tableMaxCols: 20, maxChars: 8000 })).ndjson,
    summary: (await reopened.inspect({ kind: "table", sheetId: "Summary", range: `A1:B${summaryRows.length}`, tableMaxRows: 20, tableMaxCols: 2, maxChars: 4000 })).ndjson,
  };
  await fs.writeFile(`${outputDir}/xlsx_verification.json`, JSON.stringify(verification, null, 2), "utf8");
}
