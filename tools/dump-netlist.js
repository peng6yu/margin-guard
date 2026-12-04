// Export the schematic netlist to stdout via `lceda-pro invoke`.
// The page MUST be opened and activated first, otherwise getNetlist returns "".
// The project tree also loads asynchronously after `open`, so wait for it.
await eda.dmt_Project.waitForReady();

async function pagesOf() {
  for (let i = 0; i < 20; i++) {
    const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
    if (pages && pages.length) return pages;
    await new Promise(r => setTimeout(r, 250));
    await eda.dmt_Project.waitForReady();
  }
  return [];
}

const pages = await pagesOf();
if (!pages.length) throw new Error('no schematic page after waiting');
const out = [];
for (const page of pages) {
  const tab = await eda.dmt_EditorControl.openDocument(page.uuid);
  if (!tab) throw new Error('openDocument failed for ' + page.name);
  const ready = await eda.dmt_EditorControl.waitForDocumentReady(tab);
  if (!ready) throw new Error('page not ready: ' + page.name);
  await eda.sch_Document.waitForAllDocsConsistent({ timeout: 15000 });
  const text = await eda.sch_Netlist.getNetlist('JLCEDA');
  if (!text) throw new Error('empty netlist for ' + page.name);
  out.push({ page: page.name, netlist: JSON.parse(text) });
}
return out.length === 1 ? out[0].netlist : out;
