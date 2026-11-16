// Job dialogs own their observation lifetime; server jobs survive dialog closure.
export function createJobUI({ call, h, btn, showOverlay, downloadLink, reloadAll, notify, api, API }) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  async function awaitJob(id, label) {
    const controller = new AbortController();
    const status = h("div", { class: "pl-pre", role: "status", "aria-live": "polite" }, "Queued…");
    let close;
    close = showOverlay(h("div", { class: "pl-editor" }, h("strong", {}, label), status,
      h("div", { class: "pl-dim" }, "This job continues if you close this window. Check Recent jobs in Settings and backups for its status."), btn("Close", () => close())),
      { className: "pl-narrow", onClose: () => controller.abort() });
    try {
      while (!controller.signal.aborted) {
        const job = await call(`/jobs/${id}`, { signal: controller.signal });
        if (controller.signal.aborted) return null;
        status.textContent = job.state === "running" ? "Working…" : job.state;
        if (job.state === "failed") throw new Error(job.error || "Job failed");
        if (job.state === "complete") { close(); return job.result; }
        await sleep(500);
      }
      return null;
    } catch (error) {
      if (controller.signal.aborted) return null;
      status.textContent = error.message; throw error;
    }
  }

  async function exportSelection(selection) {
    const { job } = await call("/export", { method: "POST", body: selection });
    const result = await awaitJob(job, "Export library");
    if (!result) return;
    let close;
    close = showOverlay(h("div", { class: "pl-editor" }, h("strong", {}, `${result.count} entries exported`),
      downloadLink(`/jobs/${job}/download`, "Download archive"), btn("Close", () => close())), { className: "pl-narrow" });
  }

  function chooseImport() {
    const input = h("input", { type: "file", accept: ".zip" });
    input.addEventListener("change", async () => {
      if (!input.files?.[0]) return;
      try {
        const response = await api.fetchApi(`${API}/import/preview`, { method: "POST", body: input.files[0], headers: { "Content-Type": "application/zip" } });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Upload failed");
        const report = await awaitJob(data.job, "Check archive");
        if (!report) return;
        showImportPreview(data.job, report);
      } catch (error) { notify(error.message, "error"); }
    });
    input.click();
  }

  function showImportPreview(id, report) {
    let close;
    close = showOverlay(h("div", { class: "pl-editor" }, h("strong", {}, "Import preview"),
      h("div", {}, `${report.new} new · ${report.duplicates} existing · ${report.conflict_count ?? report.conflicts.length} annotation conflicts`),
      h("div", { class: "pl-dim" }, "Local edits and removals are preserved. Missing information, tags, collections and distinct history are merged."),
      report.conflicts_truncated ? h("div", {}, "Showing a shortened conflict preview. Download the full report for all details.") : null,
      downloadLink(`/jobs/${id}/download`, "Download full preview report"),
      ...report.conflicts.map((conflict) => h("details", {}, h("summary", {}, `Conflict: ${conflict.field}`),
        h("div", { class: "pl-pre" }, `Local: ${conflict.local}\nImported: ${conflict.imported}`))),
      btn("Import archive", async () => {
        close();
        const result = await call("/import/commit", { method: "POST", body: { preview_job: id } });
        if (!await awaitJob(result.job, "Import library")) return;
        reloadAll();
        let finish;
        finish = showOverlay(h("div", { class: "pl-editor" }, h("strong", {}, "Import complete"),
          downloadLink(`/jobs/${result.job}/download`, "Download import report"), btn("Close", () => finish())), { className: "pl-narrow" });
      }, { primary: true }), btn("Cancel", () => close())), { className: "pl-narrow" });
  }

  return { awaitJob, exportSelection, chooseImport, showImportPreview };
}
